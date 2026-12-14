# Chrome DevTools: Rules & Guidelines

Governs browser automation and tab hygiene via `chrome-devtools-mcp`.

- **Safety & Tab Hygiene**: Never close user tabs; close only agent-created session tabs. Call `list_pages` first to inspect `pageId`s, reuse blank/completed tabs when appropriate, and keep automation tabs in the "AI" tab group where supported.
- **SPA & DOM Discipline**: Wait for dynamic elements (`wait_for` or `evaluate_script`) before interacting. Call `take_snapshot` for semantic `uid`s before click/fill actions, and prefer robust CSS, test-ID, or unique attributes over positional selectors.
- **Dedicated Port & Headless Default**: Runs across WSL, macOS, and Linux on dedicated port `9223` in headless mode by default (`CHROME_HEADLESS=1`).
- **Auth & Bot Friction**: Persistent profile state lives at `~/.config/chrome-devtools-mcp/profile`. When manual authentication, 2FA, or CAPTCHA resolution is required, switch to visible profile via `--relaunch-headful` (never bypass bot/CAPTCHA checks programmatically).
