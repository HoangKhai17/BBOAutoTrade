"""R1-fast-mempool: pending-tx feed + constant-product simulation of a decoded pending V2 swap (read-only).

* PendingFeed: its own WebSocket (separate from the heads/logs Feed) subscribed to
  eth_subscribe('newPendingTransactions', true) on PublicNode (full tx objects). Every tx goes through
  consumer.MempoolConsumer (decoder.py: 9 PCS V2 router swap fns + SmartRouter multicall V2 legs, CREATE2 pairs).
* simulate_hop(): effect of one decoded swap on one pair's reserves (PCS V2: 0.25% fee, integer math like the pair).
  Only simulated when the hop amount is known from calldata alone:
    exact-in  -> the pair is the FIRST hop (amountIn = calldata amountIn / msg.value)
    exact-out -> the pair is the LAST hop  (amountOut = calldata amountOut)
  Middle hops would need other pools' reserves -> returns None (counted as 'unsimulated').
Never signs or sends anything.
"""
import json, time, socket, threading, collections
from consumer import MempoolConsumer, sse_source
from wsclient import WS, WSClosed

FEE_NUM, FEE_DEN = 9975, 10000


def amount_out(ain, rin, rout):
    """UniswapV2Library.getAmountOut with PCS 0.25% fee."""
    if ain <= 0 or rin <= 0 or rout <= 0:
        return 0
    a = ain * FEE_NUM
    return a * rout // (rin * FEE_DEN + a)


def amount_in(aout, rin, rout):
    """UniswapV2Library.getAmountIn with PCS 0.25% fee (None if impossible)."""
    if aout <= 0 or rin <= 0 or aout >= rout:
        return None
    return rin * aout * FEE_DEN // ((rout - aout) * FEE_NUM) + 1


def simulate_hop(ev, pair, r0, r1, token0):
    """Post-swap reserves of `pair` if pending swap `ev` (decoder dict) executes against (r0, r1).

    Returns dict(r0, r1, token_in, amount_in, amount_out, hop, would_revert) or None when the hop amount is unknown.
    would_revert=True when a single-hop swap's slippage bound fails against these reserves (then r0/r1 are unchanged
    reserves: a reverted tx moves nothing)."""
    pairs, path = ev.get("pairs") or [], ev.get("path") or []
    pair = pair.lower()
    if pair not in pairs:
        return None
    i = pairs.index(pair)
    tin = path[i].lower()
    in_is0 = tin == token0.lower()
    rin, rout = (r0, r1) if in_is0 else (r1, r0)
    single = len(pairs) == 1
    revert = False
    if ev.get("exact") == "in" and i == 0 and ev.get("amount_in"):
        ain = int(ev["amount_in"])
        aout = amount_out(ain, rin, rout)
        if single and ev.get("amount_out_min") is not None and aout < int(ev["amount_out_min"]):
            revert = True
    elif ev.get("exact") == "out" and i == len(pairs) - 1 and ev.get("amount_out"):
        aout = int(ev["amount_out"])
        ain = amount_in(aout, rin, rout)
        if ain is None:
            return dict(r0=r0, r1=r1, token_in=tin, amount_in=None, amount_out=aout, hop=i, would_revert=True)
        if single and ev.get("amount_in_max") is not None and ain > int(ev["amount_in_max"]):
            revert = True
    else:
        return None
    if revert:
        return dict(r0=r0, r1=r1, token_in=tin, amount_in=ain, amount_out=aout, hop=i, would_revert=True)
    rin2, rout2 = rin + ain, rout - aout
    n0, n1 = (rin2, rout2) if in_is0 else (rout2, rin2)
    return dict(r0=n0, r1=n1, token_in=tin, amount_in=ain, amount_out=aout, hop=i, would_revert=False)


