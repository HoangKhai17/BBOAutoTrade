#!/usr/bin/env python3
"""Vietnamese-ready daily summary of the R1 paper bot. Usage: python3 daily_report.py [--hours 24] [--offline]"""
import os, sys, json, time, argparse
from datetime import datetime, timezone, timedelta
CODE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("R1FAST_ROOT") or CODE   # state/equity/evals files (may be a separate data dir)
sys.path.insert(0, CODE)                        # imports (chain, rpcx, ...) come from the code dir
TZ7 = timezone(timedelta(hours=7))
ap = argparse.ArgumentParser()
ap.add_argument("--hours", type=float, default=24)
ap.add_argument("--offline", action="store_true", help="use last marks stored by the bot instead of live reserves")
a = ap.parse_args()


def f7(ts):
    return datetime.fromtimestamp(ts, TZ7).strftime("%d/%m %H:%M")


st = json.load(open(os.path.join(ROOT, "state.json")))
now = time.time()
since = now - a.hours * 3600
live = {}
bnb = None
if not a.offline:
    try:
        import chain as C
        pairs = sorted({x["pair"] for L in st["ledgers"].values() for x in L["open"]})
        res = C.reserves_many(pairs + [C.WBNB_USDT_PAIR])
        bnb = C.bnb_usd(res[C.WBNB_USDT_PAIR])
        live = res
    except Exception as e:
        print(f"(không lấy được giá live, dùng giá bot lưu gần nhất: {e})")


def mark(x):
    rr = live.get(x["pair"]) if live else None
    if rr and bnb:
        import chain as C
        rq_raw, rt_raw = (rr[0], rr[1]) if x["q_is0"] else (rr[1], rr[0])
        rq, rt = rq_raw / 1e18, rt_raw / 10 ** x["decimals"]
        qu = 1.0 if x["quote"] in C.STABLE_Q else bnb
        val = C.sell_quote(rq, rt, x["tokens"]) * (1 - 0.005) * qu
        mid = rq / rt * qu if rt else 0
    else:
        val, mid = x.get("last_val", x["size"]), x.get("last_mid", x["entry_mid"])
    return val, mid


hb = open(os.path.join(ROOT, "heartbeat.txt")).read().split()[0] if os.path.exists(os.path.join(ROOT, "heartbeat.txt")) else "0"
age = now - float(hb)
print(f"BÁO CÁO PAPER BOT R1 — {datetime.fromtimestamp(now, TZ7).strftime('%d/%m/%Y %H:%M')} (UTC+7), {a.hours:g}h gần nhất")
print(f"Bot: {'ĐANG CHẠY' if age < 300 else 'CÓ VẤN ĐỀ (heartbeat cũ ' + str(int(age)) + 's)'}; bắt đầu {datetime.fromtimestamp(st['created'], TZ7).strftime('%d/%m %H:%M')} UTC+7")
c = st.get("counters", {})
ev = [json.loads(l) for l in open(os.path.join(ROOT, "evals.jsonl"))] if os.path.exists(os.path.join(ROOT, "evals.jsonl")) else []
ev24 = [e for e in ev if e["t"] >= since]
from collections import Counter
print(f"Cặp đã kiểm tra mốc 24h (tổng): {c.get('evaluated_total',0) + len(ev)}; lọt bước sâu {len(ev)} "
      f"(trong {a.hours:g}h: {len(ev24)} — {dict(Counter(e['result'] for e in ev24))})")
for e in ev24:
    if e["result"] in ("ENTER", "honeypot_fail", "tax_nonzero", "liq_lt_200k"):
        print(f"  - {e.get('sym','?')} {e['base']}: {e['result']} | thanh khoản ${e.get('liq_at_first_post24',0):,} | thuế mua {e.get('btax')} bán {e.get('stax')}")
for key in sorted(st["ledgers"], key=float):
    L = st["ledgers"][key]
    print(f"\n=== Sổ ${key}/lệnh ===")
    op24 = [x for x in L["open"] + L["closed"] if x["t_entry"] >= since]
    cl24 = [x for x in L["closed"] if x["t_exit"] >= since]
    print(f"Mở trong {a.hours:g}h: {len(op24)} | Đóng trong {a.hours:g}h: {len(cl24)} | bỏ lỡ do hết tiền: {L.get('skipped_no_cash',0)}")
    for x in cl24:
        print(f"  ĐÓNG {x['sym']} ({x['base']}) mua {f7(x['t_entry'])} bán {f7(x['t_exit'])} | lý do {x['reason']} | "
              f"đỉnh x{x.get('max_mult',1):.2f} | lời/lỗ ${x['pnl']:+.2f} ({x['ret']*100:+.1f}%)")
    unreal = 0.0
    mtm = 0.0
    for x in L["open"]:
        val, mid = mark(x)
        u = val - x["size"] - x["gas_buy"] - 0.05
        unreal += u
        mtm += val
        print(f"  ĐANG GIỮ {x['sym']} ({x['base']}) mua {f7(x['t_entry'])} | giá hiện tại x{mid/x['entry_mid']:.2f} so với lúc mua, "
              f"đỉnh x{x['peak']/x['entry_mid']:.2f} | tạm tính ${u:+.2f} ({u/x['size']*100:+.1f}%, đã trừ phí bán)")
    eq = L["trade_cash"] + L["fee_cash"] + mtm
    cl = L["closed"]
    wins = sum(1 for x in cl if x["pnl"] > 0)
    tot = sum(x["pnl"] for x in cl)
    print(f"Tiền mặt ${L['trade_cash']:.2f} + quỹ phí ${L['fee_cash']:.2f} + {len(L['open'])} lệnh mở (giá trị ${mtm:.2f}) = "
          f"TỔNG ${eq:.2f} (vốn đầu $150, {(eq/150-1)*100:+.1f}%)")
    if cl:
        rets = sorted(x["ret"] for x in cl)
        print(f"Tích lũy: {len(cl)} lệnh đã đóng, thắng {wins} ({wins/len(cl)*100:.0f}%), lời/lỗ đã chốt ${tot:+.2f}, "
              f"TB {sum(rets)/len(rets)*100:+.1f}%/lệnh, trung vị {rets[len(rets)//2]*100:+.1f}%, tốt nhất {rets[-1]*100:+.0f}%, tệ nhất {rets[0]*100:+.0f}%; "
              f"lý do: {dict(Counter(x['reason'] for x in cl))}")
    else:
        print("Tích lũy: chưa có lệnh đóng.")
