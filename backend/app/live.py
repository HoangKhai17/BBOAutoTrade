"""LIVE wallet — read-only (Phase 1).

Derives the wallet address from R1_LIVE_PRIVATE_KEY (env only) and reads BNB + quote-token balances.
It NEVER returns, logs, or transmits the private key. No trading happens here — the executor is a later phase.
web3 is imported lazily so the backend still runs if web3 is not installed yet.
"""
import json
import time

from . import settings

# quote tokens on BSC (all 18 decimals)
QUOTES = {
    "USDT": "0x55d398326f99059ff775485246999027b3197955",
    "USDC": "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d",
    "USD1": "0x8d0d000ee44948fc98c9b98a4fa4921476f08b0d",
    "FDUSD": "0xc5f0f7b66764f6ec8c8dff7ba683102295e16409",
    "WBNB": "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c",
}
_BALANCEOF = "0x70a08231"   # balanceOf(address) selector
_cache = {"t": 0.0, "data": None}
_CACHE_S = 15


def _cfg():
    from .schema import current_values
    try:
        return current_values()
    except Exception:
        return {}


def _book():
    """Live executor book written by the bot (live_state.json). Safe: never contains the key."""
    p = settings.BOT_DATA_DIR / "live_state.json"
    try:
        with open(p) as f:
            st = json.load(f)
    except Exception:
        return None
    opn = st.get("open", []) or []
    closed = st.get("closed", []) or []
    wins = sum(1 for t in closed if (t.get("pnl") or 0) > 0)
    return {
        "wins": wins,
        "win_rate": (wins / len(closed)) if closed else None,
        "locked": bool(st.get("locked")),
        "lock_reason": st.get("lock_reason", ""),
        "kill": (settings.BOT_DATA_DIR / ".live_off").exists(),
        "open": len(opn),
        "n_closed": int(st.get("n_closed", 0)),
        "realized_pnl": round(float(st.get("realized_pnl", 0.0)), 4),
        "day": st.get("day"),
        "day_loss": round(float(st.get("day_loss", 0.0)), 4),
        "consec_losses": int(st.get("consec_losses", 0)),
        "open_positions": [
            {"sym": o.get("sym"), "token": o.get("base"), "pair": o.get("pair"),
             "size_usd": o.get("size_usd"), "entry_mid": o.get("entry_mid"),
             "t_entry_7": o.get("t_entry_7"), "dry": o.get("dry")}
            for o in opn[:20]
        ],
        "recent": (st.get("closed", []) or [])[-10:],
    }


def _address():
    from eth_account import Account
    return Account.from_key(settings.LIVE_PRIVATE_KEY).address


def trades(limit=200):
    """Closed LIVE trades from live_trades.jsonl (newest first). Safe: no key."""
    p = settings.BOT_DATA_DIR / "live_trades.jsonl"
    out = []
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    except Exception:
        return []
    return list(reversed(out))[:limit]


def equity(hours=None):
    """Live equity points (realized PnL over time) from live_equity.jsonl."""
    p = settings.BOT_DATA_DIR / "live_equity.jsonl"
    pts = []
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                    pts.append({"t": o["t"], "eq": o.get("eq", {})})
                except Exception:
                    pass
    except Exception:
        return []
    if hours:
        cut = time.time() - hours * 3600
        pts = [x for x in pts if x["t"] >= cut]
    return pts


def wallet_status():
    """Return a safe status dict for the UI. Never includes the key."""
    cfg = _cfg()
    base = {
        "configured": bool(settings.LIVE_PRIVATE_KEY),
        "enabled": bool(cfg.get("live_enabled")),
        "dry_run": bool(cfg.get("live_dry_run", True)),
        "quote": cfg.get("live_quote", "USDT"),
        "size_usd": cfg.get("live_size_usd", 10.0),
        "max_total_usd": cfg.get("live_max_total_usd", 50.0),
        "phase": "2 — executor dry-run (tính & ghi lệnh, chưa gửi tx thật)",
        "book": _book(),
    }
    if not settings.LIVE_PRIVATE_KEY:
        return {**base, "ok": False, "reason": "Chưa cấu hình R1_LIVE_PRIVATE_KEY trong .env"}
    now = time.time()
    if _cache["data"] and now - _cache["t"] < _CACHE_S:
        return {**_cache["data"], **base}   # refresh cheap config flags, cache the RPC reads
    try:
        from web3 import Web3
    except ImportError:
        return {**base, "ok": False, "reason": "Chưa cài web3 (pip install web3)"}
    try:
        addr = _address()
    except Exception as e:
        return {**base, "ok": False, "reason": f"Private key không hợp lệ ({type(e).__name__})"}
    rpc = cfg.get("live_rpc") or "https://bsc-dataseed.binance.org"
    out = {**base, "address": addr, "rpc": rpc}
    try:
        w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 8}))
        out["block"] = int(w3.eth.block_number)
        out["bnb"] = round(int(w3.eth.get_balance(addr)) / 1e18, 6)
        qsym = base["quote"] if base["quote"] in QUOTES else "USDT"
        token = QUOTES[qsym]
        data = _BALANCEOF + addr[2:].lower().rjust(64, "0")
        raw = w3.eth.call({"to": Web3.to_checksum_address(token), "data": data})
        out["quote_symbol"] = qsym
        out["quote_balance"] = round(int.from_bytes(bytes(raw), "big") / 1e18, 4)
        out["ok"] = True
    except Exception as e:
        out["ok"] = False
        out["reason"] = f"Không đọc được số dư từ RPC ({type(e).__name__})"
    _cache.update(t=now, data=out)
    return out
