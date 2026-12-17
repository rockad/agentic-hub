#!/usr/bin/env bash
set -euo pipefail

dir="$(cd "$(dirname "$0")/.." && pwd)"

if ! command -v bun >/dev/null 2>&1 && [ -x "${HOME:-}/.bun/bin/bun" ]; then
  PATH="${HOME}/.bun/bin:$PATH"
fi

if [ ! -d "$dir/node_modules/@modelcontextprotocol/sdk" ]; then
  bun install --cwd "$dir" --production --frozen-lockfile --silent
fi

exec bun run "$dir/src/index.ts"
