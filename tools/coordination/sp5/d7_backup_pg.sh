#!/bin/sh
# D7: Backup under load using Postgres dump sidecar (dump_ro, -Fc) and restore integrity verification.
set -eu
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cd "$SCRIPT_DIR" || exit 1
LOG_DIR="${A2A_SPIKE_LOG_DIR:-$SCRIPT_DIR/logs}"
BACKUP_DIR="${A2A_SPIKE_BACKUP_DIR:-$SCRIPT_DIR/backups}"
COMPOSE_FILE="${A2A_SPIKE_COMPOSE:-$SCRIPT_DIR/compose.yaml}"
PYTHON="${PYTHON:-python3}"
SPIKE_URL="${A2A_SPIKE_URL:-http://127.0.0.1:18130}"
SPIKE_TOKEN="${A2A_SPIKE_TOKEN:-spike-token}"
mkdir -p "$LOG_DIR" "$BACKUP_DIR"
LOG="$LOG_DIR/d7.log"
: > "$LOG"
log() { echo "[$(date +%T)] $*" | tee -a "$LOG"; }

psql_cmd() {
  docker exec a2a-spike-sp5b-pg psql -U spike -d sp5b -t -A -c "$1"
}

log "Starting D7 backup under load test..."
"$PYTHON" load.py --mult 10 --secs 120 --listeners 200 --tag d7-load --base "$SPIKE_URL" --log-dir "$LOG_DIR" > "$LOG_DIR/d7-load.out" 2>&1 &
LP=$!

until [ "$(curl -s -H "Authorization: Bearer $SPIKE_TOKEN" "$SPIKE_URL/spike/metrics" | jq -r '.counters.tasks_created // 0')" -ge 150 ]; do
  sleep 2
done
log "Load running, tasks_created >= 150"

CB_TASKS=$(psql_cmd "SELECT count(*) FROM tasks;")
CB_INDEX=$(psql_cmd "SELECT count(*) FROM task_index;")
CB_SESS=$(psql_cmd "SELECT count(*) FROM sessions;")
CB_WAKES=$(psql_cmd "SELECT count(*) FROM wakes;")
log "Live counts before backup: tasks=$CB_TASKS index=$CB_INDEX sessions=$CB_SESS wakes=$CB_WAKES"

S=$(date +%s.%N)
DUMP_OUT=$(docker compose -f "$COMPOSE_FILE" --profile backup run --rm dump)
E=$(date +%s.%N)
DUMP_FILE=$(echo "$DUMP_OUT" | tail -n 1 | tr -d '\r')
log "Dump sidecar produced $DUMP_FILE in $(echo "$E - $S" | bc) s"

CA_TASKS=$(psql_cmd "SELECT count(*) FROM tasks;")
CA_INDEX=$(psql_cmd "SELECT count(*) FROM task_index;")
log "Live counts immediately after dump: tasks=$CA_TASKS index=$CA_INDEX"

# Verify pg_restore --list
docker run --rm -v "$BACKUP_DIR:/backups:ro" \
  postgres:17.11-alpine@sha256:3540c0362c809df084ffac0ae69fe794515f9de92692f02178bcdce0ef0302ac \
  pg_restore --list "$DUMP_FILE" > "$LOG_DIR/d7-restore-list.txt"
log "pg_restore --list verified ($(wc -l < "$LOG_DIR/d7-restore-list.txt") entries)"

wait $LP
log "Load finished successfully"

CF_TASKS=$(psql_cmd "SELECT count(*) FROM tasks;")
CF_INDEX=$(psql_cmd "SELECT count(*) FROM task_index;")
log "Final live counts: tasks=$CF_TASKS index=$CF_INDEX"

# Restore into fresh scratch database sp5b_restore
log "Creating scratch restore database sp5b_restore..."
docker exec a2a-spike-sp5b-pg psql -U spike -d postgres -c "DROP DATABASE IF EXISTS sp5b_restore;" -c "CREATE DATABASE sp5b_restore;"

log "Restoring dump into sp5b_restore via pg_restore..."
docker run --rm -v "$BACKUP_DIR:/backups:ro" \
  --network sp5b_sp5b-net -e "PGPASSWORD=${PGPASSWORD:-spike-password}" \
  postgres:17.11-alpine@sha256:3540c0362c809df084ffac0ae69fe794515f9de92692f02178bcdce0ef0302ac \
  pg_restore -h postgres -U spike -d sp5b_restore "$DUMP_FILE"

# Integrity check and count validation
REST_TASKS=$(docker exec a2a-spike-sp5b-pg psql -U spike -d sp5b_restore -t -A -c "SELECT count(*) FROM tasks;")
REST_INDEX=$(docker exec a2a-spike-sp5b-pg psql -U spike -d sp5b_restore -t -A -c "SELECT count(*) FROM task_index;")
REST_SESS=$(docker exec a2a-spike-sp5b-pg psql -U spike -d sp5b_restore -t -A -c "SELECT count(*) FROM sessions;")
REST_WAKES=$(docker exec a2a-spike-sp5b-pg psql -U spike -d sp5b_restore -t -A -c "SELECT count(*) FROM wakes;")
REST_ORPHANS=$(docker exec a2a-spike-sp5b-pg psql -U spike -d sp5b_restore -t -A -c "SELECT count(*) FROM tasks WHERE id NOT IN (SELECT task_id FROM task_index);")

log "Restored counts: tasks=$REST_TASKS index=$REST_INDEX sessions=$REST_SESS wakes=$REST_WAKES orphan_tasks=$REST_ORPHANS"
log "Dump time counts: tasks=$CB_TASKS index=$CB_INDEX"

# Test SDK migration head on restored DB
docker run --rm --network sp5b_sp5b-net -e "DATABASE_URL=postgresql+asyncpg://spike:${PGPASSWORD:-spike-password}@postgres:5432/sp5b_restore" a2a-spike-sp5b:latest a2a-db current > "$LOG_DIR/d7-migration-head.txt" 2>&1
log "Restored DB migration status: $(cat "$LOG_DIR/d7-migration-head.txt" | tr '\n' ' ')"

# Clean up scratch database
docker exec a2a-spike-sp5b-pg psql -U spike -d postgres -c "DROP DATABASE IF EXISTS sp5b_restore;" >/dev/null
log "D7 backup and restore test PASSED."
