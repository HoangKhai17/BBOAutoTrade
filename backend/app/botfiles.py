"""Read-only access to the bot's runtime files. Every reader tolerates missing / half-written files."""
import json, os, time
from pathlib import Path

from . import settings

B = settings.BOT_DATA_DIR    # runtime files (state/pid/heartbeat/logs) live here; = BOT_DIR unless R1_BOT_DATA_DIR set
CODE = settings.BOT_DIR      # the bot.py / supervisor.sh that must appear in the process cmdline
DAY = 86400


def p(name: str) -> Path:
    return B / name


def jload(name, default=None):
    try:
        with open(p(name)) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default


def mtime(name):
    try:
        return p(name).stat().st_mtime
    except OSError:
        return None


def tail_jsonl(name, n=None):
    out = []
    try:
        with open(p(name)) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    except (FileNotFoundError, OSError):
        return []
    return out[-n:] if n else out


# ---------------- process ----------------
IS_WIN = os.name == "nt"
_CLK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def _boot_time():
    try:
        for line in open("/proc/stat"):
            if line.startswith("btime"):
                return float(line.split()[1])
    except OSError:
        pass
    return None


def _cmdline(pid):
    try:
        return open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return ""


def _win_alive(pid):
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return bool(ok) and code.value == 259   # STILL_ACTIVE


def pid_of(pidfile: str, needle: str):
    """PID from a pid file, only if the process is alive. On Linux it also verifies the cmdline (same rule as stop.sh);
    on Windows reading another process's cmdline needs no extra deps, so a liveness check is used."""
    try:
        pid = int(open(p(pidfile)).read().strip())
    except (OSError, ValueError):
        return None
    if IS_WIN:
        try:
            return pid if _win_alive(pid) else None
        except Exception:
            return None
    return pid if needle in _cmdline(pid) else None


def bot_pid():
    return pid_of("bot.pid", f"{CODE}/bot.py")


def supervisor_pid():
    return pid_of("supervisor.pid", f"{CODE}/supervisor.sh")


def proc_start(pid):
    try:
        fields = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
        bt = _boot_time()
        return bt + int(fields[19]) / _CLK if bt else None
    except (OSError, IndexError, ValueError):
        return None


def heartbeat_age():
    try:
        return round(time.time() - float(open(p("heartbeat.txt")).read().split()[0]), 1)
    except (OSError, ValueError, IndexError):
        return None


# ---------------- status ----------------
def status():
    now = time.time()
    bpid, spid = bot_pid(), supervisor_pid()
    started = proc_start(bpid) if bpid else None
    hb = heartbeat_age()
    dash = jload("dashboard.json", {}) or {}
    dash_age = round(now - dash["updated_ts"], 1) if dash.get("updated_ts") else None
    fresh = bpid is not None and dash_age is not None and dash_age < 300
    ws, mp, pdisc = dash.get("ws") or {}, dash.get("mempool") or {}, dash.get("pair_discovery") or {}
    if bpid and hb is not None and hb > 180:
        state = "stale"
    elif bpid:
        state = "running"
    elif spid:
        state = "starting"
    else:
        state = "stopped"

    def h(ok, detail, sub):
        return dict(ok=bool(ok) if fresh else None, detail=detail, sub=sub)

    health = [
        dict(k="WebSocket (heads/logs)", **h(ws.get("healthy"), (ws.get("endpoint") or "—").replace("wss://", ""),
             f"head trễ {ws.get('head_age_s', '—')} s · reconnect {ws.get('reconnects', 0) or 0}")),
        dict(k="Mempool WS", **h(mp.get("healthy") or not mp.get("enabled", True), (mp.get("endpoint") or "—").replace("wss://", ""),
             f"{mp.get('pending_tx_per_s_60s') or 0:.0f} tx/s · msg cuối {mp.get('last_msg_age_s', '—')} s")),
        dict(k="RPC HTTP", **h(dash.get("status", {}).get("last_block") is not None, f"block {dash.get('status', {}).get('last_block') or '—'}",
             f"fallback HTTP {ws.get('http_fallback_polls', 0) or 0} lần")),
        dict(k="Quét cặp mới (PairCreated)", **h(pdisc.get("ws_ok") or not pdisc.get("scan_ws", True),
             "WS đang theo dõi" if pdisc.get("ws_subscribed") else "chỉ HTTP",
             f"HTTP scan mỗi {pdisc.get('http_scan_interval_s', '—')} s · WS {pdisc.get('pairs_new_ws', 0)} / HTTP {pdisc.get('pairs_new_http', 0)} cặp")),
    ]
    oks = [x["ok"] for x in health if x["ok"] is not None]
    return dict(
        state=state, running=bpid is not None, bot_pid=bpid, supervisor_pid=spid,
        started_ts=started, uptime_s=round(now - started) if started else None,
        heartbeat_age_s=hb, dashboard_age_s=dash_age, health=health,
        healthy=(all(oks) if oks else None), mode="paper",
        emergency=jload(".emergency.json"), stopped_by_user=p(".stopped").exists(),
        has_data=p("state.json").exists(), last_block=(dash.get("status") or {}).get("last_block"),
        bnb_usd=(dash.get("status") or {}).get("bnb_usd"), now=now,
    )


