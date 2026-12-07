"""Config schema: defaults parsed from bot.py's CFG dict (no import of the bot), plus UI metadata.
Overrides live in BOT_DIR/config.json as {"overrides": {...}} and are applied by the bot at startup."""
import ast, json, re, shutil, time
from pathlib import Path

from . import settings

CONFIG = settings.BOT_DATA_DIR / "config.json"          # the bot reads overrides from its runtime (data) dir
BACKUPS = settings.BOT_DATA_DIR / "config_backups"
LOCKED = {"variant"}

# (id, short, title, desc, scope)  scope: chung = paper+live · paper = chỉ paper · live = chỉ live
GROUPS = [
    ("entry", "Vào lệnh", "Điều kiện vào lệnh (R1)", "Lọc token tại mốc TUỔI tối thiểu sau khi cặp được tạo (mặc định 3 ngày). Dùng chung cho paper & live.", "chung"),
    ("exit", "Thoát lệnh", "Thoát lệnh", "Cắt lỗ, trailing stop và thời gian giữ tối đa. Dùng chung cho paper & live.", "chung"),
    ("cost", "Chi phí", "Chi phí & khớp lệnh (paper)", "Mô phỏng chi phí mỗi chiều mua/bán. Chỉ ảnh hưởng paper.", "paper"),
    ("books", "Vốn & size", "Vốn & kích thước lệnh (paper)", "Chỉ áp dụng khi tạo sổ paper mới (chưa có state.json).", "paper"),
    ("mempool", "Mempool", "Mempool", "Chỉ đổi block khớp giá (N+1 thay vì N+2), không đổi tín hiệu. Dùng chung.", "chung"),
    ("scan", "Quét cặp mới", "Quét cặp mới & vòng lặp", "Phát hiện PairCreated qua WS, HTTP làm dự phòng. Dùng chung.", "chung"),
    ("endpoints", "Endpoint", "Endpoint & watchdog", "WebSocket, mempool và ngưỡng phát hiện treo. Dùng chung.", "chung"),
    ("live_risk", "Live — Vốn & rủi ro", "Live: vốn & rủi ro (tiền thật)", "Chỉ áp dụng cho giao dịch LIVE. Private key đặt ở .env, không ở đây.", "live"),
    ("live_exec", "Live — Gas & thực thi", "Live: gas & thực thi (tiền thật)", "Cách gửi giao dịch thật: RPC, slippage, gas, approve.", "live"),
]

