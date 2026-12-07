#!/usr/bin/env python3
"""R1-fast real-time PAPER bot (no wallet, no keys, no transactions; read-only RPC + public WebSocket).

Rule R1 is IDENTICAL to /workspace/r1-paper (pancake-backtest PREREGISTERED nl200k_tr15_xs05):
  PancakeSwap V2 pair, quote in {WBNB, USDT, USDC, USD1, FDUSD}, base not a major.
  First Swap with ts >= created_ts + 24h: quote-side liq USD = 2*reserve_quote*quote_usd >= 200k,
  buy-tax == sell-tax == 0 (median from first-24h fills), sell-path transfer simulation guard (honeypot).
  Enter $10 (and $15 parallel ledger); bank $150 = $140 trade + $10 fee reserve.
  Exit: SL -10% on sell value, trail 15% from peak mid, max hold 3d.
  Costs: 0.25% fee + AMM impact + 0.5% slip each side, gas $0.05/tx (buy = 2 tx incl approve).

The ONLY change vs r1-paper is reaction speed:
  * exits: eth_subscribe('logs', Sync) on open-position pools over a public WSS endpoint (failover); every Sync is
    evaluated immediately from the reserves inside the event; fill = reserves at block (max(trigger, head) + 2)
    read with an eth_call pinned to that block. If WS is down: per-block HTTP multicall polling + catch-up replay.
  * entries: pairs within ~5 min of their 24h birthday that pass a cheap liq gate are 'armed' (subscribed to their
    Swap/Sync). The first post-24h Swap triggers the R1 evaluation immediately (not on a 30 s timer).
  * latency per event is logged (block time of trigger vs decision time) and exported to dashboard.json.

R1-fast-mempool = R1-fast + pending-tx (mempool) reading. Rule R1 (gates, thresholds, costs) is UNCHANGED; only WHEN
the paper fill is priced can move one block earlier, and only when the pending tx was seen before its including head:
  * a separate PublicNode WS (eth_subscribe newPendingTransactions, full tx objects) feeds mempool.PendingFeed ->
    consumer/decoder (PCS V2 router swap fns + SmartRouter multicall V2 legs, CREATE2 pair).
  * EXIT: a decoded pending swap on an open-position pair is simulated on the current reserves (x*y=k, 0.25% fee);
    if the post-swap state would hit SL/trail it is registered as a prediction. When that tx's own Sync arrives (mined in
    block N) and R1's normal on_sync check ALSO triggers on the real reserves, and the pending was seen while head < N,
    the fill is priced at block N+1 (instead of max(N, head)+2), read with the same block-pinned eth_call. Otherwise
    the existing Sync / poll / catch-up logic runs unchanged. Predictions that do not confirm are only counted.
  * ENTRY: a decoded pending swap on an armed pair (after the 24h mark) pre-runs the R1 checks (tax scan, simulated
    post-swap liquidity, honeypot). The entry DECISION is still R1's normal evaluation of the first mined post-24h Swap.
    If that Swap is the same tx, it was seen while head < N and the pre-checks had passed, fill = max(N, head when
    pre-checks finished) + 1 instead of head + 2. A pending that never mines does nothing.
  * per trade: path (mempool / ws / ws-head / poll / catchup / timer), pending lead time, fill block offset.
  * dashboard.json gets a 'mempool' block. Optional tracker SSE source (OFF by default) is used only if its txs carry
    from/input/gas/nonce.
"""
import os, sys, json, time, random, logging, traceback, signal, threading, faulthandler, queue, socket, collections
from logging.handlers import RotatingFileHandler
from datetime import datetime, timezone, timedelta

CODE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("R1FAST_ROOT") or CODE   # state dir (tests point this to a temp dir)
os.makedirs(ROOT, exist_ok=True)
os.chdir(ROOT)
sys.path.insert(0, CODE)
import rpcx
import chain as C
from multicall import encode_aggregate3, decode_aggregate3
from wsclient import WS, WSClosed
import mempool as MP
from consumer import MempoolConsumer
from live_exec import LiveExec
import hpfilter
import contract_scan

# 1rpc.io measured ~1 s per call and ~6 blocks behind head: too slow/stale for block-pinned fills and fast checks.
rpcx.CALL_EPS[:] = [u for u in rpcx.CALL_EPS if "1rpc.io" not in u]

TZ7 = timezone(timedelta(hours=7))
CFG = dict(
    variant="R1-fast-mempool",
    liq_min=200000.0, tax_eps=1e-6, xslip=0.005, sl=0.10, trail=0.15, maxhold=3 * 86400,
    entry_age_s=3 * 86400,      # TUỔI token tối thiểu khi vào lệnh (mặc định 3 ngày; nâng nếu còn dính rác)
    hp_min_buys=8,              # honeypot: chỉ xét khi có >= bấy nhiêu ví MUA (đủ dữ liệu)
    hp_sell_ratio_floor=0.06,   # honeypot: ví-bán/ví-mua < 6% -> chỉ nhúm đặc quyền bán được
    exit_sell_floor=0.5,        # lúc thoát: router trả < 50% so AMM (tax động/rug) -> đánh dấu rug_exit

    gas=0.05, bank=150.0, cap=140.0, fee_reserve=10.0, sizes=[10.0, 15.0],
    prefilter_liq=100000.0,
    await_swap_max=48 * 3600,
    late_skip=900,
    backfill_blocks=200000,
    check_sec=15, arm_sec=10, dash_sec=60,
    live_lag=90, hist_lag=300, late_gate_liq=50000.0,
    catchup_blocks=20,          # open position not marked for >20 blocks (~9 s) and not WS-covered: replay Sync logs
    fill_blocks=2,              # fill at reserves of block max(trigger_blk, head) + 2
    arm_ahead=300,              # arm pairs whose 24h birthday is within 5 min
    arm_liq=50000.0,            # loose gate for arming (the exact R1 gates are applied at the first post-24h swap)
    fast_owned_s=120,           # timer-based check() leaves armed pairs to the WS path for 2 min after birthday
    ws_eps=["wss://bsc-rpc.publicnode.com", "wss://bsc.publicnode.com",
            "wss://bsc-mainnet.nodereal.io/ws/v1/64a9df0874fb4a93b9d0a3849de012d3"],
    ws_stale=3.0,               # no newHead for 3 s -> WS unhealthy -> HTTP per-block polling
    ws_dead=10.0,               # no message for 10 s -> reconnect
    poll_sec=0.5,
    # ---- WS discovery of new pairs (PairCreated logs on the V2 factory); HTTP scan() stays as backfill/gap catch-up ----
    scan_ws=True,               # subscribe to PairCreated over the heads/logs WS (same endpoints + failover)
    scan_sec_ws=60,             # HTTP scan interval while the WS pair subscription is healthy (was 15)
    scan_sec_http=15,           # HTTP scan interval when WS is down / not subscribed (== old scan_sec)
    scan_ws_head_wait=2.0,      # max wait for the block's newHead (block timestamp) before falling back to eth_getBlockByNumber
    op_timeout=dict(scan=90, check=240, deep=120, dash=45, arm=120),
    stall_exit=300, worker_stall_exit=240,
    # ---- mempool (R1-fast-mempool only) ----
    mp_enabled=True,
    mp_eps=["wss://bsc.publicnode.com", "wss://bsc-rpc.publicnode.com"],   # own WS, separate from heads/logs
    mp_fill_blocks=1,           # fill at N+1 (vs +2) only when the pending was seen before head N
    mp_pred_ttl=30.0,           # exit prediction expires if its tx has not produced a Sync in 30 s
    mp_pre_ttl=120.0,           # entry pre-check result reusable for other pending swaps on the pair for 2 min
    mp_entry_early_s=3.0,       # accept pending swaps up to 3 s before the 24h mark (block ts must still be >= 24h)
    mp_tracker_sse=False,       # optional: user's tracker SSE; only txs with from/input/gas/nonce are used
    mp_tracker_sse_url=None,
    # ---- LIVE trading (real money). Rule/filter is SHARED with paper (entry/exit above); these are execution+risk only.
    #      The private key is NEVER here — it is read from env R1_LIVE_PRIVATE_KEY. Executor added in a later phase. ----
    live_enabled=False,         # master switch; off = paper only (unchanged)
    live_dry_run=True,          # compute + log the tx but do NOT send it
    live_quote="USDT",          # token spent to buy (USDT/WBNB/USDC/USD1/FDUSD)
    live_size_usd=10.0,         # per-trade size
    live_max_open=1,            # max concurrent live positions
    live_max_total_usd=50.0,    # hard cap on total live capital in use
    live_daily_loss_usd=20.0,   # daily loss beyond this auto-locks live
    live_max_consec_losses=3,   # consecutive losing trades -> auto-lock
    live_min_wallet_usd=15.0,   # stop opening if wallet value below this
    live_min_gas_bnb=0.01,      # always keep this much BNB for gas
    live_rpc="https://bsc-dataseed.binance.org",   # RPC used to send live tx
    live_slippage=0.01,         # buy amountOutMin slippage
    live_sell_slippage=0.02,    # sell amountOutMin slippage
    live_max_gas_gwei=5.0,      # do not send if gas price above this
    live_priority_gwei=1.0,     # priority fee (tip)
    live_gas_limit=0,           # 0 = estimate
    live_deadline_s=60,         # swap deadline
    live_tx_timeout_s=90,       # max wait for receipt
    live_confirmations=1,       # blocks to wait as confirmed
    live_approve_mode="exact",  # exact | max
    live_recheck_honeypot=True, # re-run honeypot right before a real buy
    live_max_price_impact=0.15, # skip if price impact exceeds this
    live_canary=True,           # sau khi MUA thật: bán thử 1 phần ngay để chắc ví mình BÁN được
    live_canary_frac=0.1,       # bán thử bao nhiêu % vị thế (phần còn lại giữ lại)
)
CFG_DEFAULTS = json.loads(json.dumps(CFG))   # pristine copy (the web UI reads defaults from code, not from here)
CFG_LOCKED = {"variant"}                     # never overridable


def _cfg_coerce(default, v):
    """Return v coerced to the type of default, or raise ValueError. bool is never accepted for numbers."""
    if isinstance(default, bool):
        if isinstance(v, bool):
            return v
        raise ValueError("expected bool")
    if isinstance(default, int):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or float(v) != int(v):
            raise ValueError("expected int")
        return int(v)
    if isinstance(default, float):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("expected number")
        return float(v)
    if isinstance(default, str):
        if not isinstance(v, str):
            raise ValueError("expected string")
        return v
    if default is None:                      # optional string (e.g. mp_tracker_sse_url)
        if v is None or isinstance(v, str):
            return v or None
        raise ValueError("expected string or null")
    if isinstance(default, list):
        if not isinstance(v, list) or not v:
            raise ValueError("expected non-empty list")
        proto = default[0] if default else v[0]
        return [_cfg_coerce(proto, x) for x in v]
    if isinstance(default, dict):
        if not isinstance(v, dict):
            raise ValueError("expected object")
        out = dict(default)
        for k2, x in v.items():
            if k2 in default:
                out[k2] = _cfg_coerce(default[k2], x)
        return out
    raise ValueError("unsupported type")


def load_cfg_overrides(path=None):
    """Optional ROOT/config.json written by the web UI. Unknown/locked keys are ignored, bad values are skipped.
    Without the file CFG keeps the defaults above unchanged."""
    path = path or os.path.join(ROOT, "config.json")
    applied, skipped = {}, {}
    try:
        with open(path) as f:
            data = json.load(f)
    except FileNotFoundError:
        return applied, skipped
    except Exception as e:
        print(f"config.json unreadable, using defaults: {e}", file=sys.stderr)
        return applied, {"_file": str(e)}
    if not isinstance(data, dict):
        return applied, {"_file": "not an object"}
    data = data.get("overrides", data)
    for k, v in data.items():
        if k not in CFG or k in CFG_LOCKED:
            skipped[k] = "unknown or locked key"
            continue
        try:
            CFG[k] = _cfg_coerce(CFG_DEFAULTS[k], v)
            applied[k] = CFG[k]
        except (ValueError, TypeError) as e:
            skipped[k] = str(e)
    if CFG["fee_reserve"] + CFG["cap"] > CFG["bank"] + 1e-9:   # keep the bank arithmetic consistent
        for k in ("bank", "cap", "fee_reserve"):
            CFG[k] = CFG_DEFAULTS[k]
            applied.pop(k, None)
        skipped["bank"] = "cap + fee_reserve > bank; bank/cap/fee_reserve reset to defaults"
    return applied, skipped


CFG_APPLIED, CFG_SKIPPED = load_cfg_overrides()
FAULT = open(os.path.join(ROOT, "faults.log"), "a")
faulthandler.enable(FAULT)


class OpTimeout(Exception):
    pass


def _alarm(sig, frm):
    raise OpTimeout("operation deadline exceeded")


HAS_ALARM = hasattr(signal, "SIGALRM")   # Unix only. On Windows the per-op deadline is a no-op; the watchdog thread still covers stalls.
if HAS_ALARM:
    signal.signal(signal.SIGALRM, _alarm)


