import { afterEach, describe, expect, test } from 'bun:test';
import * as fs from 'node:fs/promises';
import * as os from 'node:os';
import * as path from 'node:path';
import {
  hasValidPluginInstallLine,
  validateAll,
  validateDocDrift,
  validateNoSymlinks,
  validateVersionDrift,
} from './validate-manifests.ts';

const tempDirs: string[] = [];

async function makeTempRepo(): Promise<string> {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'agentic-hub-validate-'));
  tempDirs.push(dir);
  return dir;
}

async function writeFileEnsuringDir(filePath: string, content: string): Promise<void> {
  await fs.mkdir(path.dirname(filePath), { recursive: true });
  await fs.writeFile(filePath, content, 'utf8');
}

async function writeJson(filePath: string, value: unknown): Promise<void> {
  await writeFileEnsuringDir(filePath, JSON.stringify(value, null, 2) + '\n');
}

async function seedValidPluginRepo(root: string, pluginName = 'alpha', version = '1.2.3'): Promise<void> {
  await writeJson(path.join(root, 'marketplace.json'), {
    name: 'Test Marketplace',
    plugins: [
      {
        id: pluginName,
        name: pluginName,
        displayName: 'Alpha Plugin',
        description: 'Test plugin',
        version,
        path: `plugins/${pluginName}`,
        skills: [`plugins/${pluginName}/skills/helper`],
      },
    ],
    standalone_skills: [
      {
        id: 'solo',
        path: 'skills/solo',
      },
    ],
  });

  await writeJson(path.join(root, '.claude-plugin', 'marketplace.json'), {
    name: 'test-marketplace',
    plugins: [
      {
        name: pluginName,
        source: `./plugins/${pluginName}`,
        description: 'Test plugin',
        version,
      },
      {
        name: 'solo',
        source: './skills/solo',
        description: 'Solo skill',
        version: '1.0.0',
      },
    ],
  });

  await writeJson(path.join(root, 'plugins', pluginName, 'plugin.json'), {
    name: pluginName,
    version,
  });
  await writeJson(path.join(root, 'plugins', pluginName, '.claude-plugin', 'plugin.json'), {
    name: pluginName,
    version,
  });
  await writeFileEnsuringDir(
    path.join(root, 'plugins', pluginName, 'README.md'),
    `# ${pluginName}\n\nInstall:\n\n\`\`\`bash\nclaude plugin install ${pluginName}@agentic-hub\n\`\`\`\n`
  );
  await writeFileEnsuringDir(
    path.join(root, 'plugins', pluginName, 'skills', 'helper', 'SKILL.md'),
    `---\nname: helper\n---\n# Helper\n`
  );
  await writeFileEnsuringDir(
    path.join(root, 'skills', 'solo', 'SKILL.md'),
    `---\nname: solo\n---\n# Solo\n`
  );
  await writeFileEnsuringDir(path.join(root, 'README.md'), '# Repo\n');
  await writeFileEnsuringDir(path.join(root, 'AGENTS.md'), '# Agents\n');
}

afterEach(async () => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop()!;
    await fs.rm(dir, { recursive: true, force: true });
  }
});

describe('validateNoSymlinks', () => {
  test('passes when plugins/ and skills/ have regular files and skips venv/node_modules/dist symlinks', async () => {
    const root = await makeTempRepo();
    await seedValidPluginRepo(root);

    // Create symlinks inside skipped directories only
    const target = path.join(root, 'README.md');
    for (const skipped of ['node_modules', '.git', '.venv', 'venv', '__pycache__', 'dist']) {
      const skippedDir = path.join(root, 'plugins', 'alpha', skipped);
      await fs.mkdir(skippedDir, { recursive: true });
      await fs.symlink(target, path.join(skippedDir, 'linked-file'));
    }

    const errors = await validateNoSymlinks(root);
    expect(errors).toEqual([]);
  });

  test('fails on file symlink inside plugins/', async () => {
    const root = await makeTempRepo();
    await seedValidPluginRepo(root);

    const pluginJson = path.join(root, 'plugins', 'alpha', 'plugin.json');
    await fs.rm(pluginJson);
    await fs.symlink('.claude-plugin/plugin.json', pluginJson);

    const errors = await validateNoSymlinks(root);
    expect(errors).toHaveLength(1);
    expect(errors[0].file).toBe(pluginJson);
    expect(errors[0].message).toContain('Symlink is not allowed');
  });

  test('fails on directory symlink inside skills/', async () => {
    const root = await makeTempRepo();
    await seedValidPluginRepo(root);

    const linkDir = path.join(root, 'skills', 'aliased');
    await fs.symlink(path.join(root, 'skills', 'solo'), linkDir);

    const errors = await validateNoSymlinks(root);
    expect(errors).toHaveLength(1);
    expect(errors[0].file).toBe(linkDir);
  });
});

