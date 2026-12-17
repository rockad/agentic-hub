#!/usr/bin/env bun
/**
 * Builds the agents of plugins/subagents for three harnesses from one source per agent.
 *
 *   bun scripts/build-agents.ts           write the generated files
 *   bun scripts/build-agents.ts --check   write nothing, fail when a generated file is out of date (CI)
 *
 * Source: src/<id>.md, YAML front matter plus the system prompt. Output:
 *   agents/<id>.md          Antigravity (it reads only this folder of a plugin)
 *   claude/agents/<id>.md   Claude Code (named by "agents" in .claude-plugin/plugin.json, which is kept in step)
 *   codex/agents/<id>.toml  Codex (a role file; Codex plugins cannot carry roles, so the user copies it)
 *
 * In the prompt, {{tool:<capability>}} becomes the harness's own tool names.
 */
import * as fs from 'node:fs';
import * as path from 'node:path';

type Capability = 'read' | 'edit' | 'write' | 'shell' | 'web-search' | 'web-fetch';
type Harness = 'antigravity' | 'claude' | 'codex';

export type Agent = {
  id: string;
  title: string;
  description: string;
  can: Capability[];
  mcp: string[];
  hidden: boolean;
  body: string;
};

const ANTIGRAVITY: Record<Capability, string> = {
  read: 'view_file',
  edit: 'replace_file_content',
  write: 'write_to_file',
  shell: 'run_command',
  'web-search': 'search_web',
  'web-fetch': 'read_url_content',
};

const CLAUDE: Record<Capability, string[]> = {
  read: ['Read', 'Grep', 'Glob'],
  edit: ['Edit', 'NotebookEdit'],
  write: ['Write'],
  shell: ['Bash'],
  'web-search': ['WebSearch'],
  'web-fetch': ['WebFetch'],
};

const CODEX: Record<Capability, string> = {
  read: 'reading files',
  edit: 'editing files',
  write: 'creating files',
  shell: 'the shell',
  'web-search': 'web search',
  'web-fetch': 'web search',
};

const CAPABILITIES = Object.keys(ANTIGRAVITY) as Capability[];
const FIELDS = ['id', 'title', 'description', 'can', 'mcp', 'hidden'];
const ticked = (names: string[]): string => names.map((n) => `\`${n}\``).join(', ');

/** The text of {{tool:<name>}}. `message` is not a permission: it is how the agent reports back. */
function toolText(harness: Harness, name: string): string | null {
  if (name === 'message') return harness === 'antigravity' ? '`send_message`' : 'your final message';
  if (!CAPABILITIES.includes(name as Capability)) return null;
  const cap = name as Capability;
  if (harness === 'antigravity') return ticked([ANTIGRAVITY[cap]]);
  if (harness === 'claude') return ticked(CLAUDE[cap]);
  return CODEX[cap];
}

function isStringList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((v) => typeof v === 'string' && v !== '');
}

export function parseSource(file: string, text: string): Agent {
  const fail = (why: string): never => {
    throw new Error(`${file}: ${why}`);
  };
  const match = text.match(/^---\n([\s\S]*?)\n---\n\n(\S[\s\S]*\n)$/);
  if (!match) return fail('expected front matter between "---" lines, one empty line, then the prompt with a final newline');
  const data = Bun.YAML.parse(match[1]) as Record<string, unknown> | null;
  if (!data || typeof data !== 'object' || Array.isArray(data)) return fail('the front matter is not a map');

  const unknown = Object.keys(data).filter((k) => !FIELDS.includes(k));
  if (unknown.length > 0) fail(`unknown field: ${unknown.join(', ')}`);
  const missing = FIELDS.filter((k) => !(k in data));
  if (missing.length > 0) fail(`missing field: ${missing.join(', ')}`);

  const { id, title, description, can, mcp, hidden } = data;
  if (typeof id !== 'string' || !/^[a-z0-9]+(-[a-z0-9]+)*$/.test(id)) return fail('"id" must be kebab-case');
  if (`${id}.md` !== path.basename(file)) fail(`"id" is ${id}, so the file must be ${id}.md`);
  if (typeof title !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9 -]*$/.test(title)) return fail('"title" must be plain words');
  if (typeof description !== 'string' || description.trim() === '' || description.includes('\n')) {
    return fail('"description" must be one non-empty line');
  }
  if (!isStringList(can)) return fail('"can" must be a list of capabilities');
  const badCan = can.filter((c) => !CAPABILITIES.includes(c as Capability));
  if (badCan.length > 0) fail(`unknown capability: ${badCan.join(', ')} (known: ${CAPABILITIES.join(', ')})`);
  if (!can.includes('read')) fail('every agent needs the "read" capability');
  if (!isStringList(mcp)) return fail('"mcp" must be a list of server names');
  if (typeof hidden !== 'boolean') return fail('"hidden" must be true or false');
  return { id, title, description, can: can as Capability[], mcp, hidden, body: match[2] };
}

function renderBody(agent: Agent, harness: Harness): string {
  const body = agent.body.replace(/\{\{tool:([a-z-]+)\}\}/g, (label, name: string) => {
    const text = toolText(harness, name);
    if (text === null) throw new Error(`${agent.id}: unknown label ${label}`);
    return text;
  });
  const left = body.match(/\{\{[^}]*\}\}/);
  if (left) throw new Error(`${agent.id}: unknown label ${left[0]}`);
  return body;
}

const yamlString = (s: string): string => `'${s.replaceAll("'", "''")}'`;
const generatedNote = (agent: Agent): string =>
  `# Generated from src/${agent.id}.md by scripts/build-agents.ts. Do not edit.`;

