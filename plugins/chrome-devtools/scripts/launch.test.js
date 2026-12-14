'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const launch = require('./launch.js');
const shim = require('./launch-windows.js');

test('detectPlatform identifies wsl, darwin, and native linux', () => {
  assert.equal(launch.detectPlatform({ platform: 'darwin', env: {} }), 'darwin');
  assert.equal(
    launch.detectPlatform({ platform: 'linux', env: { WSL_DISTRO_NAME: 'Ubuntu' }, procVersion: '' }),
    'wsl'
  );
  assert.equal(
    launch.detectPlatform({
      platform: 'linux',
      env: {},
      procVersion: 'Linux version 6.6.87.2-microsoft-standard-WSL2',
    }),
    'wsl'
  );
  assert.equal(
    launch.detectPlatform({
      platform: 'linux',
      env: {},
      procVersion: 'Linux version 6.8.0-generic (gcc)',
    }),
    'linux'
  );
});

const WIN_USER_HOME = ['C:', 'Users', 'user'].join('\\');
const WIN_OCONNOR_DIR = ['C:', 'Users', 'user', "O'Connor"].join('\\');

test('resolveProfileDir resolves platform defaults and env override', () => {
  assert.equal(
    launch.resolveProfileDir({
      platform: 'wsl',
      env: { USERPROFILE: WIN_USER_HOME },
    }),
    `${WIN_USER_HOME}\\.config\\chrome-devtools-mcp\\profile`
  );
  assert.equal(
    launch.resolveProfileDir({
      platform: 'darwin',
      env: {},
      homeDir: '/Users/user',
    }),
    path.join('/Users/user', '.config', 'chrome-devtools-mcp', 'profile')
  );
  assert.equal(
    launch.resolveProfileDir({
      platform: 'linux',
      env: { CHROME_PROFILE_DIR: '/tmp/custom-profile' },
      homeDir: '/home/user',
    }),
    '/tmp/custom-profile'
  );
});

test('resolveChromeExe picks platform default, Linux PATH candidates, and env overrides', () => {
  assert.equal(
    launch.resolveChromeExe({ platform: 'wsl', env: {} }),
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'
  );
  assert.equal(
    launch.resolveChromeExe({ platform: 'wsl', env: { CHROME_WINDOWS_PATH: 'D:\\Chrome\\chrome.exe' } }),
    'D:\\Chrome\\chrome.exe'
  );
  assert.equal(
    launch.resolveChromeExe({ platform: 'wsl', env: { CHROME_PATH: 'E:\\Chrome\\chrome.exe' } }),
    'E:\\Chrome\\chrome.exe'
  );
  assert.equal(
    launch.resolveChromeExe({ platform: 'darwin', env: {} }),
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
  );

  const available = new Set(['/usr/local/bin/chromium']);
  assert.equal(
    launch.resolveChromeExe({
      platform: 'linux',
      env: { PATH: '/usr/local/bin:/usr/bin' },
      isExecutable: (p) => available.has(p),
    }),
    '/usr/local/bin/chromium'
  );

  assert.equal(
    launch.resolveChromeExe({
      platform: 'linux',
      env: { PATH: '/usr/bin' },
      isExecutable: () => false,
    }),
    '/usr/bin/google-chrome'
  );
});

test('resolveConfig applies defaults and validates overrides', () => {
  const cfg = launch.resolveConfig({
    platform: 'linux',
    env: {},
    homeDir: '/home/user',
  });
  assert.equal(cfg.debugPort, '9223');
  assert.equal(cfg.headlessDefault, true);
  assert.equal(cfg.mcpProfile, 'lean');
  assert.equal(cfg.mcpVersion, '1.16.0');
  assert.equal(cfg.readyTimeoutMs, 25000);

  assert.equal(launch.isHeadlessEnabled({ CHROME_HEADLESS: '0' }), false);
  assert.equal(launch.isHeadlessEnabled({ CHROME_HEADLESS: 'false' }), false);
  assert.equal(launch.isHeadlessEnabled({ CHROME_HEADLESS: '1' }), true);
  assert.equal(launch.isHeadlessEnabled({ CHROME_HEADLESS: '0' }, { headlessOverride: true }), true);
  assert.equal(launch.isHeadlessEnabled({ CHROME_HEADLESS: '1' }, { headlessOverride: false }), false);

  assert.throws(
    () => launch.resolveConfig({ platform: 'linux', env: { CHROME_DEBUG_PORT: 'notaport' } }),
    /Invalid CHROME_DEBUG_PORT/
  );
  assert.throws(
    () => launch.resolveConfig({ platform: 'linux', env: { CHROME_MCP_PROFILE: 'unknown' } }),
    /Invalid CHROME_MCP_PROFILE/
  );
});

