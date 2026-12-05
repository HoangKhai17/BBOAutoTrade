#!/bin/bash
# Keeps this copy's bot.py alive: restarts on exit; if heartbeat is stale > 180s, SIGTERM, 5s grace, SIGKILL, restart.
# Runtime files (pids, heartbeat, state, logs) go to $DATA (R1_BOT_DATA_DIR, default = this script's dir).
# Kills only the PID recorded in bot.pid after confirming the exact cmdline. Never pkill by name.
DIR="$(cd "$(dirname "$0")" && pwd)"
DATA="${R1_BOT_DATA_DIR:-$DIR}"
mkdir -p "$DATA"
cd "$DATA"
echo $$ > "$DATA/supervisor.pid"
ts7() { date -u -d "+7 hours" "+%F %T UTC+7"; }
botpid() { cat "$DATA/bot.pid" 2>/dev/null; }

_is_our_bot() {
  local p="$1" cmd
  [ -n "$p" ] && [ -d "/proc/$p" ] || return 1
  cmd="$(tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null || true)"
  case "$cmd" in
    *"python3 -u $DIR/bot.py"*) return 0 ;;
    *) return 1 ;;
  esac
}

alive() {
  local p
  p="$(botpid)"
  _is_our_bot "$p"
}

_stop_recorded() {
  local p
  p="$(botpid)"
  if _is_our_bot "$p"; then
    kill -TERM "$p" 2>/dev/null || true
    for i in 1 2 3 4 5; do
      kill -0 "$p" 2>/dev/null || break
      sleep 1
    done
    if kill -0 "$p" 2>/dev/null; then
      echo "$(ts7) still alive, SIGKILL $p" >> "$DATA/supervisor.log"
      kill -9 "$p" 2>/dev/null || true
    fi
  fi
}

start_bot() {
  _stop_recorded
  echo "$(ts7) starting bot.py (ROOT=$DATA)" >> "$DATA/supervisor.log"
  date +%s > "$DATA/heartbeat.txt.grace"   # grace window for startup
  R1FAST_ROOT="$DATA" nohup python3 -u "$DIR/bot.py" >> "$DATA/stdout.log" 2>&1 &
  echo $! > "$DATA/bot.pid"
}

last=$(date +%s)
while true; do
  t=$(date +%s)
  if [ $((t-last)) -gt 60 ]; then
    echo "$(ts7) supervisor itself was not scheduled for $((t-last))s (box paused/suspended?)" >> "$DATA/supervisor.log"
  fi
  last=$t
  if ! alive; then
    start_bot
  else
    hb=$(cut -d' ' -f1 "$DATA/heartbeat.txt" 2>/dev/null || echo 0); g=$(cat "$DATA/heartbeat.txt.grace" 2>/dev/null || echo 0)
    [ "$g" -gt "$hb" ] && hb=$g
    now=$(date +%s); age=$((now-hb))
    if [ "$age" -gt 180 ]; then
      p=$(botpid)
      echo "$(ts7) heartbeat stale ${age}s, SIGTERM pid $p" >> "$DATA/supervisor.log"
      _stop_recorded
      start_bot
    fi
  fi
  sleep 10
done