# ---------------- ledgers ----------------
def _cfg():
    from .schema import current_values
    return current_values()


def books_and_positions():
    st = jload("state.json")
    if not st:
        return dict(books=[], open=[], available=False)
    cfg = _cfg()
    gas = float(cfg.get("gas", 0.05))
    sl, trail, maxhold = cfg.get("sl", 0.10), cfg.get("trail", 0.15), cfg.get("maxhold", 3 * DAY)
    now = time.time()
    books, opens = [], []
    for key, L in sorted((st.get("ledgers") or {}).items(), key=lambda kv: float(kv[0])):
        ov = 0.0
        unreal = 0.0
        for x in L.get("open", []):
            val = x.get("last_val", x["size"])
            u = val - x["size"] - x.get("gas_buy", 2 * gas) - gas
            ov += val
            unreal += u
            entry, cur = x.get("entry_mid") or 0, x.get("last_mid", x.get("entry_mid"))
            peak = x.get("peak", entry)
            opens.append(dict(book=key, symbol=x.get("sym"), token=x.get("base"), pair=x.get("pair"), size=x["size"],
                              entry_ts=x.get("t_entry"), entry_price=entry, current_price=cur,
                              pnl_usd=round(u, 4), pnl_pct=round(u / x["size"] * 100, 2) if x["size"] else 0,
                              peak_mult=round(peak / entry, 4) if entry else None,
                              trail_price=peak * (1 - trail), sl_price=entry * (1 - sl),
                              held_s=round(now - x["t_entry"]) if x.get("t_entry") else None,
                              max_exit_ts=(x["t_entry"] + maxhold) if x.get("t_entry") else None,
                              entry_path=x.get("entry_path"), entry_fill_off=x.get("entry_fill_off")))
        closed = L.get("closed", [])
        wins = sum(1 for c in closed if c.get("pnl", 0) > 0)
        realized = sum(c.get("pnl", 0) for c in closed)
        eq = L.get("trade_cash", 0) + L.get("fee_cash", 0) + ov
        bank = float(cfg.get("bank", 150.0))
        books.append(dict(key=key, size=L.get("size"), bank=bank, equity=round(eq, 4), return_pct=round((eq / bank - 1) * 100, 2),
                          trade_cash=round(L.get("trade_cash", 0), 4), fee_cash=round(L.get("fee_cash", 0), 4),
                          realized_pnl=round(realized, 4), unrealized_pnl=round(unreal, 4), pnl=round(realized + unreal, 4),
                          n_closed=len(closed), wins=wins, win_rate=round(wins / len(closed), 4) if closed else None,
                          n_open=len(L.get("open", [])), skipped_no_cash=L.get("skipped_no_cash", 0)))
    opens.sort(key=lambda o: -(o["entry_ts"] or 0))
    return dict(books=books, open=opens, available=True, created_ts=st.get("created"))