test('escapePsSingleQuote and formatPsStartProcessArg quote safely', () => {
  assert.equal(launch.escapePsSingleQuote(`${WIN_OCONNOR_DIR}\\profile`), `${WIN_USER_HOME}\\O''Connor\\profile`);
  assert.equal(launch.formatPsStartProcessArg('--no-first-run'), "'--no-first-run'");
  assert.equal(
    launch.formatPsStartProcessArg('--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64)'),
    "'\"--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64)\"'"
  );
  assert.equal(
    launch.formatPsStartProcessArg(`${WIN_OCONNOR_DIR}\\My Profile`),
    `'"${WIN_USER_HOME}\\O''Connor\\My Profile"'`
  );
});

test('buildMaskedUserAgent and parseChromeMajorVersion mask per platform', () => {
  assert.equal(launch.parseChromeMajorVersion('Google Chrome 135.0.7049.84'), '135');
  assert.equal(launch.parseChromeMajorVersion('136.0.1.2'), '136');
  assert.equal(launch.parseChromeMajorVersion(''), null);

  assert.equal(
    launch.buildMaskedUserAgent('wsl', '135.0.7049.84'),
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36'
  );
  assert.equal(
    launch.buildMaskedUserAgent('darwin', '135'),
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36'
  );
  assert.equal(
    launch.buildMaskedUserAgent('linux', '135'),
    'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36'
  );
});

test('buildChromeArgs handles headless UA masking, custom UA, and headful mode', () => {
  const headlessArgs = launch.buildChromeArgs({
    debugPort: '9223',
    profileDir: '/tmp/profile',
    headless: true,
    platform: 'linux',
    chromeMajorVersion: '135',
  });
  assert.ok(headlessArgs.includes('--headless=new'));
  assert.ok(headlessArgs.includes('--window-size=1920,1080'));
  assert.ok(headlessArgs.includes('--disable-blink-features=AutomationControlled'));
  assert.ok(
    headlessArgs.includes(
      '--user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36'
    )
  );
  assert.equal(headlessArgs[headlessArgs.length - 1], 'about:blank');

  const customUaArgs = launch.buildChromeArgs({
    debugPort: '9223',
    profileDir: '/tmp/profile',
    headless: true,
    platform: 'wsl',
    chromeMajorVersion: '135',
    userAgent: 'CustomAgent/1.0',
  });
  assert.ok(customUaArgs.includes('--user-agent=CustomAgent/1.0'));

  const headfulArgs = launch.buildChromeArgs({
    debugPort: '9223',
    profileDir: '/tmp/profile',
    headless: false,
    platform: 'wsl',
    chromeMajorVersion: '135',
    userAgent: null,
  });
  assert.equal(headfulArgs.some((a) => a.startsWith('--headless')), false);
  assert.equal(headfulArgs.some((a) => a.startsWith('--user-agent')), false);
});