# key: (group, label, help, advanced, min, max, unit)
META = {
    "entry_age_s": ("entry", "Tuổi token tối thiểu", "Chỉ vào lệnh khi cặp đã tồn tại ≥ thời gian này (tránh token mới toàn rác/honeypot). 3 ngày=259200, 5 ngày=432000, 7 ngày=604800.", False, 86400, 30 * 86400, "giây"),
    "hp_min_buys": ("entry", "Honeypot — số ví mua tối thiểu", "Chỉ chấm honeypot khi cặp đã có ≥ số ví mua này (đủ dữ liệu để xét).", True, 1, 1000, "ví"),
    "hp_sell_ratio_floor": ("entry", "Honeypot — tỉ lệ ví bán tối thiểu", "Tỉ lệ (ví bán / ví mua) dưới mức này ⇒ coi là honeypot và loại. 0.06 = 6%.", True, 0, 1, "pct"),
    "liq_min": ("entry", "Thanh khoản tối thiểu", "Thanh khoản phía quote tại swap đầu tiên sau mốc tuổi. Luật R1 gốc: $200k.", False, 0, 1e9, "usd"),
    "prefilter_liq": ("entry", "Lọc sơ bộ thanh khoản", "Cặp dưới ngưỡng này bị loại sớm, không kiểm tra sâu.", False, 0, 1e9, "usd"),
    "arm_liq": ("entry", "Ngưỡng arm (theo dõi nhanh)", "Cặp sắp tới 24h có thanh khoản ≥ mức này sẽ được subscribe Swap/Sync.", True, 0, 1e9, "usd"),
    "late_gate_liq": ("entry", "Ngưỡng thanh khoản cho check trễ", "Dùng khi bot kiểm tra muộn sau downtime.", True, 0, 1e9, "usd"),
    "tax_eps": ("entry", "Dung sai thuế", "Thuế mua/bán (trung vị 24h đầu) phải ≤ giá trị này.", True, 0, 0.5, ""),
    "arm_ahead": ("entry", "Arm trước mốc 24h", "Arm cặp có sinh nhật 24h trong vòng N giây.", True, 10, 3600, "giây"),
    "await_swap_max": ("entry", "Chờ swap đầu tối đa", "Quá thời gian này mà chưa có swap sau 24h thì bỏ cặp.", True, 60, 7 * 86400, "giây"),
    "late_skip": ("entry", "Bỏ qua nếu trễ quá", "Swap kích hoạt cũ hơn N giây so với mốc 24h thì bỏ.", True, 0, 86400, "giây"),
    "fast_owned_s": ("entry", "Ưu tiên đường WS sau mốc", "Timer check nhường cặp đã arm cho đường WS trong N giây.", True, 0, 3600, "giây"),
    "sl": ("exit", "Stop-loss", "Thoát khi giá trị bán ≤ −SL so với giá vào.", False, 0.01, 0.9, "pct"),
    "trail": ("exit", "Trailing stop", "Thoát khi giá giảm từ đỉnh quá mức này.", False, 0.01, 0.9, "pct"),
    "maxhold": ("exit", "Giữ tối đa", "3 ngày = 259200 giây.", False, 600, 30 * 86400, "giây"),
    "exit_sell_floor": ("exit", "Ngưỡng bán được khi thoát (chống rug)", "Lúc thoát, nếu router thật trả < mức này so với giá AMM (tax động/rút LP) ⇒ đánh dấu rug_exit và ghi lỗ thật. 0.5 = 50%.", True, 0, 1, "pct"),
    "xslip": ("cost", "Trượt giá (slippage)", "Áp dụng mỗi chiều, cộng thêm tác động AMM.", False, 0, 0.2, "pct"),
    "gas": ("cost", "Gas mỗi tx", "Mua = 2 tx (gồm approve). Trừ vào quỹ phí.", False, 0, 10, "usd"),
    "fill_blocks": ("cost", "Khớp ở block N + …", "Mặc định khớp ở max(block kích hoạt, head) + 2.", True, 1, 10, "block"),
    "catchup_blocks": ("cost", "Replay Sync sau N block", "Vị thế không được mark quá N block thì replay log Sync.", True, 1, 1000, "block"),
    "bank": ("books", "Vốn mỗi sổ", "Chỉ áp dụng cho sổ mới.", False, 1, 1e7, "usd"),
    "sizes": ("books", "Size lệnh (mỗi sổ một size)", "Ví dụ 10, 15 = sổ $10 và sổ $15. Chỉ áp dụng cho sổ mới.", False, 0.1, 1e6, "usd"),
    "cap": ("books", "Vốn giao dịch", "Phần vốn dùng vào lệnh (cap + quỹ phí ≤ vốn).", True, 0, 1e7, "usd"),
    "fee_reserve": ("books", "Quỹ phí", "Phần vốn dành trả gas.", True, 0, 1e7, "usd"),
    "mp_enabled": ("mempool", "Bật mempool", "Tắt = chạy như R1-fast thuần (khớp N+2).", False, None, None, ""),
    "mp_fill_blocks": ("mempool", "Khớp ở N + … (mempool)", "Chỉ khi tx kích hoạt đã thấy pending trước block N.", True, 1, 5, "block"),
    "mp_pred_ttl": ("mempool", "TTL dự đoán thoát", "Dự đoán hết hạn nếu tx không tạo Sync trong N giây.", True, 1, 600, "giây"),
    "mp_pre_ttl": ("mempool", "TTL pre-check vào lệnh", "Kết quả pre-check được dùng lại trong N giây.", True, 1, 3600, "giây"),
    "mp_entry_early_s": ("mempool", "Nhận swap pending sớm", "Cho phép swap pending tới N giây trước mốc 24h.", True, 0, 60, "giây"),
    "mp_eps": ("mempool", "WS mempool (failover)", "Kết nối riêng, không dùng chung với heads/logs.", False, None, None, "url"),
    "mp_tracker_sse": ("mempool", "Nguồn tracker SSE", "Chỉ dùng tx có đủ from/input/gas/nonce.", True, None, None, ""),
    "mp_tracker_sse_url": ("mempool", "URL tracker SSE", "Để trống nếu không dùng.", True, None, None, "url"),
    "scan_ws": ("scan", "Quét PairCreated qua WebSocket", "Tắt = chỉ quét HTTP như cũ.", False, None, None, ""),
    "scan_sec_ws": ("scan", "Chu kỳ HTTP scan khi WS ổn", "", True, 5, 3600, "giây"),
    "scan_sec_http": ("scan", "Chu kỳ HTTP scan khi WS lỗi", "", True, 3, 3600, "giây"),
    "scan_ws_head_wait": ("scan", "Chờ newHead tối đa", "", True, 0, 30, "giây"),
    "backfill_blocks": ("scan", "Backfill lần đầu", "~25 giờ trên BSC.", True, 0, 2_000_000, "block"),
    "check_sec": ("scan", "Chu kỳ check 24h", "", True, 1, 600, "giây"),
    "arm_sec": ("scan", "Chu kỳ arm", "", True, 1, 600, "giây"),
    "dash_sec": ("scan", "Chu kỳ ghi dashboard.json", "", True, 5, 3600, "giây"),
    "live_lag": ("scan", "Độ trễ live", "", True, 0, 3600, "giây"),
    "hist_lag": ("scan", "Độ trễ lịch sử", "", True, 0, 3600, "giây"),
    "ws_eps": ("endpoints", "WS heads/logs (failover)", "Thử theo thứ tự. API key được che.", False, None, None, "url"),
    "ws_stale": ("endpoints", "WS stale sau", "Không có newHead N giây → polling HTTP.", True, 0.5, 120, "giây"),
    "ws_dead": ("endpoints", "WS dead sau", "Không có message N giây → reconnect.", True, 1, 600, "giây"),
    "poll_sec": ("endpoints", "Chu kỳ polling dự phòng", "", True, 0.1, 60, "giây"),
    "op_timeout": ("endpoints", "Timeout từng tác vụ", "Giây cho scan/check/deep/dash/arm.", True, 1, 3600, "giây"),
    "stall_exit": ("endpoints", "Thoát nếu treo", "Supervisor sẽ khởi động lại bot.", True, 30, 3600, "giây"),
    "worker_stall_exit": ("endpoints", "Thoát nếu worker treo", "", True, 30, 3600, "giây"),
    # ---- Live — Vốn & rủi ro ----
    "live_enabled": ("live_risk", "Bật chế độ Live", "Cho phép giao dịch THẬT. Tắt = chỉ chạy paper.", False, None, None, ""),
    "live_dry_run": ("live_risk", "Chạy thử (dry-run)", "Tính toán + ghi log giao dịch nhưng KHÔNG gửi tx thật.", False, None, None, ""),
    "live_quote": ("live_risk", "Token mua bằng", "Token bỏ ra để mua: USDT / WBNB / USDC / USD1 / FDUSD.", False, None, None, ""),
    "live_size_usd": ("live_risk", "Tiền mỗi lệnh", "Số USD cho mỗi lệnh live.", False, 0, 1e6, "usd"),
    "live_max_open": ("live_risk", "Vị thế mở tối đa", "Số vị thế live mở cùng lúc.", False, 0, 100, ""),
    "live_max_total_usd": ("live_risk", "Tổng vốn tối đa", "Trần tổng tiền live được dùng.", False, 0, 1e7, "usd"),
    "live_daily_loss_usd": ("live_risk", "Chặn lỗ/ngày", "Lỗ trong ngày vượt mức này → tự khoá live.", False, 0, 1e7, "usd"),
    "live_max_consec_losses": ("live_risk", "Lỗ liên tiếp tối đa", "Số lệnh lỗ liên tiếp → tự khoá live.", True, 0, 100, ""),
    "live_min_wallet_usd": ("live_risk", "Số dư ví tối thiểu", "Ví dưới mức này thì ngừng vào lệnh mới.", True, 0, 1e7, "usd"),
    "live_min_gas_bnb": ("live_risk", "BNB giữ cho gas", "Luôn giữ tối thiểu lượng BNB này cho phí gas.", True, 0, 100, ""),
    # ---- Live — Gas & thực thi ----
    "live_rpc": ("live_exec", "RPC gửi giao dịch", "Endpoint dùng để gửi tx live.", False, None, None, "url"),
    "live_slippage": ("live_exec", "Trượt giá khi mua", "Dùng tính amountOutMin khi mua.", False, 0, 0.5, "pct"),
    "live_sell_slippage": ("live_exec", "Trượt giá khi bán", "Dùng tính amountOutMin khi bán.", True, 0, 0.5, "pct"),
    "live_max_gas_gwei": ("live_exec", "Trần gas (gwei)", "Không gửi tx nếu gas price vượt mức này.", False, 0, 1000, ""),
    "live_priority_gwei": ("live_exec", "Tip/priority (gwei)", "Priority fee cho tx.", True, 0, 1000, ""),
    "live_gas_limit": ("live_exec", "Gas limit", "0 = tự ước lượng.", True, 0, 5000000, ""),
    "live_deadline_s": ("live_exec", "Hạn giao dịch", "Deadline cho swap.", True, 1, 3600, "giây"),
    "live_tx_timeout_s": ("live_exec", "Chờ receipt tối đa", "Thời gian chờ xác nhận tx.", True, 1, 600, "giây"),
    "live_confirmations": ("live_exec", "Số block xác nhận", "Chờ bao nhiêu block coi như xong.", True, 0, 50, "block"),
    "live_approve_mode": ("live_exec", "Cách approve", "exact = đúng lượng · max = tối đa (tiện nhưng rủi ro hơn).", True, None, None, ""),
    "live_recheck_honeypot": ("live_exec", "Soi lại honeypot trước khi mua", "Kiểm tra honeypot ngay trước lệnh mua thật.", True, None, None, ""),
    "live_canary": ("live_exec", "Canary — bán thử sau khi mua", "Sau khi mua THẬT, bán thử một phần nhỏ bằng chính ví bot để chắc bán được (bắt honeypot chặn ví mình). Revert ⇒ blacklist, không giữ vị thế.", False, None, None, ""),
    "live_canary_frac": ("live_exec", "Canary — tỉ lệ bán thử", "Bán thử bao nhiêu phần vị thế vừa mua. 0.1 = 10%.", True, 0.01, 0.9, "pct"),
    "live_max_price_impact": ("live_exec", "Impact tối đa", "Bỏ lệnh nếu tác động giá vượt mức.", True, 0, 1, "pct"),
}

