# Triển khai R1 Trader lên VPS Ubuntu

R1 Trader gồm 3 phần trong cùng một thư mục:

| Thư mục | Nội dung |
|---|---|
| `bot/` | Bot paper R1-fast-mempool (Python thuần, không cần thư viện ngoài). Đọc thêm `bot/config.json` nếu có. |
| `backend/` | FastAPI: đăng nhập, API đọc dữ liệu bot, cấu hình, điều khiển, WebSocket realtime. Phục vụ luôn giao diện web. |
| `frontend/` | Mã nguồn React + Vite + Tailwind. Bản build sẵn nằm ở `frontend/web-static/` nên **VPS không cần Node**. |

Chỉ có **một tiến trình, một cổng** (mặc định `127.0.0.1:8800`). Nginx đứng trước để có HTTPS.
Backend bật/tắt bot qua `bot/start.sh` và `bot/stop.sh`. Bot chạy dưới `supervisor.sh` (tự khởi động lại khi bot chết).

> Chỉ hỗ trợ **paper**. API từ chối mọi yêu cầu chuyển sang live.

---

## 1. Yêu cầu

- Ubuntu 22.04 hoặc 24.04, Python ≥ 3.10 (có sẵn trên Ubuntu 22.04+).
- RAM ≥ 1 GB. Bot giữ vài nghìn cặp đang chờ trong bộ nhớ.
- Tên miền trỏ về IP VPS, nếu muốn dùng HTTPS.
- Node.js **không bắt buộc**. Chỉ cần khi bạn sửa giao diện và build lại.

## 2. Cài nhanh (khuyên dùng)

```bash
# chép project lên VPS, ví dụ /opt/r1-trader
sudo mkdir -p /opt && cd /opt
sudo unzip ~/r1-trader.zip         # tạo /opt/r1-trader
sudo chown -R $USER /opt/r1-trader
cd /opt/r1-trader

# cài: venv + pip + .env (hỏi mật khẩu admin) + systemd
sudo bash deploy/install.sh

# hoặc cài kèm nginx + HTTPS (DNS của tên miền phải trỏ về VPS trước)
sudo R1_DOMAIN=trader.tenmien.com bash deploy/install.sh
```

Script `install.sh` làm các việc sau:

1. Cài `python3-venv` và tạo `.venv/`, rồi `pip install -r backend/requirements.txt` (fastapi, uvicorn).
2. Tạo `.env` ở thư mục gốc. Script hỏi mật khẩu, lưu **hash** pbkdf2 (không lưu mật khẩu gốc), sinh `R1_SECRET_KEY` ngẫu nhiên, rồi `chmod 600`.
3. Cài `/etc/systemd/system/r1-trader.service` và `systemctl enable --now`.
4. Nếu có `R1_DOMAIN`: cài nginx và certbot, tạo site, xin chứng chỉ, bật redirect sang HTTPS.

Kiểm tra:

```bash
curl -s http://127.0.0.1:8800/api/health      # {"ok":true}
systemctl status r1-trader
journalctl -u r1-trader -f                    # log backend
tail -f bot/bot.log                           # log bot
```

Sau đó mở `https://trader.tenmien.com`, hoặc dùng SSH tunnel nếu chưa có tên miền (mục 6), rồi đăng nhập bằng `admin` và mật khẩu vừa đặt.
Với `R1_BOT_AUTOSTART=true`, bot tự chạy khi backend khởi động. Nếu không, bấm **Khởi động** ở trang **Điều khiển**.

## 3. Cài thủ công (từng bước)

```bash
cd /opt/r1-trader
sudo apt update && sudo apt install -y python3 python3-venv python3-pip
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt

# tạo hash mật khẩu
cd backend && ../.venv/bin/python -m app.auth 'mat-khau-cua-ban' && cd ..
cp deploy/.env.example .env && nano .env      # dán hash vào R1_ADMIN_PASSWORD_HASH, đổi R1_SECRET_KEY
chmod 600 .env

# chạy thử ở foreground
backend/run.sh                               # Ctrl+C để dừng
```

### systemd

```bash
sed -e "s#__DIR__#/opt/r1-trader#g" -e "s#__USER__#$USER#g" deploy/r1-trader.service | sudo tee /etc/systemd/system/r1-trader.service
sudo systemctl daemon-reload && sudo systemctl enable --now r1-trader
```

Unit dùng `KillMode=process`: **restart hoặc stop backend không làm dừng bot**. Bot là tiến trình riêng, có supervisor riêng.
Muốn dừng bot thì bấm **Dừng** trên web, hoặc chạy `bash bot/stop.sh`.

### pm2 (thay cho systemd)

```bash
sudo npm i -g pm2
pm2 start deploy/ecosystem.config.cjs && pm2 save && pm2 startup
```

> Đừng chạy song song `bot/ecosystem.config.cjs` (pm2 cũ của bot) với backend. Hãy để backend quản lý bot.

## 4. Nginx + HTTPS (nếu không dùng `R1_DOMAIN` trong install.sh)

