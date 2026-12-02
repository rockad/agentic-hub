#!/bin/sh
# D7: backup under load, restore to a fresh volume. Server container a2a-spike-sp5 must be running (index/deferred config).
set -u
T=a2a-spike-sp5-tools
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cd "$SCRIPT_DIR" || exit 1
LOG_DIR="${A2A_SPIKE_LOG_DIR:-$SCRIPT_DIR/logs}"
mkdir -p "$LOG_DIR"
PYTHON="${PYTHON:-python3}"
SPIKE_URL="${A2A_SPIKE_URL:-http://127.0.0.1:18125}"
SPIKE_TOKEN="${A2A_SPIKE_TOKEN:-spike-token}"
LOG="$LOG_DIR/d7.log"
: > "$LOG"
log() { echo "[$(date +%T)] $*" | tee -a "$LOG"; }
x() { docker exec "$T" "$@"; }
sq() { docker exec "$T" sqlite3 -readonly "$@"; }

x sh -c 'rm -rf /data/backup && mkdir -p /data/backup'
"$PYTHON" load.py --mult 10 --secs 100 --listeners 200 --tag d7-load --base "$SPIKE_URL" --log-dir "$LOG_DIR" > "$LOG_DIR/d7-load.out" 2>&1 &
LP=$!
until [ "$(curl -s -H "Authorization: Bearer $SPIKE_TOKEN" "$SPIKE_URL/spike/metrics" | jq -r ".counters.tasks_created // 0")" -ge 150 ]; do sleep 2; done
log "load running, tasks_created >= 150"
log "WAL size at backup time: $(x stat -c %s /data/a2a.db-wal) bytes; db: $(x stat -c %s /data/a2a.db) bytes"
CB=$(sq /data/a2a.db "select (select count(*) from tasks)||'/'||(select count(*) from task_index)")
log "live counts before backup (tasks/task_index): $CB"
S=$(date +%s.%N)
x sqlite3 /data/a2a.db ".backup /data/backup/backup.db"
E=$(date +%s.%N); log "sqlite3 .backup took $(echo "$E - $S" | bc) s"
CA=$(sq /data/a2a.db "select (select count(*) from tasks)||'/'||(select count(*) from task_index)")
log "live counts after backup (tasks/task_index):  $CA"
S=$(date +%s.%N)
x sqlite3 /data/a2a.db "VACUUM INTO '/data/backup/vacuum.db'"
E=$(date +%s.%N); log "VACUUM INTO took $(echo "$E - $S" | bc) s"
# unsafe: copy only the .db file while WAL is active; and db + wal copied one after the other
x cp /data/a2a.db /data/backup/cp-db-only.db
x sh -c 'cp /data/a2a.db /data/backup/cp-seq.db; cp /data/a2a.db-wal /data/backup/cp-seq.db-wal 2>/dev/null; true'
CC=$(sq /data/a2a.db "select (select count(*) from tasks)||'/'||(select count(*) from task_index)")
log "live counts after copies (tasks/task_index): $CC"
wait $LP
log "load finished"
CF=$(sq /data/a2a.db "select (select count(*) from tasks)||'/'||(select count(*) from task_index)")
log "live counts at end (tasks/task_index): $CF"
for f in backup vacuum cp-db-only cp-seq; do
  IC=$(sq /data/backup/$f.db "pragma integrity_check" 2>&1 | head -3 | tr '\n' ' ')
  CN=$(sq /data/backup/$f.db "select (select count(*) from tasks)||'/'||(select count(*) from task_index)||' orphan_tasks='||(select count(*) from tasks where id not in (select task_id from task_index))||' orphan_index='||(select count(*) from task_index where task_id not in (select id from tasks))" 2>&1 | head -2)
  log "$f.db: integrity_check=[$IC] counts=$CN"
done

# restore into a fresh volume
docker volume rm a2a-spike-sp5-restore >/dev/null 2>&1
docker volume create a2a-spike-sp5-restore >/dev/null
docker run --rm -v a2a-spike-sp5-data:/src:ro -v a2a-spike-sp5-restore:/dst --entrypoint cp a2a-spike-sp5:latest /src/backup/backup.db /dst/a2a.db
docker run --rm -v a2a-spike-sp5-restore:/dst --entrypoint sh a2a-spike-sp5:latest -c 'sqlite3 /dst/a2a.db "pragma integrity_check; select count(*) from tasks; select count(*) from task_index; select count(*) from sessions; select count(*) from wakes; select count(*) from audit; select version from coord_schema_version; select version_num from a2a_alembic_version;" | tr "\n" " "' | tee -a "$LOG"
echo | tee -a "$LOG"
docker rm -f a2a-spike-sp5-restore >/dev/null 2>&1
docker run -d --name a2a-spike-sp5-restore -v a2a-spike-sp5-restore:/data -p 127.0.0.1:18127:18125 -e A2A_DB_URL=sqlite+aiosqlite:////data/a2a.db a2a-spike-sp5:latest >/dev/null
sleep 6
log "restored server health: $(curl -s 127.0.0.1:18127/healthz)"
TID=$(sq /data/backup/backup.db "select task_id from task_index limit 1")
log "GetTask on restored server for $TID: $(curl -s -H "Authorization: Bearer $SPIKE_TOKEN" -H 'A2A-Version: 1.0' "127.0.0.1:18127/a2a/v1/tasks/$TID" | jq -c '{id, state: .status.state}')"
log "restored ListTasks totalSize: $(curl -s -H "Authorization: Bearer $SPIKE_TOKEN" -H 'A2A-Version: 1.0' '127.0.0.1:18127/a2a/v1/tasks?pageSize=1' | jq -c '.totalSize')"
log "restored server accepts new write: $(curl -s -H "Authorization: Bearer $SPIKE_TOKEN" -H 'A2A-Version: 1.0' -H 'Content-Type: application/json' 127.0.0.1:18127/a2a/v1/message:send -d '{"message":{"messageId":"restore-probe","role":"ROLE_USER","parts":[{"text":"x"}],"metadata":{"coord":{"to":"card-a/h1"}}}}' | jq -c '.task.status.state')"
docker rm -f a2a-spike-sp5-restore >/dev/null 2>&1