_cache = {"mtime": None, "defaults": None}


def defaults():
    src = settings.BOT_DIR / "bot.py"
    m = src.stat().st_mtime
    if _cache["mtime"] == m:
        return _cache["defaults"]
    tree = ast.parse(src.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "CFG" for t in node.targets):
            expr = ast.Expression(node.value)
            ast.fix_missing_locations(expr)
            for n in ast.walk(expr):   # literals, arithmetic, dict()/list literals only
                if isinstance(n, ast.Call) and not (isinstance(n.func, ast.Name) and n.func.id == "dict"):
                    raise RuntimeError("unexpected call in CFG")
                if isinstance(n, (ast.Attribute, ast.Lambda, ast.Subscript)):
                    raise RuntimeError("unexpected expression in CFG")
            d = eval(compile(expr, "CFG", "eval"), {"__builtins__": {}}, {"dict": dict})
            _cache.update(mtime=m, defaults=d)
            return d
    raise RuntimeError("CFG not found in bot.py")


def overrides():
    try:
        data = json.loads(CONFIG.read_text())
        data = data.get("overrides", data) if isinstance(data, dict) else {}
        return {k: v for k, v in data.items() if k in defaults() and k not in LOCKED}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def current_values():
    v = dict(defaults())
    v.update(overrides())
    return v