class deadline:
    """Hard wall-clock limit on a block of work (main thread only). No-op where SIGALRM is unavailable (Windows)."""
    def __init__(self, secs):
        self.secs = int(secs)

    def __enter__(self):
        if not HAS_ALARM:
            return
        self.t0 = time.time()
        self.prev = signal.alarm(0)
        secs = min(self.secs, self.prev) if self.prev else self.secs
        signal.alarm(max(1, secs))

    def __exit__(self, *a):
        if not HAS_ALARM:
            return False
        signal.alarm(0)
        if self.prev:
            signal.alarm(max(1, int(self.prev - (time.time() - self.t0))))
        return False


STATE = os.path.join(ROOT, "state.json")
PENDING = os.path.join(ROOT, "pending.json")
EVALS = os.path.join(ROOT, "evals.jsonl")
EQUITY = os.path.join(ROOT, "equity.jsonl")
HEART = os.path.join(ROOT, "heartbeat.txt")
TAXCACHE = os.path.join(ROOT, "deep_cache.json")
LATLOG = os.path.join(ROOT, "latency.jsonl")
TRADES = os.path.join(ROOT, "trades.jsonl")   # flat, append-only log of every closed trade (kept across resets)
BLACKLIST = os.path.join(ROOT, "honeypot_blacklist.json")   # token honeypot/rug đã xác nhận -> không mua lại

log = logging.getLogger("r1fast")
log.setLevel(logging.INFO)
_h = RotatingFileHandler(os.path.join(ROOT, "bot.log"), maxBytes=20_000_000, backupCount=5)
_h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(threadName)s] %(message)s"))
log.addHandler(_h)
if not os.environ.get("R1FAST_QUIET"):
    _s = logging.StreamHandler(sys.stdout)
    _s.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(_s)
logging.Formatter.converter = lambda *a: datetime.now(TZ7).timetuple()
if CFG_APPLIED or CFG_SKIPPED:
    log.info(f"config.json overrides applied={CFG_APPLIED} skipped={CFG_SKIPPED}")


def f7(ts):
    return datetime.fromtimestamp(ts, TZ7).strftime("%Y-%m-%d %H:%M:%S")


def jload(p, d):
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return d


def jsave(p, obj):
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, default=float)
    for _ in range(20):   # Windows: a concurrent reader (the backend) can briefly block the atomic replace
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(tmp, p)    # last attempt; raise if still locked


def jappend(p, obj):
    with open(p, "a") as f:
        f.write(json.dumps(obj, default=float) + "\n")


def load_blacklist():
    """Tập địa chỉ token đã xác nhận honeypot/rug — không bao giờ mua lại (paper lẫn live)."""
    try:
        return {(e.get("addr") if isinstance(e, dict) else e).lower() for e in (jload(BLACKLIST, []) or [])}
    except Exception:
        return set()


def add_blacklist(addr, reason=""):
    addr = addr.lower()
    cur = jload(BLACKLIST, []) or []
    if any((e.get("addr") if isinstance(e, dict) else e).lower() == addr for e in cur):
        return
    cur.append(dict(addr=addr, reason=str(reason)[:120], t=time.time(), t7=f7(time.time())))
    jsave(BLACKLIST, cur[-5000:])
    log.warning(f"[BLACKLIST] +{addr} ({reason})")


def new_ledger(size):
    return dict(size=size, trade_cash=CFG["cap"], fee_cash=CFG["fee_reserve"], fee_short=0.0,
                open=[], closed=[], skipped_no_cash=0,
                start_bank=CFG["bank"], start_cap=CFG["cap"], start_fee=CFG["fee_reserve"])