test('buildMcpArgs supports lean, slim, and full profiles', () => {
  const lean = launch.buildMcpArgs({ debugPort: '9223', mcpProfile: 'lean' });
  assert.deepEqual(lean, [
    '--browserUrl=http://127.0.0.1:9223',
    '--no-usage-statistics',
    '--backgroundNewPages',
    '--idleTimeout=30m',
    '--screenshotFormat=webp',
    '--screenshotMaxWidth=1280',
    '--no-category-performance',
    '--no-category-memory',
    '--no-category-network',
    '--no-category-emulation',
    '--no-devtools-comments',
  ]);

  const slim = launch.buildMcpArgs({ debugPort: '9224', mcpProfile: 'slim' });
  assert.ok(slim.includes('--browserUrl=http://127.0.0.1:9224'));
  assert.ok(slim.includes('--slim'));
  assert.equal(slim.includes('--no-category-performance'), false);

  const full = launch.buildMcpArgs({ debugPort: '9223', mcpProfile: 'full' });
  assert.equal(full.includes('--slim'), false);
  assert.equal(full.includes('--no-category-performance'), false);

  assert.throws(() => launch.buildMcpArgs({ mcpProfile: 'bogus' }), /Invalid CHROME_MCP_PROFILE/);
});

test('resolveMcpCommand prefers local binary and falls back to npx with version', () => {
  const localBinCmd = launch.resolveMcpCommand({
    env: { PATH: '/usr/bin' },
    homeDir: '/home/user',
    execPath: '/usr/local/bin/node',
    mcpVersion: '1.16.0',
    isExecutable: (p) => p === '/home/user/.local/bin/chrome-devtools-mcp',
    existsSync: () => false,
  });
  assert.equal(localBinCmd.command, '/home/user/.local/bin/chrome-devtools-mcp');
  assert.deepEqual(localBinCmd.prefixArgs, []);

  const npxCmd = launch.resolveMcpCommand({
    env: { PATH: '/usr/bin' },
    homeDir: '/home/user',
    execPath: '/opt/node/bin/node',
    mcpVersion: '1.16.0',
    isExecutable: () => false,
    existsSync: (p) => p === '/opt/node/bin/npx',
  });
  assert.equal(npxCmd.command, '/opt/node/bin/npx');
  assert.deepEqual(npxCmd.prefixArgs, ['-y', 'chrome-devtools-mcp@1.16.0']);

  const env = launch.buildMcpEnv({ FOO: 'bar' }, '/opt/node/bin:/usr/bin');
  assert.equal(env.CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS, '1');
  assert.equal(env.NO_PROXY, '127.0.0.1,localhost');
  assert.equal(env.no_proxy, '127.0.0.1,localhost');
});

test('parseCliFlags parses lifecycle and modifier flags and rejects conflicts', () => {
  assert.deepEqual(launch.parseCliFlags([]), {
    mode: 'mcp',
    headlessOverride: undefined,
    json: false,
    help: false,
  });
  assert.deepEqual(launch.parseCliFlags(['--ensure-only', '--headful', '--json']), {
    mode: 'ensure-only',
    headlessOverride: false,
    json: true,
    help: false,
  });
  assert.equal(launch.parseCliFlags(['--relaunch-headful']).mode, 'relaunch-headful');
  assert.equal(launch.parseCliFlags(['--relaunch-headless']).mode, 'relaunch-headless');
  assert.equal(launch.parseCliFlags(['--status', '--json']).mode, 'status');
  assert.equal(launch.parseCliFlags(['--help']).mode, 'help');

  assert.throws(() => launch.parseCliFlags(['--status', '--ensure-only']), /Conflicting lifecycle flags/);
  assert.throws(() => launch.parseCliFlags(['--headless', '--headful']), /Conflicting flags/);
  assert.throws(() => launch.parseCliFlags(['--bogus']), /Unknown CLI flag/);
});

