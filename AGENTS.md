# AGENTS.md

This file provides guidance to Google Antigravity (CLI and IDE), Claude Code, and other AI coding assistants working in this repository. It is the single canonical source of truth for repository instructions, rules, and conventions. `CLAUDE.md` imports this file via `@./AGENTS.md`.

## What this repository is

`agentic-hub` is an **agent-provider-agnostic hub for plugins, skills, and MCP tools**. It houses reusable capabilities that work seamlessly across:
- **Google Antigravity** (CLI, daemon, and IDE)
- **Claude Code** (`claude` CLI and plugins)
- Other agent frameworks adhering to standard MCP (Model Context Protocol) and Agent Skills specifications.

```
agentic-hub/
├── plugins/              # Composite plugins bundling MCP servers, skills, and launcher scripts
│   ├── chrome-devtools/  # Persistent Windows Chrome browser automation via CDP & DevTools MCP
│   ├── clarify/          # Design clarification: /clarify, /grill-me, /clarify:plain, /clarify:eli5, plus the question hooks
│   ├── coordination/     # A2A coordination server and one plugin for Claude Code and agy (live peer sessions)
│   ├── gitea/            # Gitea repository inspection, issue reading, and commit inspection
│   ├── google-workspace/ # Google Workspace integration: Gmail and Calendar
│   ├── jev/              # Jev routing, scoring, model ceiling guard, and automated task execution
│   ├── local-transcribe/ # Local Russian/English speech transcription and call recording
│   ├── memory/           # Unified session memory umbrella wrapping Recall (:8110) & Lookup (:8100)
│   │   ├── servers/lookup/ # Relocated FTS5 search engine & extractors
│   │   ├── skills/       # memory, lookup, recall, session-handoff
│   │   └── docker-compose.yml # Resident daemon compose stack
│   ├── subagents/        # Specialised engineering, QA, research and operations subagents (edit src/, then run scripts/build-agents.ts)
│   └── todo/             # Shortcut to the harness's built-in todo (Claude Code and Antigravity)
├── skills/               # Standalone agent skills
│   ├── handoff/          # Living HANDOFF.md (optional HANDOFF_DIR), switch mode, optional drift hook
│   ├── markdown-convert/ # Document to Markdown converter
│   ├── mcp-toggle/       # Toggle on-demand MCP plugins to save context tokens
│   ├── md-to-pdf/        # Markdown to PDF converter via WeasyPrint
│   ├── rclone-cloud-storage/ # Multi-cloud storage operations via rclone
│   ├── skills-doctor/    # Skills installation repair utility
│   └── sync-main/        # Merge main into the current branch, then build, test and lint with attribution
└── marketplace.json      # Public marketplace manifest
```

## Conventions

1. **Provider Agnostic**:
   - Do not hardcode provider-specific tool assumptions where general standards exist.
   - Use the standard Model Context Protocol (MCP) for tool exposure and standard YAML frontmatter for skills (`name`, `description`).

2. **Dual-Agent Compatibility**:
   - Plugins supply both `.mcp.json` (for MCP clients / Claude Code) and wrapper entrypoints that Antigravity can execute.
   - Relative paths inside plugins are resolved relative to the plugin root or repo root.

3. **Tool Choice & Execution**:
   - Adhere to the machine-wide tool guidelines: reach for purpose-built tools (`jq`, `yq`, `mdq`, `rg`, `fd`, `sd`) before ad-hoc python glue.
   - Use native edit tools (`replace_file_content` / `Edit`) rather than custom read-replace-write scripts.

## Standalone skills: two install routes

Standalone skills live in `skills/<name>/` and must stay there (do not move or rename them):

- **`npx skills add rockad/agentic-hub --skill <name>`** and the Antigravity root `marketplace.json` (`standalone_skills`) read `skills/<name>/` directly.
- **Claude Code marketplace** (`/plugin install <name>@agentic-hub`): `.claude-plugin/marketplace.json` has one plugin entry per skill with `"source": "./skills/<name>"`. The skill directory is the plugin root (`SKILL.md` at the root loads as one skill; its frontmatter `name` is required). No files are duplicated.
- **Adding a skill**: create `skills/<name>/SKILL.md`, then add a matching entry to `.claude-plugin/marketplace.json` (and `standalone_skills` in the root `marketplace.json`). `scripts/check-skills-marketplace.sh` (CI) fails when a `skills/*/SKILL.md` has no Claude marketplace entry.
- **Validate**: `claude plugin validate .` and `bash scripts/check-skills-marketplace.sh`. Validate at the marketplace level only: `claude plugin validate ./skills/<name>` fails with "No manifest found in directory" because a single-skill plugin has no manifest, so a per-skill validate step cannot cover these entries. The marketplace-level validate plus the drift check are what cover them.

