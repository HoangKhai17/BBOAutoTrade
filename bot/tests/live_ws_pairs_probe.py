"""Live probe (read-only, temp state dir): real Feed + PairCreated WS subscription, N seconds (default 75).
Prints each PairCreated received over WS and what the shared handler decided; compares with HTTP getLogs for the same blocks.
Usage: python3 tests/live_ws_pairs_probe.py [seconds]"""
import os, sys, time, tempfile, threading
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["R1FAST_ROOT"] = tempfile.mkdtemp(prefix="r1fast-wsprobe-")
sys.path.insert(0, os.path.join(HERE, ".."))
import bot as B, rpcx, chain as C

SECS = float(sys.argv[1]) if len(sys.argv) > 1 else 75
b = B.Bot()
b.feed = B.Feed(B.CFG["ws_eps"], b._ws_head, b._ws_log, b._ws_event, on_pair=b._ws_pair)
b.feed.start()
threading.Thread(target=b.pair_worker, daemon=True).start()
t0 = time.time()
b0 = None
while time.time() - t0 < SECS:
    time.sleep(1)
    if b0 is None and b.feed.head:
        b0 = b.feed.head
print(f"endpoint={b.feed.endpoint} connected={b.feed.connected} pairs_active={b.feed.pairs_active} heads={b.feed.n_heads} "
      f"pair_logs_ws={b.feed.n_pair_logs} removed={b.feed.n_pair_removed}")
print("counters:", {k: v for k, v in b.st["counters"].items() if k.startswith("pairs")})
print("pending (accepted via ws):", len(b.pending))
if b0:
    time.sleep(2)
    h1 = b.feed.head - 2
    logs = rpcx.get_logs(C.FACTORY, [C.PAIR_CREATED], b0, h1)
    ws_keys = set(b.feed.seen_pairs)
    http_keys = {(l["blockNumber"], l["logIndex"]) for l in logs}
    print(f"HTTP getLogs blocks {b0}-{h1}: {len(http_keys)} PairCreated; WS saw {len(ws_keys)}; "
          f"HTTP-only={len(http_keys - ws_keys)} (blocks>={b0}) WS-only={len(ws_keys - http_keys)}")
