"""Build tests/mp_fixtures/sim_cases.json from REAL mined PCS V2 router swaps (read-only RPC: receipts only).
For each tx of mp_fixtures/verified_v2.json (+ example_mined.json): decode calldata, take the receipt's Sync + Swap of
the hop pair, rebuild pre-swap reserves = post Sync - amountsIn + amountsOut. test_mempool.py then checks that
mempool.simulate_hop(pre, calldata) reproduces the mined post-swap reserves. Usage: python3 tests/build_sim_fixtures.py"""
import os, sys, json
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import rpcx, decoder as D
SWAP = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
SYNC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
FX = os.path.join(HERE, "mp_fixtures")
txs = [dict(hash=v["hash"], input=v["input"], value=v["value"]) for v in json.load(open(os.path.join(FX, "verified_v2.json")))]
ex = json.load(open(os.path.join(FX, "example_mined.json")))
txs.append(dict(hash=ex["tx"]["hash"], input=ex["tx"]["input"], value=ex["tx"]["value"], receipt=ex["receipt"]))
cases = []
for t in txs:
    d = D.decode_v2(t["input"], t["value"])
    if not d:
        continue
    rc = t.get("receipt") or rpcx.call("eth_getTransactionReceipt", [t["hash"]], tries=4)
    if not rc or rc.get("status") != "0x1":
        continue
    for hop, pair in enumerate(d["pairs"]):
        logs = [l for l in rc["logs"] if l["address"].lower() == pair]
        syncs = [l for l in logs if l["topics"][0] == SYNC]
        swaps = [l for l in logs if l["topics"][0] == SWAP]
        if len(syncs) != 1 or len(swaps) != 1:
            continue
        w = syncs[0]["data"][2:]
        post = [int(w[:64], 16), int(w[64:128], 16)]
        w = swaps[0]["data"][2:]
        a0i, a1i, a0o, a1o = (int(w[i:i + 64], 16) for i in range(0, 256, 64))
        pre = [post[0] - a0i + a0o, post[1] - a1i + a1o]
        a, b = d["path"][hop], d["path"][hop + 1]
        cases.append(dict(hash=t["hash"], input=t["input"], value=t["value"], fn=d["fn"], hop=hop, n_hops=len(d["pairs"]),
                          pair=pair, token0=min(a, b), pre=pre, post=post, swap=[a0i, a1i, a0o, a1o]))
json.dump(cases, open(os.path.join(FX, "sim_cases.json"), "w"), indent=0)
print(len(cases), "cases from", len(txs), "txs")
