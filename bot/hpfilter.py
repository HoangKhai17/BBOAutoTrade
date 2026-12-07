"""Bộ lọc honeypot theo HÀNH VI (behavioral) — tín hiệu đáng tin nhất.

Vì sao không dùng mô phỏng (eth_call/state-override) làm tiêu chí chính:
  Honeypot đời mới là loại "né mô phỏng" — chúng CỐ TÌNH cho qua mọi bài test
  eth_call (approve OK, bán OK trong sim) rồi CHẶN giao dịch thật. Đã kiểm chứng
  trực tiếp bằng tiền thật trên token 小水滴: sim nói "bán được", nhưng approve+bán
  thật đều revert. Nên "mô phỏng giỏi hơn" là cuộc đua ta thua.

Tiêu chí chính ở đây là SỰ THẬT ON-CHAIN mà contract KHÔNG giả được:
  "Đã có bao nhiêu VÍ KHÁC NHAU thực sự BÁN được token này?"
  - Honeypot: chỉ ~1 ví (owner) từng bán được, dù có hàng chục ví mua.
  - Token thật: nhiều ví khác nhau bán được.

Cách đo: quét sự kiện Swap trên pair (đã settle on-chain => là giao dịch THẬT
thành công), đếm số ví NHẬN quote ở các lệnh BÁN. Lệnh bán đi qua router và
unwrap ra BNB thì "to" là router — khi đó truy ngược tx.from để lấy ví thật.
"""
import chain as C
import rpcx

SWAP = C.SWAP if C.SWAP.startswith("0x") else "0x" + C.SWAP
ZERO = "0x" + "0" * 40
_R = C.ROUTER.lower()


def _addr(topic):
    h = topic.hex() if isinstance(topic, (bytes, bytearray)) else topic
    return "0x" + h[-40:].lower()


def _hex(data):
    h = data.hex() if isinstance(data, (bytes, bytearray)) else data
    return h[2:] if h.startswith("0x") else h


def _txhash(lg):
    h = lg.get("transactionHash")
    if isinstance(h, (bytes, bytearray)):
        h = "0x" + h.hex()
    return h


def scan(pair, base_is_token0, head, lookback=130000, chunk=20000,
         enough=2, cap_logs=5000, resolve_router=10, log=None):
    """Quét Swap trên pair (mới -> cũ), đếm ví mua / ví bán THẬT.

    Dừng sớm ngay khi đã thấy >= `enough` ví bán khác nhau (chắc chắn bán được)
    => token thật thoát rất nhanh; chỉ honeypot mới phải quét sâu.
    """
    pair_l = pair.lower()
    buyers, sellers = set(), set()
    buys = sells = scanned = 0
    router_txs = []
    b1 = head
    low = head - lookback
    while b1 >= low and scanned < cap_logs:
        b0 = max(low, b1 - chunk + 1)
        try:
            logs = rpcx.get_logs(pair, [SWAP], b0, b1, eps=[rpcx.NR, rpcx.PUB], tries=3)
        except Exception as e:
            if log:
                log.info(f"hp scan {b0}-{b1} fail: {str(e)[:60]}")
            b1 = b0 - 1
            continue
        for lg in reversed(logs):  # newest first
            scanned += 1
            d = _hex(lg["data"])
            a0in, a1in = int(d[0:64], 16), int(d[64:128], 16)
            tok_in = a0in if base_is_token0 else a1in   # token vào pair => BÁN
            to = _addr(lg["topics"][2])
            if tok_in > 0:
                sells += 1
                if to in (_R, pair_l, ZERO):
                    if to == _R and len(router_txs) < resolve_router:
                        router_txs.append(_txhash(lg))
                else:
                    sellers.add(to)
            else:
                buys += 1
                if to not in (_R, pair_l, ZERO):
                    buyers.add(to)
        if len(sellers) >= enough:
            break
        b1 = b0 - 1
    # Bán unwrap ra BNB => to=router. Truy tx.from để lấy ví bán thật.
    if len(sellers) < enough and router_txs:
        for txh in router_txs:
            if not txh:
                continue
            try:
                tx = rpcx.call("eth_getTransactionByHash", [txh])
            except Exception:
                continue
            frm = ((tx or {}).get("from") or "").lower()
            if frm and frm not in (_R, pair_l, ZERO):
                sellers.add(frm)
            if len(sellers) >= enough:
                break
    return dict(buys=buys, sells=sells, scanned=scanned,
                n_buyers=len(buyers), n_sellers=len(sellers),
                sellers=sorted(sellers)[:8])


def check(pair, base_is_token0, head=None, min_buys=8, log=None):
    """Kết luận hành vi.

    pass=True  : >=2 ví khác nhau đã bán được  -> bán được thật
    pass=False : nhiều người mua (>=min_buys) nhưng <=1 ví từng bán -> HONEYPOT
    pass=None  : chưa đủ dữ liệu (token quá mới/ít giao dịch) -> để bên gọi quyết
    """
    if head is None:
        head = rpcx.block_number()
    r = scan(pair, base_is_token0, head, log=log)
    r["min_buys"] = min_buys
    nb, ns = r["n_buyers"], r["n_sellers"]
    if ns >= 2:
        r["pass"] = True
        r["verdict"] = "sellable"
    elif nb >= min_buys and ns <= 1:
        r["pass"] = False
        r["verdict"] = "honeypot_no_real_sellers"
    else:
        r["pass"] = None
        r["verdict"] = "insufficient_data"
    return r


if __name__ == "__main__":
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    head = rpcx.block_number()
    cases = [
        ("小水滴 (honeypot)", "0x0b47d4e57a2d99b6002c6f3e062a9a1af24ecce6",
         "0x76a50343c3da7f87ca3ca499d9a7096bd433a968"),
        ("CAKE (thường)", "0x0ed7e52944161450477ee417de9cd3a859b14fd0",
         "0x0e09fabb73bd3ade0a17ecc321fd13a19e81ce82"),
    ]
    for name, pair, token in cases:
        base_is_token0 = token.lower() == min(token.lower(), C.WBNB.lower())
        r = check(pair, base_is_token0, head)
        mark = {True: "✅ BÁN ĐƯỢC", False: "❌ HONEYPOT", None: "⚠️ THIẾU DỮ LIỆU"}[r["pass"]]
        print(f"{name}: {mark} ({r['verdict']}) · mua {r['n_buyers']} ví · "
              f"bán {r['n_sellers']} ví · quét {r['scanned']} swap")
