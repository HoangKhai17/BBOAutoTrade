#!/usr/bin/env bash
# Run the backend (serves API + web-static) — used by systemd / pm2 / by hand.
set -e
cd "$(dirname "$0")"
VENV="${R1_VENV:-../.venv}"
exec "$VENV/bin/uvicorn" app.main:app --host "${R1_HOST:-127.0.0.1}" --port "${R1_PORT:-8800}" --proxy-headers --forwarded-allow-ips="${R1_FORWARDED_IPS:-127.0.0.1}"
