#!/bin/bash
# Stop only this copy's supervisor + bot (by recorded PID + exact cmdline). Never touches other python/pm2 processes.
# Reads PIDs from $DATA (R1_BOT_DATA_DIR, default = this script's dir).
DIR="$(cd "$(dirname "$0")" && pwd)"
DATA="${R1_BOT_DATA_DIR:-$DIR}"

_is_ours() {
  # $1=pid  $2=needle that must appear as a fixed string in cmdline
  local pid="$1" needle="$2" cmd
  [ -n "$pid" ] && [ -d "/proc/$pid" ] || return 1
  cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
  case "$cmd" in
    *"$needle"*) return 0 ;;
    *) return 1 ;;
  esac
}

# Stop supervisor first so it cannot restart the bot
if [ -f "$DATA/supervisor.pid" ]; then
  spid="$(cat "$DATA/supervisor.pid")"
  if _is_ours "$spid" "$DIR/supervisor.sh"; then
    kill -TERM "$spid" 2>/dev/null || true
    sleep 1
    kill -9 "$spid" 2>/dev/null || true
  fi
  rm -f "$DATA/supervisor.pid"
fi

if [ -f "$DATA/bot.pid" ]; then
  pid="$(cat "$DATA/bot.pid")"
  if _is_ours "$pid" "python3 -u $DIR/bot.py"; then
    kill -TERM "$pid" 2>/dev/null || true
    for i in 1 2 3 4 5; do
      kill -0 "$pid" 2>/dev/null || break
      sleep 1
    done
    kill -9 "$pid" 2>/dev/null || true
  fi
  rm -f "$DATA/bot.pid"
fi
echo stopped
