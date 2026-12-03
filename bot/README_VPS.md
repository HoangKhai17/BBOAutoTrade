# Bot paper R1-fast-mempool — chạy trên VPS

Đây là bản **R1-fast có đọc mempool**. Vẫn là bot **giả lập (paper)**: không ví, không private key, không `.env`, không gửi giao dịch. Bot chỉ đọc RPC/WebSocket công cộng của BSC rồi ghi sổ $150 giả (sổ $10 và sổ $15).

Luật R1 giữ **y hệt** `r1-paper` và `r1-fast`: thanh khoản ≥ $200k, thuế mua/bán = 0, qua kiểm tra honeypot, cắt lỗ −10%, chốt theo đỉnh 15%, giữ tối đa 3 ngày, cùng phí và trượt giá. Chỗ khác duy nhất là **block dùng để tính giá khớp**:

- **Bán:** bot nghe giao dịch pending (chưa vào block) qua một WebSocket riêng của PublicNode. Gặp lệnh swap PancakeSwap V2 trên pool đang giữ, bot tính thử giá sau swap. Nếu giá đó chạm cắt lỗ hoặc chốt theo đỉnh thì bot ghi nhận "dự đoán". Khi giao dịch đó thật sự vào block N và luật R1 cũng kích hoạt trên giá thật, bot khớp theo giá của block **N+1** thay vì N+2, với điều kiện đã thấy pending **trước** khi block N tới. Giá khớp vẫn đọc từ pool thật ở block đó, không dùng giá tính thử.
- **Mua:** kèo đã qua mốc 24h mà có swap pending, bot chạy trước các bước kiểm tra (thuế, thanh khoản, honeypot). Quyết định mua vẫn theo swap đầu tiên sau 24h đã vào block, như R1. Nếu đó đúng là giao dịch đã thấy pending trước block N và kiểm tra trước đã đạt, giá khớp lấy ở block `max(N, block lúc kiểm tra xong) + 1` thay vì `block hiện tại + 2`. Pending mà không vào block thì bot không làm gì.
- Các trường hợp khác chạy y như R1-fast: WebSocket Sync/Swap, rớt WS thì hỏi giá qua HTTP 0,5 giây một lần, phát lại log giá bị lỡ.

Chọn **một** cách giữ bot sống: `./start.sh` hoặc pm2, đừng chạy cả hai. Bản này chạy song song được với `r1-paper` và `r1-fast` vì nằm ở thư mục riêng, có tên pm2 riêng là `r1-fast-mempool`, và có file PID riêng.

## Yêu cầu

- Linux, Python **3.8+** (nên dùng 3.10 trở lên). Kiểm bằng `python3 --version`.
- Không cần `pip install`. Chỉ dùng thư viện chuẩn của Python; WebSocket client và keccak nằm sẵn trong code.
- VPS phải ra Internet được qua cổng 443 tới `bsc-rpc.publicnode.com`, `bsc.publicnode.com`, `bsc-mainnet.nodereal.io`.
- Luồng pending của PublicNode khoảng 150 giao dịch/giây, nên bot tốn thêm chút CPU và băng thông so với R1-fast.

## Đưa lên VPS

```bash
unzip -o r1-fast-mempool-vps-20261202.zip
cd r1-fast-mempool
python3 tests/test_exits.py                                   # phải in "RESULT: PASS"
python3 -m unittest discover -s tests -p "test_[dcm]*.py"     # phải in "OK"
```

Sổ cái bắt đầu lại từ $150. Lần đầu chạy, bot quét lại khoảng 25 giờ cặp mới, mất vài phút.

## Chạy / dừng

```bash
chmod +x start.sh stop.sh supervisor.sh keepalive.sh
./start.sh        # bật supervisor; bot chết hoặc treo >180s là tự khởi động lại
./keepalive.sh    # giống start.sh, gọi bao nhiêu lần cũng được (để trong cron cũng được)
./stop.sh         # chỉ tắt đúng bot trong thư mục này
```

Script chỉ kill đúng PID ghi trong `bot.pid` / `supervisor.pid` sau khi đối chiếu câu lệnh `python3 -u <thư-mục-này>/bot.py`. Không dùng `pkill`, nên không đụng pm2 hay bot khác.

Dùng pm2 thay cho `start.sh`:

```bash
pm2 start ecosystem.config.cjs   # tên tiến trình: r1-fast-mempool
pm2 save
pm2 logs r1-fast-mempool
pm2 stop r1-fast-mempool
```

## Xem kết quả

```bash
python3 daily_report.py            # báo cáo 24h
tail -f stdout.log                 # log chạy
grep MEMPOOL bot.log | tail        # dự đoán bán / kiểm tra trước khi mua từ mempool
grep LATENCY bot.log | tail        # độ trễ và block khớp của từng lệnh
```

Trong `dashboard.json` (khoảng 60 giây ghi một lần):

- `variant: "R1-fast-mempool"`
- `ledgers."10"` / `ledgers."15"`: vốn, lời lỗ, lệnh mở, lệnh đóng. Mỗi lệnh có `entry_path` / `exit_src` (`mempool`, `ws`, `ws-head`, `poll`, `catchup`, `timer`), `entry_fill_off` / `exit_fill_off` (khớp ở block thứ mấy sau tín hiệu), và `*_mp_lead_s` (thấy pending sớm hơn block bao nhiêu giây).
- `mempool`: đang nối endpoint nào, số giao dịch pending/giây, số swap giải mã được, số lần trúng pool đang giữ / pool sắp tới 24h, số dự đoán bán, số dự đoán được xác nhận, số dự đoán sai, số lần nối lại.
- `latency`, `ws`, `missed`, `stalls`: như R1-fast.

## Tuỳ chọn: tracker SSE của mày

Mặc định **tắt**. Muốn bật thì sửa trong `bot.py`: `mp_tracker_sse=True` và `mp_tracker_sse_url="<url /api/mempool/stream>"`. Bot chỉ dùng giao dịch nào có đủ `from`, `input`, `gas`, `nonce`. Bản tracker hiện tại chưa có các trường đó nên bật lên cũng chỉ đếm, không dùng được.

## Lưu ý

- Đây vẫn là giả lập. Giả định chính: bot thật thấy pending trước block N thì lệnh của nó vào được block N+1. Nếu bot thật bán ngay theo dự đoán, nó sẽ bán cả những lần dự đoán sai; bản paper không bán những lần đó mà chỉ đếm trong `mempool.exit.false_mined`.
- Chỉ giải mã được swap gửi qua router PancakeSwap V2 và SmartRouter (chặng V2). Swap qua aggregator hay bot riêng thì không thấy, lúc đó bot chạy như R1-fast.
- Kèo sập gọn trong một block thì nhanh cỡ nào cũng không thoát được.
