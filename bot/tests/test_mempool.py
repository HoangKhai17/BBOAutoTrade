"""Offline tests for the mempool additions (no network; temp state dir).
  1) mempool.simulate_hop vs REAL mined swaps (mp_fixtures/sim_cases.json: pre reserves + calldata -> mined Sync)
  2) synthetic edge cases (middle hop, slippage revert, exact-out)
  3) Bot exit path: pending sell predicted -> its Sync confirms -> fill at N+1 ('mempool'); seen after head -> N+2;
     prediction not confirmed by the mined state -> no exit (counted)
  4) Bot entry fill: N+1 only for the same tx, seen before head N, pre-checks passed
  5) replay: recorded pending JSONL through MempoolConsumer + simulate_hop (skipped if the records are absent)
Usage: python3 -m unittest tests/test_mempool.py -v   (or python3 tests/test_mempool.py)"""
import os, sys, json, glob, tempfile, types, time as _time, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("R1FAST_ROOT", tempfile.mkdtemp(prefix="r1fastmp-test-"))
os.environ["R1FAST_QUIET"] = "1"
sys.path.insert(0, os.path.dirname(HERE))
import mempool as MP
import bot as B
import chain as C
from consumer import MempoolConsumer, jsonl_replay
from decoder import decode_v2

CLOCK = [None]
B.time = types.SimpleNamespace(time=lambda: CLOCK[0] if CLOCK[0] is not None else _time.time(), sleep=_time.sleep)
FX = os.path.join(HERE, "mp_fixtures")


