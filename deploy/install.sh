#!/usr/bin/env bash
# One-shot install on Ubuntu 22.04/24.04. Run from the project folder:  sudo bash deploy/install.sh
# Options (env): R1_PASSWORD=...  R1_USER=admin  R1_DOMAIN=trader.example.com  R1_NO_SYSTEMD=1
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
RUN_USER="${SUDO_USER:-$(id -un)}"
echo "==> Project: $DIR  (service user: $RUN_USER)"
AS() { if [ "$(id -u)" = 0 ] && [ "$RUN_USER" != root ]; then sudo -u "$RUN_USER" "$@"; else "$@"; fi; }

if command -v apt-get >/dev/null && [ "$(id -u)" = 0 ]; then
  apt-get update -y
  apt-get install -y python3 python3-venv python3-pip ca-certificates
fi
PYV=$(python3 -c 'import sys;print("%d%02d"%sys.version_info[:2])')
[ "$PYV" -ge 310 ] || { echo "Cần Python >= 3.10 (đang có $(python3 -V))"; exit 1; }

echo "==> venv + pip"
[ -d "$DIR/.venv" ] || AS python3 -m venv "$DIR/.venv"
AS "$DIR/.venv/bin/pip" install -q --upgrade pip
AS "$DIR/.venv/bin/pip" install -q -r "$DIR/backend/requirements.txt"

ENVF="$DIR/.env"
if [ ! -f "$ENVF" ]; then
  echo "==> Tạo .env"
  USER_NAME="${R1_USER:-admin}"
  PW="${R1_PASSWORD:-}"
  if [ -z "$PW" ]; then
    read -r -s -p "Mật khẩu admin cho web UI: " PW; echo
    read -r -s -p "Nhập lại: " PW2; echo
    [ "$PW" = "$PW2" ] || { echo "Mật khẩu không khớp"; exit 1; }
  fi
  [ ${#PW} -ge 8 ] || { echo "Mật khẩu tối thiểu 8 ký tự"; exit 1; }
  HASH=$(cd "$DIR/backend" && R1_PW="$PW" "$DIR/.venv/bin/python" -c 'import os;from app.auth import hash_password;print(hash_password(os.environ["R1_PW"]))')
  SECRET=$(python3 -c 'import secrets;print(secrets.token_urlsafe(48))')
  SECURE=false; [ -n "${R1_DOMAIN:-}" ] && SECURE=true
  umask 077
  cat > "$ENVF" <<EOF
R1_ADMIN_USER=$USER_NAME
R1_ADMIN_PASSWORD_HASH=$HASH
R1_SECRET_KEY=$SECRET
R1_SESSION_HOURS=12
R1_COOKIE_SECURE=$SECURE
R1_BOT_AUTOSTART=true
EOF
  chmod 600 "$ENVF"; [ "$(id -u)" = 0 ] && chown "$RUN_USER" "$ENVF" || true
else
  echo "==> Giữ nguyên .env hiện có"
fi

chmod +x "$DIR/backend/run.sh" "$DIR"/bot/*.sh
[ "$(id -u)" = 0 ] && chown -R "$RUN_USER" "$DIR" || true

if [ -z "${R1_NO_SYSTEMD:-}" ] && [ "$(id -u)" = 0 ] && command -v systemctl >/dev/null; then
  echo "==> systemd: r1-trader.service"
  sed -e "s#__DIR__#$DIR#g" -e "s#__USER__#$RUN_USER#g" "$DIR/deploy/r1-trader.service" > /etc/systemd/system/r1-trader.service
  systemctl daemon-reload
  systemctl enable --now r1-trader.service
  sleep 3
  systemctl --no-pager --lines=5 status r1-trader.service || true
fi

if [ -n "${R1_DOMAIN:-}" ] && [ "$(id -u)" = 0 ]; then
  echo "==> nginx + certbot cho $R1_DOMAIN"
  apt-get install -y nginx certbot python3-certbot-nginx
  sed "s/trader.example.com/$R1_DOMAIN/g" "$DIR/deploy/nginx-r1-trader.conf" > /etc/nginx/sites-available/r1-trader
  ln -sf /etc/nginx/sites-available/r1-trader /etc/nginx/sites-enabled/r1-trader
  nginx -t && systemctl reload nginx
  certbot --nginx -d "$R1_DOMAIN" --non-interactive --agree-tos --register-unsafely-without-email --redirect || echo "certbot lỗi: kiểm tra DNS rồi chạy lại: certbot --nginx -d $R1_DOMAIN"
fi

echo "==> Xong. Kiểm tra: curl -s http://127.0.0.1:8800/api/health"
