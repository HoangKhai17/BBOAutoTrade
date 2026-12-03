"""Mempool consumer: one code path for
  (a) PublicNode full pending WS (eth_subscribe newPendingTransactions, true), and
  (b) the tracker SSE (/api/mempool/stream) tx objects {hash,to,sel,tip,value,src,peer,t,hit}
      PLUS optional from/input/gas/nonce/gasPrice (when the tracker adds them, the same code decodes them),
  (c) JSONL replay of either (tests / offline sims).

Read-only. Never signs or sends anything.

    c = MempoolConsumer(watch_pairs={...}, on_swap=fn)
    for tx in publicnode_source(url): c.process(tx)       # or sse_source(url) / jsonl_replay(path)

on_swap(ev) gets: hash, from, pair, pairs, kind (buy/sell/t2t), fn, path, amount_in, amount_out_min, amount_out,
amount_in_max, to, deadline, gas, gas_price, nonce, t_seen (first-seen wall clock), t_decoded, src.
Tracker txs WITHOUT input go to on_hint(ev) (router + selector only; pair unknown) unless an `enrich` callable
(e.g. eth_getTransactionByHash) is given, which is then called to fetch input/from.
"""
import json, time, socket, urllib.request
from collections import OrderedDict
from decoder import decode_v2, V2_ROUTER, V3_ROUTER, sel_name

ROUTERS = {V2_ROUTER, V3_ROUTER}


def _int(x):
    if x is None or x == "":
        return None
    if isinstance(x, (int, float)):
        return int(x)
    s = str(x)
    return int(s, 16) if s.startswith("0x") else int(float(s))


def _ts(x, fallback):
    """Tracker 't' may be seconds or milliseconds."""
    if x is None:
        return fallback
    v = float(x)
    return v / 1000.0 if v > 1e11 else v


def normalize(obj, t_recv=None, src=None):
    """Return a normalized pending tx dict from a PublicNode tx object, a tracker SSE tx, or a recorder JSONL row."""
    t_recv = time.time() if t_recv is None else t_recv
    g = obj.get
    h = (g("hash") or g("h") or "").lower()
    inp = g("input") if g("input") is not None else g("in")
    to = (g("to") or "").lower()
    sel = g("sel") or (inp[:10] if inp else None)
    if "peer" in obj or "hit" in obj or "tip" in obj:
        src = src or "tracker:" + str(g("src") or "sse")
        t_seen = _ts(g("t"), t_recv)
    else:
        src = src or ("record" if "h" in obj else "publicnode")
        t_seen = float(g("t")) if (g("t") is not None and "h" in obj) else t_recv
    return dict(hash=h, to=to, sel=sel.lower() if sel else None, input=inp,
                frm=(g("from") or g("f") or "").lower() or None,
                gas=_int(g("gas")), gas_price=_int(g("gasPrice") if g("gasPrice") is not None else g("gp")),
                tip=_int(g("tip")), nonce=_int(g("nonce") if g("nonce") is not None else g("n")),
                value=_int(g("value") if g("value") is not None else g("v")) or 0,
                t_seen=t_seen, t_recv=t_recv, src=src)


class MempoolConsumer:
    def __init__(self, watch_pairs=None, on_swap=None, on_hint=None, enrich=None, dedup=200000):
        self.watch = {p.lower() for p in watch_pairs} if watch_pairs else None
        self.on_swap, self.on_hint, self.enrich = on_swap, on_hint, enrich
        self.seen = OrderedDict()
        self.dedup = dedup
        self.stats = dict(txs=0, dup=0, router=0, decoded=0, no_input=0, enriched=0, watched=0, undecodable=0)

    def set_watch(self, pairs):
        self.watch = {p.lower() for p in pairs} if pairs is not None else None

    def process(self, raw, t_recv=None, src=None):
        tx = raw if "t_seen" in raw else normalize(raw, t_recv, src)
        self.stats["txs"] += 1
        if tx["hash"] in self.seen:
            self.stats["dup"] += 1
            return None
        self.seen[tx["hash"]] = tx["t_seen"]
        if len(self.seen) > self.dedup:
            self.seen.popitem(last=False)
        if tx["to"] not in ROUTERS:
            return None
        self.stats["router"] += 1
        if not tx["input"] or tx["input"] == "0x":
            if self.enrich:
                full = self.enrich(tx["hash"])
                if full and full.get("input"):
                    self.stats["enriched"] += 1
                    for k_src, k in (("input", "input"), ("from", "frm")):
                        tx[k] = (full.get(k_src) or "").lower() if k == "frm" else full.get(k_src)
                    tx["gas"] = tx["gas"] or _int(full.get("gas"))
                    tx["nonce"] = tx["nonce"] if tx["nonce"] is not None else _int(full.get("nonce"))
                    tx["gas_price"] = tx["gas_price"] or _int(full.get("gasPrice"))
            if not tx["input"] or tx["input"] == "0x":
                self.stats["no_input"] += 1
                if self.on_hint:
                    self.on_hint(dict(hash=tx["hash"], to=tx["to"], sel=tx["sel"], fn=sel_name(tx["sel"]),
                                      t_seen=tx["t_seen"], src=tx["src"]))
                return None
        d = decode_v2(tx["input"], tx["value"])
        if not d:
            self.stats["undecodable"] += 1
            return None
        self.stats["decoded"] += 1
        hit = [p for p in d["pairs"] if self.watch is None or p in self.watch]
        if not hit:
            return None
        self.stats["watched"] += 1
        ev = dict(hash=tx["hash"], frm=tx["frm"], pair=hit[0], gas=tx["gas"], gas_price=tx["gas_price"], tip=tx["tip"],
                  nonce=tx["nonce"], value=tx["value"], t_seen=tx["t_seen"], t_decoded=time.time(), src=tx["src"], **d)
        if self.on_swap:
            self.on_swap(ev)
        return ev


