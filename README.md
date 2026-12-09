# agentic-hub

An agent-provider-agnostic hub for AI skills, plugins, and MCP integrations. Built to run interchangeably across **Google Antigravity**, **Claude Code**, **OpenCode**, and modern Model Context Protocol (MCP) agent environments.

## Repository Structure

```text
agentic-hub/
├── .claude-plugin/       # Claude Code plugin registry manifest
│   └── marketplace.json
├── plugins/              # Composite plugins bundling MCP servers, skills, and launchers
│   ├── chrome-devtools/  # Persistent Windows Chrome browser automation via CDP & DevTools MCP
│   ├── coordination/     # A2A coordination server and one plugin for Claude Code and agy (live peer sessions)
│   ├── gitea/            # Gitea repository inspection, issue reading, and commit inspection
│   ├── google-workspace/ # Google Workspace integration: Gmail and Calendar
│   ├── jev/              # TypeSafe Jev decision engine v2.3.0, OpenCode & Claude Code integration
│   ├── local-transcribe/ # Local Russian/English audio/video transcription & call recorder
│   ├── memory/           # Unified session memory umbrella wrapping Recall (:8110) & Lookup (:8100)
│   │   ├── servers/lookup/ # Resident SQLite FTS5 search engine & extractors
│   │   ├── skills/       # memory, lookup, recall
│   │   └── docker-compose.yml # Dual-service daemon stack for recall & lookup
│   ├── subagents/        # Specialised engineering, QA, research and operations subagents (edit src/, then run scripts/build-agents.ts)
│   └── todo/             # Shortcut to the harness's built-in todo (Claude Code and Antigravity)
├── skills/               # Standalone agent skills
│   ├── clarify/          # Interactive design clarification skill
│   ├── handoff/          # Living HANDOFF.md (optional HANDOFF_DIR), switch mode, optional drift hook
│   ├── markdown-convert/ # PDF, Office, and EML to Markdown converter via local OCR
│   ├── md-to-pdf/        # Markdown to PDF converter via WeasyPrint
│   ├── rclone-cloud-storage/ # Multi-cloud storage operations via rclone
│   ├── skills-doctor/    # Diagnostic and repair tool for npx skills installs
│   └── sync-main/        # Merge main into the current branch, then build, test and lint with attribution
├── marketplace.json      # Google Antigravity plugin and skill marketplace manifest
├── AGENTS.md             # Canonical AI agent guidance
└── LICENSE               # MIT Open Source License
```

---

## Included Plugins & Skills

### `plugins/jev`
- **What it does**: System 1 decision engine providing fast probabilistic routing, task evaluation, quality gate enforcement, thinking effort governance, and free-tier coprocessor offloading.
- **Key Features**:
  - **MCP Server (`jev-mcp`)**: Exposes decision tools (`jev_route`, `jev_judge`, `jev_score`, `jev_dispatch`, `jev_agent_free`, `jev_execute_free`, `jev_set_mode`, `jev_get_mode`, `jev_quota`, `jev_select_model`).
  - **Claude Code Integration**: Lifecycle hooks (`plugins/jev/claude/`) enforcing session model ceiling governance and Jev task routing advice.
  - **Router & Free Models**: Uses OpenRouter Decisions API (`~typesafe/jev-latest`) for ~800ms scoring/judging and offloads to `openrouter/free` models for zero-cost generation.
  - **Quality Gates & Commits**: Includes `commit` (`plugins/jev/scripts/commit.ts`) semantic commit generator with `jev_judge` quality gate verification.

### `plugins/local-transcribe`
- **What it does**: End-to-end local transcription and call recording pipeline optimized for mixed Russian/English speech without sending audio to cloud services.
- **Key Features**:
  - **Local Whisper & Diarization**: High-accuracy local speech recognition via whisper.cpp / PyTorch whisper.
  - **Call & Screen Recording**: Local OBS and macOS screencapture automation via `record` skill.
  - **Speaker Separation & Naming**: Heuristic and diarization-based speaker labelling with vocabulary spelling correction.
  - **Zero-Cloud Privacy**: Processes audio strictly on local GPU/CPU hardware.

### `plugins/chrome-devtools`
- **What it does**: Controls a native Google Chrome browser instance from Linux/WSL or desktop using the Chrome DevTools Protocol (`chrome-devtools-mcp`).
- **Resilience**:
  - Automatically launches Chrome with `--remote-debugging-port=9222`, `--remote-allow-origins=*`, and an isolated persistent profile directory if not already running.
  - Automatically attaches via `--browserUrl=http://127.0.0.1:9222`.
- **Skills included**:
  - `chrome-devtools`: Navigation, tab management, web interaction, accessibility snapshots, downscaled screenshots, and Lighthouse audits.

### `plugins/gitea`
- **What it does**: Gitea repository inspection, issue reading, commit history inspection, and tree exploration via `gitea-mcp`.
- **Skills included**:
  - `gitea`: Repository search, file reading/writing, commit and issue inspection.

### `plugins/google-workspace`
- **What it does**: Google Workspace integration covering Gmail (search, read, draft) and Calendar (events, freebusy) via `workspace-mcp`.
- **Skills included**:
  - `google-workspace`: Mail triage, draft creation, and calendar scheduling.

