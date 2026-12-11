import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import { build, drift, expectedFiles, parseSource, renderAntigravity, renderClaude, renderCodex } from './build-agents';

const PLUGIN = path.resolve(import.meta.dir, '../plugins/subagents');

const source = (over: Record<string, string> = {}, body = 'Use {{tool:edit}}, report via {{tool:message}}.\n'): string => {
  const fields = {
    id: 'sample-agent',
    title: 'Sample Agent',
    description: "'It''s a \"sample\"'",
    can: '[read, edit]',
    mcp: '[jev]',
    hidden: 'false',
    ...over,
  };
  return `---\n${Object.entries(fields).map(([k, v]) => `${k}: ${v}`).join('\n')}\n---\n\n${body}`;
};
const agent = (over?: Record<string, string>, body?: string) => parseSource('src/sample-agent.md', source(over, body));

describe('rendering', () => {
  test('Antigravity gets its own tool names in the front matter and the prompt', () => {
    expect(renderAntigravity(agent())).toBe(
      [
        '---',
        'name: Sample Agent',
        "description: 'It''s a \"sample\"'",
        'tools: [view_file, replace_file_content]',
        'mcp_servers: [jev]',
        'hidden: false',
        '---',
        '',
        'Use `replace_file_content`, report via `send_message`.',
        '',
      ].join('\n')
    );
  });

  test('Claude Code gets a deny list of what the agent may not do', () => {
    const text = renderClaude(agent());
    expect(text).toContain('\nname: sample-agent\n');
    expect(text).toContain('\ndisallowedTools: Write, Bash, WebSearch, WebFetch\n');
    expect(text).not.toMatch(/^tools:/m);
    expect(text).toContain('Use `Edit`, `NotebookEdit`, report via your final message.');
  });

  test('Claude Code gets no deny list when the agent may do everything', () => {
    expect(renderClaude(agent({ can: '[read, edit, write, shell, web-search, web-fetch]' }))).not.toContain('disallowedTools');
  });

  test('Codex gets only the keys a role file may have', () => {
    const role = Bun.TOML.parse(renderCodex(agent())) as Record<string, string>;
    expect(Object.keys(role).sort()).toEqual(['description', 'developer_instructions', 'name']);
    expect(role.name).toBe('sample-agent');
    expect(role.description).toBe('It\'s a "sample"');
    expect(role.developer_instructions.trim()).toBe('Use editing files, report via your final message.');
  });

  test('a prompt that would end the TOML string is refused', () => {
    expect(() => renderCodex(agent({}, "a ''' b\n"))).toThrow("'''");
  });

  test.each(['{{tool:fly}}', '{{tools}}', '{{ tool:edit }}'])('the unknown label %s is refused', (label) => {
    expect(() => renderClaude(agent({}, `Use ${label}.\n`))).toThrow('unknown label');
  });
});

describe('sources', () => {
  test.each([
    ['an unknown capability', { can: '[read, fly]' }, 'unknown capability: fly'],
    ['no read capability', { can: '[edit]' }, '"read"'],
    ['an unknown field', { tools: '[Read]' }, 'unknown field: tools'],
    ['an id that is not the file name', { id: 'other-agent' }, 'must be other-agent.md'],
    ['an id that is not kebab-case', { id: 'Sample Agent' }, 'kebab-case'],
    ['an empty description', { description: "''" }, '"description"'],
    ['hidden that is not a boolean', { hidden: "'no'" }, '"hidden"'],
  ])('%s is refused', (_what, over, message) => {
    expect(() => agent(over as Record<string, string>)).toThrow(message);
  });

  test('a missing field is refused', () => {
    expect(() => parseSource('src/sample-agent.md', source().replace('hidden: false\n', ''))).toThrow('missing field: hidden');
  });

  test('a file without front matter is refused', () => {
    expect(() => parseSource('src/sample-agent.md', '# Just a prompt\n')).toThrow('front matter');
  });
});

describe('the plugin', () => {
  let root: string;
  beforeEach(() => {
    root = fs.mkdtempSync(path.join(os.tmpdir(), 'build-agents-'));
    fs.cpSync(PLUGIN, root, { recursive: true });
  });
  afterEach(() => fs.rmSync(root, { recursive: true, force: true }));

  test('the committed files match their sources', () => {
    expect(drift(PLUGIN)).toEqual([]);
  });

  test('a hand edit of any generated file is found, and a build puts it back', () => {
    for (const rel of expectedFiles(root).keys()) {
      if (rel.endsWith('.json')) continue;
      fs.appendFileSync(path.join(root, rel), 'edited\n');
      expect(drift(root)).toEqual([`out of date: ${rel}`]);
      expect(build(root)).toEqual([]);
    }
  });

  test('a changed source is found in all three outputs', () => {
    fs.appendFileSync(path.join(root, 'src/qa-engineer.md'), '\nOne more rule.\n');
    expect(drift(root)).toEqual([
      'out of date: agents/qa-engineer.md',
      'out of date: claude/agents/qa-engineer.md',
      'out of date: codex/agents/qa-engineer.toml',
    ]);
  });

  test('a missing generated file is found', () => {
    fs.rmSync(path.join(root, 'codex/agents/qa-engineer.toml'));
    expect(drift(root)).toEqual(['missing: codex/agents/qa-engineer.toml']);
  });

  test('a removed source leaves files that are reported and not deleted', () => {
    fs.rmSync(path.join(root, 'src/qa-engineer.md'));
    expect(build(root)).toEqual([
      'no source: agents/qa-engineer.md',
      'no source: claude/agents/qa-engineer.md',
      'no source: codex/agents/qa-engineer.toml',
    ]);
    expect(fs.existsSync(path.join(root, 'agents/qa-engineer.md'))).toBe(true);
  });

  test('an agent missing from the Claude Code manifest is found', () => {
    const file = path.join(root, '.claude-plugin/plugin.json');
    const manifest = JSON.parse(fs.readFileSync(file, 'utf8'));
    manifest.agents.pop();
    fs.writeFileSync(file, `${JSON.stringify(manifest, null, 2)}\n`);
    expect(drift(root)).toEqual(['out of date: .claude-plugin/plugin.json']);
  });

  test('no Antigravity tool name is left for Claude Code or Codex', () => {
    const names = /view_file|replace_file_content|write_to_file|run_command|search_web|read_url_content|send_message/;
    for (const [rel, text] of expectedFiles(root)) {
      if (/^(claude|codex)\//.test(rel)) expect([rel, names.test(text)]).toEqual([rel, false]);
    }
  });
});
