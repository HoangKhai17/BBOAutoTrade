"""Offline tests for WS PairCreated discovery (no network; temp state dir).
  1) ingest_pair_log: same filters as the old scan() (one quote, base not major), dedup, late-skip, pending entry shape
  2) handle_ws_pair: removed logs ignored, block time from newHead / blockTimestamp, counters, ws+http dedup (handled once)
  3) Feed session with a scripted fake socket: subscribes PairCreated on the factory, parses notifications,
     ignores removed=true and duplicate (block, logIndex), reports pairs_active, resets on disconnect
  4) scan_interval(): 60 s while the pair subscription is healthy, 15 s otherwise
Usage: python3 -m unittest tests/test_ws_pairs.py -v"""
import os, sys, json, tempfile, time, unittest, threading
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("R1FAST_ROOT", tempfile.mkdtemp(prefix="r1fastws-test-"))
os.environ["R1FAST_QUIET"] = "1"
sys.path.insert(0, os.path.dirname(HERE))
import bot as B
import chain as C
from wsclient import WSClosed

PAIR1 = "0x" + "11" * 20
PAIR2 = "0x" + "22" * 20
PAIR3 = "0x" + "33" * 20
TOK_A = "0x" + "aa" * 20
TOK_B = "0x" + "bb" * 20


def topic(a):
    return "0x" + "0" * 24 + a[2:]


def mklog(t0, t1, pair, blk=1000, idx=0, ts=None, removed=False):
    l = dict(address=C.FACTORY, topics=[C.PAIR_CREATED, topic(t0), topic(t1)],
             data="0x" + "0" * 24 + pair[2:] + "0" * 63 + "1", blockNumber=hex(blk), logIndex=hex(idx),
             transactionHash="0x" + "ab" * 32, removed=removed)
    if ts:
        l["blockTimestamp"] = hex(ts)
    return l


def mkbot():
    b = B.Bot()
    b.pending = {}
    b.st["counters"] = {}
    return b


class TestIngest(unittest.TestCase):
    def setUp(self):
        self.b = mkbot()
        self.now = time.time()

    def test_filters(self):
        b = self.b
        ts = int(self.now)
        self.assertEqual(b.ingest_pair_log(mklog(TOK_A, TOK_B, PAIR1, ts=ts), self.now, "ws"), "skipped")      # no quote
        self.assertEqual(b.ingest_pair_log(mklog(C.WBNB, C.USDT, PAIR1, ts=ts), self.now, "ws"), "skipped")   # two quotes
        self.assertEqual(b.ingest_pair_log(mklog(C.CAKE, C.WBNB, PAIR1, ts=ts), self.now, "ws"), "skipped")   # major base
        self.assertEqual(b.pending, {})

    def test_new_entry_shape_and_dedup(self):
        b = self.b
        ts = int(self.now) - 5
        self.assertEqual(b.ingest_pair_log(mklog(TOK_A, C.WBNB, PAIR1, blk=1234, ts=ts), self.now, "ws"), "new")
        self.assertEqual(b.pending[PAIR1], dict(base=TOK_A, quote=C.WBNB, q_is0=False, cb=1234, cts=ts, st="wait"))
        self.assertTrue(b.dirty_pending)
        # quote as token0
        self.assertEqual(b.ingest_pair_log(mklog(C.USDT, TOK_B, PAIR2, ts=ts), self.now, "http"), "new")
        self.assertEqual(b.pending[PAIR2]["q_is0"], True)
        self.assertEqual(b.pending[PAIR2]["base"], TOK_B)
        # same pair again (other path) -> dup, entry untouched
        before = dict(b.pending[PAIR1])
        self.assertEqual(b.ingest_pair_log(mklog(TOK_A, C.WBNB, PAIR1, blk=1234, ts=ts + 1), self.now, "http"), "dup")
        self.assertEqual(b.pending[PAIR1], before)

    def test_late(self):
        b = self.b
        ts = int(self.now) - 86400 - B.CFG["late_skip"] - 10
        self.assertEqual(b.ingest_pair_log(mklog(TOK_A, C.WBNB, PAIR1, ts=ts), self.now, "http"), "missed")
        self.assertNotIn(PAIR1, b.pending)


class _FeedStub:
    def __init__(self, heads=None, pairs_active=True, healthy=True):
        self.heads = heads or {}
        self.pairs_active = pairs_active
        self.on_pair = lambda *a: None
        self._healthy = healthy

    def block_time(self, n):
        return self.heads.get(n)

    def healthy(self):
        return self._healthy