test('socket & process parsers and ownership verification catch foreign processes', () => {
  const ssOutput = [
    'State  Recv-Q Send-Q  Local Address:Port  Peer Address:PortProcess',
    'LISTEN 0      4096    127.0.0.1:9223       0.0.0.0:*    users:(("chrome",pid=4102,fd=35))',
    'LISTEN 0      4096    127.0.0.1:9222       0.0.0.0:*    users:(("chrome",pid=1111,fd=35))',
  ].join('\n');
  assert.deepEqual(launch.parseListeningPidsFromSs(ssOutput, '9223'), [4102]);
  assert.deepEqual(launch.parseListeningPidsFromLsof('4102\n4102\n'), [4102]);

  const winProcs = launch.parseWin32Processes([
    `100\t50\t"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" --user-data-dir="${WIN_USER_HOME}\\AppData\\Local\\Google\\Chrome\\User Data"`,
    `200\t50\t"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" --remote-debugging-port=9223 --user-data-dir=${WIN_USER_HOME}\\.config\\chrome-devtools-mcp\\profile --headless=new`,
    '205\t200\t"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" --type=utility --utility-sub-type=network.mojom.NetworkService',
  ].join('\n'));

  const tree = launch.findProfileProcessTree(
    winProcs,
    `${WIN_USER_HOME}\\.config\\chrome-devtools-mcp\\profile`,
    { caseInsensitive: true }
  );
  assert.deepEqual(tree.rootPids, [200]);
  assert.deepEqual(tree.treePids, [200, 205]);

  // Owned by profile root or child network-service process
  const ownedByChild = launch.evaluateOwnership({
    cdpReady: true,
    listeningPids: [205],
    listeningInspected: true,
    profileRootPids: tree.rootPids,
    profileTreePids: tree.treePids,
  });
  assert.equal(ownedByChild.status, 'ready');
  assert.equal(ownedByChild.ownedByProfile, true);

  // Foreign daily Chrome listening on the debug port
  const foreignOwned = launch.evaluateOwnership({
    cdpReady: true,
    listeningPids: [100],
    listeningInspected: true,
    profileRootPids: tree.rootPids,
    profileTreePids: tree.treePids,
  });
  assert.equal(foreignOwned.status, 'foreign');
  assert.equal(foreignOwned.ownedByProfile, false);
  assert.deepEqual(foreignOwned.foreignPids, [100]);

  // Open CDP port with zero profile processes -> foreign
  const noProfileRoot = launch.evaluateOwnership({
    cdpReady: true,
    listeningPids: [],
    listeningInspected: false,
    profileRootPids: [],
    profileTreePids: [],
  });
  assert.equal(noProfileRoot.status, 'foreign');

  const down = launch.evaluateOwnership({
    cdpReady: false,
    listeningPids: [],
    listeningInspected: true,
    profileRootPids: [],
    profileTreePids: [],
  });
  assert.equal(down.status, 'down');
});

test('detectHeadlessMode inspects both User-Agent and CommandLine', () => {
  assert.equal(
    launch.detectHeadlessMode({
      userAgent: 'Mozilla/5.0 HeadlessChrome/135.0.0.0 Safari/537.36',
      commandLines: [],
    }),
    true
  );
  assert.equal(
    launch.detectHeadlessMode({
      userAgent: 'Mozilla/5.0 Chrome/135.0.0.0 Safari/537.36',
      commandLines: ['/usr/bin/google-chrome --headless=new --remote-debugging-port=9223'],
    }),
    true
  );
  assert.equal(
    launch.detectHeadlessMode({
      userAgent: 'Mozilla/5.0 Chrome/135.0.0.0 Safari/537.36',
      commandLines: ['/usr/bin/google-chrome --remote-debugging-port=9223'],
    }),
    false
  );
  assert.equal(launch.detectHeadlessMode({}), null);
});

test('fetchCdpVersion parses /json/version payload from local CDP endpoint', async () => {
  const server = http.createServer((req, res) => {
    if (req.url === '/json/version') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          Browser: 'Chrome/135.0.7049.84',
          'User-Agent': 'Mozilla/5.0 Chrome/135.0.0.0',
        })
      );
      return;
    }
    res.writeHead(404);
    res.end();
  });

  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address();

  try {
    const ok = await launch.fetchCdpVersion(String(port), 1500);
    assert.equal(ok.ready, true);
    assert.equal(ok.version.Browser, 'Chrome/135.0.7049.84');
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }

  const down = await launch.fetchCdpVersion(String(port), 500);
  assert.equal(down.ready, false);
});