### `plugins/memory`
- **What it does**: Unified session memory umbrella wrapping Recall (knowledge graph @ `:8110`) and Lookup (FTS5 search @ `:8100`) for cross-harness state tracking and context retrieval.
- **Key Features**:
  - **Relocated Lookup Engine**: Houses the complete, pure Python SQLite FTS5 search engine (`plugins/memory/servers/lookup/`) with robust extractors and MCP server.
  - **Dual-Daemon Stack**: Supplies `docker-compose.yml` for running both `recall` (`basic-memory:0.23.2`) and `lookup`.
  - **Three Bundled Skills**: `skills/memory` (cross-harness coordination), `skills/lookup` (archive/transcript search), and `skills/recall` (durable note/entity storage).
  - **Cross-Harness Coordination**: Bridges session goals, milestones, and next actions across Google Antigravity, OpenCode, and Claude Code.
  - **Fail-Soft Local Cache**: Operates seamlessly even if daemons are offline by falling back to local `.agents/memory.json` / `.agents/MEMORY.md`.
  - **CLI Tool**: Portable `scripts/memory.sh` supporting `status`, `get`, `set`, `mark-done`, `search`, `up`, and `down`.

### `plugins/clarify`
Walk non-trivial designs through their forks one question at a time, with trade-off analysis and structured option selection.
- **Skill and commands**: the `clarify` skill (`/clarify`, `/grill-me`), plus `/clarify:plain` (plain English, no jargon) and `/clarify:eli5` ("explain like I'm five"), which run it in plain-English mode.
- **Hooks**: a Claude Code `PreToolUse` hook that blocks a question asked without its write-up, and an Antigravity `Stop` hook that blocks a reply that skips `ask_question`.

### `plugins/todo`
A shortcut to the harness's built-in todo, not a reimplementation: create it if missing, reconcile it if it exists, and carry the progress of subagents and workflows into it. Only the main session marks items completed or creates follow-ups. Maps both Claude Code (`TaskCreate`/`TaskUpdate`/`TaskList`/`TaskGet`) and Antigravity (`update_steps`).

### Standalone Skills
- **`skills/handoff`**: Keep a project's `HANDOFF.md` (state, decisions with what was rejected, deferred branches with triggers, next actions) so a new session can continue without the original conversation; the file can live outside the repository when `HANDOFF_DIR` is set (unset, it silently lands in the project root; see the skill's Gotchas); `/handoff switch` carries work across a change of login or subscription; optional SessionStart hook that reminds you when it falls behind the project's files. File-based, so it works without the memory daemons; complements `plugins/memory`'s `session-handoff`.
- **`skills/markdown-convert`**: Convert PDFs, Office documents, and `.eml` emails to Markdown sidecar files with offline OCR fallback.
- **`skills/md-to-pdf`**: Generate clean, professional PDFs from Markdown using HTML/CSS templates and WeasyPrint.
- **`skills/rclone-cloud-storage`**: Safe cloud storage management (Google Drive, OneDrive, etc.) via rclone.
- **`skills/skills-doctor`**: Diagnose and repair `npx skills` installations across projects and global directories.
- **`skills/sync-main`**: Merge the latest main into the current branch (main wins on shared code, the branch keeps its own), then build, test and lint the affected parts, attribute each failure to the merge or to the branch, and offer options instead of fixing silently. Never pushes on its own.
- **`skills/mcp-toggle`**: Context window optimizer; inspect and toggle on-demand MCP plugins (`chrome-devtools`, `google-workspace`, `jev`) saving ~22,000–24,000 tokens per turn.

---

## Installation

### Google Antigravity
Plugins and skills are discoverable and installable via the marketplace manifest:
```bash
agy marketplace add https://github.com/rockad/agentic-hub.git
```

### Claude Code
Install plugins directly from the Claude Code marketplace:
```bash
/plugin marketplace add rockad/agentic-hub
/plugin install jev@agentic-hub
```

Every standalone skill under `skills/` is also listed in the Claude Code marketplace as its own single-skill plugin (plugin name = skill name), so it shows up in `/plugin` and installs the same way:
```bash
/plugin install handoff@agentic-hub
/plugin install sync-main@agentic-hub
```
The skill is then invoked as `/handoff:handoff` (or the bare `/handoff` when no other command uses that name).

### OpenCode & Standalone Skills
Install standalone skills via `npx skills` (works for Claude Code, OpenCode and other agents; an alternative to the marketplace route above):
```bash
# List available skills
npx skills add rockad/agentic-hub -l

# Install a specific skill
npx skills add rockad/agentic-hub --skill md-to-pdf
```

Both routes read the same `skills/<name>/` directories, so a skill is installed from one source of truth. `scripts/check-skills-marketplace.sh` (run in CI) fails if a `skills/*/SKILL.md` is missing from `.claude-plugin/marketplace.json`. Validate with `claude plugin validate .` at the marketplace level; `claude plugin validate ./skills/<name>` fails with "No manifest found in directory" because these single-skill plugins carry no manifest.

## License

MIT — see [LICENSE](LICENSE) for details.