def closed_trades(limit=200):
    st = jload("state.json") or {}
    out = []
    for key, L in (st.get("ledgers") or {}).items():
        for x in L.get("closed", []):
            out.append(dict(book=key, symbol=x.get("sym"), token=x.get("base"), pair=x.get("pair"), size=x.get("size"),
                            entry_ts=x.get("t_entry"), exit_ts=x.get("t_exit"), reason=x.get("reason"),
                            pnl_usd=round(x.get("pnl", 0), 4), pnl_pct=round(x.get("ret", 0) * 100, 2),
                            hold_h=round(x.get("hold_h", 0), 2), entry_path=x.get("entry_path"), exit_src=x.get("exit_src")))
    out.sort(key=lambda r: -(r["exit_ts"] or 0))
    return out[:limit]


def evaluations(limit=50):
    evs = tail_jsonl("evals.jsonl", limit)
    return [dict(t=e.get("t"), time_7=e.get("t7"), symbol=e.get("sym"), token=e.get("base"), pair=e.get("pair"),
                 result=e.get("result"), liq_usd=e.get("liq_at_first_post24", e.get("liq_now")),
                 buy_tax=e.get("btax"), sell_tax=e.get("stax"), path=e.get("path")) for e in reversed(evs)]


def equity(hours=None, max_points=600):
    rows = tail_jsonl("equity.jsonl")
    if hours:
        cut = time.time() - hours * 3600
        rows = [r for r in rows if r.get("t", 0) >= cut]
    pts = []
    for r in rows:
        books = {k: v.get("equity_mtm") for k, v in r.items() if isinstance(v, dict) and "equity_mtm" in v}
        if books:
            pts.append(dict(t=int(r["t"]), eq=books))
    if len(pts) > max_points:
        k = len(pts) // max_points + 1
        pts = pts[::k] + [pts[-1]]
    live = books_and_positions()
    if live["books"]:
        pts.append(dict(t=int(time.time()), eq={b["key"]: b["equity"] for b in live["books"]}, live=True))
    return pts


def pending(limit=60):
    pend = jload("pending.json", {}) or {}
    now = time.time()
    rows = []
    for pair, r in pend.items():
        if r.get("st") not in ("wait", "await_swap"):
            continue
        cts = r.get("cts") or 0
        rows.append(dict(pair=pair, token=r.get("base"), quote=r.get("quote"), state=r.get("st"), armed=bool(r.get("armed")),
                         arm_liq=r.get("arm_liq"), created_ts=cts, birthday_ts=cts + DAY, countdown_s=round(cts + DAY - now)))
    rows.sort(key=lambda x: (x["state"] != "await_swap", x["countdown_s"]))
    counts = dict(wait=sum(1 for x in rows if x["state"] == "wait"), await_swap=sum(1 for x in rows if x["state"] == "await_swap"),
                  armed=sum(1 for x in rows if x["armed"]), next_1h=sum(1 for x in rows if 0 < x["countdown_s"] <= 3600))
    upcoming = [x for x in rows if x["state"] == "await_swap" or x["countdown_s"] > -900]
    return dict(counts=counts, items=upcoming[:limit])


def mempool():
    d = jload("dashboard.json", {}) or {}
    mp = d.get("mempool")
    if not mp:
        return dict(available=False)
    ex, en = mp.get("exit") or {}, mp.get("entry") or {}
    leads = [x for x in ((c.get("entry_mp_lead_s"), c.get("exit_mp_lead_s")) for L in (d.get("ledgers") or {}).values() for c in L.get("closed", [])) for x in x if x is not None]
    return dict(available=True, enabled=mp.get("enabled"), healthy=mp.get("healthy"), endpoint=mp.get("endpoint"),
                tx_per_s=mp.get("pending_tx_per_s_60s"), decoded=mp.get("decoded_swaps"), watched_pairs=mp.get("watched_pairs"),
                hits_open=mp.get("hits_open"), hits_armed=mp.get("hits_armed"),
                exit_predictions=ex.get("predictions", 0), exit_confirmed=ex.get("confirmed_used", 0),
                exit_false=ex.get("false_mined", 0), exit_expired=ex.get("expired_unmatched", 0),
                entry_prechecks=en.get("prechecks", 0), entry_pass=en.get("pass_", 0), entry_used=en.get("used", 0),
                lead_avg_s=round(sum(leads) / len(leads), 2) if leads else None, updated_ts=d.get("updated_ts"))
