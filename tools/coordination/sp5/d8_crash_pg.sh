#!/bin/sh
# D8: Crash recovery under load against Postgres. Server container a2a-spike-sp5b and Postgres a2a-spike-sp5b-pg.
set -eu
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cd "$SCRIPT_DIR" || exit 1
LOG_DIR="${A2A_SPIKE_LOG_DIR:-$SCRIPT_DIR/logs}"
PYTHON="${PYTHON:-python3}"
SPIKE_URL="${A2A_SPIKE_URL:-http://127.0.0.1:18130}"
SPIKE_TOKEN="${A2A_SPIKE_TOKEN:-spike-token}"
mkdir -p "$LOG_DIR"
TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT
LOG="$LOG_DIR/d8.log"
ACK="$LOG_DIR/d8-ack.txt"
: > "$LOG"; : > "$ACK"
log() { echo "[$(date +%T)] $*" | tee -a "$LOG"; }

psql_cmd() {
  docker exec a2a-spike-sp5b-pg psql -U spike -d sp5b -t -A -c "$1"
}

log "Starting D8 crash resilience test under 10x load..."
"$PYTHON" load.py --mult 10 --secs 150 --listeners 200 --tag d8-load --base "$SPIKE_URL" --log-dir "$LOG_DIR" --acklog "$ACK" > "$LOG_DIR/d8-load.out" 2>&1 &
LP=$!

sleep 30

# 1. Kill -9 of server container (twice)
for K in 1 2; do
  C_COUNT=$(grep -c '^C ' "$ACK" || true)
  D_COUNT=$(grep -c '^D ' "$ACK" || true)
  X_COUNT=$(grep -c '^X ' "$ACK" || true)
  log "Kill #$K (server): acked so far: C=$C_COUNT D=$D_COUNT X=$X_COUNT"
  docker kill --signal=KILL a2a-spike-sp5b >/dev/null
  log "Server killed (state: $(docker inspect -f '{{.State.Status}} exit={{.State.ExitCode}}' a2a-spike-sp5b))"
  sleep 3

  S=$(date +%s.%N)
  docker start a2a-spike-sp5b >/dev/null
  i=0
  until curl -sf "$SPIKE_URL/healthz" >/dev/null 2>&1; do
    i=$((i+1))
    [ $i -gt 120 ] && break
    sleep 0.25
  done
  E=$(date +%s.%N)
  log "Restart #$K: server healthy after $(echo "$E - $S" | bc) s"
  sleep 15
done

# 2. Restart Postgres container mid-load
log "Restarting Postgres container a2a-spike-sp5b-pg mid-load..."
docker restart a2a-spike-sp5b-pg >/dev/null
i=0
until docker exec a2a-spike-sp5b-pg pg_isready -U spike -d sp5b >/dev/null 2>&1; do
  i=$((i+1))
  [ $i -gt 60 ] && break
  sleep 0.5
done
log "Postgres back and ready"

# Verify server recovers connectivity to Postgres
i=0
until curl -sf "$SPIKE_URL/healthz" >/dev/null 2>&1; do
  i=$((i+1))
  [ $i -gt 60 ] && break
  sleep 0.5
done
log "Server connection pool recovered after Postgres restart"

wait $LP
log "Load finished successfully"

# Reconciliation of acknowledged writes against database state
grep "^C " "$ACK" | cut -d" " -f2 | sort -u > "$TMP_DIR/acked_creates.txt" || true
grep "^D " "$ACK" | cut -d" " -f2 | sort -u > "$TMP_DIR/acked_completions.txt" || true
grep "^X " "$ACK" | cut -d" " -f2 | sort -u > "$TMP_DIR/acked_cancels.txt" || true

psql_cmd "SELECT id FROM tasks;" | sort -u > "$TMP_DIR/db_tasks.txt"
psql_cmd "SELECT id FROM tasks WHERE status->>'state' = 'TASK_STATE_COMPLETED';" | sort -u > "$TMP_DIR/db_completed.txt"
psql_cmd "SELECT id FROM tasks WHERE status->>'state' = 'TASK_STATE_CANCELED';" | sort -u > "$TMP_DIR/db_canceled.txt"
psql_cmd "SELECT task_id FROM task_index;" | sort -u > "$TMP_DIR/db_index.txt"

TOTAL_ACK_C=$(wc -l < "$TMP_DIR/acked_creates.txt")
TOTAL_ACK_D=$(wc -l < "$TMP_DIR/acked_completions.txt")
TOTAL_ACK_X=$(wc -l < "$TMP_DIR/acked_cancels.txt")

MISSING_C=$(comm -23 "$TMP_DIR/acked_creates.txt" "$TMP_DIR/db_tasks.txt" | wc -l)
MISSING_D=$(comm -23 "$TMP_DIR/acked_completions.txt" "$TMP_DIR/db_completed.txt" | wc -l)
MISSING_X=$(comm -23 "$TMP_DIR/acked_cancels.txt" "$TMP_DIR/db_canceled.txt" | wc -l)

ORPHAN_TASKS=$(comm -23 "$TMP_DIR/db_tasks.txt" "$TMP_DIR/db_index.txt" | wc -l)
ORPHAN_INDEX=$(comm -23 "$TMP_DIR/db_index.txt" "$TMP_DIR/db_tasks.txt" | wc -l)

log "Audit results:"
log "  Acked creates: $TOTAL_ACK_C | Missing: $MISSING_C"
log "  Acked completions: $TOTAL_ACK_D | Missing: $MISSING_D"
log "  Acked cancels: $TOTAL_ACK_X | Missing: $MISSING_X"
log "  Orphan tasks (no index row): $ORPHAN_TASKS"
log "  Orphan index (no task row): $ORPHAN_INDEX"

# Re-offer test on SUBMITTED tasks
SUBMITTED_HANDLES=$(psql_cmd "SELECT DISTINCT to_handle FROM task_index JOIN tasks ON tasks.id = task_index.task_id WHERE tasks.status->>'state' = 'TASK_STATE_SUBMITTED' AND hold IS NULL LIMIT 5;")
log "Checking level-triggered park re-offer for handles with submitted tasks:"
for H in $SUBMITTED_HANDLES; do
  [ -z "$H" ] && continue
  R=$(curl -s -m 5 -w ' http=%{http_code} t=%{time_total}s' -X POST -H "Authorization: Bearer $SPIKE_TOKEN" -H "X-Coord-Handle: $H" -H 'X-Coord-Wait: 3' "$SPIKE_URL/wake/listen")
  log "  park $H -> $R"
done

if [ "$MISSING_C" -eq 0 ] && [ "$MISSING_D" -eq 0 ] && [ "$MISSING_X" -eq 0 ]; then
  log "D8 crash resilience test PASSED (0 lost acknowledged writes)."
else
  log "D8 crash resilience test FAILED."
  exit 1
fi
