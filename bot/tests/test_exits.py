"""Unit test: feed recorded Sync sequences through R1-fast's real exit handler (Bot.on_sync -> fire_exits -> close).
No network: reserves at the fill block come from the recorded Sync stream. Writes only to a temp state dir.
Usage: python3 tests/test_exits.py   (exit code 0 = all assertions passed)"""
import os, sys, json, tempfile, glob
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["R1FAST_ROOT"] = tempfile.mkdtemp(prefix="r1fast-test-")
os.environ["R1FAST_QUIET"] = "1"
sys.path.insert(0, os.path.join(HERE, ".."))
import bot as B
import chain as C
import types, time as _time

# Fixture-relative clock: the bot's exit math reads time.time() (max hold 3 days). The fixtures were recorded around
# 21-25/11, so against the wall clock every position looked >3 days old and closed as 'maxhold' (12 false failures).
# Only the bot module's `time` name is replaced; each event sets the clock to the recorded block time (+0.3 s recv).
CLOCK = [None]
B.time = types.SimpleNamespace(time=lambda: CLOCK[0] if CLOCK[0] is not None else _time.time(), sleep=_time.sleep)


def run_case(fx, extra_delay_blocks=0):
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
    b.record_latency = lambda kind, rec: None

    def state_at(blk):
        st = [s for s in syncs if s[0] <= blk]
        return (st[-1][2], st[-1][3])

    def reserves_fill(pairs, fb):
        fb += extra_delay_blocks
        out = {p: state_at(fb) for p in pairs if p != C.WBNB_USDT_PAIR}
        out[C.WBNB_USDT_PAIR] = (int(bnb * 1e18), 10 ** 18)
        return out, fb
    b.reserves_fill = reserves_fill

    fp_blk = fx["first_post24_blk"]
    fill = [s for s in syncs if s[0] <= fp_blk + 2][-1]
    fpts = [s[1] for s in syncs if s[0] >= fp_blk][0]
    q_is0 = fx["quote"].lower() < fx["base"].lower()
    r = dict(base=fx["base"], quote=fx["quote"], q_is0=q_is0, cts=0)
    meta = dict(sym=fx["sym"], decimals=fx["decimals"])
    CLOCK[0] = fill[1]
    b.enter(fx["pair"], r, meta, {}, dict(ts=fpts, blk=fp_blk), hist=dict(sync=fill, after=[]))
    n_events = 0
    for blk, ts, r0, r1 in syncs:
        if blk <= fill[0]:
            continue
        if not b.open_set and not any(L["open"] for L in b.st["ledgers"].values()):
            break
        CLOCK[0] = ts + 0.3
        b.on_sync(fx["pair"], r0, r1, blk, ts, ts + 0.3)
        n_events += 1
    out = {}
    for key, L in b.st["ledgers"].items():
        assert not L["open"], f"{fx['sym']} ledger {key} still open"
        tr = L["closed"][-1]
        out[key] = dict(reason=tr["reason"], ret_pct=round(tr["ret"] * 100, 2), trig_blk=tr.get("exit_trig_blk"),
                        fill_blk=tr.get("exit_fill_blk"), peak_mult=round(tr.get("max_mult", 0), 3))
    return out, n_events


def replay_ref(fx):
    """Reference: r1-paper's catch-up replay() over the same recorded Syncs."""
    b = B.Bot()
    bnb = fx["bnb_at_entry"] or 1.0
    b.bnb = bnb
    b.refresh_bnb = lambda: bnb
    b.save_st = lambda: None
    b._refresh_sets = lambda: None
    syncs = fx["syncs"]
    fp_blk = fx["first_post24_blk"]
    fill = [s for s in syncs if s[0] <= fp_blk + 2][-1]
    fpts = [s[1] for s in syncs if s[0] >= fp_blk][0]
    r = dict(base=fx["base"], quote=fx["quote"], q_is0=fx["quote"].lower() < fx["base"].lower(), cts=0)
    CLOCK[0] = fill[1]
    b.enter(fx["pair"], r, dict(sym=fx["sym"], decimals=fx["decimals"]), {}, dict(ts=fpts, blk=fp_blk),
            hist=dict(sync=fill, after=[s for s in syncs if s[0] > fill[0]]))
    return {k: dict(reason=L["closed"][-1]["reason"], ret_pct=round(L["closed"][-1]["ret"] * 100, 2))
            for k, L in b.st["ledgers"].items()}


fails = 0
results = {}
for fn in sorted(glob.glob(os.path.join(HERE, "fixtures", "*.json"))):
    fx = json.load(open(fn))
    res, n = run_case(fx)
    res_late, _ = run_case(fx, extra_delay_blocks=1)
    ref = {r["ledger"]: r for r in fx["sim_per_sync"]}
    results[fx["sym"]] = dict(fast_fill_trig_plus2=res, fast_fill_trig_plus3=res_late, events=n,
                              ref_replay_per_sync={k: dict(reason=v["exit"], ret_pct=v["ret_pct"]) for k, v in ref.items()})
    loc = replay_ref(fx)
    results[fx["sym"]]["local_replay_same_bnb"] = loc
    for key, v in res.items():
        # (1) live event path == r1-paper replay() semantics exactly (same rule, same fill = trigger+2, same BNB price)
        if v["reason"] != loc[key]["reason"] or abs(v["ret_pct"] - loc[key]["ret_pct"]) > 0.01:
            print("MISMATCH vs local replay", fx["sym"], key, v, loc[key]); fails += 1
        # (2) vs r1-missed-sim per-Sync replay: same reason; USDT pairs exact, WBNB pairs differ only by BNB/USD at exit
        tol = 0.05 if fx["bnb_at_entry"] is None else 1.5
        if v["reason"] != ref[key]["exit"] or abs(v["ret_pct"] - ref[key]["ret_pct"]) > tol:
            print("MISMATCH vs sim", fx["sym"], key, v, ref[key]["exit"], ref[key]["ret_pct"]); fails += 1
print(json.dumps(results, indent=1))
print("poll-60s reference (r1-missed-sim/missed_trades.csv): THANKS stop -65.9%, ANTS stop -44.6%, Jensen Huang stop -52.7% ($10 ledger)")
print("RESULT:", "PASS" if not fails else f"FAIL ({fails})")
sys.exit(1 if fails else 0)
