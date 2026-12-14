#!/usr/bin/env node
/**
 * Agentic-Hub: Cross-Platform Chrome Launcher & CDP MCP Bridge
 *
 * Supports WSL (bridging to Windows Chrome via PowerShell), macOS, and native
 * Linux. Verifies CDP port ownership against the dedicated debug profile before
 * accepting an open port, manages headless/headful lifecycle and User-Agent
 * masking, and launches chrome-devtools-mcp with token-lean profile flags.
 */

'use strict';

const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');
const { spawn, spawnSync } = require('child_process');

const DEFAULT_DEBUG_PORT = '9223';
const DEFAULT_MCP_VERSION = '1.16.0';
const DEFAULT_MCP_PROFILE = 'lean';
const DEFAULT_READY_TIMEOUT_MS = 25000;
const DEFAULT_POWERSHELL_PATH = '/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe';
const DEFAULT_WINDOWS_CHROME_PATH = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const DEFAULT_MACOS_CHROME_PATH = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const DEFAULT_LINUX_CHROME_PATH = '/usr/bin/google-chrome';
const LINUX_CHROME_CANDIDATES = [
  'google-chrome',
  'google-chrome-stable',
  'chromium',
  'chromium-browser',
];

const VALID_MCP_PROFILES = new Set(['lean', 'slim', 'full']);
const LIFECYCLE_MODES = new Set([
  'ensure-only',
  'relaunch-headful',
  'relaunch-headless',
  'status',
]);

/**
 * Detect the runtime platform ('wsl' | 'darwin' | 'linux').
 */
function detectPlatform(opts = {}) {
  const platform = opts.platform || process.platform;
  const env = opts.env || process.env;

  if (platform === 'darwin') {
    return 'darwin';
  }

  if (platform === 'linux') {
    if (env.WSL_DISTRO_NAME) {
      return 'wsl';
    }
    let procVersion = opts.procVersion;
    if (procVersion === undefined) {
      try {
        procVersion = fs.readFileSync('/proc/version', 'utf8');
      } catch {
        procVersion = '';
      }
    }
    if (/microsoft/i.test(procVersion)) {
      return 'wsl';
    }
    return 'linux';
  }

  return platform;
}

/**
 * Escape single quotes for PowerShell single-quoted string literals.
 */