def config_mtime():
    try:
        return CONFIG.stat().st_mtime
    except OSError:
        return None


# ---------- type / validation (mirrors bot._cfg_coerce) ----------
def type_of(v):
    if isinstance(v, bool): return "bool"
    if isinstance(v, int): return "int"
    if isinstance(v, float): return "float"
    if isinstance(v, str): return "str"
    if v is None: return "str?"
    if isinstance(v, list): return "list[" + type_of(v[0]) + "]" if v else "list[str]"
    if isinstance(v, dict): return "dict"
    return "unknown"


def coerce(default, v):
    if isinstance(default, bool):
        if isinstance(v, bool): return v
        raise ValueError("phải là true/false")
    if isinstance(default, int):
        if isinstance(v, str): v = v.strip().replace(",", "")
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise ValueError("phải là số nguyên")
        if isinstance(v, bool) or f != int(f): raise ValueError("phải là số nguyên")
        return int(f)
    if isinstance(default, float):
        if isinstance(v, bool): raise ValueError("phải là số")
        try:
            return float(str(v).strip().replace(",", "")) if isinstance(v, str) else float(v)
        except (TypeError, ValueError):
            raise ValueError("phải là số")
    if isinstance(default, str):
        if not isinstance(v, str): raise ValueError("phải là chuỗi")
        return v
    if default is None:
        if v is None or isinstance(v, str): return (v or "").strip() or None
        raise ValueError("phải là chuỗi")
    if isinstance(default, list):
        if isinstance(v, str): v = [x.strip() for x in v.split(",") if x.strip()]
        if not isinstance(v, list) or not v: raise ValueError("danh sách không được rỗng")
        return [coerce(default[0], x) for x in v]
    if isinstance(default, dict):
        if not isinstance(v, dict): raise ValueError("phải là object")
        out = dict(default)
        for k, x in v.items():
            if k in default: out[k] = coerce(default[k], x)
        return out
    raise ValueError("kiểu không hỗ trợ")


