"""Fetch recorded Sync sequences (NodeReal getLogs) for the missed R1 trades of 21-25/11 -> fixtures/*.json.
Read-only. Entry parameters come from /workspace/r1-paper/evals.jsonl (read only) and r1-missed-sim results."""
import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import rpcx, chain as C

EVALS = "/workspace/r1-paper/evals.jsonl"
SIM = "/workspace/r1-missed-sim/sim_result.json"
WANT = sys.argv[1:] or ["THANKS", "ANTS", "Jensen Huang"]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def nr_logs(p, b0, b1):
    out = []; b = b0; span = 5000
    while b <= b1:
        e = min(b1, b + span - 1)
        try:
            out += rpcx.call("eth_getLogs", [{"fromBlock": hex(b), "toBlock": hex(e), "address": p, "topics": [C.SYNC]}],
                             eps=[rpcx.NR], tries=8)
        except rpcx.RPCError as ex:
            if str(ex).startswith("RANGE:") and span > 200:
                span //= 4; continue
            raise
        b = e + 1
    out.sort(key=lambda l: (int(l["blockNumber"], 16), int(l["logIndex"], 16)))
    return out


def bnb_at(blk):
    r = rpcx.call("eth_call", [{"to": C.WBNB_USDT_PAIR, "data": C.SEL_RES}, hex(blk)], eps=[rpcx.NR], tries=8)
    return int(r[2:66], 16) / int(r[66:130], 16)


evs = [json.loads(l) for l in open(EVALS)]
evs = {e["sym"]: e for e in evs if e["result"] == "missed_downtime_eligible"}
sim = json.load(open(SIM))["rows"]
for sym in WANT:
    e = evs[sym]
    row = [r for r in sim if r["symbol"] == sym and r["ledger"] == "10"][0]
    fb = e["first_post24_blk"]
    span = int(row["hold_h"] * 3600 / 0.45) + 2000
    logs = nr_logs(e["pair"], fb - 400, fb + span)
    syncs = [[int(l["blockNumber"], 16), int(l["blockTimestamp"], 16), int(l["data"][2:66], 16), int(l["data"][66:130], 16)]
             for l in logs]
    fx = dict(sym=sym, pair=e["pair"], base=e["base"], quote=e["quote"], decimals=e["decimals"], first_post24_blk=fb,
              bnb_at_entry=bnb_at(fb + 2) if e["quote"] == C.WBNB else None, syncs=syncs,
              sim_per_sync=[r for r in sim if r["symbol"] == sym])
    fn = os.path.join(OUT, sym.replace(" ", "_") + ".json")
    json.dump(fx, open(fn, "w"))
    print(sym, len(syncs), "syncs ->", fn)
