"""Live probe (read-only, temp state dir): real WS feed + real exit/entry workers on an active Pancake V2 pool.
1) entry: arm the pool as if its 24h birthday just passed -> first Swap seen over WS triggers the R1 evaluation.
2) exit: put a paper position on the pool with an artificial peak so the 15% trail fires on the next Sync.
3) reconnect: drop the WS socket and check reconnect + re-subscribe + catch-up.
Usage: python3 tests/live_probe.py <pair>"""
import os, sys, time, json, tempfile, threading
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["R1FAST_ROOT"] = tempfile.mkdtemp(prefix="r1fast-probe-")
sys.path.insert(0, os.path.join(HERE, ".."))
import bot as B, rpcx, chain as C

PAIR = (sys.argv[1] if len(sys.argv) > 1 else "0x43e610ef88a1cbc597c75ff138d7425b81421212").lower()
t0 = "0x" + rpcx.eth_call(PAIR, "0x0dfe1681")[-40:]
t1 = "0x" + rpcx.eth_call(PAIR, "0xd21220a7")[-40:]
q0 = t0 in C.QUOTES
base, quote = (t1, t0) if q0 else (t0, t1)
b = B.Bot()
b.refresh_bnb()
b.feed = B.Feed(B.CFG["ws_eps"], b._ws_head, b._ws_log, b._ws_event)
b.feed.start()
threading.Thread(target=b.exit_worker, daemon=True).start()
threading.Thread(target=b.entry_worker, daemon=True).start()
while not b.ws_ok():
    time.sleep(0.2)
print("WS ok", b.feed.endpoint)

# ---- 1) entry probe
head = rpcx.block_number()
with b.lk_pend:
    b.pending[PAIR] = dict(base=base, quote=quote, q_is0=q0, cb=head - 3000, cts=time.time() - 86400 - 1, st="wait", armed=True)
    b.deep_scan(PAIR, head)          # pre-warm, as arm() does
b._refresh_sets()
t_end = time.time() + 90
while time.time() < t_end and PAIR in b.pending and not b.st["latency"].get("entry"):
    time.sleep(0.2)
evs = [json.loads(l) for l in open(B.EVALS)] if os.path.exists(B.EVALS) else []
print("ENTRY result:", [(e["result"], e.get("path"), e.get("first_post24_blk"), e.get("lag_s"), e.get("liq_at_first_post24")) for e in evs])
print("ENTRY latency:", b.st["latency"].get("entry"))

# ---- 2) exit probe
with b.lk_led:
    L = b.st["ledgers"]["10"]
    if not L["open"]:
        res = C.reserves_many([PAIR])[PAIR]
        meta = C.token_meta([base])[base]
        rq, rt = (res[0], res[1]) if q0 else (res[1], res[0])
        rq, rt = rq / 1e18, rt / 10 ** meta["decimals"]
        qu = b.qusd(quote)
        mid = rq / rt * qu
        tokens = C.buy_tokens(rq, rt, 10 / qu) * 0.995
        L["open"].append(dict(pair=PAIR, base=base, quote=quote, sym=meta["sym"], decimals=meta["decimals"], q_is0=q0,
                              size=10.0, tokens=tokens, t_entry=time.time(), entry_blk=b.feed.head, entry_mid=mid,
                              peak=mid, last_mid=mid, last_val=10.0, last_t=time.time(), liq_entry=2 * rq * qu,
                              gas_buy=0.1, t_signal=time.time(), last_blk=b.feed.head))
    for L2 in b.st["ledgers"].values():
        for x in L2["open"]:
            x["peak"] = x["entry_mid"] * 10   # artificial: next Sync is >15% below peak -> trail exit
    print("probe positions:", [(k, len(L2["open"])) for k, L2 in b.st["ledgers"].items()])
b._refresh_sets()
t_end = time.time() + 90
while time.time() < t_end and any(L2["open"] for L2 in b.st["ledgers"].values()):
    time.sleep(0.2)
print("EXIT latency:", json.dumps(b.st["latency"].get("exit"), indent=0))

# ---- 3) reconnect probe
ep0, n0 = b.feed.epoch, b.feed.reconnects
t_drop = time.time()
b.feed._ws.sock.close()
while time.time() - t_drop < 30 and not (b.feed.reconnects > n0 and b.ws_ok()):
    time.sleep(0.1)
print(f"RECONNECT: epoch {ep0}->{b.feed.epoch} reconnects {n0}->{b.feed.reconnects} healthy={b.ws_ok()} "
      f"after {time.time()-t_drop:.2f}s endpoint={b.feed.endpoint} errors={list(b.feed.errors)[-2:]}")
lat, ws = b.latency_block()
print("WS stats:", json.dumps({k: v for k, v in lat.items() if k.endswith("_s")}))
print("ws:", json.dumps(ws))
print("state dir:", os.environ["R1FAST_ROOT"])