def _range(key, val, lo, hi):
    vals = val if isinstance(val, list) else list(val.values()) if isinstance(val, dict) else [val]
    for x in vals:
        if isinstance(x, (int, float)) and not isinstance(x, bool):
            if lo is not None and x < lo: raise ValueError(f"phải ≥ {lo:g}")
            if hi is not None and x > hi: raise ValueError(f"phải ≤ {hi:g}")


URL_RE = re.compile(r"^wss?://[^\s]+$|^https?://[^\s]+$")


# ---------- secret masking (API keys inside endpoint URLs) ----------
_TOK = re.compile(r"(/)([A-Za-z0-9_\-]{16,})")


def mask_url(u):
    if not isinstance(u, str): return u
    return _TOK.sub(lambda m: m.group(1) + "••••" + m.group(2)[-4:], u)


def is_secret_key(k):
    return META.get(k, (None,) * 7)[6] == "url"


def masked(k, v):
    if not is_secret_key(k): return v
    return [mask_url(x) for x in v] if isinstance(v, list) else mask_url(v)


def unmask(k, new, old):
    """Replace masked items by the matching real value from old."""
    if not is_secret_key(k): return new
    olds = old if isinstance(old, list) else [old]
    lut = {mask_url(o): o for o in olds if isinstance(o, str)}
    if isinstance(new, list):
        return [lut.get(x, x) if isinstance(x, str) and "••••" in x else x for x in new]
    return lut.get(new, new) if isinstance(new, str) and "••••" in new else new


def schema():
    d, cur = defaults(), current_values()
    items = []
    for k, dv in d.items():
        if k in LOCKED: continue
        g, label, help_, adv, lo, hi, unit = META.get(k, ("endpoints", k, "", True, None, None, ""))
        items.append(dict(key=k, group=g, label=label, help=help_, advanced=adv, min=lo, max=hi, unit=unit,
                          type=type_of(dv), default=masked(k, dv), value=masked(k, cur[k]),
                          secret=is_secret_key(k), restart=True, overridden=k in overrides()))
    return dict(groups=[dict(id=a, short=b, title=c, desc=e, scope=f) for a, b, c, e, f in GROUPS], items=items,
                config_mtime=config_mtime())


def validate(changes: dict):
    """changes: {key: value(masked allowed)} -> (clean_overrides_full, errors)"""
    d, cur = defaults(), current_values()
    errors, new = {}, dict(overrides())
    for k, v in changes.items():
        if k not in d or k in LOCKED:
            errors[k] = "key không hợp lệ"
            continue
        try:
            v = unmask(k, v, cur[k])
            val = coerce(d[k], v)
            lo, hi = META.get(k, (None,) * 7)[4:6]
            _range(k, val, lo, hi)
            if META.get(k, (None,) * 7)[6] == "url":
                for u in (val if isinstance(val, list) else [val]):
                    if u is not None and not URL_RE.match(u): raise ValueError(f"URL không hợp lệ: {mask_url(u)}")
        except ValueError as e:
            errors[k] = str(e)
            continue
        if val == d[k]:
            new.pop(k, None)
        else:
            new[k] = val
    merged = dict(d); merged.update(new)
    if merged["cap"] + merged["fee_reserve"] > merged["bank"] + 1e-9:
        errors["cap"] = "cap + fee_reserve phải ≤ bank"
    return new, errors


def save(new_overrides: dict, user: str):
    BACKUPS.mkdir(exist_ok=True)
    if CONFIG.exists():
        shutil.copy2(CONFIG, BACKUPS / (time.strftime("config-%Y%m%d-%H%M%S-") + f"{time.time_ns() % 10**6:06d}.json"))
        for old in sorted(BACKUPS.glob("config-*.json"))[:-30]:
            old.unlink(missing_ok=True)
    tmp = CONFIG.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(dict(overrides=new_overrides, updated_ts=time.time(), updated_by=user), indent=2, ensure_ascii=False))
    tmp.replace(CONFIG)
