# Chrome DevTools Browser Automation (`chrome-devtools`)

Enables AI agents (Google Antigravity, Claude Code, OpenCode) to control a native Google Chrome browser instance via the Chrome DevTools Protocol (CDP) and `chrome-devtools-mcp`.

---

## Overview

In WSL, Linux, or macOS development environments, interacting with a desktop browser typically requires complex display configurations or headless browsers that lack user session context. 

The `chrome-devtools` plugin solves this by:
1. **Cross-Platform Resilient Launcher (`scripts/launch.js`)**: Automatically detects the operating system (WSL2 Windows Chrome via PowerShell, macOS native app, or native Linux Chromium/Chrome) and manages process lifecycles.
2. **Dedicated Debug Port & Profile**: Launches Chrome with `--remote-debugging-port=9223` (avoiding port collisions with desktop Chrome on `9222`), `--remote-allow-origins=*`, and an isolated persistent profile directory (`~/.config/chrome-devtools-mcp/profile` or Windows equivalent), preserving your cookies and session state.
3. **Headless Default with User-Agent Masking**: Runs headless by default (`CHROME_HEADLESS=1`) with proper User-Agent masking, while supporting instant headful relaunch when manual authentication or CAPTCHA intervention is required.
4. **Flexible Profiles & Version Control**: Supports configurable MCP tool profiles (`lean` default with 25 tools, `slim` with 3 tools, and `full` with 37 tools) and a pinned MCP server version (`CHROME_MCP_VERSION=1.16.0`).

---

## CLI Flags & Controls

The launcher script (`scripts/launch.js`) accepts the following flags:
- `--relaunch-headful`: Terminate any running headless debug instance and restart Chrome in visible (headful) mode on port `9223` (ideal for solving CAPTCHAs or performing manual logins).
- `--relaunch-headless`: Terminate existing instance and start in headless mode (`CHROME_HEADLESS=1`).
- `--ensure-only` / `--status`: Check if Chrome is running and responsive on the debug port without restarting.

---

## Features & Available Tools

Bridges directly to the `chrome-devtools` MCP server (`CHROME_MCP_VERSION=1.16.0`), exposing powerful page automation tools (grouped under `CHROME_MCP_PROFILE=lean` by default):

| Tool | Purpose | Primary Arguments |
| :--- | :--- | :--- |
| `list_pages` | List all open tabs and pages with IDs and titles | *(none)* |
| `new_page` | Open a new tab | `url` (optional) |
| `navigate_page` | Navigate to URL, reload, or navigate back/forward | `pageId`, `type`, `url` |
| `close_page` | Close a tab | `pageId` |
| `evaluate_script` | Evaluate JavaScript in the page context | `pageId`, `function` |
| `take_screenshot` | Capture visual screenshot of page or element | `pageId`, `format`, `quality` |
| `click` | Click on a DOM element | `pageId`, `selector` |
| `fill` | Type text into an input or form field | `pageId`, `selector`, `value` |
| `fill_form` | Batch fill form fields | `pageId`, `elements` |
| `wait_for` | Wait for selector or navigation event | `pageId`, `selector` |

---

## Installation

### Google Antigravity
Install the plugin directly from GitHub:
```bash
agy plugin install https://github.com/rockad/agentic-hub/tree/main/plugins/chrome-devtools
```

Register the MCP server at user scope pointing to `scripts/launch.js` (either in the installed plugin directory or a local repo clone), then toggle it on-demand with `mcp-toggle` to avoid carrying browser tool overhead when idle:
```bash
agy mcp add chrome-devtools -- node ~/.gemini/config/plugins/chrome-devtools/scripts/launch.js
mcp-toggle chrome-devtools on   # or off when done
```

### Claude Code
Install directly from the Claude Code marketplace:
```bash
/plugin marketplace add rockad/agentic-hub
/plugin install chrome-devtools@agentic-hub
```

---

## Configuration & Environment Variables

| Variable | Description | Default |
| :--- | :--- | :--- |
| `CHROME_DEBUG_PORT` | Remote debugging port | `9223` |
| `CHROME_HEADLESS` | Run Chrome in headless mode (`1` for headless, `0` for headful) | `1` |
| `CHROME_USER_AGENT` | Custom User-Agent string for stealth/masking | *(standard desktop UA)* |
| `CHROME_MCP_PROFILE` | MCP tool profile (`lean` 25 tools, `slim` 3 tools, `full` 37 tools) | `lean` |
| `CHROME_MCP_VERSION` | Pinned version of `chrome-devtools-mcp` package | `1.16.0` |
| `CHROME_PATH` / `CHROME_WINDOWS_PATH` | Path to browser executable | *(auto-detected per OS)* |
| `CHROME_PROFILE_DIR` | Dedicated profile directory | `~/.config/chrome-devtools-mcp/profile` |
| `CHROME_READY_TIMEOUT_MS` | Timeout for Chrome to become ready | `25000` |

---

## License

MIT — see [LICENSE](../../LICENSE) for details.

Exception: the `troubleshooting`, `debug-optimize-lcp`, `cookie-debugging`, `a11y-debugging` and
`memory-leak-debugging` skills, including their `references/`, come from the `skills/` directory of
[ChromeDevTools/chrome-devtools-mcp](https://github.com/ChromeDevTools/chrome-devtools-mcp) and stay
under the Apache License 2.0 — see [LICENSE.chrome-devtools-mcp](LICENSE.chrome-devtools-mcp). Four of
their `SKILL.md` files are copies of earlier upstream revisions (not synchronised with the latest);
nothing in the five skills or their `references/` has been modified here.