class TestHandler(unittest.TestCase):
    def setUp(self):
        self.b = mkbot()
        self.b.feed = _FeedStub()
        B.CFG["scan_ws_head_wait"] = 0.2

    def c(self, k):
        return self.b.st["counters"].get(k, 0)

    def test_removed_ignored(self):
        l = mklog(TOK_A, C.WBNB, PAIR1, ts=int(time.time()), removed=True)
        self.assertEqual(self.b.handle_ws_pair(l, time.time()), "removed")
        self.assertEqual(self.b.pending, {})

    def test_ws_then_http_once(self):
        b = self.b
        now = time.time()
        l = mklog(TOK_A, C.WBNB, PAIR1, blk=500, ts=int(now))
        self.assertEqual(b.handle_ws_pair(l, now), "new")
        self.assertEqual(b.handle_ws_pair(l, now), "dup")           # same log delivered again
        self.assertEqual((self.c("pairs_new_ws"), self.c("pairs_dup_ws"), self.c("pairs_seen_quote_ok")), (1, 1, 1))
        # HTTP scan later returns the same log: handled once, not counted as new
        orig_get_logs = B.rpcx.get_logs
        orig_bn = B.rpcx.block_number
        B.rpcx.get_logs = lambda *a, **k: [l, mklog(TOK_B, C.USDT, PAIR2, blk=501, ts=int(now))]
        B.rpcx.block_number = lambda: 600
        try:
            b.st["last_block"] = 499
            b.scan()
        finally:
            B.rpcx.get_logs, B.rpcx.block_number = orig_get_logs, orig_bn
        self.assertEqual(set(b.pending), {PAIR1, PAIR2})
        self.assertEqual(self.c("pairs_new_ws"), 1)
        self.assertEqual(self.c("pairs_new_http"), 1)
        self.assertEqual(self.c("pairs_seen_quote_ok"), 2)
        self.assertEqual(b.st["last_block"], 599)

    def test_block_time_from_head(self):
        b = self.b
        now = time.time()
        b.feed.heads[700] = now - 3.4          # float block time from milliTimestamp
        l = mklog(TOK_A, C.WBNB, PAIR1, blk=700)   # no blockTimestamp in the log
        self.assertEqual(b.handle_ws_pair(l, now), "new")
        self.assertEqual(b.pending[PAIR1]["cts"], int(now - 3.4))

    def test_block_time_rpc_fallback_and_failure(self):
        b = self.b
        now = time.time()
        orig = B.C.rpcx.get_block
        B.C.rpcx.get_block = lambda n: {"timestamp": hex(int(now) - 2)}
        try:
            self.assertEqual(b.handle_ws_pair(mklog(TOK_A, C.WBNB, PAIR1, blk=800), now), "new")
            self.assertEqual(b.pending[PAIR1]["cts"], int(now) - 2)
            def boom(n):
                raise RuntimeError("rpc down")
            B.C.rpcx.get_block = boom
            self.assertEqual(b.handle_ws_pair(mklog(TOK_A, C.USDT, PAIR2, blk=801), now), "error")
            self.assertNotIn(PAIR2, b.pending)
            self.assertEqual(self.c("pairs_ws_errors"), 1)
        finally:
            B.C.rpcx.get_block = orig

    def test_filtered_counts(self):
        b = self.b
        l = mklog(TOK_A, TOK_B, PAIR3, ts=int(time.time()))
        self.assertEqual(b.handle_ws_pair(l, time.time()), "skipped")
        self.assertEqual(self.c("pairs_ws_skipped_nonquote_or_major"), 1)
        self.assertEqual(self.c("pairs_skipped_nonquote_or_major"), 0)   # HTTP counter untouched (no double count)

    def test_scan_interval(self):
        b = self.b
        self.assertEqual(b.scan_interval(), B.CFG["scan_sec_ws"])
        b.feed.pairs_active = False
        self.assertEqual(b.scan_interval(), B.CFG["scan_sec_http"])
        b.feed.pairs_active, b.feed._healthy = True, False
        self.assertEqual(b.scan_interval(), B.CFG["scan_sec_http"])
        b.feed._healthy = True
        B.CFG["scan_ws"] = False
        try:
            self.assertEqual(b.scan_interval(), B.CFG["scan_sec_http"])
        finally:
            B.CFG["scan_ws"] = True

    def test_pair_worker_and_dashboard(self):
        b = self.b
        b.feed = B.Feed(["wss://x"], lambda *a: None, lambda *a: None, lambda *a: None, on_pair=b._ws_pair)
        threading.Thread(target=b.pair_worker, daemon=True).start()
        b.feed.heads = None
        b.feed.head_ms[900] = time.time()
        b._ws_pair(mklog(TOK_A, C.WBNB, PAIR1, blk=900), time.time())
        t0 = time.time()
        while PAIR1 not in b.pending and time.time() - t0 < 3:
            time.sleep(0.05)
        self.assertIn(PAIR1, b.pending)
        d = b.pair_discovery_block(dict(b.st["counters"]))
        self.assertEqual(d["pairs_new_ws"], 1)
        self.assertEqual(d["pairs_new_http"], 0)
        json.dumps(d)


