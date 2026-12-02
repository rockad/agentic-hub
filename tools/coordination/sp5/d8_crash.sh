#!/bin/sh
# D8: kill -9 the server container mid-load, restart, verify. Needs container a2a-spike-sp5 running.
set -u
T=a2a-spike-sp5-tools
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cd "$SCRIPT_DIR" || exit 1
LOG_DIR="${A2A_SPIKE_LOG_DIR:-$SCRIPT_DIR/logs}"
PYTHON="${PYTHON:-python3}"
SPIKE_URL="${A2A_SPIKE_URL:-http://127.0.0.1:18125}"
SPIKE_TOKEN="${A2A_SPIKE_TOKEN:-spike-token}"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/d8.log"
ACK="$LOG_DIR/d8-ack.txt"
: > "$LOG"; : > "$ACK"
log() { echo "[$(date +%T)] $*" | tee -a "$LOG"; }
sq() { docker exec "$T" sqlite3 -readonly "$@"; }

"$PYTHON" load.py --mult 10 --secs 150 --listeners 200 --tag d8-load --base "$SPIKE_URL" --log-dir "$LOG_DIR" --acklog "$ACK" > "$LOG_DIR/d8-load.out" 2>&1 &
LP=$!
sleep 40
for K in 1 2 3; do
  log "kill #$K: acked so far: C=$(grep -c '^C ' "$ACK") D=$(grep -c '^D ' "$ACK") X=$(grep -c '^X ' "$ACK"); WAL=$(docker exec "$T" stat -c %s /data/a2a.db-wal)"
  docker kill --signal=KILL a2a-spike-sp5 >/dev/null
  log "container state after kill: $(docker inspect -f '{{.State.Status}} exit={{.State.ExitCode}}' a2a-spike-sp5)"
  sleep 3
  log "files after kill: $(docker exec "$T" sh -c 'for p in /data/a2a.db*; do printf "%s:%s " "$p" "$(stat -c %s "$p")"; done')"
  # integrity check on the crashed file (opens + recovers WAL read-only view; do not modify)
  S=$(date +%s.%N)
  docker start a2a-spike-sp5 >/dev/null
  i=0; until curl -sf "$SPIKE_URL/healthz" >/dev/null 2>&1; do i=$((i+1)); [ $i -gt 120 ] && break; sleep 0.25; done
  E=$(date +%s.%N); log "restart #$K: healthy after $(echo "$E - $S" | bc) s"
  log "startup log: $(docker logs --tail 12 a2a-spike-sp5 2>&1 | grep -iE 'recover|READY|error|applied|rc=' | tr '\n' '|' | cut -c1-400)"
  # which acked creates exist?
  docker cp "$ACK" "$T":/tmp/ack.txt >/dev/null
  MISSING=$(docker exec "$T" sh -c 'grep "^C " /tmp/ack.txt | cut -d" " -f2 | sort -u > /tmp/acked.txt; sqlite3 -readonly /data/a2a.db "select id from tasks" | sort -u > /tmp/have.txt; comm -23 /tmp/acked.txt /tmp/have.txt | wc -l')
  log "after restart #$K: acked-but-missing tasks = $MISSING (of $(grep -c '^C ' "$ACK") acked)"
  [ $K -lt 3 ] && sleep 20
done
wait $LP
log "load finished"
docker cp "$ACK" "$T":/tmp/ack.txt >/dev/null
docker exec "$T" sh -c '
cut -d" " -f2 /tmp/ack.txt | sort -u > /tmp/all_acked.txt
grep "^C " /tmp/ack.txt | cut -d" " -f2 | sort -u > /tmp/acked.txt
grep "^D " /tmp/ack.txt | cut -d" " -f2 | sort -u > /tmp/acked_done.txt
grep "^X " /tmp/ack.txt | cut -d" " -f2 | sort -u > /tmp/acked_cancel.txt
sqlite3 -readonly /data/a2a.db "select id from tasks" | sort -u > /tmp/have.txt
sqlite3 -readonly /data/a2a.db "select id from tasks where json_extract(status,\"\$.state\")=\"TASK_STATE_COMPLETED\"" | sort -u > /tmp/have_done.txt
sqlite3 -readonly /data/a2a.db "select id from tasks where json_extract(status,\"\$.state\")=\"TASK_STATE_CANCELED\"" | sort -u > /tmp/have_cancel.txt
echo "acked creates: $(wc -l < /tmp/acked.txt); present: $(comm -12 /tmp/acked.txt /tmp/have.txt | wc -l); missing: $(comm -23 /tmp/acked.txt /tmp/have.txt | wc -l)"
echo "acked completions: $(wc -l < /tmp/acked_done.txt); present as COMPLETED: $(comm -12 /tmp/acked_done.txt /tmp/have_done.txt | wc -l); not completed: $(comm -23 /tmp/acked_done.txt /tmp/have_done.txt | wc -l)"
echo "acked cancels: $(wc -l < /tmp/acked_cancel.txt); present as CANCELED: $(comm -12 /tmp/acked_cancel.txt /tmp/have_cancel.txt | wc -l); not canceled: $(comm -23 /tmp/acked_cancel.txt /tmp/have_cancel.txt | wc -l)"
echo "integrity_check: $(sqlite3 -readonly /data/a2a.db "pragma integrity_check" | tr "\n" " ")"
echo "tasks=$(sqlite3 -readonly /data/a2a.db "select count(*) from tasks") task_index=$(sqlite3 -readonly /data/a2a.db "select count(*) from task_index") orphan_tasks(no index row)=$(sqlite3 -readonly /data/a2a.db "select count(*) from tasks where id not in (select task_id from task_index)") orphan_index=$(sqlite3 -readonly /data/a2a.db "select count(*) from task_index where task_id not in (select id from tasks)")"
echo "states: $(sqlite3 -readonly /data/a2a.db "select json_extract(status,\"\$.state\")||\"=\"||count(*) from tasks group by 1" | tr "\n" " ")"
' | tee -a "$LOG"
# re-offer: every SUBMITTED task must be wake-able again after restart (level-triggered park check)
HS=$(sq /data/a2a.db "select distinct to_handle from task_index join tasks on tasks.id=task_index.task_id where json_extract(tasks.status,'\$.state')='TASK_STATE_SUBMITTED' and hold is null limit 5")
N=$(echo "$HS" | grep -c .)
log "handles with SUBMITTED (offered, unconfirmed) tasks after final restart: $N (checking up to 5)"
for H in $HS; do
  R=$(curl -s -m 5 -w ' http=%{http_code} t=%{time_total}s' -X POST -H "Authorization: Bearer $SPIKE_TOKEN" -H "X-Coord-Handle: $H" -H 'X-Coord-Wait: 3' "$SPIKE_URL/wake/listen")
  log "park $H -> $R"
done
