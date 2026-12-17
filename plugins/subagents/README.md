# subagents

Four subagents for Claude Code, Google Antigravity and Codex:

| Agent | For |
| --- | --- |
| `code-engineer` | writing, refactoring and debugging code, scripts and MCP servers |
| `qa-engineer` | test suites, property tests, snapshots and benchmarks |
| `knowledge-researcher` | finding and summing up material from the memory servers and archives |
| `system-operator` | containers, local daemons, dotfiles and system services |

## Install

- **Claude Code:** `/plugin install subagents@agentic-hub`. The agents are `subagents:code-engineer` and so on. Up to 1.0.0 they were called `subagents:Code Engineer` and listed Antigravity tool names, which Claude Code does not know.
- **Antigravity:** `agy plugin install https://github.com/rockad/agentic-hub/tree/main/plugins/subagents`
- **Codex:** a Codex plugin cannot carry agents, so copy the role files from a checkout. Copy them again to update.
  ```bash
  mkdir -p ~/.codex/agents && cp plugins/subagents/codex/agents/*.toml ~/.codex/agents/
  ```

## Change an agent

Edit `src/<id>.md`, then run this from the repository root and commit everything it wrote:

```bash
bun scripts/build-agents.ts
```

Never edit the generated files. CI runs `bun scripts/build-agents.ts --check` and fails when they differ from `src/`.

| Path | What it is |
| --- | --- |
| `src/<id>.md` | the source: front matter and the prompt |
| `agents/<id>.md` | generated, Antigravity. It reads only this folder of a plugin |
| `claude/agents/<id>.md` | generated, Claude Code. Named by `agents` in `.claude-plugin/plugin.json`, which the script also keeps in step |
| `codex/agents/<id>.toml` | generated, Codex |

Front matter of a source:

- `id`: kebab-case, the same as the file name. The agent's name in Claude Code and Codex.
- `title`: the agent's name in Antigravity.
- `description`: one line. It tells the main agent when to delegate.
- `can`: what the agent may do, from `read`, `edit`, `write`, `shell`, `web-search` and `web-fetch`. Antigravity gets a list of allowed tools. Claude Code gets `disallowedTools` with the rest, because a list of allowed tools would also cut off every MCP tool. Codex has no such list, so there it only shapes the text.
- `mcp`, `hidden`: written for Antigravity only.

In the prompt, write `{{tool:edit}}` (any name from `can`) instead of a tool name, and `{{tool:message}}` for the way the agent reports back. The script refuses a label, a capability or a field it does not know.

To remove an agent, delete its source and the three generated files; the script reports leftovers and does not delete them.
