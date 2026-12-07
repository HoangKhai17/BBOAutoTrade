# R1 Trader

Web quản lý cho bot paper **R1-fast-mempool** trên BSC: dashboard, cấu hình, điều khiển, log trực tiếp.

- `bot/`: bot (Python stdlib), đọc thêm `config.json`.
- `backend/`: FastAPI (`backend/run.sh`, cổng 8800), phục vụ cả API lẫn giao diện.
- `frontend/`: React + Vite + Tailwind; bản build sẵn ở `frontend/web-static/`.
- `deploy/`: `install.sh`, systemd unit, nginx mẫu, pm2, `.env.example`, **README_DEPLOY.md** (hướng dẫn đầy đủ).
- `screens-real/`: ảnh chụp giao diện với dữ liệu thật.

Cài nhanh trên Ubuntu: `sudo bash deploy/install.sh`, rồi đọc `deploy/README_DEPLOY.md`.

## Chạy local trên Windows

Cần Python 3.10+ và một file `.env` ở thư mục gốc (xem `deploy/.env.example`). Mở PowerShell tại thư mục dự án rồi chạy:

```powershell
./run-local.ps1
```

Mở trình duyệt `http://127.0.0.1:8800`, đăng nhập bằng `admin` + mật khẩu trong `.env`. Backend phục vụ luôn giao diện và tự khởi động bot cùng lúc (`R1_BOT_AUTOSTART=true`).

- Tuỳ chọn tách dữ liệu khỏi code: đặt `R1_BOT_DATA_DIR=<đường/dẫn>/data` trong `.env` để state/config/log nằm riêng (git pull/clone không đụng tới).

## Cập nhật trên server

Kéo code mới và khởi động lại backend:

```bash
cd ~/BBOAutoTrade && git pull && sudo systemctl restart r1-trader
```

Lần đầu nếu `git pull` báo vướng quyền thực thi các file `.sh`, chạy một lần: `git config core.fileMode false`. Restart `r1-trader` chỉ khởi động lại backend; muốn bot chạy code mới thì bấm **Khởi động lại** ở trang Điều khiển (hoặc `bash bot/stop.sh && bash bot/start.sh`).

## Chế độ Live (GĐ2 — executor dry-run)

Bot chạy song song paper + live. Khi rule R1 kích hoạt (cùng bộ lọc với paper), executor live **tính ra giao dịch thật** (approve + swap PancakeSwap V2: số lượng, `amountOutMin`, gas, deadline) rồi **ghi log** mà **chưa gửi** khi còn `live_dry_run`.

Bật thử (an toàn, không tốn tiền):

1. Cài web3 cho backend: `pip install 'web3>=6,<8'` (local đã có; server: `.venv/bin/pip install 'web3>=6,<8'`).
2. Dùng **ví hot riêng** (không phải ví chính), nạp một ít. Thêm vào `.env`: `R1_LIVE_PRIVATE_KEY=0x...` rồi `chmod 600 .env`.
3. Trong tab **Cấu hình**: bật **live_enabled = true**, giữ **live_dry_run = true**. Lưu và **Khởi động lại** bot.
4. Xem log bot: mỗi lần R1 vào/ra lệnh sẽ in `[LIVE][DRY-RUN] WOULD BUY/SELL …`. Sổ live hiện ở trang **Điều khiển** (thẻ *Sổ Live*).

An toàn: khoá cứng khi file `.live_off` tồn tại trong thư mục data, tự khoá khi chạm `live_daily_loss_usd` / `live_max_consec_losses`. Private key **chỉ** ở `.env`, không bao giờ ghi log / gửi đi. Gửi tx thật là GĐ3 (tắt `live_dry_run`).