## `plugins/jev` — Decision Engine & Router

`plugins/jev` provides fast, low-cost System 1 decision-making, task routing, quality gate enforcement, and free-tier coprocessor execution.

- **Default OFF (Opt-In Intent)**: Strictly **OFF by default** when unconfigured (`defaults.mode: "off"`). No background decisions, pre-flight routing, or external network calls occur until explicitly enabled via `/jev on` or `/jev on-demand`.
- **Single-Store Architecture (`~/.config/jev/config.json`)**: Sole source of truth for global defaults (`defaults.mode`) and per-harness overrides (`harnesses.<harness>.mode`). Legacy `mode.json` is completely deprecated and ignored, and can be safely deleted.
- **Shell Script Retirement**: `scripts/jev-mode` is retired. Mode switching and inspection are handled natively via the `/jev` slash command / skill inside agent harnesses and the `jev_set_mode` / `jev_get_mode` MCP tools.
- **Dynamic Subagent Discovery**: Discovers subagents per harness without hardcoded persona assumptions:
  - Antigravity: `<workspace>/.agents/agents/`
  - Claude Code: `<workspace>/.claude/agents/`
  - OpenCode: `<workspace>/.opencode/agents/`
  - Universal Shared Global: `~/.agents/agents/` across all harnesses (local workspace agents take precedence).
- **Dynamic Semantic Batch Dispatch (`jev_batch_dispatch`)**: Routes multi-task DAG workstreams dynamically using OpenRouter Decisions API (`~typesafe/jev-latest`), falling back to local description keyword scoring if offline or timed out. Configurable via `routing.strategy` (`"router"` | `"keyword"`) in `config.json`.
- **MCP Server (`jev-mcp`)**: Exposes decision tools (`jev_route`, `jev_judge`, `jev_score`, `jev_dispatch`, `jev_batch_dispatch`, `jev_agent_free`, `jev_execute_free`, `jev_execute_free_guarded`, `jev_set_mode`, `jev_get_mode`, `jev_quota`, `jev_select_model`).
- **Router & Free Models**:
  - Router/Judge: OpenRouter Decisions API (`~typesafe/jev-latest`).
  - Free Execution: `openrouter/free` auto-router.
- **Quality Gate Scripts**:
  - `plugins/jev/scripts/commit.ts` (`commit.sh`): Semantic commit generator using `openrouter/free` and `jev_judge` validation. Enforces strict quality gate blocking (`noul >= 0.35` required, exits code 1 if rejected unless overridden with `--force` or `--no-verify`; falls back non-blockingly if the decision API is unreachable).

## `plugins/memory` — Unified Session Memory Umbrella

`plugins/memory` coordinates durable memory state, cross-harness handoffs, and full-text transcript search.

- **Architecture**:
  - **Recall (`http://127.0.0.1:8110/mcp`)**: Structured entities, semantic search, and `session-memory:<workspace>` notes.
  - **Lookup (`http://127.0.0.1:8100/mcp`)**: Fast SQLite FTS5 search engine over session transcripts, docs, and archives.
  - **Local Disk Fallback**: Automatic fail-soft persistence in `.agents/memory.json` / `.agents/MEMORY.md`.
- **Bundled Skills**:
  - `memory`: Cross-harness session goal and milestone coordination.
  - `lookup`: Full-text document and transcript archive search.
  - `recall`: Durable note creation, semantic search, and project entities.
  - `session-handoff`: Cross-harness session handoff and context retrieval.
- **CLI (`scripts/memory.sh`)**:
  - `memory.sh status` / `get` / `set` / `mark-done` / `search` / `up` / `down`.
- **Daemon Stack (`docker-compose.yml`)**:
  - Brings up `recall` (`basic-memory:0.24.1`) and `lookup` (`ghcr.io/rockad/lookup`, with local build override in `docker-compose.build.yml` / `servers/lookup/Dockerfile`).


