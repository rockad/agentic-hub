# Memory Plugin

Unified Memory umbrella wrapping **Recall** (durable memory graph @ `127.0.0.1:8110`) and **Lookup** (semantic transcript and archive index @ `127.0.0.1:8100`).

## Features

- **Unified Memory CLI (`scripts/memory.sh`)**: Canonical CLI tool managing cross-harness session state and semantic transcript retrieval across Google Antigravity, Claude Code, and OpenCode.
- **Recall Integration (`http://127.0.0.1:8110/mcp`)**: Stores durable, structured session memory state in Recall note `session-memory:<workspace>` (with `session-handoff:<workspace>` mirrored for full backwards compatibility) with YAML frontmatter metadata.
- **Lookup Integration (`http://127.0.0.1:8100/mcp`)**: Fast SQLite FTS5 search across agent transcripts (`~/.gemini/antigravity-cli/brain/`), OpenCode logs (`~/.local/share/opencode/`), vault notes, and knowledge archives via `search_archive`.
- **Local Fallback**: Automatically caches and syncs with `.agents/memory.json` / `.agents/MEMORY.md` (and `.agents/handoff.json` / `.agents/HANDOFF.md`) if services are offline.
- **Harness Hooks**: Preflight hooks automatically inject memory state into Antigravity turns (`plugins/jev/antigravity/preflight.ts`) and Claude Code turns (`plugins/jev/claude/`).

## Install

- **Claude Code:**
  ```bash
  /plugin marketplace add rockad/agentic-hub
  /plugin install memory@agentic-hub
  # or from shell:
  claude plugin install memory --marketplace rockad/agentic-hub
  ```
- **Google Antigravity:**
  ```bash
  agy plugin install https://github.com/rockad/agentic-hub/tree/main/plugins/memory
  ```

## Structure

```
memory/
├── .claude-plugin/
│   └── plugin.json
├── .env.example
├── README.md
├── claude/
│   └── mcp.json
├── docker-compose.build.yml
├── docker-compose.yml
├── docs/
│   └── v1-migration-plan.md
├── plugin.json
├── rules/
│   └── AGENTS.md
├── scripts/
│   └── memory.sh
├── servers/
│   └── lookup/          # Resident SQLite FTS5 search engine, extractors, and MCP server
└── skills/
    ├── lookup/
    │   └── SKILL.md
    ├── memory/
    │   └── SKILL.md
    ├── recall/
    │   └── SKILL.md
    └── session-handoff/
        └── SKILL.md
```

## CLI Interface

The CLI tool `scripts/memory.sh` manages session state and context retrieval:

```bash
# View human-readable session status
./scripts/memory.sh status [--workspace <name>]

# Get raw JSON state
./scripts/memory.sh get [--workspace <name>]

# Set goal, current milestone, and next action
./scripts/memory.sh set [--workspace <name>] [--harness <antigravity|opencode>] [--goal "..."] [--milestone "..."] [--next "..."]

# Mark milestone complete
./scripts/memory.sh mark-done <milestone>

# Semantic search over transcripts, logs, and docs
./scripts/memory.sh search <query>

# Generate markdown files from state
./scripts/memory.sh dump-markdown
```

## Setup & Endpoints

- **Recall Endpoint**: `http://127.0.0.1:8110/mcp` (Streamable HTTP, FastMCP)
- **Lookup Endpoint**: `http://127.0.0.1:8100/mcp` (Streamable HTTP, FTS5)
- **CLI Utility**: `scripts/memory.sh`

### Lookup on a new machine

1. `cp .env.example .env` in this directory (gitignored) and set `LOOKUP_HOME`, `LOOKUP_MANIFEST_DIR` and `LOOKUP_MANIFEST_FILE` to your own manifest, kept outside the repo. Use absolute paths.
2. Generate the source mounts from that manifest into a file outside the repo, and point `COMPOSE_FILE` in `.env` at it (the commands are in `.env.example`).
3. `docker compose up -d lookup`, then `curl -s localhost:8100/healthz` should report a non-zero `docs` count.

If `archive_stats` says `index not found at /data/index.db` and the container log shows `manifest not found`, step 1 or 2 is missing. Under rootless Docker an SMB source cannot be mounted in the container; mount it on the host instead.