```bash
sudo apt install -y nginx certbot python3-certbot-nginx
sudo cp deploy/nginx-r1-trader.conf /etc/nginx/sites-available/r1-trader
sudo sed -i 's/trader.example.com/trader.tenmien.com/' /etc/nginx/sites-available/r1-trader
sudo ln -s /etc/nginx/sites-available/r1-trader /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d trader.tenmien.com --redirect
```

Sau khi HTTPS chạy, đặt `R1_COOKIE_SECURE=true` trong `.env` rồi `sudo systemctl restart r1-trader`.
Nếu `R1_COOKIE_SECURE=true` mà bạn vào bằng `http://`, trình duyệt sẽ không lưu cookie và bạn không đăng nhập được.
File nginx mẫu đã có sẵn phần nâng cấp WebSocket cho `/ws/` (dữ liệu realtime và log trực tiếp).

## 5. Tường lửa

```bash
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'      # 80 + 443
sudo ufw enable
```

Backend chỉ nghe `127.0.0.1:8800`. **Không mở cổng 8800 ra Internet.**

## 6. Chưa có tên miền? Dùng SSH tunnel

```bash
# trên máy của bạn
ssh -L 8800:127.0.0.1:8800 user@IP_VPS
# rồi mở http://localhost:8800  (giữ R1_COOKIE_SECURE=false)
```

## 7. Cấu hình bot

- Trang **Cấu hình** ghi `bot/config.json` dạng `{"overrides": {...}}`. Chỉ lưu các key khác mặc định trong `bot.py`.
- Mỗi lần lưu đều sao lưu bản cũ vào `bot/config_backups/` (giữ 30 bản).
- Bot **chỉ đọc config khi khởi động**. Sau khi lưu, bấm **Lưu & khởi động lại** hoặc **Khởi động lại**.
- Dòng `config.json overrides applied=...` trong `bot.log` cho biết bot đã nhận cấu hình.
- `bank`, `sizes`, `cap`, `fee_reserve` chỉ có tác dụng khi tạo sổ **mới** (chưa có `bot/state.json`).
- API key trong URL endpoint được che (`••••abcd`). Nếu giữ nguyên dòng bị che, key cũ được giữ.
- Muốn quay về mặc định: xoá `bot/config.json` rồi khởi động lại bot.

## 8. Dừng khẩn cấp

Nút **Dừng khẩn cấp** dừng bot và supervisor, tạo `bot/.emergency.json` và **khoá** bot.
Khi bị khoá, bot không tự chạy lại, kể cả khi backend hoặc VPS khởi động lại.
Muốn chạy lại, vào trang Điều khiển và chọn **Gỡ khoá & khởi động**.
Khi bạn bấm **Dừng** thường, backend tạo `bot/.stopped`, và autostart sẽ tôn trọng file này.

## 9. Cập nhật phiên bản mới

```bash
cd /opt/r1-trader
# giữ: .env, bot/state.json, bot/pending.json, bot/*.jsonl, bot/config.json, backend/data/
unzip -o ~/r1-trader-new.zip -d /tmp/r1new
cp -r /tmp/r1new/r1-trader/{backend,frontend,deploy} .
cp /tmp/r1new/r1-trader/bot/*.py /tmp/r1new/r1-trader/bot/*.sh bot/
.venv/bin/pip install -r backend/requirements.txt
sudo systemctl restart r1-trader          # backend; bot vẫn chạy
# nếu bot.py thay đổi: bấm "Khởi động lại" trên trang Điều khiển
```

Nếu bạn sửa giao diện: `cd frontend && npm ci && npm run build`. Bản build ra `frontend/web-static/`.
Khi phát triển giao diện: chạy backend ở :8800, sau đó `npm run dev` (Vite proxy `/api` và `/ws` sang :8800).

## 10. Đổi mật khẩu

```bash
cd /opt/r1-trader/backend && ../.venv/bin/python -m app.auth 'mat-khau-moi'
nano ../.env            # thay R1_ADMIN_PASSWORD_HASH
sudo systemctl restart r1-trader
```

Đổi `R1_SECRET_KEY` sẽ đăng xuất mọi phiên đang mở.
Đăng nhập sai 8 lần trong 5 phút từ cùng một IP sẽ bị chặn tạm thời.

## 11. Các file quan trọng

| File | Ý nghĩa |
|---|---|
| `.env` | Tài khoản admin (hash), secret, tuỳ chọn. Không chia sẻ file này. |
| `bot/state.json` | Sổ lệnh paper (vị thế mở và đã đóng). Xoá file này là bắt đầu sổ mới. |
| `bot/pending.json` | Các cặp đang chờ mốc 24h. |
| `bot/equity.jsonl`, `bot/evals.jsonl` | Lịch sử equity và các lần đánh giá. |
| `bot/bot.log` | Log bot (xoay vòng 20 MB × 5). |
| `backend/data/audit.jsonl` | Nhật ký thao tác: đăng nhập, start/stop, lưu cấu hình. |

## 12. Chạy test của bot (offline)

```bash
cd bot
python3 tests/test_exits.py
for t in test_consumer test_decoder test_mempool test_ws_pairs; do python3 -m unittest tests.$t; done
```

(Không dùng `unittest discover -p "test_*.py"` vì lệnh này import luôn `test_exits.py`, vốn là script chạy riêng, và sẽ chạy rất lâu.)
