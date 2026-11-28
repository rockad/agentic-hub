#!/usr/bin/env bash
# clarify-labels-agy.sh - Antigravity PreToolUse wrapper (matcher ask_question) for clarify-labels.mjs.
# Denies a clarify question whose picker labels disagree with the printed option headings
# (issue #123). Fails open, loudly: without node it prints nothing and exits 0, which is the
# pass-through for an Antigravity PreToolUse hook (a non-zero exit, such as the 127 of a missing
# command, has an unverified effect there and must never be left to chance).

command -v node >/dev/null 2>&1 || { echo "clarify-labels: node is not installed, option-label check skipped" >&2; exit 0; }
exec node "$(cd "$(dirname "$0")" && pwd)/clarify-labels.mjs" agy-pre
