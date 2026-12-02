# SP5 / SP5b Coordination Drivers

- Purpose: SP5 / SP5b load, race, parity, backup-under-load, and crash-recovery drivers kept as source only (no logs, dumps, or binary data; CI p99 gate waits for S2 sizing).

## Dependencies

- `uv` (or Python 3.12+)
- `httpx`
- `mcp` for `d12_mcp.py`
- `docker`
- `curl`
- `jq`
- `bc` for the `.sh` scripts

## Environment variables

- `A2A_SPIKE_URL`: default `http://127.0.0.1:18130` (`lib.py`, `load.py`, `d12_mcp.py`, `d7_backup_pg.sh`, `d8_crash_pg.sh`) or `http://127.0.0.1:18125` (`d7_backup.sh`, `d8_crash.sh`)
- `A2A_SPIKE_TOKEN`: default `spike-token` (primary local bearer token for `lib.py`, `load.py`, `d12_mcp.py`, and shell drivers)
- `A2A_SPIKE_LOG_DIR`: default `./logs`, also overrideable via `--log-dir`
- `A2A_SPIKE_BACKUP_DIR`: default `./backups` in `d7_backup_pg.sh`
- `A2A_SPIKE_COMPOSE`: default `./compose.yaml` in `d7_backup_pg.sh`
- `PGPASSWORD`: default `spike-password` in `d7_backup_pg.sh` and `d8_crash_pg.sh`
- `PYTHON`: default `python3` in the `.sh` scripts

## Files and how to run

Run Python drivers with `uv run --with httpx python ...` unless noted.

- `lib.py`: shared `httpx.AsyncClient` helpers (`A2A`, `Mcp`, `metrics`, `reset`, `wait_ready`, `pct`) using throwaway local spike tokens (`spike-token`, `spike-token-b`, `spike-token-c`).
- `load.py`: D2 mixed load and wake latency driver (`--mult`, `--secs`, `--listeners`, `--agents`, `--round`, `--tag`, `--base`, `--cancel-frac`, `--acklog`, `--log-dir`).
  - Example: `uv run --with httpx python load.py --mult 10 --secs 60 --listeners 200 --tag smoke`
- `d3_race.py`: D3 concurrent cancel-vs-complete and double-take race driver (`--rounds`, `--base`, `--tag`, `--log-dir`).
- `d4_d5_d11.py`: D4/D5/D11 ownership, index, hold/quarantine, visibility, and pagination checks (`--suite owner|index`, `--base`, `--db`, `--pg`, `--log-dir`).
- `d12_mcp.py`: D12 mounted `/mcp` middleware, official `mcp` client, and wake-starvation checks (`--base`, `--tag`, `--with-listeners`, `--log-dir`).
  - Run with `uv run --with httpx --with mcp python d12_mcp.py`.
- `d7_backup.sh` / `d7_backup_pg.sh`: D7 SQLite and Postgres backup-under-load + restore integrity verification.
- `d8_crash.sh` / `d8_crash_pg.sh`: D8 mid-load `kill -9` (and Postgres restart) crash-recovery + acknowledged-write reconciliation.
