#!/usr/bin/env bun
/**
 * Manifest Validator & CI Guard for agentic-hub
 * Validates all .claude-plugin/plugin.json, plugin.json, and .mcp.json files across plugins/, and a file
 * that a .claude-plugin/plugin.json names in its "mcpServers" field.
 *
 * Checks:
 *  1. Valid JSON formatting.
 *  2. In .claude-plugin/plugin.json, file/script paths (e.g. hooks) start with "./".
 *  3. In .mcp.json, remote servers (having "url") declare "type": "http".
 *  4. Per plugins/<dir>, the name and version (when present) of plugin.json, .claude-plugin/plugin.json and
 *     the plugin's entries in .claude-plugin/marketplace.json and marketplace.json are equal.
 *  5. Root marketplace.json schema invariants: kebab-case plugins[].name (matching id and plugins/<dir>),
 *     non-empty displayName/description/version, existing plugins/<dir> and standalone_skills paths on disk.
 *  6. Zero symlinks inside plugins/ and skills/ (skipping node_modules, .git, .venv, venv, __pycache__, dist).
 *  7. Doc drift guards: ban `agy marketplace add` across docs/skills and require valid marketplace/GitHub
 *     install instructions in every marketplace plugin's README.md.
 */
import * as fsSync from 'node:fs';
import * as fs from 'node:fs/promises';
import * as path from 'node:path';

export interface ValidationIssue {
  file: string;
  message: string;
}

export interface ValidationResult {
  filesChecked: number;
  errors: ValidationIssue[];
}

export const SYMLINK_SKIP_DIRS = new Set([
  'node_modules',
  '.git',
  '.venv',
  'venv',
  '__pycache__',
  'dist',
]);

const FIND_SKIP_DIRS = new Set([
  ...SYMLINK_SKIP_DIRS,
  '.agents',
]);

const DEFAULT_REPO_ROOT = path.resolve(import.meta.dir, '..');

function pushError(errors: ValidationIssue[], filePath: string, message: string): void {
  errors.push({ file: filePath, message });
}

async function findFiles(dir: string, fileNames: Set<string>): Promise<string[]> {
  const results: string[] = [];
  try {
    const entries = await fs.readdir(dir, { withFileTypes: true });
    for (const entry of entries) {
      if (FIND_SKIP_DIRS.has(entry.name)) continue;
      const fullPath = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        results.push(...(await findFiles(fullPath, fileNames)));
      } else if (entry.isFile() && fileNames.has(entry.name)) {
        results.push(fullPath);
      }
    }
  } catch {
    // skip unreadable
  }
  return results;
}

function validateClaudePluginJson(filePath: string, data: any, errors: ValidationIssue[]): void {
  // Check known path fields like "hooks"
  if (typeof data.hooks === 'string') {
    if (!data.hooks.startsWith('./')) {
      pushError(errors, filePath, `"hooks" path "${data.hooks}" must start with "./"`);
    }
  }

  // Check any additional relative path fields that might be configured
  for (const [key, val] of Object.entries(data)) {
    if (typeof val === 'string' && (key.endsWith('Path') || key === 'entrypoint' || key === 'script')) {
      if (!val.startsWith('./') && !val.startsWith('/') && !val.startsWith('http://') && !val.startsWith('https://')) {
        pushError(errors, filePath, `path field "${key}" with value "${val}" must start with "./"`);
      }
    }
  }
}

function validateMcpJson(filePath: string, data: any, errors: ValidationIssue[]): void {
  const mcpServers = data.mcpServers;
  if (!mcpServers || typeof mcpServers !== 'object') {
    pushError(errors, filePath, `missing or invalid "mcpServers" object`);
    return;
  }

  for (const [serverName, serverConfig] of Object.entries<any>(mcpServers)) {
    if (!serverConfig || typeof serverConfig !== 'object') {
      pushError(errors, filePath, `server "${serverName}" has invalid configuration`);
      continue;
    }

    // Remote servers (having url) must declare "type": "http"
    if (typeof serverConfig.url === 'string') {
      if (serverConfig.type !== 'http') {
        pushError(
          errors,
          filePath,
          `remote server "${serverName}" declares "url": "${serverConfig.url}" but must declare "type": "http" (found "${serverConfig.type}")`
        );
      }
    }
  }
}