class PendingFeed(threading.Thread):
    """Own WS for full pending txs -> consumer.process(). Reconnects with endpoint failover. Thread-safe stats."""

    def __init__(self, eps, consumer, log, ws_dead=10.0):
        super().__init__(name="mempool-ws", daemon=True)
        self.eps = list(eps)
        self.c = consumer
        self.clock = threading.Lock()   # consumer is shared with the optional SSE source
        self.log = log
        self.ws_dead = ws_dead
        self.connected = False
        self.endpoint = None
        self.reconnects = 0
        self.sessions = 0
        self.n_msgs = 0
        self.last_msg_t = 0.0
        self.per_sec = collections.deque(maxlen=120)   # (int second, count)
        self.errors = collections.deque(maxlen=10)
        self.proc_s = collections.deque(maxlen=5000)   # per-tx process() CPU time

    def process(self, obj, t_recv, src=None):
        t0 = time.perf_counter()
        with self.clock:
            ev = self.c.process(obj, t_recv=t_recv, src=src)
        self.proc_s.append(time.perf_counter() - t0)
        return ev

    def rate(self, window=60):
        now = int(time.time())
        n = sum(c for s, c in list(self.per_sec) if now - window <= s < now)
        span = min(window, max(1, now - (self.per_sec[0][0] if self.per_sec else now)))
        return round(n / span, 2) if self.per_sec else 0.0

    def healthy(self):
        return self.connected and time.time() - self.last_msg_t < self.ws_dead

    def run(self):
        k = 0
        while True:
            ep = self.eps[k % len(self.eps)]
            try:
                self._session(ep)
            except Exception as e:
                self.errors.append(f"{time.strftime('%H:%M:%S')} {ep.split('/')[2]} {e!r}"[:200])
                self.log.warning(f"mempool WS {ep.split('/')[2]} dropped: {e!r}")
            self.connected = False
            k += 1
            time.sleep(1.0 if k % len(self.eps) else 3.0)

    def _session(self, ep):
        ws = WS(ep, timeout=8)
        try:
            ws.settimeout(1.0)
            self.endpoint = ep
            ws.send({"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": ["newPendingTransactions", True]})
            sub = None
            t_start = self.last_msg_t = time.time()
            last_ping = t_start
            while True:
                now = time.time()
                if now - last_ping > 15:
                    ws.ping()
                    last_ping = now
                if now - self.last_msg_t > self.ws_dead:
                    raise WSClosed(f"no pending message for {now - self.last_msg_t:.0f}s")
                if sub is None and now - t_start > 10:
                    raise WSClosed("pending subscribe not confirmed in 10 s")
                try:
                    raw = ws.recv()
                except (socket.timeout, TimeoutError):
                    continue
                t = time.time()
                self.last_msg_t = t
                m = json.loads(raw)
                if m.get("id") == 1:
                    if "result" not in m:
                        raise WSClosed(f"newPendingTransactions refused {m.get('error')}")
                    sub = m["result"]
                    self.connected = True
                    if self.sessions:
                        self.reconnects += 1
                    self.sessions += 1
                    self.log.info(f"mempool WS connected {ep.split('/')[2]} (full pending txs)")
                    continue
                r = (m.get("params") or {}).get("result")
                if not isinstance(r, dict):
                    continue
                self.n_msgs += 1
                s = int(t)
                if self.per_sec and self.per_sec[-1][0] == s:
                    self.per_sec[-1] = (s, self.per_sec[-1][1] + 1)
                else:
                    self.per_sec.append((s, 1))
                self.process(r, t)
        finally:
            ws.close()


REQUIRED_SSE_FIELDS = ("from", "input", "gas", "nonce")


class TrackerSSE(threading.Thread):
    """Optional source (OFF by default): the user's tracker SSE. A tx is used ONLY if it carries from/input/gas/nonce;
    the tracker's current shape {hash,to,sel,tip,value,src,peer,t,hit} lacks them, so those are only counted."""

    def __init__(self, url, feed, log, headers=None):
        super().__init__(name="mempool-sse", daemon=True)
        self.url, self.feed, self.log, self.headers = url, feed, log, headers
        self.n = self.n_used = self.n_missing = 0

    def run(self):
        for tx, t in sse_source(self.url, headers=self.headers):
            self.n += 1
            if not all(tx.get(k) not in (None, "", "0x") for k in REQUIRED_SSE_FIELDS):
                self.n_missing += 1
                continue
            self.n_used += 1
            try:
                self.feed.process(tx, t)
            except Exception as e:
                self.log.warning(f"tracker SSE tx error {e!r}")