function escapePsSingleQuote(value) {
  return String(value).replace(/'/g, "''");
}

/**
 * Format an argument for PowerShell Start-Process -ArgumentList.
 * PowerShell 5.1 joins -ArgumentList elements with spaces before calling
 * CreateProcess, so arguments containing spaces or double quotes must retain
 * Win32 double-quoting inside the PowerShell single-quoted literal.
 */
function formatPsStartProcessArg(arg) {
  const str = String(arg);
  if (/[\s"]/.test(str)) {
    const win32Quoted = `"${str.replace(/"/g, '\\"')}"`;
    return `'${escapePsSingleQuote(win32Quoted)}'`;
  }
  return `'${escapePsSingleQuote(str)}'`;
}

/**
 * Check whether headless mode is enabled from env and optional CLI override.
 */
function isHeadlessEnabled(env = process.env, cliFlags = {}) {
  if (cliFlags.headlessOverride === true) return true;
  if (cliFlags.headlessOverride === false) return false;
  const raw = String(env.CHROME_HEADLESS ?? '1').trim().toLowerCase();
  return raw !== '0' && raw !== 'false';
}

/**
 * Parse CLI lifecycle and modifier flags.
 */
function parseCliFlags(argv = process.argv.slice(2)) {
  const flags = {
    mode: 'mcp',
    headlessOverride: undefined,
    json: false,
    help: false,
  };

  let lifecycleFlag = null;

  for (const arg of argv) {
    if (arg === '--help' || arg === '-h') {
      flags.help = true;
      continue;
    }
    if (arg === '--json') {
      flags.json = true;
      continue;
    }
    if (arg === '--headless') {
      if (flags.headlessOverride === false) {
        throw new Error('Conflicting flags: --headless and --headful cannot be used together.');
      }
      flags.headlessOverride = true;
      continue;
    }
    if (arg === '--headful') {
      if (flags.headlessOverride === true) {
        throw new Error('Conflicting flags: --headless and --headful cannot be used together.');
      }
      flags.headlessOverride = false;
      continue;
    }
    if (arg.startsWith('--') && LIFECYCLE_MODES.has(arg.slice(2))) {
      const nextMode = arg.slice(2);
      if (lifecycleFlag && lifecycleFlag !== nextMode) {
        throw new Error(`Conflicting lifecycle flags: --${lifecycleFlag} and ${arg} cannot be used together.`);
      }
      lifecycleFlag = nextMode;
      flags.mode = nextMode;
      continue;
    }
    throw new Error(`Unknown CLI flag: ${arg}`);
  }

  if (flags.help) {
    flags.mode = 'help';
  }

  return flags;
}

/**
 * Extract major version digits from a Chrome version string.
 */
function parseChromeMajorVersion(versionOutput) {
  const match = String(versionOutput || '').match(/(\d+)(?:\.\d+)+/);
  if (match) return match[1];
  const digitsOnly = String(versionOutput || '').trim().match(/^(\d+)$/);
  return digitsOnly ? digitsOnly[1] : null;
}

/**
 * Build a realistic Chrome User-Agent string matching the host OS and Chrome major version.
 */
function buildMaskedUserAgent(platform, majorVersion) {
  const major = parseChromeMajorVersion(majorVersion);
  if (!major) return null;

  let osToken;
  if (platform === 'wsl' || platform === 'win32') {
    osToken = 'Windows NT 10.0; Win64; x64';
  } else if (platform === 'darwin') {
    osToken = 'Macintosh; Intel Mac OS X 10_15_7';
  } else {
    osToken = 'X11; Linux x86_64';
  }

  return `Mozilla/5.0 (${osToken}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/${major}.0.0.0 Safari/537.36`;
}

/**
 * Build Chrome CLI launch arguments.
 */
function buildChromeArgs({
  debugPort = DEFAULT_DEBUG_PORT,
  profileDir,
  headless = true,
  platform = 'linux',
  chromeMajorVersion = null,
  userAgent = undefined,
}) {
  if (!profileDir) {
    throw new Error('profileDir is required to build Chrome arguments.');
  }

  const args = [
    `--remote-debugging-port=${debugPort}`,
    '--remote-allow-origins=*',
    `--user-data-dir=${profileDir}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-sync',
  ];

  if (headless) {
    args.push(
      '--headless=new',
      '--window-size=1920,1080',
      '--disable-blink-features=AutomationControlled'
    );
    const effectiveUa = userAgent || buildMaskedUserAgent(platform, chromeMajorVersion);
    if (effectiveUa) {
      args.push(`--user-agent=${effectiveUa}`);
    }
  } else if (userAgent) {
    args.push(`--user-agent=${userAgent}`);
  }

  args.push('about:blank');
  return args;
}

/**
 * Build chrome-devtools-mcp CLI arguments for the selected profile.
 */
function buildMcpArgs({
  debugPort = DEFAULT_DEBUG_PORT,
  mcpProfile = DEFAULT_MCP_PROFILE,
} = {}) {
  if (!VALID_MCP_PROFILES.has(mcpProfile)) {
    throw new Error(
      `Invalid CHROME_MCP_PROFILE "${mcpProfile}". Expected one of: lean, slim, full.`
    );
  }

  const args = [
    `--browserUrl=http://127.0.0.1:${debugPort}`,
    '--no-usage-statistics',
    '--backgroundNewPages',
    '--idleTimeout=30m',
    '--screenshotFormat=webp',
    '--screenshotMaxWidth=1280',
  ];

  if (mcpProfile === 'lean') {
    args.push(
      '--no-category-performance',
      '--no-category-memory',
      '--no-category-network',
      '--no-category-emulation',
      '--no-devtools-comments'
    );
  } else if (mcpProfile === 'slim') {
    args.push('--slim');
  }

  return args;
}

/**
 * Build environment variables for spawning chrome-devtools-mcp.
 */
function buildMcpEnv(env = process.env, resolvedPath = env.PATH || '') {
  return {
    ...env,
    PATH: resolvedPath,
    CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS: '1',
    NO_PROXY: '127.0.0.1,localhost',
    no_proxy: '127.0.0.1,localhost',
  };
}

function defaultIsExecutable(filePath) {
  try {
    const stat = fs.statSync(filePath);
    if (!stat.isFile()) return false;
    fs.accessSync(filePath, fs.constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

/**
 * Resolve Windows %USERPROFILE% when running under WSL.
 */
function resolveUserProfile(opts = {}) {
  const env = opts.env || process.env;
  const existsSync = opts.existsSync || fs.existsSync;
  const runPs = opts.runPs;

  if (env.USERPROFILE) return env.USERPROFILE;

  const wslUser = env.USER || env.LOGNAME;
  if (wslUser && existsSync(`/mnt/c/Users/${wslUser}`)) {
    return `C:\\Users\\${wslUser}`;
  }

  if (runPs) {
    try {
      const r = runPs('Write-Output $env:USERPROFILE');
      if (r && r.status === 0 && r.stdout && r.stdout.trim()) {
        return r.stdout.trim();
      }
    } catch {
      // Fall through to default Windows user path
    }
  }

  return `C:\\Users\\${wslUser || 'User'}`;
}

/**
 * Resolve the dedicated Chrome debug profile directory for the detected platform.
 */
function resolveProfileDir(opts = {}) {
  const env = opts.env || process.env;
  if (env.CHROME_PROFILE_DIR) return env.CHROME_PROFILE_DIR;

  const platform = opts.platform || detectPlatform(opts);
  if (platform === 'wsl') {
    const userProfile = resolveUserProfile(opts);
    return `${userProfile}\\.config\\chrome-devtools-mcp\\profile`;
  }

  const homeDir = opts.homeDir || os.homedir();
  return path.join(homeDir, '.config', 'chrome-devtools-mcp', 'profile');
}

/**
 * Resolve the Chrome executable path for the detected platform.
 */
function resolveChromeExe(opts = {}) {
  const env = opts.env || process.env;
  const platform = opts.platform || detectPlatform(opts);
  const isExecutable = opts.isExecutable || defaultIsExecutable;

  if (platform === 'wsl') {
    return env.CHROME_PATH || env.CHROME_WINDOWS_PATH || DEFAULT_WINDOWS_CHROME_PATH;
  }

  if (platform === 'darwin') {
    return env.CHROME_PATH || DEFAULT_MACOS_CHROME_PATH;
  }

  if (env.CHROME_PATH) {
    return env.CHROME_PATH;
  }

  const pathDirs = (env.PATH || '')
    .split(path.delimiter)
    .filter(Boolean);
  const searchDirs = [...new Set([...pathDirs, '/usr/bin', '/usr/local/bin', '/snap/bin'])];

  for (const candidate of LINUX_CHROME_CANDIDATES) {
    for (const dir of searchDirs) {
      const fullPath = path.join(dir, candidate);
      if (isExecutable(fullPath)) {
        return fullPath;
      }
    }
  }

  return DEFAULT_LINUX_CHROME_PATH;
}

/**
 * Resolve the upstream chrome-devtools-mcp executable or npx fallback.
 */
function resolveMcpCommand(opts = {}) {
  const env = opts.env || process.env;
  const homeDir = opts.homeDir || os.homedir();
  const execPath = opts.execPath || process.execPath;
  const mcpVersion = opts.mcpVersion || env.CHROME_MCP_VERSION || DEFAULT_MCP_VERSION;
  const isExecutable = opts.isExecutable || defaultIsExecutable;
  const existsSync = opts.existsSync || fs.existsSync;

  const nodeDir = path.dirname(execPath);
  const localBin = path.join(homeDir, '.local', 'bin');
  const pathDirs = (env.PATH || '').split(path.delimiter).filter(Boolean);
  const searchDirs = [...new Set([nodeDir, localBin, ...pathDirs])];
  const resolvedPath = [...new Set([nodeDir, localBin, ...pathDirs])].join(path.delimiter);

  for (const dir of searchDirs) {
    const candidate = path.join(dir, 'chrome-devtools-mcp');
    if (isExecutable(candidate)) {
      return {
        command: candidate,
        prefixArgs: [],
        resolvedPath,
      };
    }
  }

  const npxCandidate = path.join(nodeDir, 'npx');
  const npxCmd = existsSync(npxCandidate) ? npxCandidate : 'npx';
  return {
    command: npxCmd,
    prefixArgs: ['-y', `chrome-devtools-mcp@${mcpVersion}`],
    resolvedPath,
  };
}

function runPowerShell(powershellPath, command) {
  return spawnSync(
    powershellPath,
    ['-NoProfile', '-NonInteractive', '-InputFormat', 'None', '-Command', command],
    {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'pipe'],
      timeout: 15000,
    }
  );
}

/**
 * Resolve complete runtime configuration from environment variables.
 */
function resolveConfig(opts = {}) {
  const env = opts.env || process.env;
  const platform = opts.platform || detectPlatform(opts);
  const powershellPath = env.POWERSHELL_PATH || DEFAULT_POWERSHELL_PATH;
  const runPs = opts.runPs || ((cmd) => runPowerShell(powershellPath, cmd));

  const debugPort = String(env.CHROME_DEBUG_PORT || DEFAULT_DEBUG_PORT).trim();
  if (!/^\d+$/.test(debugPort) || Number(debugPort) < 1 || Number(debugPort) > 65535) {
    throw new Error(`Invalid CHROME_DEBUG_PORT: "${debugPort}"`);
  }

  const mcpProfile = String(env.CHROME_MCP_PROFILE || DEFAULT_MCP_PROFILE).trim();
  if (!VALID_MCP_PROFILES.has(mcpProfile)) {
    throw new Error(
      `Invalid CHROME_MCP_PROFILE "${mcpProfile}". Expected one of: lean, slim, full.`
    );
  }

  const readyTimeoutMs = Number(env.CHROME_READY_TIMEOUT_MS || DEFAULT_READY_TIMEOUT_MS);
  if (!Number.isFinite(readyTimeoutMs) || readyTimeoutMs <= 0) {
    throw new Error(`Invalid CHROME_READY_TIMEOUT_MS: "${env.CHROME_READY_TIMEOUT_MS}"`);
  }

  return {
    platform,
    debugPort,
    headlessDefault: isHeadlessEnabled(env),
    userAgentOverride: env.CHROME_USER_AGENT || '',
    mcpProfile,
    mcpVersion: env.CHROME_MCP_VERSION || DEFAULT_MCP_VERSION,
    profileDir: resolveProfileDir({ ...opts, env, platform, runPs }),
    chromeExe: resolveChromeExe({ ...opts, env, platform }),
    powershellPath,
    readyTimeoutMs,
  };
}

/**
 * Parse listening PIDs from `ss -ltnp` output.
 */
function parseListeningPidsFromSs(stdout, debugPort) {
  const pids = new Set();
  const portPattern = new RegExp(`:${debugPort}(?:\\s|$)`);
  for (const line of String(stdout || '').split(/\r?\n/)) {
    if (!line.trim()) continue;
    if (!portPattern.test(line)) continue;
    const matches = line.matchAll(/pid=(\d+)/g);
    for (const m of matches) {
      const pid = Number(m[1]);
      if (Number.isFinite(pid) && pid > 0) {
        pids.add(pid);
      }
    }
  }
  return [...pids];
}

/**
 * Parse listening PIDs from `lsof -nP -iTCP:<port> -sTCP:LISTEN -t` output.
 */
function parseListeningPidsFromLsof(stdout) {
  const pids = new Set();
  for (const token of String(stdout || '').split(/\s+/)) {
    const trimmed = token.trim();
    if (/^\d+$/.test(trimmed)) {
      const pid = Number(trimmed);
      if (pid > 0) pids.add(pid);
    }
  }
  return [...pids];
}

/**
 * Parse `ps -eo pid=,ppid=,args=` output into process records.
 */
function parsePsProcesses(stdout) {
  const processes = [];
  for (const line of String(stdout || '').split(/\r?\n/)) {
    const match = line.match(/^\s*(\d+)\s+(\d+)\s+(.*)$/);
    if (!match) continue;
    processes.push({
      pid: Number(match[1]),
      ppid: Number(match[2]),
      commandLine: match[3],
    });
  }
  return processes;
}

/**
 * Parse PowerShell tab-delimited `ProcessId\tParentProcessId\tCommandLine` output.
 */
function parseWin32Processes(stdout) {
  const processes = [];
  for (const line of String(stdout || '').split(/\r?\n/)) {
    if (!line.trim()) continue;
    const firstTab = line.indexOf('\t');
    if (firstTab === -1) continue;
    const secondTab = line.indexOf('\t', firstTab + 1);
    if (secondTab === -1) continue;
    const pid = Number(line.slice(0, firstTab).trim());
    const ppid = Number(line.slice(firstTab + 1, secondTab).trim());
    const commandLine = line.slice(secondTab + 1);
    if (Number.isFinite(pid) && pid > 0) {
      processes.push({
        pid,
        ppid: Number.isFinite(ppid) ? ppid : 0,
        commandLine,
      });
    }
  }
  return processes;
}

function normalizeProfilePath(profileDir, caseInsensitive) {
  const trimmed = String(profileDir || '').replace(/[\\/]+$/, '');
  return caseInsensitive ? trimmed.toLowerCase() : trimmed;
}

function commandLineMatchesProfile(commandLine, profileDir, caseInsensitive) {
  if (!commandLine || !profileDir) return false;
  const hay = caseInsensitive ? commandLine.toLowerCase() : commandLine;
  const needle = normalizeProfilePath(profileDir, caseInsensitive);
  if (!needle) return false;
  return (
    hay.includes(`--user-data-dir=${needle}`) ||
    hay.includes(`--user-data-dir="${needle}`) ||
    hay.includes(`--user-data-dir='${needle}`)
  );
}

/**
 * Identify root Chrome processes owning profileDir and all descendant processes.
 */
function findProfileProcessTree(processes, profileDir, opts = {}) {
  const caseInsensitive = opts.caseInsensitive ?? false;
  const rootProcesses = processes.filter((p) =>
    commandLineMatchesProfile(p.commandLine, profileDir, caseInsensitive)
  );
  const rootPids = rootProcesses.map((p) => p.pid);
  const treeSet = new Set(rootPids);

  let changed = true;
  while (changed) {
    changed = false;
    for (const p of processes) {
      if (!treeSet.has(p.pid) && treeSet.has(p.ppid)) {
        treeSet.add(p.pid);
        changed = true;
      }
    }
  }

  return {
    rootPids,
    treePids: [...treeSet],
    rootProcesses,
    treeProcesses: processes.filter((p) => treeSet.has(p.pid)),
  };
}

/**
 * Evaluate whether a debug port is down, owned by the dedicated profile, or foreign-owned.
 */
function evaluateOwnership({
  cdpReady,
  listeningPids = [],
  listeningInspected = true,
  profileRootPids = [],
  profileTreePids = [],
}) {
  const profileSet = new Set(profileTreePids);
  const uniqueListening = [...new Set(listeningPids)];

  if (uniqueListening.length > 0) {
    const ownedPids = uniqueListening.filter((pid) => profileSet.has(pid));
    const foreignPids = uniqueListening.filter((pid) => !profileSet.has(pid));

    if (foreignPids.length > 0) {
      return {
        status: 'foreign',
        ownedByProfile: false,
        owningPids: ownedPids,
        foreignPids,
        reason: `Port is occupied by foreign process PID(s): ${foreignPids.join(', ')}`,
      };
    }

    return {
      status: cdpReady ? 'ready' : 'port-open-no-cdp',
      ownedByProfile: true,
      owningPids: ownedPids,
      foreignPids: [],
      reason: cdpReady ? 'CDP ready and owned by profile.' : 'Port owned by profile, CDP not ready.',
    };
  }

  if (cdpReady) {
    if (profileRootPids.length === 0) {
      return {
        status: 'foreign',
        ownedByProfile: false,
        owningPids: [],
        foreignPids: [],
        reason: 'CDP port responded, but no Chrome process owns the configured profile directory.',
      };
    }
    if (!listeningInspected) {
      return {
        status: 'foreign',
        ownedByProfile: false,
        owningPids: [],
        foreignPids: [],
        reason: 'CDP port responded, but socket owner PID could not be verified.',
      };
    }
    return {
      status: 'foreign',
      ownedByProfile: false,
      owningPids: [],
      foreignPids: [],
      reason: 'CDP port responded, but no listening socket PID matched the profile.',
    };
  }

  return {
    status: 'down',
    ownedByProfile: false,
    owningPids: [],
    foreignPids: [],
    reason: 'CDP port is closed.',
  };
}

/**
 * Infer whether Chrome is running headless from CDP /json/version User-Agent or CommandLine.
 */
function detectHeadlessMode({ userAgent = '', commandLines = [] } = {}) {
  if (/HeadlessChrome/i.test(userAgent)) {
    return true;
  }
  for (const cmd of commandLines) {
    if (/(?:^|\s)--headless(?:=|\s|$)/i.test(cmd)) {
      return true;
    }
  }
  if (userAgent || commandLines.length > 0) {
    return false;
  }
  return null;
}

/**
 * Query http://127.0.0.1:<port>/json/version and parse version metadata.
 */
function fetchCdpVersion(debugPort, timeoutMs = 2500) {
  return new Promise((resolve) => {
    const req = http.get(
      `http://127.0.0.1:${debugPort}/json/version`,
      { timeout: timeoutMs },
      (res) => {
        let body = '';
        res.setEncoding('utf8');
        res.on('data', (chunk) => {
          body += chunk;
        });
        res.on('end', () => {
          if (res.statusCode !== 200) {
            resolve({ ready: false, statusCode: res.statusCode, version: null });
            return;
          }
          try {
            const parsed = JSON.parse(body);
            resolve({ ready: true, statusCode: 200, version: parsed });
          } catch {
            resolve({ ready: true, statusCode: 200, version: null });
          }
        });
      }
    );

    req.on('error', () => resolve({ ready: false, statusCode: null, version: null }));
    req.on('timeout', () => {
      req.destroy();
      resolve({ ready: false, statusCode: null, version: null });
    });
  });
}

function getListeningPids(config, deps = {}) {
  const runPs = deps.runPs || ((cmd) => runPowerShell(config.powershellPath, cmd));
  const execSync = deps.spawnSync || spawnSync;

  if (config.platform === 'wsl') {
    const script =
      `try { Get-NetTCPConnection -LocalPort ${Number(config.debugPort)} -State Listen -ErrorAction SilentlyContinue | ` +
      'Select-Object -ExpandProperty OwningProcess } catch {}; exit 0';
    const r = runPs(script);
    if (r.error || r.status !== 0) {
      return { inspected: false, pids: [], error: (r.stderr || (r.error && r.error.message) || '').trim() };
    }
    return {
      inspected: true,
      pids: parseListeningPidsFromLsof(r.stdout),
    };
  }

  if (config.platform === 'linux') {
    const ssRes = execSync('ss', ['-ltnp', 'sport', '=', `:${config.debugPort}`], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'pipe'],
      timeout: 5000,
    });
    if (!ssRes.error && ssRes.status === 0) {
      const pids = parseListeningPidsFromSs(ssRes.stdout, config.debugPort);
      if (pids.length > 0 || !ssRes.stdout.includes('LISTEN')) {
        return { inspected: true, pids };
      }
      // ss ran without pid= visibility; fall through to lsof
    }
  }

  const lsofRes = execSync('lsof', ['-nP', `-iTCP:${config.debugPort}`, '-sTCP:LISTEN', '-t'], {
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
    timeout: 5000,
  });
  if (!lsofRes.error && (lsofRes.status === 0 || (lsofRes.status === 1 && !lsofRes.stderr.trim()))) {
    return {
      inspected: true,
      pids: parseListeningPidsFromLsof(lsofRes.stdout),
    };
  }

  return {
    inspected: false,
    pids: [],
    error: (lsofRes.stderr || (lsofRes.error && lsofRes.error.message) || 'Unable to inspect socket').trim(),
  };
}

function listAllChromeProcesses(config) {
  if (config.platform === 'wsl') {
    const script =
      'Get-CimInstance Win32_Process -Filter "Name=\'chrome.exe\'" | ' +
      'ForEach-Object { "$($_.ProcessId)`t$($_.ParentProcessId)`t$($_.CommandLine)" }';
    const r = runPowerShell(config.powershellPath, script);
    if (r.error || r.status !== 0) return [];
    return parseWin32Processes(r.stdout);
  }

  const r = spawnSync('ps', ['-eo', 'pid=,ppid=,args='], {
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
    timeout: 5000,
  });
  if (r.error || r.status !== 0) return [];
  return parsePsProcesses(r.stdout);
}

function describeForeignPids(config, pids) {
  if (!pids.length) return [];
  if (config.platform === 'wsl') {
    const filter = pids.map((pid) => `ProcessId=${Number(pid)}`).join(' OR ');
    const script =
      `Get-CimInstance Win32_Process -Filter "${filter}" | ` +
      'ForEach-Object { "$($_.ProcessId)`t$($_.Name)`t$($_.CommandLine)" }';
    const r = runPowerShell(config.powershellPath, script);
    if (r.error || r.status !== 0 || !r.stdout) return [];
    return r.stdout
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
  }

  const r = spawnSync('ps', ['-p', pids.join(','), '-o', 'pid=,args='], {
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
    timeout: 5000,
  });
  if (r.error || r.status !== 0 || !r.stdout) return [];
  return r.stdout
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
}

function profileChromePids(config) {
  const processes = listAllChromeProcesses(config);
  const tree = findProfileProcessTree(processes, config.profileDir, {
    caseInsensitive: config.platform === 'wsl',
  });
  return tree.rootPids;
}

async function inspectBrowserState(config, deps = {}) {
  const fetchCdpFn = deps.fetchCdpVersion || fetchCdpVersion;
  const getListeningFn = deps.getListeningPids || getListeningPids;
  const listProcessesFn = deps.listAllChromeProcesses || listAllChromeProcesses;
  const describeForeignFn = deps.describeForeignPids || describeForeignPids;

  // Complete async HTTP probe before any blocking spawnSync calls so the
  // event loop is not starved while PowerShell/ps/lsof runs.
  const cdp = await fetchCdpFn(config.debugPort);
  const listening = getListeningFn(config);
  const processes = listProcessesFn(config);
  const tree = findProfileProcessTree(processes, config.profileDir, {
    caseInsensitive: config.platform === 'wsl',
  });

  const ownership = evaluateOwnership({
    cdpReady: cdp.ready,
    listeningPids: listening.pids,
    listeningInspected: listening.inspected,
    profileRootPids: tree.rootPids,
    profileTreePids: tree.treePids,
  });

  const foreignDetails =
    ownership.status === 'foreign' && ownership.foreignPids.length
      ? describeForeignFn(config, ownership.foreignPids)
      : [];

  const commandLines = tree.treeProcesses.map((p) => p.commandLine).filter(Boolean);
  const userAgent = (cdp.version && cdp.version['User-Agent']) || '';
  const headless = ownership.ownedByProfile
    ? detectHeadlessMode({ userAgent, commandLines })
    : null;

  return {
    platform: config.platform,
    debugPort: config.debugPort,
    profileDir: config.profileDir,
    cdpReady: cdp.ready,
    browserVersion: (cdp.version && cdp.version.Browser) || null,
    userAgent: userAgent || null,
    headless,
    listeningPids: listening.pids,
    listeningInspected: listening.inspected,
    profileRootPids: tree.rootPids,
    profileTreePids: tree.treePids,
    ownership,
    foreignDetails,
  };
}

function detectChromeMajorVersion(config) {
  if (config.platform === 'wsl') {
    const escapedExe = escapePsSingleQuote(config.chromeExe);
    const script =
      `if (Test-Path -LiteralPath '${escapedExe}') { ` +
      `(Get-Item -LiteralPath '${escapedExe}').VersionInfo.ProductVersion ` +
      '}';
    const r = runPowerShell(config.powershellPath, script);
    if (r.status === 0 && r.stdout) {
      return parseChromeMajorVersion(r.stdout);
    }
    return null;
  }

  const r = spawnSync(config.chromeExe, ['--version'], {
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
    timeout: 5000,
  });
  if (r.status === 0 && r.stdout) {
    return parseChromeMajorVersion(r.stdout);
  }
  return null;
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function stopPids(config, pids) {
  if (!pids.length) return;

  if (config.platform === 'wsl') {
    runPowerShell(
      config.powershellPath,
      `Stop-Process -Id ${pids.join(',')} -Force -ErrorAction SilentlyContinue`
    );
  } else {
    for (const pid of pids) {
      try {
        process.kill(pid, 'SIGTERM');
      } catch {
        // Ignore already-exited processes
      }
    }
  }

  const deadline = Date.now() + 3000;
  while (Date.now() < deadline) {
    const remaining = profileChromePids(config);
    if (remaining.length === 0) return;
    await wait(200);
  }

  if (config.platform !== 'wsl') {
    for (const pid of profileChromePids(config)) {
      try {
        process.kill(pid, 'SIGKILL');
      } catch {
        // Ignore already-exited processes
      }
    }
    await wait(300);
  }
}

function startChrome(config, { headless, userAgent }) {
  const chromeMajorVersion = headless && !userAgent ? detectChromeMajorVersion(config) : null;
  const args = buildChromeArgs({
    debugPort: config.debugPort,
    profileDir: config.profileDir,
    headless,
    platform: config.platform,
    chromeMajorVersion,
    userAgent,
  });

  if (config.platform === 'wsl') {
    const argList = args.map(formatPsStartProcessArg).join(', ');
    const script = `Start-Process '${escapePsSingleQuote(config.chromeExe)}' -ArgumentList ${argList}`;
    const r = runPowerShell(config.powershellPath, script);
    if (r.error || r.status !== 0) {
      const msg = (r.stderr || (r.error && r.error.message) || 'Unknown PowerShell error').trim();
      return { ok: false, error: `PowerShell could not start Chrome: ${msg}` };
    }
    return { ok: true };
  }

  try {
    fs.mkdirSync(config.profileDir, { recursive: true });
  } catch {
    // Let Chrome handle or report directory error
  }

  let spawnError = null;
  const child = spawn(config.chromeExe, args, {
    detached: true,
    stdio: 'ignore',
  });
  child.on('error', (err) => {
    spawnError = err;
  });
  child.unref();

  if (spawnError) {
    return { ok: false, error: `Could not start Chrome (${config.chromeExe}): ${spawnError.message}` };
  }
  return { ok: true };
}

function formatForeignPortError(state) {
  const lines = [
    `[launch] Refusing to attach to port 127.0.0.1:${state.debugPort}: ${state.ownership.reason}`,
    `[launch] Expected dedicated profile: ${state.profileDir}`,
  ];
  if (state.foreignDetails.length) {
    lines.push(`[launch] Occupying process: ${state.foreignDetails.join(' | ')}`);
  }
  lines.push('[launch] Close the conflicting process or change CHROME_DEBUG_PORT and retry.');
  return lines.join('\n');
}

async function ensureBrowser(config, { headless, userAgent, forceRelaunch = false } = {}) {
  const initial = await inspectBrowserState(config);

  if (initial.ownership.status === 'foreign') {
    throw new Error(formatForeignPortError(initial));
  }

  if (!forceRelaunch && initial.ownership.status === 'ready') {
    return {
      ok: true,
      action: 'already-running',
      state: initial,
    };
  }

  const pidsToStop = forceRelaunch
    ? [...new Set([...initial.profileRootPids, ...initial.profileTreePids])]
    : initial.profileRootPids;

  if (pidsToStop.length > 0) {
    const reason = forceRelaunch
      ? `relaunching Chrome (${headless ? 'headless' : 'headful'})`
      : `port ${config.debugPort} is closed but ${pidsToStop.length} Chrome process(es) hold the debug profile; restarting with debugging enabled`;
    console.error(`[launch] ${reason}`);
    await stopPids(config, pidsToStop);
    await wait(500);
  }

  const launchRes = startChrome(config, { headless, userAgent });
  if (!launchRes.ok) {
    throw new Error(launchRes.error);
  }

  const deadline = Date.now() + config.readyTimeoutMs;
  while (Date.now() < deadline) {
    const state = await inspectBrowserState(config);
    if (state.ownership.status === 'foreign') {
      throw new Error(formatForeignPortError(state));
    }
    if (state.ownership.status === 'ready') {
      return {
        ok: true,
        action: forceRelaunch ? 'relaunched' : 'started',
        state,
      };
    }
    await wait(500);
  }

  throw new Error(
    `Chrome never opened an owned CDP port on 127.0.0.1:${config.debugPort} within ${config.readyTimeoutMs}ms.\n` +
      `Check that ${config.chromeExe} exists and profile ${config.profileDir} is not locked.`
  );
}

function buildHelpText() {
  return [
    'Usage: launch.js [options]',
    '',
    'Without lifecycle options, ensures Chrome is running and bridges stdio to chrome-devtools-mcp.',
    '',
    'Options:',
    '  --ensure-only        Ensure Chrome is running with CDP and exit',
    '  --relaunch-headful   Restart profile Chrome in headful mode (no UA override)',
    '  --relaunch-headless  Restart profile Chrome in headless mode with UA masking',
    '  --status             Inspect port readiness, owning PID, and headless/headful state',
    '  --headless           Override CHROME_HEADLESS=1 for --ensure-only',
    '  --headful            Override CHROME_HEADLESS=0 for --ensure-only',
    '  --json               Emit machine-readable JSON output (lifecycle commands only)',
    '  -h, --help           Show this help text',
  ].join('\n');
}

function formatStatusSummary(state) {
  const readyLabel = state.ownership.status === 'ready' ? 'ready' : state.ownership.status;
  const modeLabel = state.headless === true ? 'headless' : state.headless === false ? 'headful' : 'unknown';
  const pidsLabel = state.ownership.owningPids.length
    ? state.ownership.owningPids.join(',')
    : state.profileRootPids.length
      ? state.profileRootPids.join(',')
      : 'none';
  return `status=${readyLabel} port=${state.debugPort} mode=${modeLabel} pids=${pidsLabel} browser=${state.browserVersion || 'none'} profile=${state.profileDir}`;
}

function emitOutput(payload, json) {
  if (json) {
    process.stdout.write(`${JSON.stringify(payload, null, 2)}\n`);
  } else if (typeof payload === 'string') {
    process.stdout.write(`${payload}\n`);
  }
}

async function runCli(argv = process.argv.slice(2)) {
  const flags = parseCliFlags(argv);

  if (flags.mode === 'help') {
    process.stdout.write(`${buildHelpText()}\n`);
    return 0;
  }

  const config = resolveConfig();

  if (flags.mode === 'status') {
    const state = await inspectBrowserState(config);
    const ok = state.ownership.status === 'ready';
    if (flags.json) {
      emitOutput({ ok, ...state }, true);
    } else {
      emitOutput(formatStatusSummary(state), false);
    }
    return ok ? 0 : 1;
  }

  if (flags.mode === 'ensure-only') {
    const headless = isHeadlessEnabled(process.env, flags);
    const userAgent = headless ? config.userAgentOverride || undefined : undefined;
    const res = await ensureBrowser(config, { headless, userAgent, forceRelaunch: false });
    if (flags.json) {
      emitOutput({ ok: true, action: res.action, ...res.state }, true);
    } else {
      emitOutput(`${res.action}: ${formatStatusSummary(res.state)}`, false);
    }
    return 0;
  }

  if (flags.mode === 'relaunch-headful') {
    const res = await ensureBrowser(config, {
      headless: false,
      userAgent: null,
      forceRelaunch: true,
    });
    if (flags.json) {
      emitOutput({ ok: true, action: res.action, ...res.state }, true);
    } else {
      emitOutput(`${res.action}: ${formatStatusSummary(res.state)}`, false);
    }
    return 0;
  }

  if (flags.mode === 'relaunch-headless') {
    const res = await ensureBrowser(config, {
      headless: true,
      userAgent: config.userAgentOverride || undefined,
      forceRelaunch: true,
    });
    if (flags.json) {
      emitOutput({ ok: true, action: res.action, ...res.state }, true);
    } else {
      emitOutput(`${res.action}: ${formatStatusSummary(res.state)}`, false);
    }
    return 0;
  }

  // Default: MCP stdio mode — NEVER write to stdout before or during MCP spawn.
  const headless = isHeadlessEnabled(process.env, flags);
  const userAgent = headless ? config.userAgentOverride || undefined : undefined;
  await ensureBrowser(config, { headless, userAgent, forceRelaunch: false });

  const mcpCmd = resolveMcpCommand({
    env: process.env,
    mcpVersion: config.mcpVersion,
  });
  const mcpArgs = [
    ...mcpCmd.prefixArgs,
    ...buildMcpArgs({
      debugPort: config.debugPort,
      mcpProfile: config.mcpProfile,
    }),
  ];
  const mcpEnv = buildMcpEnv(process.env, mcpCmd.resolvedPath);

  return new Promise((resolve) => {
    const child = spawn(mcpCmd.command, mcpArgs, {
      stdio: 'inherit',
      env: mcpEnv,
    });

    const forwardSigint = () => child.kill('SIGINT');
    const forwardSigterm = () => child.kill('SIGTERM');
    process.on('SIGINT', forwardSigint);
    process.on('SIGTERM', forwardSigterm);

    child.on('error', (err) => {
      console.error(`[launch] Failed to spawn ${mcpCmd.command}: ${err.message}`);
      resolve(1);
    });

    child.on('exit', (code, signal) => {
      process.off('SIGINT', forwardSigint);
      process.off('SIGTERM', forwardSigterm);
      resolve(code ?? (signal ? 1 : 0));
    });
  });
}

async function main() {
  try {
    const exitCode = await runCli(process.argv.slice(2));
    process.exit(exitCode);
  } catch (err) {
    console.error(`[launch] ${err && err.message ? err.message : String(err)}`);
    process.exit(1);
  }
}

if (require.main === module) {
  main();
}

module.exports = {
  DEFAULT_DEBUG_PORT,
  DEFAULT_MCP_PROFILE,
  DEFAULT_MCP_VERSION,
  DEFAULT_READY_TIMEOUT_MS,
  detectPlatform,
  escapePsSingleQuote,
  formatPsStartProcessArg,
  isHeadlessEnabled,
  parseCliFlags,
  parseChromeMajorVersion,
  buildMaskedUserAgent,
  buildChromeArgs,
  buildMcpArgs,
  buildMcpEnv,
  resolveUserProfile,
  resolveProfileDir,
  resolveChromeExe,
  resolveMcpCommand,
  resolveConfig,
  parseListeningPidsFromSs,
  parseListeningPidsFromLsof,
  parsePsProcesses,
  parseWin32Processes,
  findProfileProcessTree,
  evaluateOwnership,
  detectHeadlessMode,
  fetchCdpVersion,
  getListeningPids,
  inspectBrowserState,
  profileChromePids,
  ensureBrowser,
  runCli,
  main,
};