async function readJson(filePath: string): Promise<any | null> {
  try {
    return JSON.parse(await fs.readFile(filePath, 'utf8'));
  } catch {
    return null; // a missing file is not drift; a syntax error is already reported by validatePluginManifests()
  }
}

const KEBAB_CASE_RE = /^[a-z0-9]+(-[a-z0-9]+)*$/;

async function pathExists(targetPath: string): Promise<boolean> {
  try {
    await fs.stat(targetPath);
    return true;
  } catch {
    return false;
  }
}

async function isDirectory(targetPath: string): Promise<boolean> {
  try {
    return (await fs.stat(targetPath)).isDirectory();
  } catch {
    return false;
  }
}

/**
 * Walk plugins/ and skills/ and fail if any entry is a symlink.
 * Skips node_modules, .git, .venv, venv, __pycache__, and dist.
 */
export async function validateNoSymlinks(repoRoot: string): Promise<ValidationIssue[]> {
  const errors: ValidationIssue[] = [];
  const roots = ['plugins', 'skills'].map((dirName) => path.join(repoRoot, dirName));

  async function walk(dir: string): Promise<void> {
    let entries: string[];
    try {
      entries = await fs.readdir(dir);
    } catch {
      return;
    }

    for (const name of entries) {
      if (SYMLINK_SKIP_DIRS.has(name)) continue;
      const fullPath = path.join(dir, name);
      let stat: fsSync.Stats;
      try {
        stat = fsSync.lstatSync(fullPath);
      } catch (err: any) {
        pushError(errors, fullPath, `Failed to lstat entry: ${err.message}`);
        continue;
      }

      if (stat.isSymbolicLink()) {
        pushError(
          errors,
          fullPath,
          `Symlink is not allowed inside plugins/ or skills/ (use a regular file or directory)`
        );
        continue;
      }

      if (stat.isDirectory()) {
        await walk(fullPath);
      }
    }
  }

  for (const root of roots) {
    let stat: fsSync.Stats;
    try {
      stat = fsSync.lstatSync(root);
    } catch {
      continue;
    }
    if (stat.isSymbolicLink()) {
      pushError(errors, root, `Symlink is not allowed for plugins/ or skills/ root`);
      continue;
    }
    if (stat.isDirectory()) {
      await walk(root);
    }
  }

  return errors;
}

/**
 * Validate root marketplace.json invariants for Antigravity + repo tooling without requiring the `agy` binary:
 * - plugins[].name must be unique lowercase kebab-case matching plugins[].id and `plugins/<name>`
 * - plugins[].displayName, description, and version must be non-empty strings
 * - plugins[].path (and optional skills[]) and standalone_skills[].path must exist on disk
 */
