#!/bin/bash
# R1-fast-mempool keep-alive. Idempotent: start this folder's supervisor only if it is not running. Safe to call anytime (cron/routine).
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
if [ -f supervisor.pid ] && kill -0 "$(cat supervisor.pid)" 2>/dev/null; then
  echo "supervisor already running pid $(cat supervisor.pid)"
  exit 0
fi
nohup setsid bash "$DIR/supervisor.sh" > /dev/null 2>&1 &
for i in 1 2 3 4 5; do
  if [ -f supervisor.pid ] && kill -0 "$(cat supervisor.pid)" 2>/dev/null; then
    echo "supervisor started pid $(cat supervisor.pid)"
    exit 0
  fi
  sleep 1
done
echo "supervisor failed to start" >&2
exit 1
