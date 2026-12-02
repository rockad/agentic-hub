# Coordination Non-Plugin Tools

Standalone test and load tools kept outside the shipped runtime plugin (`bin/`, `claude/`, `hooks.json`, `skills/`, `rules/`) and server package (`servers/coordination/src/`).

- `remote_peer.py` (Z34): Python stdlib-only remote-peer test CLI (`send` and `get` over `/a2a/v1`). Reads the bearer API key from a mode-`0600` (or stricter) owner-only file and never prints or logs the key.
  - Send example: `python3 remote_peer.py send --url http://127.0.0.1:8121 --key-file ~/.config/a2a/peer.key --tenant card@host --to card@host/main~12345678 --text "hello"`
  - Get example: `python3 remote_peer.py get --url http://127.0.0.1:8121 --key-file ~/.config/a2a/peer.key --task-id <task-id>`
- `sp5/` (Z33): SP5 / SP5b load, race, parity, backup-under-load, and crash-recovery drivers. See `sp5/README.md`.
