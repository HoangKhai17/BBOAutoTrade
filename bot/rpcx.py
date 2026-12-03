"""Free, no-signup BSC RPC rotation with per-endpoint backoff."""
import json, time, random, threading, socket, urllib.request
socket.setdefaulttimeout(15)  # hard default for any socket (connect + each read)

NR = "https://bsc-mainnet.nodereal.io/v1/64a9df0874fb4a93b9d0a3849de012d3"  # same free endpoint as pancake-backtest/rpc.py
PUB = "https://bsc-rpc.publicnode.com"
CALL_EPS = [NR, PUB, "https://bsc-dataseed.bnbchain.org", "https://bsc-dataseed1.defibit.io",
            "https://bsc-dataseed1.ninicoin.io", "https://bsc-dataseed2.bnbchain.org", "https://1rpc.io/bnb"]
LOG_EPS = [NR, PUB]  # only these allow wide eth_getLogs ranges
LOG_SPAN = {NR: 20000, PUB: 45000}

_lock = threading.Lock()
_bad_until = {}
_rr = [0]
STATS = {"ok": 0, "err": 0}


class RPCError(Exception):
    pass


def _post(url, body, timeout):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json", "user-agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _order(eps):
    now = time.time()
    good = [u for u in eps if _bad_until.get(u, 0) <= now]
    if not good:
        good = sorted(eps, key=lambda u: _bad_until.get(u, 0))
    with _lock:
        _rr[0] += 1
        k = _rr[0] % len(good)
    return good[k:] + good[:k]


def _penalize(u, secs):
    with _lock:
        _bad_until[u] = time.time() + secs


def call(method, params, eps=None, tries=5, timeout=12, budget=45):
    eps = eps or (LOG_EPS if method == "eth_getLogs" else CALL_EPS)
    err = None
    t_end = time.time() + budget
    for i in range(tries):
        if time.time() > t_end:
            break
        order = _order(eps)
        u = order[i % len(order)] if i < len(order) else order[0]
        try:
            r = _post(u, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                      max(2.0, min(timeout, t_end - time.time())))
            if "error" in r:
                msg = str(r["error"])
                low = msg.lower()
                if "exceed" in low and ("range" in low or "logs count" in low) or "query returned more" in low:
                    raise RPCError("RANGE:" + msg[:200])
                if "execution reverted" in low or "revert" in low:
                    raise RPCError("REVERT:" + msg[:200])
                _penalize(u, 5 + 5 * i)
                err = RPCError(msg[:200])
                time.sleep(0.3 + random.random() * 0.5)
                continue
            STATS["ok"] += 1
            return r["result"]
        except RPCError as e:
            if str(e).startswith(("RANGE:", "REVERT:")):
                raise
            err = e
        except Exception as e:
            STATS["err"] += 1
            err = e
            _penalize(u, 10 + 5 * i)
            time.sleep(0.3 * (i + 1))
    raise err or RPCError("rpc failed")


def block_number():
    return int(call("eth_blockNumber", []), 16)


def get_block(n):
    return call("eth_getBlockByNumber", [hex(n), False])


def get_logs(address, topics, b0, b1, eps=None, tries=5):
    """Range-splitting getLogs. Returns list of raw logs ordered by (block, logIndex)."""
    out = []
    span = 20000
    b = b0
    while b <= b1:
        e = min(b1, b + span - 1)
        flt = {"fromBlock": hex(b), "toBlock": hex(e), "topics": topics}
        if address:
            flt["address"] = address
        try:
            res = call("eth_getLogs", [flt], eps=eps, tries=tries)
        except RPCError as ex:
            if str(ex).startswith("RANGE:") and span > 250:
                span = max(250, span // 4)
                continue
            raise
        out.extend(res)
        b = e + 1
        if span < 20000:
            span = min(20000, span * 2)
    out.sort(key=lambda l: (int(l["blockNumber"], 16), int(l["logIndex"], 16)))
    return out


def eth_call(to, data, frm=None, block="latest"):
    tx = {"to": to, "data": data}
    if frm:
        tx["from"] = frm
    return call("eth_call", [tx, block])
