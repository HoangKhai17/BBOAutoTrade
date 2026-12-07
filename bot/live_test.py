#!/usr/bin/env python3
"""Kiểm chứng LIVE thủ công (chạy tay) — một vòng mua/bán cực nhỏ để xác nhận
ký + approve + swap + nhận receipt chạy đúng, TRƯỚC khi bật đường tự động.

Mua một ít USDT -> WBNB (cặp thanh khoản sâu nhất) rồi bán lại WBNB -> USDT.
Dùng ĐÚNG bộ mã hoá giao dịch của bot/live_exec.py nên test này chứng minh luôn
phần executor của bot gửi tx đúng.

Dùng (chạy từ thư mục gốc project):
    python bot/live_test.py                 # XEM TRƯỚC, không gửi gì
    python bot/live_test.py --send          # GỬI GIAO DỊCH THẬT (tốn tiền thật)
    python bot/live_test.py --send --size 3 # tiêu ~3 USDT (mặc định 2)

Private key đọc từ .env (R1_LIVE_PRIVATE_KEY). KHÔNG bao giờ in ra.
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import chain as C                                           # noqa: E402
from live_exec import CHAIN_ID, MAX_UINT, _allowance_data, _approve_data, _swap_data  # noqa: E402

DEFAULTS = dict(live_rpc="https://bsc-dataseed.binance.org", live_slippage=0.01,
                live_sell_slippage=0.02, live_max_gas_gwei=5.0, live_deadline_s=60,
                live_gas_limit=0, live_approve_mode="exact", live_tx_timeout_s=120)


def load_env(path):
    env = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    except FileNotFoundError:
        pass
    return env


def load_cfg(data_dir):
    cfg = dict(DEFAULTS)
    try:
        with open(os.path.join(data_dir, "config.json"), encoding="utf-8") as f:
            data = json.load(f)
        data = data.get("overrides", data)
        for k in DEFAULTS:
            if k in data:
                cfg[k] = data[k]
    except Exception:
        pass
    return cfg


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")   # tránh lỗi in tiếng Việt trên console Windows (cp1252)
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true", help="GỬI tx thật (mặc định chỉ xem trước)")
    ap.add_argument("--size", type=float, default=2.0, help="số USDT tiêu thử (mặc định 2)")
    ap.add_argument("--force", action="store_true", help="cho phép size > 50 USD")
    args = ap.parse_args()
    if args.size > 50 and not args.force:
        print("size > 50 USD — thêm --force nếu bạn thực sự muốn."); return 1

    env = load_env(os.path.join(ROOT, ".env"))
    key = (os.environ.get("R1_LIVE_PRIVATE_KEY") or env.get("R1_LIVE_PRIVATE_KEY") or "").strip()
    if not key:
        print("Thiếu R1_LIVE_PRIVATE_KEY trong .env (gốc project)."); return 1
    data_dir = os.environ.get("R1_BOT_DATA_DIR") or env.get("R1_BOT_DATA_DIR") or ROOT
    cfg = load_cfg(data_dir)

    try:
        from eth_account import Account
        from web3 import Web3
    except ImportError:
        print("Chưa cài web3: pip install web3"); return 1

    acct = Account.from_key(key)
    addr = acct.address
    USDT, WBNB, ROUTER = C.USDT, C.WBNB, C.ROUTER
    w3 = Web3(Web3.HTTPProvider(cfg["live_rpc"], request_kwargs={"timeout": 15}))

    def bal(token):
        raw = w3.eth.call({"to": w3.to_checksum_address(token), "data": C.SEL_BAL + C.addr_word(addr)})
        return int.from_bytes(bytes(raw), "big")

    def allowance(token):
        raw = w3.eth.call({"to": w3.to_checksum_address(token), "data": _allowance_data(addr, ROUTER)})
        return int.from_bytes(bytes(raw), "big")

    try:
        bnb = w3.eth.get_balance(addr)
        usdt = bal(USDT)
        gp = int(w3.eth.gas_price)
        block = w3.eth.block_number
    except Exception as e:
        print(f"Không kết nối được RPC ({cfg['live_rpc']}): {e!r}"); return 1

    print(f"Ví    : {addr}")
    print(f"BNB   : {bnb / 1e18:.6f}")
    print(f"USDT  : {usdt / 1e18:.4f}")
    print(f"Gas   : {gp / 1e9:.2f} gwei (cap {cfg['live_max_gas_gwei']})")
    print(f"RPC   : {cfg['live_rpc']}  · block {block}")

    amount_in = int(args.size * 1e18)
    if usdt < amount_in:
        print(f"\nKhông đủ USDT (cần {args.size}, có {usdt / 1e18:.4f}). Nạp USDT (BEP-20) vào ví trên."); return 1
    if gp > cfg["live_max_gas_gwei"] * 1e9:
        print("\nGas mạng vượt cap (live_max_gas_gwei). Dừng."); return 1
    if bnb < int(0.002 * 1e18):
        print("\nBNB quá thấp để trả gas (cần ~0.002 BNB trở lên). Nạp thêm BNB."); return 1

    try:
        out_buy = C.amounts_out(amount_in, [USDT, WBNB])[-1]
    except Exception as e:
        print(f"\nKhông đọc được báo giá router: {e!r}"); return 1
    min_buy = int(out_buy * (1 - cfg["live_slippage"]))
    print(f"\nBUY  {args.size} USDT -> WBNB  (kỳ vọng {out_buy / 1e18:.6f} WBNB, tối thiểu {min_buy / 1e18:.6f})")

    if not args.send:
        print("\n[XEM TRƯỚC] Chưa gửi gì. Thêm --send để thực sự giao dịch.")
        return 0

    print("\n*** GỬI GIAO DỊCH THẬT — tiền thật trên BSC mainnet ***")
    wbnb_before = bal(WBNB)                       # chỉ bán đúng phần WBNB vừa mua (bỏ qua WBNB có sẵn)
    nonce = w3.eth.get_transaction_count(addr, "pending")

    def send(label, to, data, gas_hint):
        nonlocal nonce
        tx = {"chainId": CHAIN_ID, "to": w3.to_checksum_address(to), "from": addr,
              "value": 0, "data": data, "nonce": nonce, "gasPrice": gp}
        try:
            tx["gas"] = int(w3.eth.estimate_gas(dict(tx)) * 1.3)
        except Exception:
            tx["gas"] = gas_hint
        signed = acct.sign_transaction(tx)
        raw = getattr(signed, "raw_transaction", None) or getattr(signed, "rawTransaction")
        h = w3.eth.send_raw_transaction(raw)
        nonce += 1
        txh = h.hex()
        if not txh.startswith("0x"):
            txh = "0x" + txh
        print(f"  SENT {label}: {txh}")
        print(f"       https://bscscan.com/tx/{txh}")
        rc = w3.eth.wait_for_transaction_receipt(h, timeout=cfg["live_tx_timeout_s"])
        ok = int(rc.get("status", 0)) == 1
        print(f"  {'OK' if ok else 'FAIL'} {label} · block {rc.get('blockNumber')}")
        return ok

    deadline = int(time.time()) + int(cfg["live_deadline_s"])
    approve_amt = MAX_UINT if cfg["live_approve_mode"] == "max" else amount_in
    if allowance(USDT) < amount_in:
        if not send("approve USDT", USDT, _approve_data(ROUTER, approve_amt), 80000):
            print("approve USDT thất bại, dừng."); return 1
    if not send("BUY USDT->WBNB", ROUTER, _swap_data(amount_in, min_buy, [USDT, WBNB], addr, deadline), 300000):
        print("Mua thất bại, dừng."); return 1

    wbnb = bal(WBNB) - wbnb_before                # chỉ phần vừa mua
    print(f"\nWBNB mua được: {wbnb / 1e18:.6f}")
    if wbnb <= 0:
        print("Không thấy WBNB vừa mua để bán lại (kiểm tra tx mua)."); return 1
    try:
        out_sell = C.amounts_out(wbnb, [WBNB, USDT])[-1]
    except Exception as e:
        print(f"Không đọc được báo giá bán: {e!r}"); return 1
    min_sell = int(out_sell * (1 - cfg["live_sell_slippage"]))
    print(f"SELL {wbnb / 1e18:.6f} WBNB -> USDT (kỳ vọng {out_sell / 1e18:.4f} USDT, tối thiểu {min_sell / 1e18:.4f})")

    deadline = int(time.time()) + int(cfg["live_deadline_s"])
    approve_amt2 = MAX_UINT if cfg["live_approve_mode"] == "max" else wbnb
    if allowance(WBNB) < wbnb:
        if not send("approve WBNB", WBNB, _approve_data(ROUTER, approve_amt2), 80000):
            print("approve WBNB thất bại, dừng (WBNB còn trong ví)."); return 1
    if not send("SELL WBNB->USDT", ROUTER, _swap_data(wbnb, min_sell, [WBNB, USDT], addr, deadline), 300000):
        print("Bán thất bại (WBNB còn trong ví)."); return 1

    print(f"\nUSDT sau test: {bal(USDT) / 1e18:.4f}  (trước {usdt / 1e18:.4f})")
    print("Hoàn tất round-trip. Mở các link BscScan ở trên để xác nhận.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
