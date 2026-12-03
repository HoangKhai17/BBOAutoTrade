# R1 Trader

Web quản lý cho bot paper **R1-fast-mempool** trên BSC: dashboard, cấu hình, điều khiển, log trực tiếp.

- `bot/`: bot (Python stdlib), đọc thêm `config.json`.
- `backend/`: FastAPI (`backend/run.sh`, cổng 8800), phục vụ cả API lẫn giao diện.
- `frontend/`: React + Vite + Tailwind; bản build sẵn ở `frontend/web-static/`.
- `deploy/`: `install.sh`, systemd unit, nginx mẫu, pm2, `.env.example`, **README_DEPLOY.md** (hướng dẫn đầy đủ).
- `screens-real/`: ảnh chụp giao diện với dữ liệu thật.

Cài nhanh trên Ubuntu: `sudo bash deploy/install.sh`, rồi đọc `deploy/README_DEPLOY.md`.
