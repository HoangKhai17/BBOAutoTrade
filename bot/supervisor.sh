#!/bin/bash
# Keeps this copy's bot.py alive: restarts on exit; if heartbeat is stale > 180s, SIGTERM, 5s grace, SIGKILL, restart.
# Kills only the PID recorded in bot.pid after confirming the exact cmdline. Never pkill by name.
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
echo $$ > supervisor.pid
ts7() { date -u -d "+7 hours" "+%F %T UTC+7"; }
botpid() { cat bot.pid 2>/dev/null; }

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
      echo "$(ts7) still alive, SIGKILL $p" >> supervisor.log
      kill -9 "$p" 2>/dev/null || true
    fi
  fi
}

start_bot() {
  _stop_recorded
  echo "$(ts7) starting bot.py" >> supervisor.log
  date +%s > heartbeat.txt.grace   # grace window for startup
  nohup python3 -u "$DIR/bot.py" >> stdout.log 2>&1 &
  echo $! > bot.pid
}

last=$(date +%s)
while true; do
  t=$(date +%s)
  if [ $((t-last)) -gt 60 ]; then
    echo "$(ts7) supervisor itself was not scheduled for $((t-last))s (box paused/suspended?)" >> supervisor.log
  fi
  last=$t
  if ! alive; then
    start_bot
  else
    hb=$(cut -d' ' -f1 heartbeat.txt 2>/dev/null || echo 0); g=$(cat heartbeat.txt.grace 2>/dev/null || echo 0)
    [ "$g" -gt "$hb" ] && hb=$g
    now=$(date +%s); age=$((now-hb))
    if [ "$age" -gt 180 ]; then
      p=$(botpid)
      echo "$(ts7) heartbeat stale ${age}s, SIGTERM pid $p" >> supervisor.log
      _stop_recorded
      start_bot
    fi
  fi
  sleep 10
done