export async function validateRootMarketplace(
  repoRoot: string
): Promise<{ filesChecked: number; errors: ValidationIssue[] }> {
  const errors: ValidationIssue[] = [];
  const pluginsDir = path.join(repoRoot, 'plugins');
  const marketPath = path.join(repoRoot, 'marketplace.json');

  let raw: string;
  try {
    raw = await fs.readFile(marketPath, 'utf8');
  } catch (err: any) {
    pushError(errors, marketPath, `Failed to read root marketplace.json: ${err.message}`);
    return { filesChecked: 1, errors };
  }

  let data: any;
  try {
    data = JSON.parse(raw);
  } catch (err: any) {
    pushError(errors, marketPath, `Invalid JSON syntax: ${err.message}`);
    return { filesChecked: 1, errors };
  }

  if (!Array.isArray(data?.plugins) || data.plugins.length === 0) {
    pushError(errors, marketPath, `"plugins" must be a non-empty array`);
  } else {
    const seenNames = new Set<string>();
    for (let i = 0; i < data.plugins.length; i++) {
      const entry = data.plugins[i];
      const label = entry?.name || entry?.id || `plugins[${i}]`;

      if (typeof entry?.name !== 'string' || !KEBAB_CASE_RE.test(entry.name)) {
        pushError(errors, marketPath, `plugins[${i}] ("${label}"): "name" must be lowercase kebab-case (${KEBAB_CASE_RE})`);
      } else {
        if (seenNames.has(entry.name)) {
          pushError(errors, marketPath, `plugins[${i}] ("${entry.name}"): duplicate plugin name`);
        }
        seenNames.add(entry.name);
      }

      if (typeof entry?.id !== 'string' || entry.id.trim().length === 0) {
        pushError(errors, marketPath, `plugins[${i}] ("${label}"): "id" must be a non-empty string`);
      } else if (typeof entry?.name === 'string' && entry.id !== entry.name) {
        pushError(errors, marketPath, `plugins[${i}] ("${entry.name}"): "id" ("${entry.id}") must match "name" ("${entry.name}")`);
      }

      for (const field of ['displayName', 'description', 'version'] as const) {
        if (typeof entry?.[field] !== 'string' || entry[field].trim().length === 0) {
          pushError(errors, marketPath, `plugins[${i}] ("${label}"): "${field}" must be a non-empty string`);
        }
      }

      if (typeof entry?.path !== 'string' || entry.path.trim().length === 0) {
        pushError(errors, marketPath, `plugins[${i}] ("${label}"): "path" must be a non-empty string`);
      } else {
        const expectedPath = typeof entry?.name === 'string' ? `plugins/${entry.name}` : null;
        if (expectedPath && entry.path !== expectedPath) {
          pushError(errors, marketPath, `plugins[${i}] ("${entry.name}"): "path" ("${entry.path}") must equal "${expectedPath}"`);
        }
        const resolvedPluginDir = path.resolve(repoRoot, entry.path);
        const relToPlugins = path.relative(pluginsDir, resolvedPluginDir);
        if (relToPlugins.startsWith('..') || path.isAbsolute(relToPlugins)) {
          pushError(errors, marketPath, `plugins[${i}] ("${label}"): "path" ("${entry.path}") must reside under plugins/`);
        } else if (!(await isDirectory(resolvedPluginDir))) {
          pushError(errors, marketPath, `plugins[${i}] ("${label}"): plugin directory "${entry.path}" does not exist on disk`);
        }
      }

      if (entry?.skills !== undefined) {
        if (!Array.isArray(entry.skills)) {
          pushError(errors, marketPath, `plugins[${i}] ("${label}"): "skills" must be an array of paths when present`);
        } else {
          for (const skillPath of entry.skills) {
            if (typeof skillPath !== 'string' || !(await pathExists(path.resolve(repoRoot, skillPath, 'SKILL.md')))) {
              pushError(errors, marketPath, `plugins[${i}] ("${label}"): skill path "${skillPath}" is missing SKILL.md on disk`);
            }
          }
        }
      }
    }
  }

  if (!Array.isArray(data?.standalone_skills)) {
    pushError(errors, marketPath, `"standalone_skills" must be an array`);
  } else {
    const seenStandalone = new Set<string>();
    for (let i = 0; i < data.standalone_skills.length; i++) {
      const entry = data.standalone_skills[i];
      const label = entry?.id || `standalone_skills[${i}]`;
      if (typeof entry?.id !== 'string' || !KEBAB_CASE_RE.test(entry.id)) {
        pushError(errors, marketPath, `standalone_skills[${i}] ("${label}"): "id" must be lowercase kebab-case`);
      } else {
        if (seenStandalone.has(entry.id)) {
          pushError(errors, marketPath, `standalone_skills[${i}] ("${entry.id}"): duplicate standalone skill id`);
        }
        seenStandalone.add(entry.id);
      }

      if (typeof entry?.path !== 'string' || entry.path.trim().length === 0) {
        pushError(errors, marketPath, `standalone_skills[${i}] ("${label}"): "path" must be a non-empty string`);
      } else {
        const expectedPath = typeof entry?.id === 'string' ? `skills/${entry.id}` : null;
        if (expectedPath && entry.path !== expectedPath) {
          pushError(errors, marketPath, `standalone_skills[${i}] ("${entry.id}"): "path" ("${entry.path}") must equal "${expectedPath}"`);
        }
        const resolvedSkillDir = path.resolve(repoRoot, entry.path);
        if (!(await isDirectory(resolvedSkillDir)) || !(await pathExists(path.join(resolvedSkillDir, 'SKILL.md')))) {
          pushError(errors, marketPath, `standalone_skills[${i}] ("${label}"): "${entry.path}/SKILL.md" does not exist on disk`);
        }
      }
    }
  }

  return { filesChecked: 1, errors };
}

/**
 * Version drift guard: for every plugin in plugins/, marketplace.json, or .claude-plugin/marketplace.json,
 * plugin.json (agy), .claude-plugin/plugin.json (Claude Code), .claude-plugin/marketplace.json (source
 * "./plugins/<dir>"), and marketplace.json (path "plugins/<dir>") must agree on name and (when present) version.
 */