def jl(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class TestSim(unittest.TestCase):
    def test_amount_math(self):
        # PCS V2 getAmountOut / getAmountIn round trip
        rin, rout = 10 ** 24, 5 * 10 ** 21
        out = MP.amount_out(10 ** 21, rin, rout)
        self.assertEqual(out, 10 ** 21 * 9975 * rout // (rin * 10000 + 10 ** 21 * 9975))
        need = MP.amount_in(out, rin, rout)
        self.assertLessEqual(need, 10 ** 21)
        self.assertGreaterEqual(MP.amount_out(need, rin, rout), out)
        self.assertIsNone(MP.amount_in(rout, rin, rout))

    def test_real_mined_swaps(self):
        cases = jl(os.path.join(FX, "sim_cases.json"))
        exact = simulated = 0
        for c in cases:
            d = decode_v2(c["input"], c["value"])
            sim = MP.simulate_hop(d, c["pair"], c["pre"][0], c["pre"][1], c["token0"])
            if sim is None:
                self.assertTrue((d["exact"] == "in" and c["hop"] > 0) or (d["exact"] == "out" and c["hop"] < c["n_hops"] - 1), c["hash"])
                continue
            simulated += 1
            self.assertFalse(sim["would_revert"], c["hash"])
            a0i, a1i, a0o, a1o = c["swap"]
            actual_in = a0i if sim["token_in"] == c["token0"] else a1i
            if actual_in == sim["amount_in"]:   # no transfer tax on the way in: must match the chain exactly
                self.assertEqual([sim["r0"], sim["r1"]], c["post"], c["hash"])
                exact += 1
        print(f"\n  real swaps: {len(cases)} hops, simulated {simulated}, exact post-reserve match {exact}")
        self.assertGreaterEqual(exact, 10)

    def test_edges(self):
        A, Q = "0x" + "11" * 20, C.WBNB
        pair = "0x" + "aa" * 20
        tok0 = min(A, Q)
        ev = dict(path=[A, Q], pairs=[pair], exact="in", amount_in=10 ** 18, amount_out_min=10 ** 30, kind="sell")
        s = MP.simulate_hop(ev, pair, 10 ** 21, 10 ** 21, tok0)
        self.assertTrue(s["would_revert"])
        self.assertEqual((s["r0"], s["r1"]), (10 ** 21, 10 ** 21))
        ev["amount_out_min"] = 0
        s = MP.simulate_hop(ev, pair, 10 ** 21, 10 ** 21, tok0)
        self.assertFalse(s["would_revert"])
        ev2 = dict(path=["0x" + "22" * 20, A, Q], pairs=["0x" + "bb" * 20, pair], exact="in", amount_in=10 ** 18)
        self.assertIsNone(MP.simulate_hop(ev2, pair, 10 ** 21, 10 ** 21, tok0))     # middle hop: unknown amount
        ev3 = dict(path=["0x" + "22" * 20, A, Q], pairs=["0x" + "bb" * 20, pair], exact="out", amount_out=10 ** 18,
                   amount_in_max=None)
        s = MP.simulate_hop(ev3, pair, 10 ** 21, 10 ** 21, tok0)                      # exact-out last hop: known
        self.assertIsNotNone(s)
        q_is0 = Q == tok0
        rq_after = s["r0"] if q_is0 else s["r1"]
        self.assertEqual(rq_after, 10 ** 21 - 10 ** 18)


def make_bot(fx, extra_delay_blocks=0):
    b = B.Bot()
    syncs = fx["syncs"]
    bts = {}
    for s in syncs:
        bts.setdefault(s[0], s[1])
    bnb = fx["bnb_at_entry"] or 1.0
    b.bnb = bnb
    b.refresh_bnb = lambda: bnb
    b.ws_ok = lambda: False
    b.wait_head = lambda *a, **k: None
    b.block_time = lambda blk, fb=None: bts.get(blk, fb)
    b.save_st = lambda: None
    b._refresh_sets = lambda: None
    b.lat = []
    b.record_latency = lambda kind, rec: b.lat.append((kind, rec))

    def state_at(blk):
        st = [s for s in syncs if s[0] <= blk]
        return (st[-1][2], st[-1][3])
    b.state_at = state_at

    def reserves_fill(pairs, fb):
        out = {p: state_at(fb) for p in pairs if p != C.WBNB_USDT_PAIR}
        out[C.WBNB_USDT_PAIR] = (int(bnb * 1e18), 10 ** 18)
        return out, fb
    b.reserves_fill = reserves_fill
    fp_blk = fx["first_post24_blk"]
    fill = [s for s in syncs if s[0] <= fp_blk + 2][-1]
    fpts = [s[1] for s in syncs if s[0] >= fp_blk][0]
    q_is0 = fx["quote"].lower() < fx["base"].lower()
    r = dict(base=fx["base"], quote=fx["quote"], q_is0=q_is0, cts=0)
    CLOCK[0] = fill[1]
    b.enter(fx["pair"], r, dict(sym=fx["sym"], decimals=fx["decimals"]), {}, dict(ts=fpts, blk=fp_blk),
            hist=dict(sync=fill, after=[]))
    return b, fill, q_is0


def sell_ev(fx, q_is0, prev, new, h, head_seen, t_seen):
    """A pending exact-in sell of the base token that moves the pool from prev to (about) new."""
    base_in = (new[1] - prev[1]) if q_is0 else (new[0] - prev[0])
    return dict(hash=h, pair=fx["pair"], pairs=[fx["pair"]], path=[fx["base"], fx["quote"]], exact="in",
                amount_in=base_in, amount_out_min=0, kind="sell", fn="swapExactTokensForETHSupportingFeeOnTransferTokens",
                t_seen=t_seen, head_seen=head_seen, src="test")


class TestExitPath(unittest.TestCase):
    def run_fx(self, fx, mode):
        """mode: 'normal' | 'mempool' | 'late' (pending seen only after head N)."""
        b, fill, q_is0 = make_bot(fx)
        prev = (fill[2], fill[3])
        for blk, ts, r0, r1 in fx["syncs"]:
            if blk <= fill[0]:
                prev = (r0, r1)
                continue
            if not any(L["open"] for L in b.st["ledgers"].values()):
                break
            CLOCK[0] = ts + 0.3
            txh = None
            if mode != "normal" and (r1 - prev[1] if q_is0 else r0 - prev[0]) > 0:   # base reserve up = a sell
                txh = "0x%064x" % (blk * 1000 + len(b.mp_pred))
                b.cur_res[fx["pair"]] = (prev[0], prev[1], blk - 1)
                b.mp_predict(sell_ev(fx, q_is0, prev, (r0, r1), txh, blk - 1 if mode == "mempool" else blk, ts - 0.2))
            b.on_sync(fx["pair"], r0, r1, blk, ts, ts + 0.3, txh=txh)
            prev = (r0, r1)
        out = {}
        for k, L in b.st["ledgers"].items():
            self.assertFalse(L["open"])
            tr = L["closed"][-1]
            out[k] = tr
        return b, out

    def test_exit_mempool_vs_normal(self):
        any_mp = False
        for fn in sorted(glob.glob(os.path.join(HERE, "fixtures", "*.json"))):
            fx = jl(fn)
            _, nrm = self.run_fx(fx, "normal")
            b, mp = self.run_fx(fx, "mempool")
            _, late = self.run_fx(fx, "late")
            for k in nrm:
                n, m, l = nrm[k], mp[k], late[k]
                self.assertEqual(n["exit_fill_blk"], n["exit_trig_blk"] + 2)
                self.assertEqual(l["exit_src"], "ws")                      # seen after head -> unchanged R1-fast logic
                self.assertEqual(l["exit_fill_blk"], l["exit_trig_blk"] + 2)
                self.assertEqual((l["reason"], round(l["ret"], 9)), (n["reason"], round(n["ret"], 9)))
                if m["exit_src"] == "mempool":
                    any_mp = True
                    self.assertEqual(m["exit_fill_blk"], m["exit_trig_blk"] + 1)
                    self.assertEqual(m["exit_trig_blk"], n["exit_trig_blk"])   # same R1 trigger, earlier fill only
                    self.assertEqual(m["reason"], n["reason"])
                    rr = b.state_at(m["exit_trig_blk"] + 1)
                    rq, rt = b._rq_rt(m, rr)
                    exp = C.sell_quote(rq, rt, m["tokens"]) * (1 - B.CFG["xslip"]) * b.qusd(m["quote"])
                    self.assertAlmostEqual(m["proceeds"], exp, places=9)   # priced from real reserves at N+1, not the sim
                print(f"\n  {fx['sym']} ${k}: normal {n['reason']} {n['ret']*100:+.2f}% fill N+2 | "
                      f"mempool path={m['exit_src']} {m['reason']} {m['ret']*100:+.2f}% fill N+{m['exit_fill_off']}")
        self.assertTrue(any_mp)

    def test_false_prediction(self):
        fx = jl(sorted(glob.glob(os.path.join(HERE, "fixtures", "*.json")))[0])
        b, fill, q_is0 = make_bot(fx)
        prev = (fill[2], fill[3])
        b.cur_res[fx["pair"]] = (prev[0], prev[1], fill[0])
        big = ((prev[0], prev[1] * 3) if q_is0 else (prev[0] * 3, prev[1]))   # huge pending sell -> predicts stop
        CLOCK[0] = fill[1] + 1
        pred = b.mp_predict(sell_ev(fx, q_is0, prev, big, "0xfeed", fill[0], fill[1]))
        self.assertIsNotNone(pred)
        self.assertEqual(pred["whys"]["10"], "stop")
        b.on_sync(fx["pair"], prev[0], prev[1], fill[0] + 1, fill[1] + 1, fill[1] + 1.2, txh="0xfeed")  # mined state: no move
        self.assertTrue(all(L["open"] for L in b.st["ledgers"].values()))
        self.assertEqual(b.st["counters"].get("mp_pred_false_mined"), 1)


class TestEntryFill(unittest.TestCase):
    def setUp(self):
        self.b = B.Bot()
        self.N = 1000

    def pre(self, status="pass", head_seen=999, head_done=1000, h="0xabc"):
        return dict(status=status, head_done=head_done, dur_s=0.8, t_start=0,
                    hashes={h: dict(t_seen=1.0, head_seen=head_seen)})

    def test_rules(self):
        b, N = self.b, self.N
        fp = dict(blk=N, ts=10, tx="0xabc")
        trig = dict(blk=N)
        self.assertEqual(b.mp_entry_fill(dict(mp_pre=self.pre()), fp, trig, N + 2)["fill_blk"], N + 1)
        self.assertEqual(b.mp_entry_fill(dict(mp_pre=self.pre(head_done=N + 1)), fp, trig, N + 4)["fill_blk"], N + 2)
        self.assertIsNone(b.mp_entry_fill(dict(mp_pre=self.pre(head_done=N + 1)), fp, trig, N + 2))      # no gain
        self.assertIsNone(b.mp_entry_fill(dict(mp_pre=self.pre(h="0xdef")), fp, trig, N + 2))            # other tx
        self.assertIsNone(b.mp_entry_fill(dict(mp_pre=self.pre(head_seen=N)), fp, trig, N + 2))          # seen after head
        self.assertIsNone(b.mp_entry_fill(dict(mp_pre=self.pre(status="fail_honeypot")), fp, trig, N + 2))
        self.assertIsNone(b.mp_entry_fill(dict(mp_pre=self.pre(status="running", head_done=None)), fp, trig, N + 2))
        self.assertIsNone(b.mp_entry_fill(dict(mp_pre=self.pre()), fp, None, N + 2))                     # timer path

    def test_enter_uses_n_plus_1(self):
        b, N = self.b, self.N
        fx = jl(sorted(glob.glob(os.path.join(HERE, "fixtures", "*.json")))[0])
        bnb = fx["bnb_at_entry"] or 1.0
        b.bnb = bnb
        b.refresh_bnb = lambda: bnb
        b.ws_ok = lambda: False
        b.cur_head = lambda: N + 1          # R1-fast normal rule would fill at N+3
        b.wait_head = lambda *a, **k: None
        b.save_st = lambda: None
        b._refresh_sets = lambda: None
        b.record_latency = lambda kind, rec: None
        got = {}

        def reserves_fill(pairs, fb):
            got["fb"] = fb
            s = fx["syncs"][5]
            return {fx["pair"]: (s[2], s[3])}, fb
        b.reserves_fill = reserves_fill
        q_is0 = fx["quote"].lower() < fx["base"].lower()
        r = dict(base=fx["base"], quote=fx["quote"], q_is0=q_is0, cts=0, mp_pre=self.pre())
        CLOCK[0] = 100.0
        b.enter(fx["pair"], r, dict(sym=fx["sym"], decimals=fx["decimals"]), {}, dict(ts=10, blk=N, tx="0xabc"),
                trig=dict(blk=N, bts=10, recv_t=10.1, t_trig=10.2))
        self.assertEqual(got["fb"], N + 1)
        pos = b.st["ledgers"]["10"]["open"][-1]
        self.assertEqual((pos["entry_path"], pos["entry_fill_off"], pos["entry_blk"]), ("mempool", 1, N + 1))
        self.assertEqual(pos["entry_mp"]["normal_fill_blk"], N + 3)


class TestReplay(unittest.TestCase):
    def test_replay_records(self):
        files = sorted(glob.glob("/workspace/r1-mempool/records/*_pending.jsonl")) or [os.path.join(FX, "pending_sample.jsonl")]
        evs = []
        c = MempoolConsumer(watch_pairs=None, on_swap=evs.append)
        n = 0
        for o, t in jsonl_replay(files[0]):
            c.process(o, t_recv=t)
            n += 1
            if n >= 30000:
                break
        sims = reverts = none = 0
        for e in evs:
            tok0 = min(e["path"][0], e["path"][1])
            s = MP.simulate_hop(e, e["pairs"][0], 10 ** 26, 10 ** 26, tok0)
            if s is None:
                none += 1
            elif s["would_revert"]:
                reverts += 1
            else:
                sims += 1
                self.assertGreater(s["r0"], 0)
                self.assertGreater(s["r1"], 0)
        print(f"\n  replay {os.path.basename(files[0])}: {n} pending txs, decoded V2 swaps {len(evs)}, simulated {sims}, "
              f"revert-on-dummy-reserves {reverts}, exact-out-not-last-hop {none}; stats {c.stats}")
        self.assertGreater(len(evs), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