describe('validateVersionDrift', () => {
  test('passes when all four manifest locations match', async () => {
    const root = await makeTempRepo();
    await seedValidPluginRepo(root, 'alpha', '2.0.1');

    const errors = await validateVersionDrift(root);
    expect(errors).toEqual([]);
  });

  test('passes when version is omitted in one manifest and present ones agree', async () => {
    const root = await makeTempRepo();
    await seedValidPluginRepo(root, 'alpha', '2.0.1');
    await writeJson(path.join(root, 'plugins', 'alpha', '.claude-plugin', 'plugin.json'), {
      name: 'alpha',
    });

    const errors = await validateVersionDrift(root);
    expect(errors).toEqual([]);
  });

  test('fails when plugin.json disagrees with .claude-plugin/plugin.json', async () => {
    const root = await makeTempRepo();
    await seedValidPluginRepo(root, 'alpha', '2.0.1');
    await writeJson(path.join(root, 'plugins', 'alpha', '.claude-plugin', 'plugin.json'), {
      name: 'alpha',
      version: '2.0.2',
    });

    const errors = await validateVersionDrift(root);
    expect(errors).toHaveLength(1);
    expect(errors[0].message).toContain('version "2.0.2"');
    expect(errors[0].message).toContain('differs from "2.0.1"');
  });

  test('fails when marketplace.json disagrees with .claude-plugin/marketplace.json even without plugin.json files', async () => {
    const root = await makeTempRepo();
    await writeJson(path.join(root, 'marketplace.json'), {
      plugins: [{ id: 'beta', name: 'beta', displayName: 'Beta', description: 'd', version: '1.0.0', path: 'plugins/beta' }],
      standalone_skills: [],
    });
    await writeJson(path.join(root, '.claude-plugin', 'marketplace.json'), {
      plugins: [{ name: 'beta', source: './plugins/beta', version: '1.0.1' }],
    });

    const errors = await validateVersionDrift(root);
    expect(errors).toHaveLength(1);
    expect(errors[0].message).toContain('plugins/beta: version "1.0.0"');
  });
});

describe('validateDocDrift', () => {
  test('hasValidPluginInstallLine accepts valid Claude and Agy install lines for the matching plugin', () => {
    expect(hasValidPluginInstallLine('/plugin install memory --marketplace rockad/agentic-hub', 'memory')).toBe(true);
    expect(hasValidPluginInstallLine('`/plugin install clarify@agentic-hub`', 'clarify')).toBe(true);
    expect(hasValidPluginInstallLine('claude plugin install coordination@agentic-hub', 'coordination')).toBe(true);
    expect(
      hasValidPluginInstallLine('agy plugin install https://github.com/rockad/agentic-hub/tree/main/plugins/clarify', 'clarify')
    ).toBe(true);

    // Rejects wrong plugin name, local-only path, or missing install command
    expect(hasValidPluginInstallLine('/plugin install other@agentic-hub', 'memory')).toBe(false);
    expect(hasValidPluginInstallLine('agy plugin install /tmp/plugins/memory', 'memory')).toBe(false);
    expect(hasValidPluginInstallLine('# Memory\nJust docs.\n', 'memory')).toBe(false);
  });

  test('fails when `agy marketplace add` appears in README, AGENTS, plugin README, or SKILL.md', async () => {
    const root = await makeTempRepo();
    await seedValidPluginRepo(root);

    await writeFileEnsuringDir(path.join(root, 'README.md'), '# Repo\n\n`agy marketplace add https://example.com`\n');
    await writeFileEnsuringDir(path.join(root, 'AGENTS.md'), 'Run agy marketplace add first.\n');
    await writeFileEnsuringDir(
      path.join(root, 'plugins', 'alpha', 'skills', 'helper', 'SKILL.md'),
      '---\nname: helper\n---\n\n```bash\nagy marketplace add https://github.com/rockad/agentic-hub.git\n```\n'
    );
    await writeFileEnsuringDir(
      path.join(root, 'skills', 'solo', 'SKILL.md'),
      '---\nname: solo\n---\n\nagy marketplace add foo\n'
    );

    const { errors } = await validateDocDrift(root);
    expect(errors).toHaveLength(4);
    expect(errors.every((e) => e.message.includes('agy marketplace add'))).toBe(true);
  });

  test('fails when a marketplace plugin README.md lacks an install line, but ignores reference docs & non-marketplace dirs', async () => {
    const root = await makeTempRepo();
    await seedValidPluginRepo(root);

    await writeFileEnsuringDir(path.join(root, 'plugins', 'alpha', 'README.md'), '# Alpha\n\nNo install command here.\n');
    // Subdirectory reference doc should not trigger install-line check
    await writeFileEnsuringDir(path.join(root, 'plugins', 'alpha', 'docs', 'README.md'), '# Reference\n');
    // Non-marketplace folder under plugins/ should not trigger install-line check
    await writeFileEnsuringDir(path.join(root, 'plugins', 'internal-scratch', 'README.md'), '# Internal\n');

    const { errors } = await validateDocDrift(root);
    expect(errors).toHaveLength(1);
    expect(errors[0].file).toBe(path.join(root, 'plugins', 'alpha', 'README.md'));
    expect(errors[0].message).toContain('valid marketplace or GitHub install line');
  });
});

describe('validateAll', () => {
  test('passes end-to-end on a clean repository fixture', async () => {
    const root = await makeTempRepo();
    await seedValidPluginRepo(root);

    const result = await validateAll(root);
    expect(result.errors).toEqual([]);
    expect(result.filesChecked).toBeGreaterThan(0);
  });
});