export async function validateVersionDrift(repoRoot: string): Promise<ValidationIssue[]> {
  const errors: ValidationIssue[] = [];
  const pluginsDir = path.join(repoRoot, 'plugins');
  const claudeMarketPath = path.join(repoRoot, '.claude-plugin', 'marketplace.json');
  const rootMarketPath = path.join(repoRoot, 'marketplace.json');
  const claudeMarket = await readJson(claudeMarketPath);
  const rootMarket = await readJson(rootMarketPath);

  const pluginNames = new Set<string>();
  try {
    const dirs = (await fs.readdir(pluginsDir, { withFileTypes: true })).filter((e) => e.isDirectory());
    for (const dir of dirs) pluginNames.add(dir.name);
  } catch {
    // plugins/ may not exist in minimal fixtures
  }

  for (const entry of claudeMarket?.plugins ?? []) {
    if (typeof entry?.source === 'string' && entry.source.startsWith('./plugins/')) {
      const name = entry.source.slice('./plugins/'.length).replace(/\/+$/, '');
      if (name && !name.includes('/')) pluginNames.add(name);
    }
  }

  for (const entry of rootMarket?.plugins ?? []) {
    if (typeof entry?.path === 'string' && entry.path.startsWith('plugins/')) {
      const name = entry.path.slice('plugins/'.length).replace(/\/+$/, '');
      if (name && !name.includes('/')) pluginNames.add(name);
    }
  }

  for (const pluginName of [...pluginNames].sort()) {
    const base = path.join(pluginsDir, pluginName);
    const found: { where: string; file: string; name?: string; version?: string }[] = [];

    const agy = await readJson(path.join(base, 'plugin.json'));
    if (agy) {
      found.push({ where: 'plugin.json', file: path.join(base, 'plugin.json'), name: agy.name, version: agy.version });
    }

    const claudeFile = path.join(base, '.claude-plugin', 'plugin.json');
    const claude = await readJson(claudeFile);
    if (claude) {
      found.push({ where: '.claude-plugin/plugin.json', file: claudeFile, name: claude.name, version: claude.version });
    }

    const cm = (claudeMarket?.plugins ?? []).find((p: any) => p.source === `./plugins/${pluginName}`);
    if (cm) {
      found.push({
        where: '.claude-plugin/marketplace.json',
        file: claudeMarketPath,
        name: cm.name,
        version: cm.version,
      });
    }

    const rm = (rootMarket?.plugins ?? []).find((p: any) => p.path === `plugins/${pluginName}`);
    if (rm) {
      found.push({
        where: 'marketplace.json',
        file: rootMarketPath,
        name: rm.name ?? rm.id,
        version: rm.version,
      });
    }

    if (found.length < 2) continue;

    const first = found[0];
    for (const other of found.slice(1)) {
      if (other.name !== first.name) {
        pushError(
          errors,
          other.file,
          `plugins/${pluginName}: name "${other.name}" in ${other.where} differs from "${first.name}" in ${first.where}`
        );
      }
    }

    const withVersion = found.filter((entry) => entry.version !== undefined);
    if (withVersion.length >= 2) {
      const baseline = withVersion[0];
      for (const other of withVersion.slice(1)) {
        if (other.version !== baseline.version) {
          pushError(
            errors,
            other.file,
            `plugins/${pluginName}: version "${other.version}" in ${other.where} differs from "${baseline.version}" in ${baseline.where}`
          );
        }
      }
    }
  }

  return errors;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

export function hasValidPluginInstallLine(content: string, pluginName: string): boolean {
  const name = escapeRegExp(pluginName);
  const claudeMarketplaceRe = new RegExp(
    `(?:^|[\\s\`])(?:claude\\s+plugin\\s+install|/plugin\\s+install)\\s+${name}(?:@[a-z0-9][a-z0-9._-]*|\\s+--marketplace\\s+\\S+)`,
    'm'
  );
  const agyGithubRe = new RegExp(
    `(?:^|[\\s\`])agy\\s+plugin\\s+install\\s+https://github\\.com/\\S+/plugins/${name}(?:[\\s\`/]|$)`,
    'm'
  );
  return claudeMarketplaceRe.test(content) || agyGithubRe.test(content);
}

const BANNED_COMMAND_RE = /\bagy\s+marketplace\s+add\b/;

// Doc drift guards:
// 1. Scan README.md, AGENTS.md, plugins/*/README.md, skills/*/SKILL.md, and plugins/*/skills/*/SKILL.md
//    for the non-existent command `agy marketplace add`.
// 2. For every marketplace plugin that has a README.md, verify it includes a valid marketplace or GitHub
//    install line (e.g. `/plugin install <name>@agentic-hub`, `/plugin install <name> --marketplace ...`,
//    `claude plugin install <name>@...`, or `agy plugin install https://github.com/.../plugins/<name>`).
export async function validateDocDrift(
  repoRoot: string
): Promise<{ filesChecked: number; errors: ValidationIssue[] }> {
  const errors: ValidationIssue[] = [];
  const docFiles = new Set<string>();

  for (const topDoc of ['README.md', 'AGENTS.md']) {
    const full = path.join(repoRoot, topDoc);
    if (await pathExists(full)) docFiles.add(full);
  }

  const pluginsDir = path.join(repoRoot, 'plugins');
  try {
    const pluginEntries = await fs.readdir(pluginsDir, { withFileTypes: true });
    for (const entry of pluginEntries) {
      if (!entry.isDirectory() || SYMLINK_SKIP_DIRS.has(entry.name)) continue;
      const pluginBase = path.join(pluginsDir, entry.name);
      const pluginReadme = path.join(pluginBase, 'README.md');
      if (await pathExists(pluginReadme)) docFiles.add(pluginReadme);

      const pluginSkillsDir = path.join(pluginBase, 'skills');
      try {
        const skillEntries = await fs.readdir(pluginSkillsDir, { withFileTypes: true });
        for (const skill of skillEntries) {
          if (!skill.isDirectory() || SYMLINK_SKIP_DIRS.has(skill.name)) continue;
          const skillMd = path.join(pluginSkillsDir, skill.name, 'SKILL.md');
          if (await pathExists(skillMd)) docFiles.add(skillMd);
        }
      } catch {
        // plugin may have no skills/ directory
      }
    }
  } catch {
    // plugins/ may not exist in minimal fixtures
  }

  const skillsDir = path.join(repoRoot, 'skills');
  try {
    const skillEntries = await fs.readdir(skillsDir, { withFileTypes: true });
    for (const skill of skillEntries) {
      if (!skill.isDirectory() || SYMLINK_SKIP_DIRS.has(skill.name)) continue;
      const skillMd = path.join(skillsDir, skill.name, 'SKILL.md');
      if (await pathExists(skillMd)) docFiles.add(skillMd);
    }
  } catch {
    // skills/ may not exist in minimal fixtures
  }

  const contentByFile = new Map<string, string>();
  for (const docFile of [...docFiles].sort()) {
    try {
      const content = await fs.readFile(docFile, 'utf8');
      contentByFile.set(docFile, content);
      const lines = content.split(/\r?\n/);
      for (let idx = 0; idx < lines.length; idx++) {
        if (BANNED_COMMAND_RE.test(lines[idx])) {
          pushError(
            errors,
            docFile,
            `Line ${idx + 1}: non-existent command "agy marketplace add" is banned; use "agy plugin install <url-or-path>" instead`
          );
        }
      }
    } catch (err: any) {
      pushError(errors, docFile, `Failed to read documentation file: ${err.message}`);
    }
  }

  const rootMarket = await readJson(path.join(repoRoot, 'marketplace.json'));
  const claudeMarket = await readJson(path.join(repoRoot, '.claude-plugin', 'marketplace.json'));
  const marketplacePlugins = new Set<string>();

  for (const entry of rootMarket?.plugins ?? []) {
    if (typeof entry?.path === 'string' && entry.path.startsWith('plugins/')) {
      const name = entry.path.slice('plugins/'.length).replace(/\/+$/, '');
      if (name && !name.includes('/')) marketplacePlugins.add(name);
    }
  }
  for (const entry of claudeMarket?.plugins ?? []) {
    if (typeof entry?.source === 'string' && entry.source.startsWith('./plugins/')) {
      const name = entry.source.slice('./plugins/'.length).replace(/\/+$/, '');
      if (name && !name.includes('/')) marketplacePlugins.add(name);
    }
  }

  for (const pluginName of [...marketplacePlugins].sort()) {
    const readmePath = path.join(pluginsDir, pluginName, 'README.md');
    if (!(await pathExists(readmePath))) continue;
    const content = contentByFile.get(readmePath) ?? (await fs.readFile(readmePath, 'utf8'));
    if (!hasValidPluginInstallLine(content, pluginName)) {
      pushError(
        errors,
        readmePath,
        `Plugin README for "${pluginName}" must include a valid marketplace or GitHub install line (e.g. "/plugin install ${pluginName}@agentic-hub", "/plugin install ${pluginName} --marketplace rockad/agentic-hub", or "agy plugin install https://github.com/rockad/agentic-hub/tree/main/plugins/${pluginName}")`
      );
    }
  }

  return { filesChecked: docFiles.size, errors };
}

export async function validatePluginManifests(
  repoRoot: string
): Promise<{ filesChecked: number; errors: ValidationIssue[] }> {
  const errors: ValidationIssue[] = [];
  let filesChecked = 0;
  const pluginsDir = path.join(repoRoot, 'plugins');
  const targetNames = new Set(['plugin.json', '.mcp.json']);
  const manifestFiles = await findFiles(pluginsDir, targetNames);

  for (const filePath of manifestFiles) {
    filesChecked++;
    let rawContent: string;
    try {
      rawContent = await fs.readFile(filePath, 'utf8');
    } catch (err: any) {
      pushError(errors, filePath, `Failed to read file: ${err.message}`);
      continue;
    }

    let parsed: any;
    try {
      parsed = JSON.parse(rawContent);
    } catch (err: any) {
      pushError(errors, filePath, `Invalid JSON syntax: ${err.message}`);
      continue;
    }

    if (filePath.endsWith(path.join('.claude-plugin', 'plugin.json'))) {
      validateClaudePluginJson(filePath, parsed, errors);
      // A manifest may point `mcpServers` at a file of any name (coordination: ./claude/mcp.json, so agy,
      // which never loads a .mcp.json, finds nothing to warn about): validate that file like a .mcp.json.
      if (typeof parsed.mcpServers === 'string') {
        const target = path.resolve(path.dirname(path.dirname(filePath)), parsed.mcpServers);
        const pluginRoot = path.dirname(path.dirname(filePath));
        if (!parsed.mcpServers.startsWith('./') || path.relative(pluginRoot, target).startsWith('..')) {
          pushError(errors, filePath, `"mcpServers" path "${parsed.mcpServers}" must start with "./" and stay inside the plugin`);
        } else {
          const mcp = await readJson(target);
          if (mcp === null) {
            pushError(errors, filePath, `"mcpServers" points at "${parsed.mcpServers}", which is missing or not valid JSON`);
          } else {
            filesChecked++;
            validateMcpJson(target, mcp, errors);
          }
        }
      }
    }

    if (path.basename(filePath) === '.mcp.json') {
      validateMcpJson(filePath, parsed, errors);
    }
  }

  return { filesChecked, errors };
}

export async function validateAll(repoRoot: string = DEFAULT_REPO_ROOT): Promise<ValidationResult> {
  const manifestResult = await validatePluginManifests(repoRoot);
  const marketResult = await validateRootMarketplace(repoRoot);
  const versionErrors = await validateVersionDrift(repoRoot);
  const symlinkErrors = await validateNoSymlinks(repoRoot);
  const docResult = await validateDocDrift(repoRoot);

  return {
    filesChecked: manifestResult.filesChecked + marketResult.filesChecked + docResult.filesChecked,
    errors: [
      ...manifestResult.errors,
      ...marketResult.errors,
      ...versionErrors,
      ...symlinkErrors,
      ...docResult.errors,
    ],
  };
}

async function main(): Promise<void> {
  const repoRoot = DEFAULT_REPO_ROOT;
  console.log(`🔍 Scanning ${path.relative(repoRoot, path.join(repoRoot, 'plugins'))} for manifests, symlinks, and doc drift...`);
  const result = await validateAll(repoRoot);

  for (const issue of result.errors) {
    const relPath = path.relative(repoRoot, issue.file) || issue.file;
    console.error(`❌ [ERROR] ${relPath}: ${issue.message}`);
  }

  console.log(`\n📋 Validation Summary:`);
  console.log(`   Files checked: ${result.filesChecked}`);
  console.log(`   Errors found:  ${result.errors.length}`);

  if (result.errors.length > 0) {
    console.error(`\n❌ Manifest validation failed with ${result.errors.length} error(s).`);
    process.exit(1);
  } else {
    console.log(`\n✓ All manifests validated successfully.`);
    process.exit(0);
  }
}

if (import.meta.main) {
  await main();
}