# ---------------- sources ----------------

def publicnode_source(url="wss://bsc.publicnode.com", reconnect_s=3.0, stop=None):
    """Yield raw PublicNode full pending tx objects with receive time: (obj, t_recv)."""
    from wsclient import WS
    while not (stop and stop.is_set()):
        try:
            ws = WS(url, timeout=10)
            ws.settimeout(5)
            ws.send(dict(jsonrpc="2.0", id=1, method="eth_subscribe", params=["newPendingTransactions", True]))
            while not (stop and stop.is_set()):
                try:
                    raw = ws.recv()
                except socket.timeout:
                    continue
                t = time.time()
                m = json.loads(raw)
                r = (m.get("params") or {}).get("result")
                if isinstance(r, dict):
                    yield r, t
        except Exception:
            time.sleep(reconnect_s)


def parse_sse_data(data):
    """Tracker SSE 'data:' payload -> list of tx dicts. Accepts a tx object, a list, or {txs:[...]}/{tx:{...}}."""
    try:
        o = json.loads(data)
    except Exception:
        return []
    if isinstance(o, list):
        return [x for x in o if isinstance(x, dict) and x.get("hash")]
    if isinstance(o, dict):
        if isinstance(o.get("txs"), list):
            return [x for x in o["txs"] if isinstance(x, dict) and x.get("hash")]
        if isinstance(o.get("tx"), dict):
            return [o["tx"]]
        if o.get("hash"):
            return [o]
    return []


def sse_source(url, headers=None, stop=None, reconnect_s=3.0):
    """Yield (tracker_tx_obj, t_recv) from an SSE endpoint. Auth headers are the caller's business (none here)."""
    while not (stop and stop.is_set()):
        try:
            req = urllib.request.Request(url, headers={"accept": "text/event-stream", **(headers or {})})
            with urllib.request.urlopen(req, timeout=30) as r:
                buf = []
                for line in r:
                    if stop and stop.is_set():
                        return
                    line = line.decode("utf-8", "replace").rstrip("\r\n")
                    if line.startswith("data:"):
                        buf.append(line[5:].lstrip())
                    elif line == "" and buf:
                        t = time.time()
                        for tx in parse_sse_data("\n".join(buf)):
                            yield tx, t
                        buf = []
        except Exception:
            if stop and stop.is_set():
                return
            time.sleep(reconnect_s)


def jsonl_replay(path, realtime=False, speed=1.0):
    """Replay recorder pending JSONL (or any JSONL of tx objects). Yields (obj, t) with t = recorded time."""
    t0 = w0 = None
    with open(path) as f:
        for line in f:
            o = json.loads(line)
            t = o.get("t", time.time())
            if realtime:
                if t0 is None:
                    t0, w0 = t, time.time()
                dt = (t - t0) / speed - (time.time() - w0)
                if dt > 0:
                    time.sleep(dt)
            yield o, t


def to_tracker_shape(rec, with_fields=False):
    """Convert a recorder row into the tracker's current SSE tx shape (optionally with the proposed extra fields)."""
    tip = rec.get("gp")
    o = dict(hash=rec["h"], to=rec.get("to"), sel=rec.get("sel"), tip=_int(tip) if tip else None,
             value=rec.get("v"), src="fake", peer="fake", t=int(rec["t"] * 1000), hit=False)
    if with_fields:
        o.update({"from": rec.get("f"), "input": rec.get("in"), "gas": rec.get("gas"), "nonce": rec.get("n")})
    return o


if __name__ == "__main__":
    import argparse, threading as _th
    ap = argparse.ArgumentParser(description="print decoded PCS V2 pending swaps (read-only)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--publicnode", nargs="?", const="wss://bsc.publicnode.com")
    g.add_argument("--sse")
    g.add_argument("--replay")
    ap.add_argument("--secs", type=float, default=30)
    ap.add_argument("--pairs", default="", help="comma-separated pair addresses to watch (default: all)")
    a = ap.parse_args()
    stop = _th.Event()
    _th.Timer(a.secs, stop.set).start()
    show = lambda e: print(json.dumps({k: e[k] for k in ("hash", "fn", "kind", "pair", "path", "amount_in", "amount_out_min", "t_seen", "src")}))
    c = MempoolConsumer(watch_pairs=[p for p in a.pairs.split(",") if p] or None, on_swap=show,
                        on_hint=lambda h: print("hint", json.dumps(h)))
    src = publicnode_source(a.publicnode, stop=stop) if a.publicnode else sse_source(a.sse, stop=stop) if a.sse else jsonl_replay(a.replay)
    for o, t in src:
        c.process(o, t_recv=t)
        if stop.is_set():
            break
    stop.set()
    print("stats", c.stats)
