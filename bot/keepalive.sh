#!/bin/bash
# R1-fast-mempool keep-alive. Idempotent: start this folder's supervisor only if not running. Safe anytime (cron/routine).
# Runtime files go to $DATA (R1_BOT_DATA_DIR, default = this script's dir).
DIR="$(cd "$(dirname "$0")" && pwd)"
DATA="${R1_BOT_DATA_DIR:-$DIR}"
mkdir -p "$DATA"
export R1_BOT_DATA_DIR="$DATA"
if [ -f "$DATA/supervisor.pid" ] && kill -0 "$(cat "$DATA/supervisor.pid")" 2>/dev/null; then
  echo "supervisor already running pid $(cat "$DATA/supervisor.pid")"
  exit 0
fi
nohup setsid bash "$DIR/supervisor.sh" > /dev/null 2>&1 &
for i in 1 2 3 4 5; do
  if [ -f "$DATA/supervisor.pid" ] && kill -0 "$(cat "$DATA/supervisor.pid")" 2>/dev/null; then
    echo "supervisor started pid $(cat "$DATA/supervisor.pid")"
    exit 0
  fi
  sleep 1
done
echo "supervisor failed to start" >&2
exit 1