test('shim, CLI --help, and claude/mcp.json wiring are valid', () => {
  assert.equal(shim.buildMcpArgs, launch.buildMcpArgs);

  const helpRes = spawnSync(process.execPath, [path.join(__dirname, 'launch.js'), '--help'], {
    encoding: 'utf8',
  });
  assert.equal(helpRes.status, 0);
  assert.match(helpRes.stdout, /--ensure-only/);
  assert.match(helpRes.stdout, /--relaunch-headful/);
  assert.match(helpRes.stdout, /--relaunch-headless/);
  assert.match(helpRes.stdout, /--status/);

  const mcpJson = JSON.parse(
    fs.readFileSync(path.join(__dirname, '..', 'claude', 'mcp.json'), 'utf8')
  );
  assert.deepEqual(mcpJson.mcpServers['chrome-devtools'].args, [
    '${CLAUDE_PLUGIN_ROOT}/scripts/launch.js',
  ]);
  assert.equal(
    mcpJson.mcpServers['chrome-devtools'].env.CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS,
    '1'
  );
});

test('getListeningPids on WSL appends exit 0 for closed ports and fails on PS invocation error', () => {
  let capturedScript = '';
  const emptyRes = launch.getListeningPids(
    { platform: 'wsl', debugPort: '9223', powershellPath: 'powershell.exe' },
    {
      runPs: (script) => {
        capturedScript = script;
        return { status: 0, stdout: '', stderr: '' };
      },
    }
  );
  assert.match(capturedScript, /try \{ Get-NetTCPConnection -LocalPort 9223 -State Listen/);
  assert.match(capturedScript, /catch \{\}; exit 0$/);
  assert.deepEqual(emptyRes, { inspected: true, pids: [] });

  const activeRes = launch.getListeningPids(
    { platform: 'wsl', debugPort: '9223', powershellPath: 'powershell.exe' },
    {
      runPs: () => ({ status: 0, stdout: '4102\r\n4102\r\n', stderr: '' }),
    }
  );
  assert.deepEqual(activeRes, { inspected: true, pids: [4102] });

  const errorRes = launch.getListeningPids(
    { platform: 'wsl', debugPort: '9223', powershellPath: 'powershell.exe' },
    {
      runPs: () => ({ status: 1, stdout: '', stderr: 'powershell failed', error: null }),
    }
  );
  assert.equal(errorRes.inspected, false);
  assert.deepEqual(errorRes.pids, []);
});

test('inspectBrowserState completes fetchCdpVersion before blocking process inspection', async () => {
  const server = http.createServer((req, res) => {
    if (req.url === '/json/version') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          Browser: 'Chrome/135.0.7049.84',
          'User-Agent': 'Mozilla/5.0 Chrome/135.0.0.0',
        })
      );
      return;
    }
    res.writeHead(404);
    res.end();
  });

  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address();
  const callOrder = [];

  try {
    const state = await launch.inspectBrowserState(
      {
        platform: 'wsl',
        debugPort: String(port),
        profileDir: `${WIN_USER_HOME}\\.config\\chrome-devtools-mcp\\profile`,
      },
      {
        fetchCdpVersion: async (p) => {
          callOrder.push('fetchCdpVersion:start');
          const res = await launch.fetchCdpVersion(p, 2500);
          callOrder.push('fetchCdpVersion:end');
          return res;
        },
        getListeningPids: () => {
          callOrder.push('getListeningPids');
          // Simulate synchronous spawnSync delay without starving the already-resolved HTTP probe
          const end = Date.now() + 50;
          while (Date.now() < end) {}
          return { inspected: true, pids: [200] };
        },
        listAllChromeProcesses: () => {
          callOrder.push('listAllChromeProcesses');
          return [
            {
              pid: 200,
              ppid: 50,
              commandLine:
                `chrome.exe --remote-debugging-port=9223 --user-data-dir=${WIN_USER_HOME}\\.config\\chrome-devtools-mcp\\profile --headless=new`,
            },
          ];
        },
      }
    );

    assert.deepEqual(callOrder, [
      'fetchCdpVersion:start',
      'fetchCdpVersion:end',
      'getListeningPids',
      'listAllChromeProcesses',
    ]);
    assert.equal(state.cdpReady, true);
    assert.equal(state.ownership.status, 'ready');
    assert.equal(state.ownership.ownedByProfile, true);
    assert.equal(state.headless, true);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});