class FakeWS:
    """Scripted socket: answers eth_subscribe, then pushes notifications, then closes."""
    instances = []

    def __init__(self, url, timeout=8):
        self.sent, self.out, self.state = [], [], 0
        self.script = []
        FakeWS.instances.append(self)

    def settimeout(self, t):
        pass

    def ping(self):
        pass

    def close(self):
        pass

    def send(self, obj):
        self.sent.append(obj)
        if obj["method"] == "eth_subscribe":
            kind = obj["params"][0]
            sid = "0xheads" if kind == "newHeads" else "0xpairs"
            if kind == "logs" and obj["params"][1].get("address") != C.FACTORY:
                sid = "0xsynclogs"
            self.out.append(json.dumps({"jsonrpc": "2.0", "id": obj["id"], "result": sid}))
            if kind == "newHeads":
                now = int(time.time())
                self.out.append(json.dumps({"method": "eth_subscription", "params": dict(subscription="0xheads", result=dict(
                    number=hex(1000), timestamp=hex(now), milliTimestamp=hex(now * 1000)))}))
                if not B.CFG["scan_ws"]:
                    self.out.append("CLOSE")
            if sid == "0xpairs":
                ts = int(time.time())
                notes = [mklog(TOK_A, C.WBNB, PAIR1, blk=1000, idx=3, ts=ts),
                         mklog(TOK_A, C.WBNB, PAIR1, blk=1000, idx=3, ts=ts),                 # duplicate delivery
                         mklog(TOK_B, C.USDT, PAIR2, blk=1001, idx=1, ts=ts, removed=True),  # reorged out
                         mklog(TOK_B, C.USDT, PAIR3, blk=1002, idx=0, ts=ts)]
                for n in notes:
                    self.out.append(json.dumps({"method": "eth_subscription", "params": dict(subscription="0xpairs", result=n)}))
                self.out.append("CLOSE")

    def recv(self):
        if not self.out:
            raise TimeoutError()
        m = self.out.pop(0)
        if m == "CLOSE":
            raise WSClosed("scripted close")
        return m


class TestFeedSession(unittest.TestCase):
    def test_session(self):
        got, events = [], []
        orig = B.WS
        B.WS = FakeWS
        try:
            f = B.Feed(["wss://fake"], lambda *a: None, lambda *a: None, lambda k, i: events.append(k),
                       on_pair=lambda l, t: got.append(l))
            with self.assertRaises(WSClosed):
                f._session("wss://fake")
        finally:
            B.WS = orig
        ws = FakeWS.instances[-1]
        subs = [m for m in ws.sent if m["method"] == "eth_subscribe"]
        pair_sub = [m for m in subs if m["params"][0] == "logs"][0]
        self.assertEqual(pair_sub["params"][1], {"address": C.FACTORY, "topics": [C.PAIR_CREATED]})
        self.assertEqual([int(l["blockNumber"], 16) for l in got], [1000, 1002])   # dup + removed dropped
        self.assertEqual(f.n_pair_logs, 2)
        self.assertEqual(f.n_pair_removed, 1)
        self.assertTrue(f.pairs_active)
        self.assertIn("pairs_subscribed", events)

    def test_disabled(self):
        orig, cfg = B.WS, B.CFG["scan_ws"]
        B.WS = FakeWS
        B.CFG["scan_ws"] = False
        try:
            f = B.Feed(["wss://fake"], lambda *a: None, lambda *a: None, lambda k, i: None, on_pair=lambda l, t: None)
            try:
                f._session("wss://fake")
            except Exception:
                pass
        finally:
            B.WS, B.CFG["scan_ws"] = orig, cfg
        self.assertFalse(any(m["method"] == "eth_subscribe" and m["params"][0] == "logs" for m in FakeWS.instances[-1].sent))


if __name__ == "__main__":
    unittest.main()
