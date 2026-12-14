---
name: chrome-devtools
description: Automate browsing and web inspection using cross-platform Chrome (WSL/macOS/Linux) running headless by default on port 9223 via Chrome DevTools Protocol. Supports page navigation, script evaluation, screenshots, and AI tab group management.
when_to_use: Automate web browsing, interact with dynamic web applications, fill forms, take screenshots, run Lighthouse audits, or inspect page DOM using Chrome DevTools Protocol.
allowed-tools: mcp(chrome-devtools/*)
metadata:
  author: aleksandr
  requires: chrome-devtools-mcp
  mcp: chrome-devtools
---

# Chrome DevTools Browser Automation Skill

This skill guides AI agents (Google Antigravity, Claude Code, and other assistants) in controlling Google Chrome across WSL, macOS, and Linux via the Chrome DevTools Protocol (`chrome-devtools-mcp`). It runs on dedicated port `9223` in headless mode by default (`CHROME_HEADLESS=1`).

## 1. Tool Mapping & Capabilities

The following MCP tools are available under the `chrome-devtools` server (with `CHROME_MCP_PROFILE=lean` exposing 25 tools by default):

| Tool | Purpose | Primary Arguments |
| :--- | :--- | :--- |
| `list_pages` | List all open tabs and pages with their IDs and titles | *(none)* |
| `new_page` | Open a new blank or target page | `url` (optional) |
| `navigate_page` | Go to a specific URL, reload, or navigate back/forward | `pageId`, `type` (`url`), `url` |
| `close_page` | Close a tab | `pageId` |
| `evaluate_script` | Run arbitrary JavaScript inside a page's context | `pageId`, `function` |
| `take_screenshot` | Capture visual state of a page or element | `pageId`, `format`, `quality` |
| `take_snapshot` | Capture semantic accessibility DOM snapshot with element UIDs | `pageId` |
| `click` | Click on a DOM element | `pageId`, `uid` or `selector` |
| `fill` | Type text into an input or form field | `pageId`, `selector`, `value` |
| `fill_form` | Batch fill multiple form elements | `pageId`, `elements` |
| `hover` | Hover over an element | `pageId`, `selector` |
| `wait_for` | Wait for selector or navigation event | `pageId`, `selector` |
| `lighthouse_audit` | Run Lighthouse performance/SEO/accessibility audit | `pageId` |
| `performance_start_trace` | Start recording DevTools performance trace | `pageId` |
| `performance_stop_trace` | Stop recording DevTools performance trace | `pageId` |

## 2. Common Patterns

### Open a page
```json
mcp(chrome-devtools/new_page) { "url": "https://example.com" }
```

### Click an element
```json
mcp(chrome-devtools/click) { "pageId": 1, "uid": "e5", "includeSnapshot": true }
```

### Take a screenshot
```json
mcp(chrome-devtools/take_screenshot) { "pageId": 1 }
```

### Run a Lighthouse audit
```json
mcp(chrome-devtools/lighthouse_audit) { "pageId": 1 }
```

## 3. Browsing Workflows & Rules

1. **Always inspect open tabs first**:
   - Begin tasks by calling `list_pages` to see existing tabs and discover `pageId`s.
   - Reuse an existing blank or completed page when appropriate rather than endlessly spawning new tabs.

2. **Respect the user's browser environment**:
   - The browser runs on dedicated port `9223` with persistent profile state stored at `~/.config/chrome-devtools-mcp/profile` (or Windows equivalent via WSL).
   - Do **NOT** close user tabs. Only close tabs that were created by the agent during the current session.

3. **Snapshots & Selectors**:
   - Use `take_snapshot` to discover element `uid`s before clicking.
   - For form-filling, `fill_form` accepts an elements object keyed by label or selector.

4. **Tab Grouping ("AI" Tab Group)**:
   - When opening new tabs for research or tasks, keep them organized.
   - The user has configured Tab Manager AI / tab group extensions. You can evaluate scripts to group agent tabs under an "AI" group or use designated windows.

5. **Interacting with Dynamic Web Content**:
   - For Single Page Applications (SPAs) and dynamic apps, use `evaluate_script` or `wait_for` to check DOM state and verify that elements are mounted before clicking.
   - Prefer semantic CSS selectors or unique element IDs.

6. **Auth, Bot Friction & Profiles**:
   - Running headless by default (`CHROME_HEADLESS=1`) preserves session cookies and state.
   - If bot detection or CAPTCHAs require manual interaction, use `--relaunch-headful` via the launcher script (`scripts/launch.js`) to switch to a visible window, complete authentication, and then resume headless mode with `--relaunch-headless`.
   - Set `CHROME_MCP_PROFILE=full` if advanced performance, network interception, memory, or emulation tools are required beyond the `lean` default (25 tools).
