import os, sys, json, threading, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import consumer as C
import decoder as D
from fake_sse import make_server

SAMPLE = os.path.join(HERE, "mp_fixtures", "pending_sample.jsonl")


def rows():
    return [json.loads(l) for l in open(SAMPLE)]


class TestConsumer(unittest.TestCase):
    def setUp(self):
        if not os.path.exists(SAMPLE):
            self.skipTest("no sample")
        self.rows = rows()
        self.v2 = [r for r in self.rows if r.get("to") == D.V2_ROUTER and D.decode_v2(r.get("in"), int(r.get("v") or "0x0", 16))]
        self.assertGreater(len(self.v2), 0)

    def test_replay_publicnode_rows(self):
        got = []
        c = C.MempoolConsumer(on_swap=got.append)
        for o, t in C.jsonl_replay(SAMPLE):
            c.process(o)
        self.assertEqual(len(got), len(self.v2))
        # t_seen is the recorded receive time, decode adds ~0
        for ev in got:
            self.assertLess(ev["t_decoded"] - ev["t_seen"], 3600 * 24 * 365)  # recorded t is in the past
        self.assertEqual({e["hash"] for e in got}, {r["h"] for r in self.v2})

    def test_raw_publicnode_object(self):
        r = self.v2[0]
        obj = {"hash": r["h"], "from": r["f"], "to": r["to"], "input": r["in"], "gas": r["gas"], "gasPrice": r["gp"],
               "nonce": r["n"], "value": r["v"], "blockHash": None, "blockNumber": None}
        ev = C.MempoolConsumer().process(obj, t_recv=123.0)
        self.assertEqual(ev["hash"], r["h"]); self.assertEqual(ev["t_seen"], 123.0); self.assertEqual(ev["src"], "publicnode")
        self.assertEqual(ev["frm"], r["f"])

    def test_watch_filter(self):
        d = D.decode_v2(self.v2[0]["in"], int(self.v2[0]["v"], 16))
        got = []
        c = C.MempoolConsumer(watch_pairs={d["pairs"][0]}, on_swap=got.append)
        for r in self.rows:
            c.process(r)
        self.assertTrue(all(d["pairs"][0] in e["pairs"] for e in got))
        self.assertGreaterEqual(len(got), 1)

    def test_tracker_shape_without_fields_gives_hints_only(self):
        sw, hints = [], []
        c = C.MempoolConsumer(on_swap=sw.append, on_hint=hints.append)
        for r in self.rows:
            c.process(C.to_tracker_shape(r, with_fields=False))
        self.assertEqual(sw, [])
        self.assertEqual(len(hints), sum(1 for r in self.rows if r.get("to") in C.ROUTERS))

    def test_tracker_shape_with_fields_equals_publicnode(self):
        a, b = [], []
        ca, cb = C.MempoolConsumer(on_swap=a.append), C.MempoolConsumer(on_swap=b.append)
        for r in self.rows:
            ca.process(r)
            cb.process(C.to_tracker_shape(r, with_fields=True))
        strip = lambda e: {k: v for k, v in e.items() if k not in ("t_decoded", "src", "tip", "gas_price", "t_seen")}
        self.assertEqual([strip(x) for x in a], [strip(x) for x in b])
        self.assertTrue(all(x["src"].startswith("tracker:") for x in b))
        # tracker t (ms) -> seconds
        self.assertAlmostEqual(a[0]["t_seen"], b[0]["t_seen"], places=2)

    def test_enrich_hook(self):
        by = {r["h"]: r for r in self.rows}
        enr = lambda h: {"input": by[h].get("in"), "from": by[h].get("f"), "gas": by[h].get("gas"), "nonce": by[h].get("n")}
        sw = []
        c = C.MempoolConsumer(on_swap=sw.append, enrich=enr)
        for r in self.rows:
            c.process(C.to_tracker_shape(r, with_fields=False))
        self.assertEqual(len(sw), len(self.v2))

    def test_dedup(self):
        c = C.MempoolConsumer()
        r = self.v2[0]
        self.assertIsNotNone(c.process(r)); self.assertIsNone(c.process(r)); self.assertEqual(c.stats["dup"], 1)

    def test_parse_sse_variants(self):
        tx = {"hash": "0xab", "to": D.V2_ROUTER}
        self.assertEqual(C.parse_sse_data(json.dumps(tx)), [tx])
        self.assertEqual(C.parse_sse_data(json.dumps([tx])), [tx])
        self.assertEqual(C.parse_sse_data(json.dumps({"txs": [tx]})), [tx])
        self.assertEqual(C.parse_sse_data("not json"), [])

    def _sse_run(self, with_fields, batch):
        srv = make_server(SAMPLE, 0, with_fields=with_fields, speed=0, batch=batch)
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/mempool/stream"
        stop = threading.Event()
        sw, hints = [], []
        c = C.MempoolConsumer(on_swap=sw.append, on_hint=hints.append)
        n = 0
        for o, t in C.sse_source(url, stop=stop):
            c.process(o, t_recv=t)
            n += 1
            if n >= len(self.rows):
                stop.set()
                break
        srv.shutdown()
        return sw, hints, n

    def test_fake_sse_with_fields(self):
        sw, hints, n = self._sse_run(True, False)
        self.assertEqual(n, len(self.rows)); self.assertEqual(len(sw), len(self.v2))

    def test_fake_sse_batch_without_fields(self):
        sw, hints, n = self._sse_run(False, True)
        self.assertEqual(n, len(self.rows)); self.assertEqual(sw, []); self.assertGreater(len(hints), 0)


if __name__ == "__main__":
    unittest.main()