export function renderAntigravity(agent: Agent): string {
  return [
    '---',
    `name: ${agent.title}`,
    `description: ${yamlString(agent.description)}`,
    `tools: [${agent.can.map((c) => ANTIGRAVITY[c]).join(', ')}]`,
    `mcp_servers: [${agent.mcp.join(', ')}]`,
    `hidden: ${agent.hidden}`,
    '---',
    '',
    renderBody(agent, 'antigravity'),
  ].join('\n');
}

/**
 * Claude Code gets a deny list, not `tools`: an allow list would also cut off every MCP tool, and the names of those
 * depend on how the server was installed. `mcpServers` is ignored for the agents of a plugin, so it is not written.
 */
export function renderClaude(agent: Agent): string {
  const denied = CAPABILITIES.filter((c) => !agent.can.includes(c)).flatMap((c) => CLAUDE[c]);
  return [
    '---',
    generatedNote(agent),
    `name: ${agent.id}`,
    `description: ${yamlString(agent.description)}`,
    ...(denied.length > 0 ? [`disallowedTools: ${denied.join(', ')}`] : []),
    '---',
    '',
    renderBody(agent, 'claude'),
  ].join('\n');
}

/** Codex drops a role file with an unknown key or without instructions and says nothing, so the result is read back. */
export function renderCodex(agent: Agent): string {
  const body = renderBody(agent, 'codex');
  if (body.includes("'''")) throw new Error(`${agent.id}: the prompt contains ''', which would end the TOML string`);
  const text = [
    generatedNote(agent),
    `name = ${JSON.stringify(agent.id)}`,
    `description = ${JSON.stringify(agent.description)}`,
    `developer_instructions = '''\n${body}'''`,
    '',
  ].join('\n');
  const back = Bun.TOML.parse(text) as Record<string, unknown>;
  // TOML drops the newline right after the opening quotes; the parser of Bun 1.3 keeps it.
  const instructions = String(back.developer_instructions).replace(/^\n/, '');
  if (back.name !== agent.id || back.description !== agent.description || instructions !== body) {
    throw new Error(`${agent.id}: the TOML does not read back as written`);
  }
  return text;
}

const TARGETS: { dir: string; ext: string; render: (agent: Agent) => string }[] = [
  { dir: 'agents', ext: '.md', render: renderAntigravity },
  { dir: 'claude/agents', ext: '.md', render: renderClaude },
  { dir: 'codex/agents', ext: '.toml', render: renderCodex },
];
const MANIFEST = '.claude-plugin/plugin.json';

const readOrNull = (file: string): string | null => (fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : null);

/** Every generated file of the plugin at `root`, by relative path. */
export function expectedFiles(root: string): Map<string, string> {
  const src = path.join(root, 'src');
  const names = fs.readdirSync(src).filter((n) => n.endsWith('.md')).sort();
  if (names.length === 0) throw new Error(`${src}: no agent sources`);
  const agents = names.map((n) => parseSource(path.join('src', n), fs.readFileSync(path.join(src, n), 'utf8')));

  const files = new Map<string, string>();
  for (const { dir, ext, render } of TARGETS) {
    for (const agent of agents) files.set(`${dir}/${agent.id}${ext}`, render(agent));
  }
  const manifest = JSON.parse(fs.readFileSync(path.join(root, MANIFEST), 'utf8')) as Record<string, unknown>;
  const listed = agents.map((a) => `./claude/agents/${a.id}.md`);
  files.set(MANIFEST, `${JSON.stringify({ ...manifest, agents: listed }, null, 2)}\n`);
  return files;
}

/** What differs between the plugin at `root` and its sources. Empty when everything is up to date. */
export function drift(root: string, files: Map<string, string> = expectedFiles(root)): string[] {
  const problems: string[] = [];
  for (const [rel, text] of files) {
    const now = readOrNull(path.join(root, rel));
    if (now === null) problems.push(`missing: ${rel}`);
    else if (now !== text) problems.push(`out of date: ${rel}`);
  }
  for (const { dir } of TARGETS) {
    const abs = path.join(root, dir);
    if (!fs.existsSync(abs)) continue;
    for (const name of fs.readdirSync(abs).sort()) {
      if (!files.has(`${dir}/${name}`)) problems.push(`no source: ${dir}/${name}`);
    }
  }
  return problems;
}

/** Writes the generated files. A file without a source is reported, never deleted. */
export function build(root: string): string[] {
  const files = expectedFiles(root);
  for (const [rel, text] of files) {
    const abs = path.join(root, rel);
    if (readOrNull(abs) === text) continue;
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    fs.writeFileSync(abs, text);
    console.log(`wrote ${rel}`);
  }
  return drift(root, files);
}

if (import.meta.main) {
  const args = process.argv.slice(2);
  if (args.some((a) => a !== '--check')) {
    console.error('usage: bun scripts/build-agents.ts [--check]');
    process.exit(2);
  }
  const root = path.resolve(import.meta.dir, '../plugins/subagents');
  const check = args.includes('--check');
  try {
    const problems = check ? drift(root) : build(root);
    for (const p of problems) console.error(`❌ plugins/subagents: ${p}`);
    if (problems.length > 0) {
      console.error(check ? 'Edit src/, run `bun scripts/build-agents.ts` and commit the result.' : 'Delete the files that have no source.');
      process.exit(1);
    }
    console.log('✅ plugins/subagents: the generated agents match src/');
  } catch (error) {
    console.error(`❌ plugins/subagents: ${error instanceof Error ? error.message : String(error)}`);
    process.exit(1);
  }
}
