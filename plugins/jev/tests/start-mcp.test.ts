import { describe, it, expect, beforeEach, afterEach } from 'bun:test';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';

const PLUGIN_ROOT = path.resolve(import.meta.dir, '..');
const START_MCP = path.join(PLUGIN_ROOT, 'scripts', 'start-mcp.sh');

function makeTempPlugin(opts: { withSdk: boolean; installExitCode?: number }): {
  root: string;
  binDir: string;
  logFile: string;
} {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'jev-start-mcp-'));
  const scriptsDir = path.join(root, 'scripts');
  const srcDir = path.join(root, 'src');
  const binDir = path.join(root, 'bin');
  const logFile = path.join(root, 'bun-calls.log');

  fs.mkdirSync(scriptsDir, { recursive: true });
  fs.mkdirSync(srcDir, { recursive: true });
  fs.mkdirSync(binDir, { recursive: true });

  fs.copyFileSync(START_MCP, path.join(scriptsDir, 'start-mcp.sh'));
  fs.chmodSync(path.join(scriptsDir, 'start-mcp.sh'), 0o755);
  fs.writeFileSync(path.join(srcDir, 'index.ts'), '// stub\n');

  if (opts.withSdk) {
    fs.mkdirSync(path.join(root, 'node_modules', '@modelcontextprotocol', 'sdk'), { recursive: true });
  }

  const installCode = opts.installExitCode ?? 0;
  const mockBun = `#!/usr/bin/env bash
printf '%s\\n' "$*" >> ${JSON.stringify(logFile)}
if [ "\${1:-}" = "install" ]; then
  if [ "${installCode}" -ne 0 ]; then
    echo "mock bun install failure" >&2
    exit ${installCode}
  fi
  mkdir -p ${JSON.stringify(path.join(root, 'node_modules', '@modelcontextprotocol', 'sdk'))}
  exit 0
fi
exit 0
`;
  const bunPath = path.join(binDir, 'bun');
  fs.writeFileSync(bunPath, mockBun, { mode: 0o755 });

  return { root, binDir, logFile };
}

describe('plugins/jev/scripts/start-mcp.sh & MCP configs', () => {
  const tempRoots: string[] = [];

  beforeEach(() => {});

  afterEach(() => {
    while (tempRoots.length > 0) {
      const dir = tempRoots.pop()!;
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it('start-mcp.sh exists and is executable', () => {
    const stat = fs.statSync(START_MCP);
    expect(stat.isFile()).toBe(true);
    expect((stat.mode & 0o111) !== 0).toBe(true);
  });

  it('claude/mcp.json and mcp_config.json invoke start-mcp.sh', () => {
    const claudeMcp = JSON.parse(fs.readFileSync(path.join(PLUGIN_ROOT, 'claude', 'mcp.json'), 'utf8'));
    expect(claudeMcp.mcpServers.jev).toEqual({
      command: 'bash',
      args: ['${CLAUDE_PLUGIN_ROOT}/scripts/start-mcp.sh'],
    });

    const agyMcp = JSON.parse(fs.readFileSync(path.join(PLUGIN_ROOT, 'mcp_config.json'), 'utf8'));
    expect(agyMcp.mcpServers.jev).toEqual({
      command: 'bash',
      args: ['${PLUGIN_ROOT}/scripts/start-mcp.sh'],
    });
  });

  it('skips bun install when @modelcontextprotocol/sdk already exists', () => {
    const { root, binDir, logFile } = makeTempPlugin({ withSdk: true });
    tempRoots.push(root);

    const proc = Bun.spawnSync(['bash', path.join(root, 'scripts', 'start-mcp.sh')], {
      env: { PATH: `${binDir}:/usr/bin:/bin`, HOME: root },
    });

    expect(proc.exitCode).toBe(0);
    const calls = fs.readFileSync(logFile, 'utf8').trim().split('\n');
    expect(calls).toEqual([`run ${path.join(root, 'src', 'index.ts')}`]);
  });

  it('runs production frozen-lockfile bun install when @modelcontextprotocol/sdk is missing', () => {
    const { root, binDir, logFile } = makeTempPlugin({ withSdk: false });
    tempRoots.push(root);

    const proc = Bun.spawnSync(['bash', path.join(root, 'scripts', 'start-mcp.sh')], {
      env: { PATH: `${binDir}:/usr/bin:/bin`, HOME: root },
    });

    expect(proc.exitCode).toBe(0);
    const calls = fs.readFileSync(logFile, 'utf8').trim().split('\n');
    expect(calls).toEqual([
      `install --cwd ${root} --production --frozen-lockfile --silent`,
      `run ${path.join(root, 'src', 'index.ts')}`,
    ]);
  });

  it('fails loudly and does not start MCP server if bun install fails', () => {
    const { root, binDir, logFile } = makeTempPlugin({ withSdk: false, installExitCode: 23 });
    tempRoots.push(root);

    const proc = Bun.spawnSync(['bash', path.join(root, 'scripts', 'start-mcp.sh')], {
      env: { PATH: `${binDir}:/usr/bin:/bin`, HOME: root },
    });

    expect(proc.exitCode).toBe(23);
    expect(proc.stderr.toString()).toContain('mock bun install failure');
    const calls = fs.readFileSync(logFile, 'utf8').trim().split('\n');
    expect(calls).toEqual([`install --cwd ${root} --production --frozen-lockfile --silent`]);
  });
});