def med_tax(xs):  # identical to build_streams.med_tax
    xs = [x for x in xs if 0 <= x < 0.6]
    if len(xs) < 3:
        return 0.0
    xs.sort()
    return xs[len(xs) // 2]


def qstats(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return dict(n=0)
    def q(p):
        return round(xs[min(len(xs) - 1, int(p * (len(xs) - 1) + 0.5))], 3)
    return dict(n=len(xs), median=q(0.5), p90=q(0.9), p99=q(0.99), max=round(xs[-1], 3), min=round(xs[0], 3))


def logs_pref_nr(address, topics, b0, b1):
    """getLogs preferring NodeReal (publicnode silently drops older logs); fall back to publicnode."""
    try:
        return rpcx.get_logs(address, topics, b0, b1, eps=[rpcx.NR], tries=4)
    except Exception as e:
        log.warning(f"NodeReal getLogs failed ({e!r}); falling back to publicnode")
        return rpcx.get_logs(address, topics, b0, b1, eps=[rpcx.PUB], tries=4)


def reserves_at(pairs, blk):
    """getReserves for pairs at a specific block (one multicall eth_call pinned to blk)."""
    data = encode_aggregate3([(p, True, C.SEL_RES) for p in pairs])
    raw = rpcx.call("eth_call", [{"to": C.MC, "data": data}, hex(blk)], tries=4, budget=8)
    dec = decode_aggregate3(raw)
    return {p: (C.decode_reserves(d) if ok else None) for p, (ok, d) in zip(pairs, dec)}


# ======================================================================================
# WebSocket feed (own thread): newHeads + logs(Sync, Swap) for a dynamic address set
# ======================================================================================
class Feed(threading.Thread):
    def __init__(self, eps, on_head, on_log, on_event, on_pair=None):
        super().__init__(name="ws", daemon=True)
        self.eps = list(eps)
        self.on_head, self.on_log, self.on_event = on_head, on_log, on_event
        self.on_pair = on_pair       # PairCreated log callback (None = no pair subscription)
        self.pairs_active = False    # PairCreated subscription confirmed in the current session
        self.pairs_t = 0.0           # time the pair subscription was confirmed
        self.n_pair_logs = self.n_pair_removed = 0
        self.seen_pairs = collections.OrderedDict()
        self.lock = threading.Lock()
        self.want = frozenset()
        self.want_ver = 0
        self.connected = False
        self.endpoint = None
        self.epoch = 0               # increments on every (re)connect; coverage is only valid within one epoch
        self.active = frozenset()    # addresses covered by the confirmed logs subscription
        self.head = 0
        self.head_ms = {}            # block -> block time (s, ms precision when the node gives milliTimestamp)
        self.head_recv = {}          # block -> wall-clock time this box received the head
        self.last_head_t = 0.0
        self.last_msg_t = 0.0
        self.reconnects = 0
        self.n_heads = self.n_logs = 0
        self.errors = collections.deque(maxlen=10)
        self.seen = collections.OrderedDict()

    def set_addrs(self, addrs):
        addrs = frozenset(a.lower() for a in addrs)
        with self.lock:
            if addrs != self.want:
                self.want = addrs
                self.want_ver += 1

    def healthy(self):
        return self.connected and time.time() - self.last_head_t < CFG["ws_stale"]

    def block_time(self, blk):
        return self.head_ms.get(blk)

    def run(self):
        k = 0
        while True:
            ep = self.eps[k % len(self.eps)]
            try:
                self._session(ep)
            except Exception as e:
                self.errors.append(f"{f7(time.time())} {ep.split('/')[2]} {e!r}"[:200])
                log.warning(f"WS {ep.split('/')[2]} dropped: {e!r}")
            self.connected = False
            self.pairs_active = False
            self.active = frozenset()
            self.epoch += 1
            try:
                self.on_event("disconnected", None)
            except Exception:
                pass
            k += 1
            time.sleep(1.0 if k % len(self.eps) else 3.0)

    def _session(self, ep):
        ws = WS(ep, timeout=8)
        self._ws = ws
        try:
            ws.settimeout(1.0)
            self.endpoint = ep
            nid = [10]

            def send(method, params):
                nid[0] += 1
                ws.send({"jsonrpc": "2.0", "id": nid[0], "method": method, "params": params})
                return nid[0]
            heads_req = send("eth_subscribe", ["newHeads"])
            heads_id = logs_id = None
            pairs_req = pairs_id = None
            old_ids = set()
            pend = None   # (req_id, addrs, ver, sent_t)
            active_ver = -1
            self.last_msg_t = time.time()
            last_ping = time.time()
            while True:
                now = time.time()
                with self.lock:
                    want, ver = self.want, self.want_ver
                if heads_id and ver != active_ver and pend is None and want:
                    rid = send("eth_subscribe", ["logs", {"address": sorted(want), "topics": [[C.SYNC, C.SWAP]]}])
                    pend = (rid, want, ver, now)
                if pend and now - pend[3] > 10:
                    raise WSClosed("logs subscribe not confirmed in 10 s")
                if now - last_ping > 15:
                    ws.ping()
                    last_ping = now
                if now - self.last_msg_t > CFG["ws_dead"]:
                    raise WSClosed(f"no message for {now - self.last_msg_t:.0f}s")
                try:
                    raw = ws.recv()
                except (socket.timeout, TimeoutError):
                    continue
                t_recv = time.time()
                self.last_msg_t = t_recv
                m = json.loads(raw)
                if "id" in m:
                    if m["id"] == heads_req:
                        if "result" not in m:
                            raise WSClosed(f"newHeads refused {m.get('error')}")
                        heads_id = m["result"]
                        self.connected = True
                        if self.epoch:
                            self.reconnects += 1
                        log.info(f"WS connected {ep.split('/')[2]} epoch={self.epoch}")
                        if self.on_pair is not None and CFG.get("scan_ws"):
                            pairs_req = send("eth_subscribe", ["logs", {"address": C.FACTORY, "topics": [C.PAIR_CREATED]}])
                    elif pairs_req is not None and m["id"] == pairs_req:
                        if "result" not in m:   # not fatal: HTTP scan keeps working at the fast interval
                            self.errors.append(f"{f7(now)} PairCreated sub error {m.get('error')}"[:200])
                            log.warning(f"WS PairCreated subscription refused on {ep.split('/')[2]}: {m.get('error')}")
                            pairs_req = None
                            continue
                        pairs_id = m["result"]
                        self.pairs_active = True
                        self.pairs_t = time.time()
                        log.info(f"WS PairCreated subscribed on {ep.split('/')[2]} epoch={self.epoch}")
                        try:
                            self.on_event("pairs_subscribed", dict(epoch=self.epoch, head=self.head))
                        except Exception:
                            pass
                    elif pend and m["id"] == pend[0]:
                        if "result" not in m:
                            self.errors.append(f"{f7(now)} logs sub error {m.get('error')}"[:200])
                            pend = None
                            active_ver = ver   # do not spin; retry when the set changes again
                            continue
                        if logs_id:
                            old_ids.add(logs_id)
                            send("eth_unsubscribe", [logs_id])
                        logs_id = m["result"]
                        self.active = pend[1]
                        active_ver = pend[2]
                        pend = None
                        self.on_event("subscribed", dict(addrs=self.active, head=self.head, epoch=self.epoch))
                    continue
                if m.get("method") != "eth_subscription":
                    continue
                p = m["params"]
                r = p["result"]
                if p["subscription"] == heads_id:
                    n = int(r["number"], 16)
                    bt = int(r["milliTimestamp"], 16) / 1000.0 if r.get("milliTimestamp") else float(int(r["timestamp"], 16))
                    self.head_ms[n] = bt
                    self.head_recv.setdefault(n, t_recv)
                    if len(self.head_ms) > 4000:
                        for b in sorted(self.head_ms)[:1000]:
                            self.head_ms.pop(b, None)
                            self.head_recv.pop(b, None)
                    if n > self.head:
                        self.head = n
                    self.last_head_t = t_recv
                    self.n_heads += 1
                    self.on_head(n, bt, t_recv)
                elif pairs_id and p["subscription"] == pairs_id:
                    if r.get("removed"):     # reorged-out PairCreated: ignore (HTTP scan only sees canonical blocks)
                        self.n_pair_removed += 1
                        continue
                    key = (r.get("blockNumber"), r.get("logIndex"))
                    if key in self.seen_pairs:
                        continue
                    self.seen_pairs[key] = 1
                    if len(self.seen_pairs) > 5000:
                        self.seen_pairs.popitem(last=False)
                    self.n_pair_logs += 1
                    try:
                        self.on_pair(r, t_recv)
                    except Exception as e:
                        log.error(f"on_pair error {e!r}")
                elif p["subscription"] == logs_id or p["subscription"] in old_ids:
                    if r.get("removed"):
                        continue
                    key = (r["blockNumber"], r["logIndex"])
                    if key in self.seen:
                        continue
                    self.seen[key] = 1
                    if len(self.seen) > 20000:
                        self.seen.popitem(last=False)
                    self.n_logs += 1
                    self.on_log(r, t_recv)
        finally:
            ws.close()


class Bot:
    def __init__(self):
        st = jload(STATE, None)
        if st is None:
            st = dict(created=time.time(), last_block=None, ledgers={str(int(s)): new_ledger(s) for s in CFG["sizes"]},
                      signals=[], counters={}, cfg=CFG, variant=CFG["variant"])
        st.setdefault("latency", dict(exit=[], entry=[]))
        self.st = st
        self.pending = jload(PENDING, {})
        self.deep = jload(TAXCACHE, {})
        self.last_scan = self.last_check = self.last_eq = self.last_arm = self.last_dash = 0.0
        self.bnb = None
        self.dirty_pending = False
        self.lk_pend = threading.RLock()   # pending / deep cache (lock order: lk_pend -> lk_led)
        self.lk_led = threading.RLock()    # st: ledgers, counters, signals, latency
        self.exit_q = queue.Queue()
        self.entry_q = queue.Queue()
        self.open_set = frozenset()
        self.armed_set = frozenset()
        self.lat_ws_log = collections.deque(maxlen=5000)
        self.lat_ws_head = collections.deque(maxlen=5000)
        self.n_polls = 0
        self.feed = None
        self.pair_q = queue.Queue()        # PairCreated logs from WS (handled by thread 'pairs-ws')
        self.last_pair_beat = time.time()
        self.scan_kick = False
        self.last_ws_pair_t = None
        self.last_http_pair_t = None
        self.last_beat = self.last_worker_beat = self.last_entry_beat = time.time()
        # ---- mempool ----
        self.cur_res = {}                  # pair -> (r0, r1, blk) from WS Sync (open + armed pairs)
        self.lk_mp = threading.Lock()
        self.mp_pred = {}                  # tx hash -> exit prediction
        self.mp_q = queue.Queue()          # pending swaps on open pairs (exit predictions)
        self.mp_pre_q = queue.Queue()      # pending swaps on armed pairs (entry pre-checks)
        self.mp_hits = collections.deque(maxlen=30)
        self.mp_feed = self.mp_sse = None
        self.mpc = MempoolConsumer(watch_pairs=set(), on_swap=self._mp_swap, dedup=60000)
        self.last_mp_beat = self.last_mp_pre_beat = time.time()
        # ---- LIVE executor (real trades). Default off + dry-run; shares the paper R1 trigger. ----
        self.live = LiveExec(CFG, ROOT, log, jload, jsave, jappend, f7)
        self._refresh_sets()

    # ---------- helpers ----------
    def cnt(self, k, n=1):
        with self.lk_led:
            c = self.st.setdefault("counters", {})
            c[k] = c.get(k, 0) + n

    def save_st(self):
        with self.lk_led:
            jsave(STATE, self.st)

    def save(self):
        with self.lk_pend:
            with self.lk_led:
                jsave(STATE, self.st)
            if self.dirty_pending:
                jsave(PENDING, self.pending)
                jsave(TAXCACHE, self.deep)
                self.dirty_pending = False

    def qusd(self, quote):
        return 1.0 if quote in C.STABLE_Q else self.bnb

    def refresh_bnb(self):
        self.bnb = C.bnb_usd()
        return self.bnb

    def _refresh_sets(self):
        with self.lk_led:
            self.open_set = frozenset(x["pair"] for L in self.st["ledgers"].values() for x in L["open"])
        if self.lk_pend.acquire(blocking=False):   # never block the exit thread behind a long entry evaluation
            try:
                self.armed_set = frozenset(p for p, r in self.pending.items() if r.get("armed"))
            finally:
                self.lk_pend.release()
        if self.feed:
            self.feed.set_addrs(set(self.open_set) | set(self.armed_set) | {C.WBNB_USDT_PAIR})
        if getattr(self, "mpc", None) is not None:
            self.mpc.set_watch(set(self.open_set) | set(self.armed_set))

    def ws_ok(self):
        return bool(self.feed and self.feed.healthy())

    def cur_head(self):
        if self.ws_ok():
            return self.feed.head
        return rpcx.block_number()

    def block_time(self, blk, fallback=None):
        bt = self.feed.block_time(blk) if self.feed else None
        return bt if bt is not None else fallback

    def wait_head(self, blk, max_s=4.0):
        t_end = time.time() + max_s
        while time.time() < t_end:
            if self.ws_ok():
                if self.feed.head >= blk:
                    return
                time.sleep(0.05)
            else:
                if rpcx.block_number() >= blk:
                    return
                time.sleep(0.25)

    def reserves_fill(self, pairs, fb):
        """Reserves at fill block fb (pinned eth_call). Fallback: latest. Returns (dict, block_used)."""
        err = None
        for i in range(3):
            try:
                return reserves_at(pairs, fb), fb
            except Exception as e:
                err = e
                time.sleep(0.3)
        log.warning(f"pinned reserves at {fb} failed ({err!r}); using latest")
        res = C.reserves_many(pairs)
        return res, rpcx.block_number()

    def record_latency(self, kind, rec):
        rec = dict(rec, kind=kind, t=round(time.time(), 3), t7=f7(time.time()))
        with self.lk_led:
            L = self.st["latency"].setdefault(kind, [])
            L.append(rec)
            del L[:-500]
        jappend(LATLOG, rec)
        log.info(f"LATENCY {kind} {json.dumps(rec, default=float)[:400]}")

    def beat(self):
        self.last_beat = time.time()
        with open(HEART, "w") as f:
            f.write(f"{time.time():.0f} {f7(time.time())}\n")

    # ---------- 1) PairCreated scanner ----------
    def ingest_pair_log(self, l, now, src, cts=None):
        """Shared PairCreated handling for HTTP scan() and the WS path (same filters, same pending entry).
        Returns 'new' | 'missed' | 'skipped' | 'dup'. cts (block timestamp) may be passed in; else taken from the
        log's blockTimestamp, else eth_getBlockByNumber. Idempotent: a pair already in pending is never re-added."""
        t0 = "0x" + l["topics"][1][-40:]
        t1 = "0x" + l["topics"][2][-40:]
        pair = "0x" + l["data"][2:66][-40:]
        q0, q1 = t0 in C.QUOTES, t1 in C.QUOTES
        if q0 == q1:
            return "skipped"
        base, quote = (t1, t0) if q0 else (t0, t1)
        if base in C.MAJORS:
            return "skipped"
        with self.lk_pend:
            if pair in self.pending:
                return "dup"
        cb = int(l["blockNumber"], 16)
        if cts is None:
            cts = int(l.get("blockTimestamp") or "0x0", 16) or None
        if cts is None:
            cts = int(C.rpcx.get_block(cb)["timestamp"], 16)
        with self.lk_pend:            # RLock: scan() already holds it; the WS thread takes it only here
            if pair in self.pending:
                return "dup"
            if now > cts + CFG["entry_age_s"] + CFG["late_skip"]:
                return "missed"
            self.pending[pair] = dict(base=base, quote=quote, q_is0=q0, cb=cb, cts=cts, st="wait")
            self.dirty_pending = True
            return "new"

    def _ws_pair(self, l, recv_t):
        """Feed callback (WS thread; must be fast): queue the PairCreated log."""
        self.pair_q.put((l, recv_t))

    def handle_ws_pair(self, l, recv_t):
        """PairCreated over WS -> same path as scan(). Runs in thread 'pairs-ws' (may do one RPC for the block time)."""
        if l.get("removed"):
            return "removed"
        cb = int(l["blockNumber"], 16)
        cts = int(l.get("blockTimestamp") or "0x0", 16) or None
        if cts is None and self.feed:
            t_end = time.time() + CFG["scan_ws_head_wait"]
            while time.time() < t_end:
                bt = self.feed.block_time(cb)
                if bt is not None:
                    cts = int(bt)
                    break
                time.sleep(0.05)
        try:
            r = self.ingest_pair_log(l, time.time(), "ws", cts)
        except Exception as e:     # e.g. block lookup failed: the HTTP scan will pick the pair up
            log.warning(f"ws PairCreated handling failed ({e!r}); left to HTTP scan")
            self.cnt("pairs_ws_errors")
            return "error"
        if r == "new":
            self.cnt("pairs_new_ws")
            self.cnt("pairs_seen_quote_ok")
            self.last_ws_pair_t = time.time()
            pair = "0x" + l["data"][2:66][-40:]
            log.info(f"ws PairCreated pair={pair} blk={cb} recv_lag={recv_t - (self.feed.block_time(cb) or recv_t):.2f}s "
                     f"pending={len(self.pending)}")
        elif r == "dup":
            self.cnt("pairs_dup_ws")
        elif r == "missed":
            self.cnt("pairs_missed_ws")
        else:
            self.cnt("pairs_ws_skipped_nonquote_or_major")
        return r

    def pair_worker(self):
        while True:
            self.last_pair_beat = time.time()
            try:
                l, recv_t = self.pair_q.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
                self.handle_ws_pair(l, recv_t)
            except Exception as e:
                log.error(f"pair worker error {e!r}\n{traceback.format_exc()[-600:]}")

    def pairs_ws_ok(self):
        f = self.feed
        return bool(CFG.get("scan_ws") and f and f.on_pair is not None and f.pairs_active and f.healthy())

    def scan_interval(self):
        return CFG["scan_sec_ws"] if self.pairs_ws_ok() else CFG["scan_sec_http"]

    def scan(self):
        head = rpcx.block_number() - 1
        lb = self.st.get("last_block")
        if lb is None:
            lb = head - CFG["backfill_blocks"]
            self.st["backfill_from"] = lb
            log.info(f"BACKFILL PairCreated from block {lb} to {head}")
        if head <= lb:
            return
        b1 = min(head, lb + 60000)
        logs = rpcx.get_logs(C.FACTORY, [C.PAIR_CREATED], lb + 1, b1)
        now = time.time()
        new = missed = skipped = 0
        with self.lk_pend:
            for l in logs:
                r = self.ingest_pair_log(l, now, "http")
                if r == "new":
                    new += 1
                elif r == "missed":
                    missed += 1
                elif r == "skipped":
                    skipped += 1
            self.dirty_pending = True
        with self.lk_led:
            self.st["last_block"] = b1
        self.cnt("pairs_seen_quote_ok", new + missed)
        self.cnt("pairs_new_http", new)
        if new:
            self.last_http_pair_t = time.time()
        self.cnt("pairs_missed_backfill", missed)
        self.cnt("pairs_skipped_nonquote_or_major", skipped)
        if new or missed:
            log.info(f"scan {lb+1}-{b1}: PairCreated={len(logs)} scheduled={new} missed(late)={missed} "
                     f"skipped={skipped} pending={len(self.pending)}")

    # ---------- 1b) arming pairs near their birthday (fast entries) ----------
    def arm(self):
        now = time.time()
        with self.lk_pend:
            cands = [p for p, r in self.pending.items() if not r.get("armed") and not r.get("arm_skip") and
                     ((r["st"] == "wait" and 0 < r["cts"] + CFG["entry_age_s"] - now <= CFG["arm_ahead"]) or r["st"] == "await_swap")]
        if not cands:
            return
        if self.bnb is None:
            self.refresh_bnb()
        cands = cands[:400]
        res = C.reserves_many(cands)
        armed = []
        with self.lk_pend:
            for p in cands:
                r = self.pending.get(p)
                if not r:
                    continue
                rr = res.get(p)
                liq = 2.0 * (rr[0] if r["q_is0"] else rr[1]) / 1e18 * self.qusd(r["quote"]) if rr else 0.0
                if r["st"] == "await_swap" or liq >= CFG["arm_liq"]:
                    r["armed"] = True
                    r["arm_liq"] = round(liq)
                    armed.append(p)
                else:
                    r["arm_skip"] = True
            self.dirty_pending = True
        if armed:
            self._refresh_sets()
            log.info(f"ARMED {len(armed)} pair(s) for fast entry: {[(p, self.pending.get(p, {}).get('arm_liq')) for p in armed]}")
            self.cnt("armed_total", len(armed))
            head = rpcx.block_number()
            for p in armed:   # pre-warm the first-24h tax scan so the trigger only needs a few blocks of logs
                self.beat()
                try:
                    with self.lk_pend:
                        if p in self.pending and self.pending[p]["st"] == "wait":
                            self.deep_scan(p, head)
                except Exception as e:
                    log.warning(f"pre-warm {p} failed {e!r}")

    # ---------- 2) 24h birthday checks (timer path, also fallback for the WS path) ----------
    def fast_owned(self, p, r, now):
        return bool(r.get("armed")) and self.ws_ok() and now - (r["cts"] + CFG["entry_age_s"]) < CFG["fast_owned_s"]

    def due_pairs(self, now):
        return [p for p, r in self.pending.items() if r["st"] in ("wait", "await_swap") and now >= r["cts"] + CFG["entry_age_s"]
                and now >= r.get("next", 0) and not self.fast_owned(p, r, now)]

    def check(self):
        now = time.time()
        with self.lk_pend:
            due = self.due_pairs(now)
        if not due:
            return
        self.refresh_bnb()
        due = due[:400]
        res = C.reserves_many(due)
        deep, cheap = [], []
        with self.lk_pend:
            for p in due:
                r = self.pending.get(p)
                if r is None:
                    continue
                rr = res.get(p)
                if not rr:
                    self.finish(p, "no_reserves", {})
                    continue
                rq = rr[0] if r["q_is0"] else rr[1]
                liq_now = 2.0 * rq / 1e18 * self.qusd(r["quote"])
                late = now - (r["cts"] + CFG["entry_age_s"]) > CFG["hist_lag"] and r["st"] == "wait"
                if late:
                    r["late"] = True
                    self.cnt("late_checks_after_downtime")
                gate = CFG["late_gate_liq"] if late else CFG["prefilter_liq"]
                if liq_now < gate and r["st"] == "wait":
                    cheap.append((p, dict(r), liq_now, late))
                    self.finish(p, "liq_lt_100k_now_late" if late else "liq_lt_100k_now", dict(liq_now=round(liq_now)), quiet=True)
                    continue
                r["liq_now"] = liq_now
                deep.append(p)
            self.dirty_pending = True
        if cheap:
            self.record_cheap(cheap)
        if deep:
            log.info(f"birthday batch: due={len(due)} deep_eval={len(deep)} (rest liq<$100k) BNB=${self.bnb:.2f}")
        for p in deep:
            self.beat()
            with self.lk_pend:
                if p not in self.pending:
                    continue
                try:
                    with deadline(CFG["op_timeout"]["deep"]):
                        self.deep_eval(p)
                except Exception as e:
                    if p not in self.pending:
                        continue
                    log.warning(f"deep_eval {p} error {e!r}; retry later")
                    self.pending[p]["next"] = time.time() + 120
                    self.pending[p]["errs"] = self.pending[p].get("errs", 0) + 1
                    if self.pending[p]["errs"] > 15:
                        self.finish(p, "eval_error", dict(err=str(e)[:200]))
                self.dirty_pending = True
        self._refresh_sets()

    def finish(self, p, why, info, quiet=False):
        r = self.pending.pop(p, None)
        self.cnt("reject_" + why if why != "ENTER" else "entered")
        self.deep.pop(p, None)
        self.dirty_pending = True
        if not quiet:
            rec = dict(t=time.time(), t7=f7(time.time()), pair=p, base=r and r["base"], quote=r and r["quote"],
                       created7=r and f7(r["cts"]), result=why, armed=bool(r and r.get("armed")), **info)
            jappend(EVALS, rec)
            log.info(f"EVAL {p} {info.get('sym','')} -> {why} {json.dumps({k: v for k, v in info.items() if k not in ('holders',)}, default=float)[:400]}")
        else:
            self.cnt("evaluated_total")

    def record_cheap(self, items):
        try:
            meta = C.token_meta([r["base"] for _, r, _, _ in items])
        except Exception:
            meta = {}
        with self.lk_led:
            lst = self.st.setdefault("cheap_rejects", [])
            for p, r, liq, late in items:
                lst.append(dict(t=int(time.time()), time_7=f7(time.time()), symbol=(meta.get(r["base"]) or {}).get("sym", "?"),
                                token=r["base"], pair=p, liq_usd=round(liq), late=late, created_7=f7(r["cts"])))
            del lst[:-40]

    def deep_scan(self, p, head, expect_blk=None):
        """Incremental first-24h tax / first-post-24h-swap scan of pair logs up to `head` (same math as r1-paper)."""
        r = self.pending[p]
        bday = r["cts"] + CFG["entry_age_s"]
        d = self.deep.get(p) or dict(scanned=r["cb"] - 1, last_sync=None, b_tax=[], s_tax=[], n_sw24=0,
                                     first_post=None, buyers=[])
        if head <= d["scanned"]:
            return d
        for i in range(10):
            logs = rpcx.get_logs(p, [[C.SWAP, C.SYNC]], d["scanned"] + 1, head)
            if expect_blk is None or any(int(l["blockNumber"], 16) == expect_blk and l["topics"][0] == C.SWAP for l in logs):
                break
            time.sleep(0.4)   # node has not indexed the trigger block yet
        else:
            raise RuntimeError(f"trigger swap at block {expect_blk} not visible via getLogs yet")
        last_sync = d["last_sync"]
        for l in logs:
            tp = l["topics"][0]
            w = l["data"][2:]
            ts = int(l.get("blockTimestamp") or "0x0", 16)
            if tp == C.SYNC:
                last_sync = [int(w[0:64], 16), int(w[64:128], 16)]
                if ts >= bday - 60:
                    d.setdefault("post_syncs", []).append([int(l["blockNumber"], 16), ts] + last_sync)
                continue
            if tp != C.SWAP or last_sync is None:
                continue
            a0i, a1i, a0o, a1o = (int(w[i:i + 64], 16) for i in range(0, 256, 64))
            r0, r1 = last_sync
            if r["q_is0"]:
                rq, rt, qi, ti, qo, to_ = r0, r1, a0i, a1i, a0o, a1o
            else:
                rq, rt, qi, ti, qo, to_ = r1, r0, a1i, a0i, a1o, a0o
            is_buy = qi > 0 and to_ > 0
            is_sell = (not is_buy) and ti > 0 and qo > 0
            if not (rq > 0 and rt > 0 and (is_buy or is_sell)):
                continue
            if ts >= bday:
                if d["first_post"] is None:
                    d["first_post"] = dict(blk=int(l["blockNumber"], 16), ts=ts, rq=rq, rt=rt,
                                           tx=l["transactionHash"], side="buy" if is_buy else "sell")
                if is_buy:
                    d["buyers"] = (d["buyers"] + ["0x" + l["topics"][2][-40:]])[-12:]
                continue
            d["n_sw24"] += 1
            if is_buy:
                d["buyers"] = (d["buyers"] + ["0x" + l["topics"][2][-40:]])[-12:]
            rq_pre = rq - qi + qo
            rt_pre = rt + ti - to_
            if rq_pre <= 0 or rt_pre <= 0:
                continue
            if is_buy:
                exp_b = rt_pre * (qi * 0.9975) / (rq_pre + qi * 0.9975)
                if exp_b > 0 and to_ <= exp_b * 1.02:
                    d["b_tax"].append(max(0.0, 1.0 - to_ / exp_b))
            else:
                exp_s = rq_pre * (ti * 0.9975) / (rt_pre + ti * 0.9975)
                if exp_s > 0 and qo <= exp_s * 1.02:
                    d["s_tax"].append(max(0.0, 1.0 - qo / exp_s))
        d["last_sync"] = last_sync
        d["scanned"] = head
        d["post_syncs"] = d.get("post_syncs", [])[-5000:]
        d["b_tax"] = d["b_tax"][-4000:]
        d["s_tax"] = d["s_tax"][-4000:]
        self.deep[p] = d
        self.dirty_pending = True
        return d

    def deep_eval(self, p, head=None, expect_blk=None, trig=None):
        r = self.pending[p]
        bday = r["cts"] + CFG["entry_age_s"]
        if head is None:
            head = rpcx.block_number()
        tm = {}
        t0 = time.time()
        d = self.deep_scan(p, head, expect_blk)
        tm["scan"] = round(time.time() - t0, 2)
        btax, stax = med_tax(list(d["b_tax"])), med_tax(list(d["s_tax"]))
        base_info = dict(btax=round(btax, 4), stax=round(stax, 4), n_btax=len(d["b_tax"]), n_stax=len(d["s_tax"]),
                         n_swaps_24h=d["n_sw24"], liq_now=round(r.get("liq_now", 0)))
        if d["first_post"] is None:
            if time.time() > bday + CFG["await_swap_max"]:
                self.finish(p, "no_post24_swap", base_info)
            else:
                if r["st"] != "await_swap":
                    log.info(f"await first post-24h swap {p} {base_info}")
                r["st"] = "await_swap"
                r["next"] = time.time() + 60
            return
        fp = d["first_post"]
        liq = 2.0 * fp["rq"] / 1e18 * self.qusd(r["quote"])
        t0 = time.time()
        meta = C.token_meta([r["base"]])[r["base"]]
        tm["meta"] = round(time.time() - t0, 2)
        info = dict(base_info, sym=meta["sym"], decimals=meta["decimals"], liq_at_first_post24=round(liq),
                    first_post24_7=f7(fp["ts"]), first_post24_blk=fp["blk"], path="ws" if trig else "timer", timing_s=tm)
        if liq < CFG["liq_min"]:
            return self.finish(p, "liq_lt_200k", info)
        if not (btax <= CFG["tax_eps"] and stax <= CFG["tax_eps"]):
            return self.finish(p, "tax_nonzero", info)
        if meta["decimals"] is None:
            return self.finish(p, "no_decimals", info)
        t0 = time.time()
        hp = self.honeypot(p, r, d, meta)
        tm["honeypot"] = round(time.time() - t0, 2)
        info["honeypot"] = hp
        if not hp["pass"]:
            return self.finish(p, "honeypot_fail", info)
        lag = time.time() - fp["ts"]
        info["lag_s"] = round(lag, 2)
        if lag <= CFG["live_lag"]:
            self.enter(p, r, meta, info, fp, trig=trig)
        elif lag <= CFG["hist_lag"]:
            fill = [x for x in d.get("post_syncs", []) if x[0] <= fp["blk"] + 2]
            if not fill:
                return self.finish(p, "missed_downtime_eligible", info)
            info["fill"] = "historical blk+2"
            self.enter(p, r, meta, info, fp, hist=dict(sync=fill[-1], after=[x for x in d["post_syncs"] if x[0] > fill[-1][0]]))
        else:
            self.cnt("missed_downtime_eligible_total")
            return self.finish(p, "missed_downtime_eligible", info)
        self.finish(p, "ENTER", info)
        self._refresh_sets()

    def honeypot(self, p, r, d, meta):
        out = dict(pass_=True)
        base = r["base"]
        if base.lower() in load_blacklist():          # đã xác nhận honeypot/rug trước đó
            return {"pass": False, "reason": "blacklisted", "behavioral": None, "contract": None}
        res = C.reserves_many([p])[p]
        rq, rt = (res[0], res[1]) if r["q_is0"] else (res[1], res[0])
        amt = max(1, rt // 1000)
        try:
            ro = C.amounts_out(amt, [base, r["quote"]])[-1]
            mine = C.sell_quote(rq, rt, amt)
            out["router_vs_amm"] = round(ro / mine, 6) if mine else None
        except Exception as e:
            out["router_err"] = str(e)[:120]
        # --- Tiêu chí CHÍNH: hành vi bán THẬT on-chain (contract không giả được) ---
        # Honeypot đời mới "né mô phỏng": qua mọi eth_call rồi chặn giao dịch thật.
        # Nên ta nhìn sự thật đã settle on-chain: đã có bao nhiêu VÍ KHÁC NHAU bán được.
        try:
            bh = hpfilter.check(p, base_is_token0=not r["q_is0"],
                                min_buys=CFG.get("hp_min_buys", 8),
                                ratio_floor=CFG.get("hp_sell_ratio_floor", 0.06), log=log)
        except Exception as e:
            bh = dict(pass_=None, verdict="scan_error", err=str(e)[:120])
            bh["pass"] = None
        out["behavioral"] = bh
        # --- Quét bytecode: CHẶN CỨNG nếu proxy/upgradeable (logic có thể biến thành
        # honeypot sau khi mua). Cờ mềm (blacklist/fee/mint...) chỉ ghi nhận để chấm điểm.
        try:
            cs = contract_scan.scan(base)
        except Exception as e:
            cs = dict(hard_block=False, reasons=[f"scan_err:{str(e)[:60]}"], flags={}, score=0)
        out["contract"] = cs
        # --- Phụ: mô phỏng transfer (chỉ bắt honeypot "cứng"; KHÔNG tin với loại né-sim).
        # Chỉ dùng làm cứu cánh khi hành vi thiếu dữ liệu (token quá mới/ít giao dịch).
        dummy = "0x" + "%040x" % random.getrandbits(160)
        ok_b, why_b = C.sim_transfer(base, p, dummy, max(1, rt // 10000))
        out["buy_path"] = why_b if not ok_b else "ok"
        tested = succ = 0
        holders = []
        skip = {p, C.ROUTER, "0x0000000000000000000000000000000000000000"}
        for h in reversed(list(dict.fromkeys(d["buyers"]))):
            if h in skip or tested >= 4:
                continue
            try:
                bal = C.balance_of(base, h)
            except Exception:
                continue
            if bal <= 0:
                continue
            ok, why = C.sim_transfer(base, h, p, max(1, bal // 2))
            tested += 1
            succ += ok
            holders.append(dict(h=h, ok=ok, why=why[:80]))
        out.update(sell_tested=tested, sell_ok=succ, holders=holders)
        sim_fail = (tested > 0 and succ == 0)
        # LƯU Ý: proxy/upgradeable KHÔNG chặn cứng nữa — nhiều token thật (Binance-Peg
        # USDC/DOGE/BTCB, OZ upgradeable) là proxy. Chỉ ghi nhận cs["hard_block"] làm cờ.
        # Bộ lọc HÀNH VI (tỉ lệ bán) mới là cổng chính.
        if bh.get("pass") is False:
            out["pass"] = False                    # hành vi: honeypot rõ ràng (không ai bán được)
            out["reason"] = bh.get("verdict")
            add_blacklist(base, "behavioral:" + str(bh.get("verdict")))
        elif bh.get("pass") is True:
            out["pass"] = True                     # có ví thật bán được = sự thật on-chain
            out["reason"] = "behavioral_sellable"
        else:
            out["pass"] = not sim_fail             # thiếu dữ liệu hành vi -> dựa mô phỏng như cũ
            out["reason"] = f"{bh.get('verdict')}+sim_{'fail' if sim_fail else 'ok'}"
        out.pop("pass_")
        return out

    # ---------- 2b) WS entry worker ----------
    def entry_worker(self):
        last_blk = {}
        while True:
            self.last_entry_beat = time.time()
            try:
                ev = self.entry_q.get(timeout=1.0)
            except queue.Empty:
                continue
            p, blk, bts, recv_t = ev
            if blk <= last_blk.get(p, 0):
                continue
            last_blk[p] = blk
            try:
                self.fast_entry(p, blk, bts, recv_t)
            except Exception as e:
                log.error(f"fast_entry {p} error {e!r}\n{traceback.format_exc()[-600:]}")
                with self.lk_pend:
                    if p in self.pending:
                        self.pending[p]["next"] = time.time() + 30   # let the timer path retry soon
                        self.pending[p]["armed"] = False
                        self.dirty_pending = True
                self._refresh_sets()

    def fast_entry(self, p, blk, bts, recv_t):
        t_trig = time.time()
        with self.lk_pend:
            waited = time.time() - t_trig
            if waited > 0.5:
                log.info(f"fast_entry waited {waited:.2f}s for the pending lock")
            r = self.pending.get(p)
            if not r or r["st"] not in ("wait", "await_swap"):
                return
            if bts < r["cts"] + CFG["entry_age_s"]:
                return
            if r.get("trig_blk", 0) >= blk:
                return
            r["trig_blk"] = blk
            self.cnt("ws_entry_triggers")
            self.refresh_bnb()
            rr = C.reserves_many([p])[p]
            if not rr:
                self.finish(p, "no_reserves", {})
                self._refresh_sets()
                return
            liq_now = 2.0 * (rr[0] if r["q_is0"] else rr[1]) / 1e18 * self.qusd(r["quote"])
            if liq_now < CFG["prefilter_liq"] and r["st"] == "wait":
                self.finish(p, "liq_lt_100k_now", dict(liq_now=round(liq_now), path="ws"))
                self._refresh_sets()
                return
            r["liq_now"] = liq_now
            log.info(f"WS entry trigger {p} swap blk={blk} recv_lag={recv_t - self.block_time(blk, bts):.2f}s liq_now=${liq_now:,.0f}")
            self.deep_eval(p, head=blk, expect_blk=blk, trig=dict(blk=blk, bts=bts, recv_t=recv_t, t_trig=t_trig))
            self.dirty_pending = True
        self._refresh_sets()

    # ---------- 3) paper entry ----------
    def enter(self, p, r, meta, info, fp, hist=None, trig=None):
        self.refresh_bnb()
        t_dec = time.time()
        mpe = None
        if hist:
            blk, t_fill, r0h, r1h = hist["sync"]
            res = (r0h, r1h)
        else:
            fb = self.cur_head() + CFG["fill_blocks"]
            mpe = self.mp_entry_fill(r, fp, trig, fb)
            if mpe:
                fb = mpe["fill_blk"]
                info["path"] = "mempool"
            self.wait_head(fb)
            rmap, blk = self.reserves_fill([p], fb)
            res = rmap[p]
            t_fill = None
        rq_raw, rt_raw = (res[0], res[1]) if r["q_is0"] else (res[1], res[0])
        rq, rt = rq_raw / 1e18, rt_raw / 10 ** meta["decimals"]
        qu = self.qusd(r["quote"])
        mid = rq / rt * qu
        now = t_fill or time.time()
        if not hist:
            old = self.cur_res.get(p)
            if old is None or blk >= old[2]:
                self.cur_res[p] = (res[0], res[1], blk)
        entry_path = "catchup" if hist else ("mempool" if (not hist and mpe) else ("ws" if trig else "timer"))
        sig = dict(pair=p, base=r["base"], quote=r["quote"], sym=meta["sym"], decimals=meta["decimals"],
                   q_is0=r["q_is0"], created7=f7(r["cts"]), t_signal=fp["ts"], t_entry=now, entry_blk=blk,
                   entry_mid=mid, liq_entry=2 * rq * qu, info={k: v for k, v in info.items() if k != "honeypot"})
        with self.lk_led:
            self.st["signals"].append(sig)
            for key, L in self.st["ledgers"].items():
                size = L["size"]
                if L["trade_cash"] < size - 1e-9:
                    L["skipped_no_cash"] += 1
                    log.info(f"[${key}] SKIP {meta['sym']} no cash ({L['trade_cash']:.2f})")
                    continue
                q = size / qu
                tokens = C.buy_tokens(rq, rt, q) * (1.0 - CFG["xslip"])
                self.take_gas(L, CFG["gas"] * 2)
                L["trade_cash"] -= size
                pos = dict(pair=p, base=r["base"], quote=r["quote"], sym=meta["sym"], decimals=meta["decimals"],
                           q_is0=r["q_is0"], size=size, tokens=tokens, t_entry=now, entry_blk=blk, entry_mid=mid,
                           entry_px_eff=size / tokens if tokens else None, peak=mid, last_mid=mid,
                           last_val=C.sell_quote(rq, rt, tokens) * (1 - CFG["xslip"]) * qu, last_t=now,
                           liq_entry=2 * rq * qu, gas_buy=CFG["gas"] * 2, t_signal=fp["ts"])
                L["open"].append(pos)
                pos["last_blk"] = blk
                if self.feed and p in self.feed.active:
                    pos["ws_cov"] = self.feed.epoch   # pool already streamed (was armed)
                if hist:
                    pos["hist_fill"] = True
                pos["entry_path"], pos["entry_fill_off"] = entry_path, blk - fp["blk"]
                if not hist and mpe:
                    pos["entry_mp"] = mpe
                log.info(f"[${key}] PAPER BUY {meta['sym']} {r['base']} size=${size} mid=${mid:.6g} "
                         f"tokens={tokens:.6g} liq=${2*rq*qu:,.0f} cash={L['trade_cash']:.2f} fill_blk={blk}"
                         f"{' (historical fill ' + f7(now) + ')' if hist else ''}")
                if hist and hist["after"]:
                    ex = self.replay(pos, hist["after"])
                    if ex:
                        self.close(key, pos, ex[0], ex[1], t_exit=ex[2], src="catchup")
            self.open_set = frozenset(x["pair"] for L in self.st["ledgers"].values() for x in L["open"])
        if not hist:
            bt = self.block_time(fp["blk"], float(fp["ts"]))
            fbt = self.block_time(blk)
            self.record_latency("entry", dict(
                sym=meta["sym"], pair=p, path=entry_path, trig_blk=fp["blk"], trig_block_time=bt,
                mp_hash=mpe and mpe["hash"], mp_lead_head_s=mpe and mpe.get("lead_head_s"),
                mp_lead_block_s=mpe and mpe.get("lead_block_s"), mp_head_done=mpe and mpe.get("head_done"),
                recv_lag_s=round(trig["recv_t"] - bt, 3) if trig else None,
                decision_lat_s=round(t_dec - bt, 3),
                checks_s=round(t_dec - trig["t_trig"], 3) if trig else None, timing_s=info.get("timing_s"),
                fill_blk=blk, fill_delay_s=round(fbt - bt, 3) if fbt else None, blocks_after_trigger=blk - fp["blk"]))
        self.last_dash = 0
        self.save_st()
        self._refresh_sets()
        if not hist:   # LIVE acts on fresh signals only (never on historical catch-up replays)
            try:
                self.live.try_buy(p, r, meta, rq_raw, rt_raw, qu, mid, blk)
            except Exception as e:
                log.warning(f"[LIVE] buy hook failed {e!r}")

    def take_gas(self, L, g):
        if L["fee_cash"] >= g:
            L["fee_cash"] -= g
        else:
            need = g - L["fee_cash"]
            L["fee_short"] += need
            L["fee_cash"] = 0.0
            L["trade_cash"] -= need

    # ---------- 4) exits ----------
    def mark(self, x, rr, blk, now):
        """Mark position from reserves (same math as r1-paper monitor/replay). Returns exit reason or None."""
        rq, rt = self._rq_rt(x, rr)
        if rt <= 0:
            return None
        qu = self.qusd(x["quote"])
        mid = rq / rt * qu
        val_gross = C.sell_quote(rq, rt, x["tokens"]) * qu
        mult = val_gross / x["size"]
        x["peak"] = max(x["peak"], mid)
        x["last_mid"], x["last_val"], x["last_t"] = mid, val_gross * (1 - CFG["xslip"]), now
        x["last_blk"] = max(x.get("last_blk") or 0, blk)
        x["max_mult"] = max(x.get("max_mult", 0), mid / x["entry_mid"] if x["entry_mid"] else 0)
        if now >= x["t_entry"] + CFG["maxhold"]:
            return "maxhold"
        if mult <= 1.0 - CFG["sl"]:
            return "stop"
        if mid <= x["peak"] * (1.0 - CFG["trail"]):
            return "trail"
        return None

    def on_sync(self, pair, r0, r1, blk, bts, recv_t, src="ws", txh=None):
        """Called for every Sync event of an open-position pool (exit thread)."""
        mp = None
        if txh:
            with self.lk_mp:
                mp = self.mp_pred.pop(txh, None)
            if mp and mp["pair"] != pair:
                mp = None
        now = time.time()
        trig = []
        with self.lk_led:
            for key, L in self.st["ledgers"].items():
                for x in L["open"]:
                    if x["pair"] != pair or x.get("exiting") or blk <= x.get("entry_blk", 0):
                        continue
                    if blk < (x.get("last_blk") or 0):
                        continue   # older than what a catch-up replay already processed
                    why = self.mark(x, (r0, r1), blk, now)
                    if why:
                        x["exiting"] = True
                        trig.append((key, x, why))
        if trig:
            if mp and mp["head_seen"] is not None and mp["head_seen"] < blk:
                # the pending tx that causes this trigger was seen before head N: a mempool bot sells in N+1
                self.cnt("mp_exit_confirmed")
                self.fire_exits(trig, blk, self.block_time(blk, bts), recv_t, "mempool",
                                fill_blk=max(blk, mp["head_seen"]) + CFG["mp_fill_blocks"], mp=mp)
                return
            if mp:
                self.cnt("mp_exit_seen_after_head")
            self.fire_exits(trig, blk, self.block_time(blk, bts), recv_t, src)
        elif mp:
            self.cnt("mp_pred_false_mined")   # predicted SL/trail, but the mined state did not trigger R1
            log.info(f"mempool exit prediction NOT confirmed {mp['sym']} tx={txh} blk={blk} pred={mp['whys']}")

    def fire_exits(self, trig, trig_blk, trig_bt, recv_t, src, fill_blk=None, mp=None):
        t_dec = time.time()
        head = self.feed.head if self.ws_ok() else trig_blk
        fb = fill_blk if fill_blk is not None else max(trig_blk, head) + CFG["fill_blocks"]
        self.wait_head(fb)
        pairs = sorted({x["pair"] for _, x, _ in trig})
        try:
            res, used = self.reserves_fill(pairs + [C.WBNB_USDT_PAIR], fb)
        except Exception as e:
            log.error(f"exit fill read failed {e!r}; will retry on next event")
            with self.lk_led:
                for _, x, _ in trig:
                    x.pop("exiting", None)
            return
        fbt = self.block_time(used)
        with self.lk_led:
            if res.get(C.WBNB_USDT_PAIR):
                self.bnb = C.bnb_usd(res[C.WBNB_USDT_PAIR])
            for key, x, why in trig:
                L = self.st["ledgers"][key]
                if not any(y is x for y in L["open"]):
                    continue
                rr = res.get(x["pair"])
                if not rr:
                    x.pop("exiting", None)
                    continue
                tr = self.close(key, x, why, rr, src=src)
                tr["exit_trig_blk"], tr["exit_fill_blk"] = trig_blk, used
                tr["exit_fill_off"] = used - trig_blk
                lead = self.mp_lead(mp, trig_blk, trig_bt) if mp else {}
                if mp:
                    tr["exit_mp"] = dict(lead, hash=mp["hash"], head_seen=mp["head_seen"], pred=mp["whys"])
                self.record_latency("exit", dict(
                    sym=x["sym"], ledger=key, reason=why, src=src, path=src, trig_blk=trig_blk, trig_block_time=trig_bt,
                    recv_lag_s=round(recv_t - trig_bt, 3) if (recv_t and trig_bt) else None,
                    decision_lat_s=round((mp["t_seen"] if mp else t_dec) - trig_bt, 3) if trig_bt else None,
                    fill_blk=used, fill_delay_s=round(fbt - trig_bt, 3) if (fbt and trig_bt) else None,
                    blocks_after_trigger=used - trig_blk, ret_pct=round(tr["ret"] * 100, 2),
                    mp_hash=mp and mp["hash"], **lead))
            self.open_set = frozenset(y["pair"] for L in self.st["ledgers"].values() for y in L["open"])
        self.last_dash = 0
        self.save_st()
        self._refresh_sets()

    def replay(self, x, syncs):
        """Walk historical Sync states (blk, ts, r0, r1) after the last mark. Returns (why, fill_reserves, ts) or None."""
        qu = self.qusd(x["quote"])
        for k, (blk, ts, r0, r1) in enumerate(syncs):
            rq, rt = self._rq_rt(x, (r0, r1))
            if rt <= 0:
                continue
            mid = rq / rt * qu
            mult = C.sell_quote(rq, rt, x["tokens"]) * qu / x["size"]
            x["peak"] = max(x["peak"], mid)
            x["max_mult"] = max(x.get("max_mult", 0), mid / x["entry_mid"])
            x["last_blk"] = blk
            x["last_mid"], x["last_val"] = mid, mult * x["size"] * (1 - CFG["xslip"])
            why = None
            if ts >= x["t_entry"] + CFG["maxhold"]:
                why = "maxhold"
            elif mult <= 1.0 - CFG["sl"]:
                why = "stop"
            elif mid <= x["peak"] * (1.0 - CFG["trail"]):
                why = "trail"
            if why:
                fill = [y for y in syncs[k:] if y[0] <= blk + 2][-1]
                return why, (fill[2], fill[3]), fill[1]
        return None

    def catchup(self, head, thresh, why_log=""):
        """Replay Sync logs (NodeReal first) for positions not marked for > thresh blocks."""
        with self.lk_led:
            todo = [(key, x) for key, L in self.st["ledgers"].items() for x in L["open"]
                    if x.get("last_blk") is not None and head - x["last_blk"] > thresh and not x.get("exiting")]
        by_pair = {}
        for key, x in todo:
            by_pair.setdefault((x["pair"], x["last_blk"]), []).append((key, x))
        for (pair, lb), items in by_pair.items():
            logs = logs_pref_nr(pair, [C.SYNC], lb + 1, head)
            syncs = [[int(l["blockNumber"], 16), int(l.get("blockTimestamp") or "0x0", 16),
                      int(l["data"][2:66], 16), int(l["data"][66:130], 16)] for l in logs]
            with self.lk_led:
                for key, x in items:
                    if not any(y is x for y in self.st["ledgers"][key]["open"]) or x.get("exiting"):
                        continue
                    self.cnt("catchup_replays")
                    log.info(f"[${key}] catch-up replay {x['sym']} {len(syncs)} syncs over {head-lb} blocks {why_log}")
                    ex = self.replay(x, syncs)
                    if ex:
                        tr = self.close(key, x, ex[0], ex[1], t_exit=ex[2], src="catchup")
                        self.cnt("catchup_exits")
                    else:
                        x["last_blk"] = head
                self.open_set = frozenset(y["pair"] for L in self.st["ledgers"].values() for y in L["open"])
        if todo:
            self.save_st()
            self._refresh_sets()

    def poll_once(self):
        """HTTP fallback when WS is unhealthy: per-block reserves for open pairs."""
        if not self.open_set:
            return
        head = rpcx.block_number()
        self.catchup(head, CFG["catchup_blocks"], "(poll fallback)")
        pairs = sorted(self.open_set)
        if not pairs:
            return
        res = C.reserves_many(pairs + [C.WBNB_USDT_PAIR])
        self.n_polls += 1
        now = time.time()
        trig = []
        with self.lk_led:
            self.bnb = C.bnb_usd(res[C.WBNB_USDT_PAIR])
            for key, L in self.st["ledgers"].items():
                for x in L["open"]:
                    rr = res.get(x["pair"])
                    if not rr or x.get("exiting"):
                        continue
                    why = self.mark(x, rr, head, now)
                    if why:
                        x["exiting"] = True
                        trig.append((key, x, why))
        if trig:
            self.fire_exits(trig, head, self.block_time(head), None, "poll")

    def exit_worker(self):
        last_poll = last_stale = 0.0
        while True:
            self.last_worker_beat = time.time()
            try:
                try:
                    ev = self.exit_q.get(timeout=0.25)
                except queue.Empty:
                    ev = None
                if ev:
                    kind = ev[0]
                    if kind == "sync":
                        _, pair, r0, r1, blk, bts, recv_t, txh = ev
                        self.on_sync(pair, r0, r1, blk, bts, recv_t, txh=txh)
                    elif kind == "head":
                        _, n, bt, recv_t = ev
                        if self.exit_q.qsize() < 50:   # skip stale heads under backlog
                            self.on_head_worker(n, bt)
                    elif kind == "subscribed":
                        info = ev[1]
                        if self.open_set & info["addrs"]:
                            self.catchup(info["head"] or rpcx.block_number(), 0, "(ws subscribed)")
                            with self.lk_led:
                                for L in self.st["ledgers"].values():
                                    for x in L["open"]:
                                        if x["pair"] in info["addrs"]:
                                            x["ws_cov"] = info["epoch"]
                    elif kind == "disconnected":
                        self.cnt("ws_disconnects")
                now = time.time()
                if self.open_set and not self.ws_ok() and now - last_poll >= CFG["poll_sec"]:
                    last_poll = now
                    self.poll_once()
                if self.open_set and self.ws_ok() and now - last_stale >= 5:
                    last_stale = now
                    with self.lk_led:
                        stale = any(self.feed.head - (x.get("last_blk") or 0) > CFG["catchup_blocks"]
                                    for L in self.st["ledgers"].values() for x in L["open"] if not x.get("exiting"))
                    if stale:
                        self.catchup(self.feed.head, CFG["catchup_blocks"], "(stale mark)")
            except Exception as e:
                log.error(f"exit worker error {e!r}\n{traceback.format_exc()[-800:]}")
                time.sleep(1)

    def on_head_worker(self, n, bt):
        now = time.time()
        trig = []
        ep = self.feed.epoch if self.feed else -1
        with self.lk_led:
            for key, L in self.st["ledgers"].items():
                for x in L["open"]:
                    if x.get("exiting"):
                        continue
                    if x.get("ws_cov") == ep and self.feed and x["pair"] in self.feed.active:
                        x["last_blk"] = max(x.get("last_blk") or 0, n - 1)
                    if now >= x["t_entry"] + CFG["maxhold"]:
                        x["exiting"] = True
                        trig.append((key, x, "maxhold"))
        if trig:
            self.fire_exits(trig, n, bt, None, "ws-head")

    # ---------- WS callbacks (WS thread; must be fast) ----------
    def _ws_head(self, n, bt, recv_t):
        self.lat_ws_head.append(recv_t - bt)
        self.exit_q.put(("head", n, bt, recv_t))

    def _ws_log(self, l, recv_t):
        a = l["address"].lower()
        tp = l["topics"][0]
        blk = int(l["blockNumber"], 16)
        bts = float(int(l.get("blockTimestamp") or "0x0", 16))
        bt = self.feed.block_time(blk) or bts
        if bt:
            self.lat_ws_log.append(recv_t - bt)
        if tp == C.SYNC:
            w = l["data"][2:]
            r0, r1 = int(w[0:64], 16), int(w[64:128], 16)
            if a == C.WBNB_USDT_PAIR and r1:
                self.bnb = r0 / r1
            elif a in self.open_set or a in self.armed_set:
                old = self.cur_res.get(a)
                if old is None or blk >= old[2]:
                    self.cur_res[a] = (r0, r1, blk)
            if a in self.open_set:
                self.exit_q.put(("sync", a, r0, r1, blk, bts, recv_t, (l.get("transactionHash") or "").lower()))
        elif tp == C.SWAP and a in self.armed_set:
            self.entry_q.put((a, blk, bts, recv_t))

    def _ws_event(self, kind, info):
        if kind in ("pairs_subscribed", "disconnected"):
            self.scan_kick = True    # (re)subscribed or dropped: run an HTTP scan soon to close any gap (from last_block)
        if kind == "pairs_subscribed":
            return
        self.exit_q.put((kind, info))

    # ---------- mempool (R1-fast-mempool) ----------
    def _mp_swap(self, ev):
        """consumer callback (mempool WS thread; must be fast): decoded pending swap on an open or armed pair."""
        pair = ev["pair"]
        ev["head_seen"] = self.feed.head if self.ws_ok() else None
        kinds = [k for k, S in (("open", self.open_set), ("armed", self.armed_set)) if pair in S]
        if not kinds:
            return
        self.mp_hits.append(dict(t7=f7(ev["t_seen"]), kind="+".join(kinds), pair=pair, hash=ev["hash"], fn=ev["fn"],
                                 side=ev["kind"], head_seen=ev["head_seen"], src=ev["src"]))
        for k in kinds:
            self.cnt("mp_hits_" + k)
        if "open" in kinds:
            self.mp_q.put(ev)
        if "armed" in kinds:
            self.mp_pre_q.put(ev)

    def mp_lead(self, mp, blk, bt):
        """Pending lead time vs the head of the including block (box receive time) and vs its block time."""
        hr = self.feed.head_recv.get(blk) if self.feed else None
        return dict(mp_lead_head_s=round(hr - mp["t_seen"], 3) if hr else None,
                    mp_lead_block_s=round(bt - mp["t_seen"], 3) if bt else None,
                    lead_head_s=round(hr - mp["t_seen"], 3) if hr else None)

    def would_trigger(self, x, rr):
        """Pure version of mark(): would reserves rr hit SL or trail for position x? (no state change)"""
        rq, rt = self._rq_rt(x, rr)
        if rt <= 0:
            return None
        qu = self.qusd(x["quote"])
        mid = rq / rt * qu
        mult = C.sell_quote(rq, rt, x["tokens"]) * qu / x["size"]
        if mult <= 1.0 - CFG["sl"]:
            return "stop"
        if mid <= max(x["peak"], mid) * (1.0 - CFG["trail"]):
            return "trail"
        return None

    def mp_reserves(self, pair):
        rr = self.cur_res.get(pair)
        if rr:
            return rr[0], rr[1]
        self.cnt("mp_reserves_http")
        rr = C.reserves_many([pair])[pair]
        return rr

    def mp_worker(self):
        """Exit predictions: simulate pending swaps on open pairs; register txs whose result would hit SL/trail."""
        while True:
            self.last_mp_beat = time.time()
            try:
                now = time.time()
                with self.lk_mp:
                    old = [h for h, m in self.mp_pred.items() if now - m["t_pred"] > CFG["mp_pred_ttl"]]
                    for h in old:
                        self.mp_pred.pop(h, None)
                if old:
                    self.cnt("mp_pred_expired", len(old))
                try:
                    ev = self.mp_q.get(timeout=1.0)
                except queue.Empty:
                    continue
                self.mp_predict(ev)
            except Exception as e:
                log.error(f"mp worker error {e!r}\n{traceback.format_exc()[-600:]}")
                time.sleep(1)

    def mp_predict(self, ev):
        """Simulate one pending swap on an open pair; register it if the post-swap state would hit SL/trail."""
        pair = ev["pair"]
        if ev["head_seen"] is None:
            self.cnt("mp_exit_skip_ws_down")
            return None
        with self.lk_led:
            xs = [x for L in self.st["ledgers"].values() for x in L["open"] if x["pair"] == pair and not x.get("exiting")]
        if not xs:
            return None
        rr = self.mp_reserves(pair)
        if not rr:
            return None
        x0 = xs[0]
        token0 = x0["quote"] if x0["q_is0"] else x0["base"]
        sim = MP.simulate_hop(ev, pair, rr[0], rr[1], token0)
        if sim is None:
            self.cnt("mp_unsimulated")
            return None
        self.cnt("mp_simulated")
        if sim["would_revert"]:
            self.cnt("mp_sim_would_revert")
            return None
        with self.lk_led:
            whys = {k: self.would_trigger(x, (sim["r0"], sim["r1"])) for k, x in
                    ((str(int(x["size"])), x) for x in xs)}
            rq0, rt0 = self._rq_rt(x0, rr)
            rq1, rt1 = self._rq_rt(x0, (sim["r0"], sim["r1"]))
        if not any(whys.values()):
            return None
        pred = dict(hash=ev["hash"], pair=pair, sym=x0["sym"], t_seen=ev["t_seen"], head_seen=ev["head_seen"],
                    t_pred=time.time(), whys=whys, side=ev["kind"], fn=ev["fn"],
                    sim_px_mult=round((rq1 / rt1) / (rq0 / rt0), 4) if rt1 and rt0 and rq0 else None)
        with self.lk_mp:
            self.mp_pred[ev["hash"]] = pred
        self.cnt("mp_exit_predictions")
        log.info(f"MEMPOOL exit prediction {x0['sym']} {pair} tx={ev['hash']} {ev['fn']} head_seen={ev['head_seen']} "
                 f"whys={whys} px_mult={pred['sim_px_mult']} predict_lat={time.time() - ev['t_seen']:.3f}s")
        return pred

    def mp_pre_worker(self):
        """Entry pre-checks: a pending swap on an armed pair after its 24h mark pre-runs tax / liq / honeypot."""
        while True:
            self.last_mp_pre_beat = time.time()
            try:
                try:
                    ev = self.mp_pre_q.get(timeout=1.0)
                except queue.Empty:
                    continue
                self.mp_precheck(ev)
            except Exception as e:
                log.error(f"mp pre-check error {e!r}\n{traceback.format_exc()[-600:]}")
                time.sleep(1)

    def mp_precheck(self, ev):
        p = ev["pair"]
        hrec = dict(t_seen=ev["t_seen"], head_seen=ev["head_seen"], fn=ev["fn"], side=ev["kind"])
        if ev["head_seen"] is None:
            self.cnt("mp_pre_skip_ws_down")
            return None
        t0 = time.time()
        with self.lk_pend:
            r = self.pending.get(p)
            if not r or r["st"] not in ("wait", "await_swap") or not r.get("armed"):
                return None
            if t0 < r["cts"] + CFG["entry_age_s"] - CFG["mp_entry_early_s"]:
                self.cnt("mp_pre_too_early")
                return None
            pre = r.get("mp_pre")
            if pre and t0 - pre["t_start"] < CFG["mp_pre_ttl"]:
                pre["hashes"][ev["hash"]] = hrec   # checks already (being) run for this pair: reuse
                del_keys = list(pre["hashes"])[:-50]
                for k in del_keys:
                    pre["hashes"].pop(k, None)
                self.dirty_pending = True
                return pre
            pre = dict(t_start=t0, t_start7=f7(t0), status="running", hashes={ev["hash"]: hrec})
            r["mp_pre"] = pre
            self.dirty_pending = True
            head = self.cur_head() - 3   # HTTP log nodes can lag the WS head by a block or two: never mark unindexed blocks as scanned
            d = self.deep_scan(p, head)
            btax, stax = med_tax(list(d["b_tax"])), med_tax(list(d["s_tax"]))
            first_post = d["first_post"]
            rr0 = dict(base=r["base"], quote=r["quote"], q_is0=r["q_is0"])
        self.cnt("mp_prechecks")
        res = dict(btax=round(btax, 4), stax=round(stax, 4), scan_head=head)
        if first_post is not None:
            status = "not_first_post24"   # a swap after 24h already mined: R1's trigger is that one, not this pending
        else:
            meta = C.token_meta([rr0["base"]])[rr0["base"]]
            rr = self.mp_reserves(p)
            token0 = rr0["quote"] if rr0["q_is0"] else rr0["base"]
            sim = MP.simulate_hop(ev, p, rr[0], rr[1], token0) if rr else None
            if sim and not sim["would_revert"]:
                post, res["liq_src"] = (sim["r0"], sim["r1"]), "sim_post_swap"
            else:
                post, res["liq_src"] = rr, "current_reserves"
            rq = (post[0] if rr0["q_is0"] else post[1]) if post else 0
            liq = 2.0 * rq / 1e18 * self.qusd(rr0["quote"])
            res["liq_sim"] = round(liq)
            if liq < CFG["liq_min"]:
                status = "fail_liq"
            elif not (btax <= CFG["tax_eps"] and stax <= CFG["tax_eps"]):
                status = "fail_tax"
            elif meta["decimals"] is None:
                status = "fail_decimals"
            else:
                hp = self.honeypot(p, rr0, d, meta)
                res["honeypot_pass"] = hp["pass"]
                status = "pass" if hp["pass"] else "fail_honeypot"
        head_done = self.cur_head()
        with self.lk_pend:
            pre.update(res, status=status, head_done=head_done, t_done=time.time(), dur_s=round(time.time() - t0, 3))
            self.dirty_pending = True
        self.cnt("mp_pre_" + status)
        log.info(f"MEMPOOL entry pre-check {p} tx={ev['hash']} {ev['fn']} -> {status} {res} head_seen={ev['head_seen']} "
                 f"head_done={head_done} dur={pre['dur_s']}s")
        return pre

    def mp_entry_fill(self, r, fp, trig, fb_normal):
        """Earlier fill for an entry R1 already accepted: only if the first post-24h Swap's tx was seen pending while
        head < N and the pre-checks had passed. Fill = max(N, head when pre-checks finished) + 1."""
        if not trig:
            return None
        pre = r.get("mp_pre")
        txh = (fp.get("tx") or "").lower()
        if not pre or txh not in pre.get("hashes", {}):
            if pre:
                self.cnt("mp_entry_other_tx")
            return None
        h = pre["hashes"][txh]
        if pre.get("status") != "pass" or pre.get("head_done") is None:
            self.cnt("mp_entry_pre_not_ready_or_failed")
            return None
        if h["head_seen"] is None or h["head_seen"] >= fp["blk"]:
            self.cnt("mp_entry_seen_after_head")
            return None
        fb = max(fp["blk"], pre["head_done"]) + CFG["mp_fill_blocks"]
        if fb >= fb_normal:
            self.cnt("mp_entry_no_gain")
            return None
        self.cnt("mp_entry_used")
        bt = self.block_time(fp["blk"], float(fp["ts"]))
        hr = self.feed.head_recv.get(fp["blk"]) if self.feed else None
        return dict(hash=txh, fill_blk=fb, normal_fill_blk=fb_normal, head_seen=h["head_seen"], head_done=pre["head_done"],
                    lead_head_s=round(hr - h["t_seen"], 3) if hr else None,
                    lead_block_s=round(bt - h["t_seen"], 3) if bt else None, pre_dur_s=pre.get("dur_s"))

    def mempool_block(self, counters):
        f = self.mp_feed
        c = {k[3:]: v for k, v in counters.items() if k.startswith("mp_")}
        with self.lk_mp:
            preds = [dict(sym=m["sym"], hash=m["hash"], whys=m["whys"], head_seen=m["head_seen"]) for m in self.mp_pred.values()]
        procs = list(f.proc_s) if f else []
        st = dict(self.mpc.stats)
        return dict(
            enabled=CFG["mp_enabled"], connected=bool(f and f.connected), healthy=bool(f and f.healthy()),
            endpoint=f and f.endpoint, endpoints=CFG["mp_eps"], reconnects=f and f.reconnects,
            msgs_received=f and f.n_msgs, pending_tx_per_s_60s=f.rate(60) if f else None,
            last_msg_age_s=round(time.time() - f.last_msg_t, 2) if f and f.last_msg_t else None,
            consumer=st, decoded_swaps=st.get("decoded"), watched_pairs=len(self.mpc.watch or ()),
            process_us=qstats([x * 1e6 for x in procs]),
            hits_open=c.get("hits_open", 0), hits_armed=c.get("hits_armed", 0),
            exit=dict(simulated=c.get("simulated", 0), unsimulated_middle_hop=c.get("unsimulated", 0),
                      would_revert=c.get("sim_would_revert", 0), predictions=c.get("exit_predictions", 0),
                      confirmed_used=c.get("exit_confirmed", 0), seen_after_head=c.get("exit_seen_after_head", 0),
                      false_mined=c.get("pred_false_mined", 0), expired_unmatched=c.get("pred_expired", 0),
                      live_predictions=preds),
            entry=dict(prechecks=c.get("prechecks", 0), pass_=c.get("pre_pass", 0),
                       results={k[4:]: v for k, v in c.items() if k.startswith("pre_") and k not in ("pre_skip_ws_down",)},
                       used=c.get("entry_used", 0), other_tx=c.get("entry_other_tx", 0),
                       seen_after_head=c.get("entry_seen_after_head", 0), no_gain=c.get("entry_no_gain", 0)),
            reserves_http_fallbacks=c.get("reserves_http", 0),
            recent_hits=list(reversed(self.mp_hits))[:20], recent_errors=list(f.errors) if f else [],
            tracker_sse=dict(enabled=bool(CFG["mp_tracker_sse"] and CFG["mp_tracker_sse_url"]),
                             txs=self.mp_sse and self.mp_sse.n, used=self.mp_sse and self.mp_sse.n_used,
                             missing_fields=self.mp_sse and self.mp_sse.n_missing,
                             note="used only if txs carry from/input/gas/nonce"),
            note="fill N+1 only when the triggering tx was seen pending while head < N; R1 decision itself unchanged",
        )


    # ---------- misc ----------
    def _rq_rt(self, x, rr):
        rq_raw, rt_raw = (rr[0], rr[1]) if x["q_is0"] else (rr[1], rr[0])
        return rq_raw / 1e18, rt_raw / 10 ** x["decimals"]

    def close(self, key, x, why, rr, t_exit=None, src=None):
        L = self.st["ledgers"][key]
        rq, rt = self._rq_rt(x, rr)
        qu = self.qusd(x["quote"])
        amm_out = C.sell_quote(rq, rt, x["tokens"])
        out = amm_out * (1.0 - CFG["xslip"]) * qu
        # --- Re-check lúc THOÁT: tax bán động / rug / mất thanh khoản ---
        # Router THẬT trả về bao nhiêu so với AMM lý tưởng (ratio): tax-0 => ~1;
        # owner nâng tax bán => <1; honeypot bật sau / rút LP => router revert => 0.
        # Định giá thoát theo output thật => thống kê không còn "lãi ảo" của token kẹt.
        exit_ratio, exit_note = None, None
        if x["base"].lower() in load_blacklist():      # honeypot đã xác nhận -> vốn kẹt, không bán được
            exit_ratio, exit_note = 0.0, "honeypot_blacklisted"
        else:
            try:
                router_out = C.amounts_out(x["tokens"], [x["base"], x["quote"]])[-1]
                exit_ratio = (router_out / amm_out) if amm_out > 0 else None
            except Exception as e:
                exit_ratio, exit_note = 0.0, "router_revert:" + str(e)[:60]
        if exit_ratio is not None:
            exit_ratio = max(0.0, min(1.0, exit_ratio))
            out *= exit_ratio
        liq_at_exit = 2.0 * rq / 1e18 * qu
        sellable_exit = exit_ratio is None or exit_ratio >= CFG.get("exit_sell_floor", 0.5)
        if not sellable_exit:
            why = f"{why}+rug_exit({exit_ratio:.2f})"
        self.take_gas(L, CFG["gas"])
        L["trade_cash"] += out
        now = t_exit or time.time()
        gas_used = x["gas_buy"] + CFG["gas"]
        pnl = out - x["size"] - gas_used
        x.pop("exiting", None)
        tr = dict(x, t_exit=now, hist_exit=bool(t_exit), exit_mid=rq / rt * qu if rt else 0, proceeds=out, reason=why,
                  gas_used=gas_used, pnl=pnl, ret=pnl / x["size"], hold_h=(now - x["t_entry"]) / 3600, exit_src=src,
                  exit_sell_ratio=(round(exit_ratio, 4) if exit_ratio is not None else None),
                  liq_at_exit=round(liq_at_exit), sellable_exit=sellable_exit, exit_note=exit_note)
        L["open"] = [y for y in L["open"] if y is not x]
        L["closed"].append(tr)
        try:   # flat append-only trade log for analysis (survives ledger resets)
            jappend(TRADES, dict(
                book=key, size=x["size"], symbol=x.get("sym"), token=x["base"], pair=x["pair"], quote=x["quote"],
                t_entry=x["t_entry"], t_entry_7=f7(x["t_entry"]), t_exit=now, t_exit_7=f7(now),
                hold_h=round(tr["hold_h"], 4), entry_mid=x.get("entry_mid"), exit_mid=tr["exit_mid"], tokens=x.get("tokens"),
                proceeds=round(out, 6), gas_used=round(gas_used, 6), pnl=round(pnl, 6), ret=round(tr["ret"], 6),
                reason=why, exit_src=src, entry_path=x.get("entry_path"), entry_blk=x.get("entry_blk"),
                liq_entry=x.get("liq_entry"), exit_sell_ratio=tr["exit_sell_ratio"],
                liq_at_exit=tr["liq_at_exit"], sellable_exit=sellable_exit, variant=CFG["variant"]))
        except Exception as e:
            log.warning(f"trades.jsonl append failed {e!r}")
        log.info(f"[${key}] PAPER SELL {x['sym']} reason={why} proceeds=${out:.3f} pnl=${pnl:+.3f} "
                 f"({tr['ret']*100:+.1f}%) hold={tr['hold_h']:.1f}h cash={L['trade_cash']:.2f}")
        try:   # LIVE mirrors the paper exit on the same pair (idempotent across ledgers)
            self.live.try_sell(x["pair"], rr, qu, why)
        except Exception as e:
            log.warning(f"[LIVE] sell hook failed {e!r}")
        return tr

    def equity_snapshot(self):
        rec = dict(t=time.time(), t7=f7(time.time()), bnb=self.bnb)
        with self.lk_led:
            for key, L in self.st["ledgers"].items():
                mtm = sum(x.get("last_val", x["size"]) for x in L["open"])
                rec[key] = dict(cash=round(L["trade_cash"], 4), fee=round(L["fee_cash"], 4), open=len(L["open"]),
                                equity_mtm=round(L["trade_cash"] + L["fee_cash"] + mtm, 4))
        jappend(EQUITY, rec)
        if self.live.g("live_enabled"):   # parallel live equity curve (realized PnL over time)
            try:
                self.live.snapshot_equity()
            except Exception as e:
                log.warning(f"[LIVE] equity snapshot failed {e!r}")

    # ---------- dashboard export ----------
    def latency_block(self):
        lat = self.st.get("latency", {})
        ex = [e for e in lat.get("exit", []) if e.get("src") in ("ws", "ws-head")]
        en = [e for e in lat.get("entry", []) if e.get("path") == "ws"]
        f = self.feed
        latency = dict(
            exit_decision_s=qstats([e.get("decision_lat_s") for e in ex]),
            exit_fill_delay_s=qstats([e.get("fill_delay_s") for e in ex]),
            entry_decision_s=qstats([e.get("decision_lat_s") for e in en]),
            entry_fill_delay_s=qstats([e.get("fill_delay_s") for e in en]),
            ws_log_recv_s=qstats(list(self.lat_ws_log)),
            ws_head_recv_s=qstats(list(self.lat_ws_head)),
            recent_exits=list(reversed(lat.get("exit", [])[-20:])),
            recent_entries=list(reversed(lat.get("entry", [])[-20:])),
            note="decision = time the bot decided minus block time of the trigger event; "
                 "fill = block whose reserves priced the paper fill (trigger/head + 2)",
        )
        ws = dict(
            connected=bool(f and f.connected), healthy=self.ws_ok(), endpoint=f and f.endpoint,
            endpoints=CFG["ws_eps"], epoch=f and f.epoch, reconnects=f and f.reconnects,
            head=f and f.head, head_age_s=round(time.time() - f.last_head_t, 2) if f and f.last_head_t else None,
            heads_received=f and f.n_heads, logs_received=f and f.n_logs,
            subscribed_addrs=len(f.active) if f else 0, armed_pairs=len(self.armed_set), open_pairs=len(self.open_set),
            http_fallback_polls=self.n_polls, recent_errors=list(f.errors) if f else [],
        )
        return latency, ws

    def pair_discovery_block(self, counters):
        f = self.feed
        return dict(
            scan_ws=bool(CFG.get("scan_ws")), ws_subscribed=bool(f and f.pairs_active), ws_ok=self.pairs_ws_ok(),
            http_scan_interval_s=self.scan_interval(), pair_logs_received_ws=f and f.n_pair_logs,
            pair_logs_removed_ignored=f and f.n_pair_removed, pair_queue=self.pair_q.qsize(),
            pairs_new_ws=counters.get("pairs_new_ws", 0), pairs_new_http=counters.get("pairs_new_http", 0),
            pairs_dup_ws=counters.get("pairs_dup_ws", 0), pairs_ws_errors=counters.get("pairs_ws_errors", 0),
            last_ws_pair_time_7=f7(self.last_ws_pair_t) if self.last_ws_pair_t else None,
            last_http_pair_time_7=f7(self.last_http_pair_t) if self.last_http_pair_t else None,
            note="pairs_new_http = pairs the HTTP scan added first (WS missed/down/backfill); pairs found by both are counted once (as ws or http)",
        )

    def export_dashboard(self):
        now = time.time()

        def totals(cl):
            n = len(cl)
            if not n:
                return dict(n_closed=0, wins=0, win_rate=None, realized_pnl=0.0, avg_ret_pct=None,
                            ex_top5_n=0, ex_top5_pnl=None, ex_top5_avg_ret_pct=None, best_ret_pct=None, worst_ret_pct=None)
            rets = sorted((x["ret"] for x in cl), reverse=True)
            pn = sorted((x["pnl"] for x in cl), reverse=True)
            ex = rets[5:]
            return dict(n_closed=n, wins=sum(1 for x in cl if x["pnl"] > 0),
                        win_rate=round(sum(1 for x in cl if x["pnl"] > 0) / n, 4),
                        realized_pnl=round(sum(pn), 4), avg_ret_pct=round(sum(rets) / n * 100, 2),
                        ex_top5_n=len(ex), ex_top5_pnl=round(sum(pn[5:]), 4) if ex else None,
                        ex_top5_avg_ret_pct=round(sum(ex) / len(ex) * 100, 2) if ex else None,
                        best_ret_pct=round(rets[0] * 100, 2), worst_ret_pct=round(rets[-1] * 100, 2))
        with self.lk_pend:
            pend_vals = [dict(st=r["st"], cts=r["cts"], armed=r.get("armed")) for r in self.pending.values()]
        led = {}
        with self.lk_led:
            for key, L in self.st["ledgers"].items():
                opens = []
                for x in L["open"]:
                    val = x.get("last_val", x["size"])
                    u = val - x["size"] - x["gas_buy"] - CFG["gas"]
                    opens.append(dict(symbol=x["sym"], token=x["base"], pair=x["pair"], entry_ts=x["t_entry"],
                                      entry_time_7=f7(x["t_entry"]), size_usd=x["size"], entry_price_usd=x["entry_mid"],
                                      current_price_usd=x.get("last_mid"), current_mult=round(x.get("last_mid", x["entry_mid"]) / x["entry_mid"], 4),
                                      peak_mult=round(x["peak"] / x["entry_mid"], 4), value_usd=round(val, 4),
                                      unrealized_pnl_usd=round(u, 4), unrealized_pnl_pct=round(u / x["size"] * 100, 2),
                                      stop_at_mult=round(1 - CFG["sl"], 2), trail_at_price_usd=x["peak"] * (1 - CFG["trail"]),
                                      max_exit_time_7=f7(x["t_entry"] + CFG["maxhold"]), marked_time_7=f7(x.get("last_t", x["t_entry"])),
                                      marked_blk=x.get("last_blk"), entry_path=x.get("entry_path"),
                                      entry_fill_off=x.get("entry_fill_off")))
                closed = [dict(symbol=x["sym"], token=x["base"], pair=x["pair"], entry_time_7=f7(x["t_entry"]),
                               exit_time_7=f7(x["t_exit"]), entry_ts=x["t_entry"], exit_ts=x["t_exit"], reason=x["reason"],
                               size_usd=x["size"], proceeds_usd=round(x["proceeds"], 4), pnl_usd=round(x["pnl"], 4),
                               pnl_pct=round(x["ret"] * 100, 2), peak_mult=round(x.get("max_mult", 1), 4),
                               hold_h=round(x["hold_h"], 2), exit_src=x.get("exit_src"),
                               entry_path=x.get("entry_path"), entry_fill_off=x.get("entry_fill_off"),
                               exit_fill_off=x.get("exit_fill_off"),
                               entry_mp_lead_s=(x.get("entry_mp") or {}).get("lead_head_s"),
                               exit_mp_lead_s=(x.get("exit_mp") or {}).get("lead_head_s"))
                          for x in sorted(L["closed"], key=lambda y: -y["t_exit"])]
                ov = sum(o["value_usd"] for o in opens)
                eq = L["trade_cash"] + L["fee_cash"] + ov
                led[key] = dict(size_usd=L["size"], start_bank=CFG["bank"], trade_cash=round(L["trade_cash"], 4),
                                fee_cash=round(L["fee_cash"], 4), open_value=round(ov, 4), equity=round(eq, 4),
                                return_pct=round((eq / CFG["bank"] - 1) * 100, 2), n_open=len(opens),
                                unrealized_pnl=round(sum(o["unrealized_pnl_usd"] for o in opens), 4),
                                skipped_no_cash=L.get("skipped_no_cash", 0), totals=totals(L["closed"]),
                                open=sorted(opens, key=lambda o: -o["entry_ts"]), closed=closed)
            counters = dict(self.st.get("counters", {}))
            stalls = list(self.st.get("stalls", []))
            cheap_rej = list(reversed(self.st.get("cheap_rejects", [])))
            latency, ws = self.latency_block()
        curve = []
        try:
            with open(EQUITY) as f:
                for line in f:
                    e = json.loads(line)
                    curve.append(dict(t=int(e["t"]), t7=e["t7"], eq10=e.get("10", {}).get("equity_mtm"),
                                      eq15=e.get("15", {}).get("equity_mtm")))
        except FileNotFoundError:
            pass
        if len(curve) > 1500:
            k = len(curve) // 1500 + 1
            curve = curve[::k] + [curve[-1]]
        curve.append(dict(t=int(now), t7=f7(now), eq10=led.get("10", {}).get("equity"), eq15=led.get("15", {}).get("equity")))
        evs = []
        try:
            with open(EVALS) as f:
                evs = [json.loads(l) for l in f][-40:]
        except FileNotFoundError:
            pass
        nxt = sorted(r["cts"] + CFG["entry_age_s"] for r in pend_vals if r["st"] == "wait" and r["cts"] + CFG["entry_age_s"] > now)
        dash = dict(
            schema_version=1, variant=CFG["variant"], updated_ts=int(now), updated_time_7=f7(now), timezone="UTC+7",
            bot_started_time_7=f7(self.st["created"]), mode="PAPER (no real trades)",
            rule=dict(name="R1 nl200k_tr15_xs05", entry=f"PancakeSwap V2 pair at {CFG['entry_age_s']//86400}-day age, quote liq >= $200k, buy/sell tax 0, honeypot behavioral",
                      exit="stop -10%, trail 15% from peak, max hold 3 days", costs="0.25% fee + AMM impact + 0.5% slip each side, $0.05 gas/tx",
                      speed="WS Sync/Swap subscriptions; exits/entries decided on each event; fill at block trigger+2; "
                            "mempool: fill at N+1 when the triggering tx was seen pending before head N (and R1 confirms)"),
            status=dict(pending_24h_checks=sum(1 for r in pend_vals if r["st"] == "wait"),
                        awaiting_first_post24_swap=sum(1 for r in pend_vals if r["st"] == "await_swap"),
                        armed_for_fast_entry=sum(1 for r in pend_vals if r.get("armed")),
                        next_24h_check_time_7=f7(nxt[0]) if nxt else None,
                        checks_next_1h=sum(1 for t in nxt if t <= now + 3600),
                        last_block=self.st.get("last_block"), bnb_usd=round(self.bnb, 2) if self.bnb else None,
                        counters=counters),
            rejects_by_reason={k[len("reject_"):]: v for k, v in sorted(counters.items(), key=lambda kv: -kv[1]) if k.startswith("reject_")},
            missed=dict(backfill_already_past_24h=counters.get("pairs_missed_backfill", 0),
                        downtime_late_checks=counters.get("late_checks_after_downtime", 0),
                        downtime_eligible_missed=counters.get("reject_missed_downtime_eligible", 0)),
            stalls=stalls,
            recent_cheap_rejects=cheap_rej,
            ledgers=led, equity_curve=curve,
            recent_evaluations=[dict(time_7=e.get("t7"), symbol=e.get("sym"), token=e.get("base"), pair=e.get("pair"),
                                     result=e.get("result"), liq_usd=e.get("liq_at_first_post24", e.get("liq_now")),
                                     buy_tax=e.get("btax"), sell_tax=e.get("stax"), path=e.get("path")) for e in reversed(evs)],
            latency=latency, ws=ws, mempool=self.mempool_block(counters),
            pair_discovery=self.pair_discovery_block(counters),
        )
        jsave(os.path.join(ROOT, "dashboard.json"), dash)

    # ---------- loop ----------
    def run(self):
        log.info(f"{CFG['variant']} paper bot start pid={os.getpid()} pending={len(self.pending)} last_block={self.st.get('last_block')}")
        try:
            last = float(open(HEART).read().split()[0])
            gap = time.time() - last
            if gap > 180:
                self.st.setdefault("stalls", []).append(dict(from_7=f7(last), to_7=f7(time.time()), gap_s=round(gap)))
                del self.st["stalls"][:-20]
                log.info(f"previous run stalled/was down for {gap:.0f}s (since {f7(last)})")
        except Exception:
            pass
        self.beat()
        with deadline(30):
            self.refresh_bnb()
        self.feed = Feed(CFG["ws_eps"], self._ws_head, self._ws_log, self._ws_event,
                         on_pair=self._ws_pair if CFG.get("scan_ws") else None)
        self._refresh_sets()
        self.feed.start()
        threading.Thread(target=self.exit_worker, name="exits", daemon=True).start()
        threading.Thread(target=self.entry_worker, name="entries", daemon=True).start()
        threading.Thread(target=self._watchdog, name="watchdog", daemon=True).start()
        if CFG.get("scan_ws"):
            threading.Thread(target=self.pair_worker, name="pairs-ws", daemon=True).start()
        if CFG["mp_enabled"]:
            threading.Thread(target=self.mp_worker, name="mp-exit", daemon=True).start()
            threading.Thread(target=self.mp_pre_worker, name="mp-entry", daemon=True).start()
            self.mp_feed = MP.PendingFeed(CFG["mp_eps"], self.mpc, log)
            self.mp_feed.start()
            if CFG["mp_tracker_sse"] and CFG["mp_tracker_sse_url"]:
                self.mp_sse = MP.TrackerSSE(CFG["mp_tracker_sse_url"], self.mp_feed, log)
                self.mp_sse.start()
        T = CFG["op_timeout"]
        while True:
            now = time.time()
            try:
                if now - self.last_scan >= self.scan_interval() or (self.scan_kick and now - self.last_scan >= 5):
                    self.scan_kick = False
                    with deadline(T["scan"]):
                        self.scan()
                    self.last_scan = time.time()
                    self.beat()
                if now - self.last_arm >= CFG["arm_sec"]:
                    with deadline(T["arm"]):
                        self.arm()
                    self.last_arm = now
                    self.beat()
                if now - self.last_check >= CFG["check_sec"]:
                    with deadline(T["check"]):
                        self.check()
                    self.last_check = now
                    self.beat()
                if now - self.last_eq >= 120:
                    self.equity_snapshot()
                    self.last_eq = now
                    with self.lk_pend:
                        nxt = sorted(r["cts"] + CFG["entry_age_s"] for r in self.pending.values() if r["st"] == "wait")
                    f = self.feed
                    log.info(f"status pending={len(self.pending)} next_birthday={f7(nxt[0]) if nxt else '-'} "
                             f"open={len(self.open_set)} armed={len(self.armed_set)} ws={f.endpoint} ok={self.ws_ok()} "
                             f"heads={f.n_heads} logs={f.n_logs} pair_ws={f.pairs_active}/{f.n_pair_logs} reconnects={f.reconnects} rpc={rpcx.STATS} counters={self.st.get('counters')}")
                if now - self.last_dash >= CFG["dash_sec"]:
                    with deadline(T["dash"]):
                        self.export_dashboard()
                    self.last_dash = now
                self._refresh_sets()
                self.save()
            except Exception as e:
                log.error(f"loop error {e!r}\n{traceback.format_exc()[-800:]}")
                time.sleep(5)
            self.beat()
            time.sleep(1)

    def _watchdog(self):
        while True:
            time.sleep(15)
            now = time.time()
            idle = now - self.last_beat
            widle = now - self.last_worker_beat
            eidle = now - self.last_entry_beat
            if idle > CFG["stall_exit"] or widle > CFG["worker_stall_exit"]:
                log.error(f"WATCHDOG: stalled main={idle:.0f}s exits={widle:.0f}s entries={eidle:.0f}s; dumping stacks, hard exit")
                faulthandler.dump_traceback(FAULT, all_threads=True)
                FAULT.flush()
                os._exit(3)


if __name__ == "__main__":
    Bot().run()
