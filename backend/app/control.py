"""Bot process control.

Linux: through the bot's own start.sh / stop.sh (supervisor keep-alive; they only touch PIDs recorded in this folder).
Windows: launch bot.py directly as a detached child process (no supervisor); stop/kill the recorded PID with taskkill.
"""
import json, os, shutil, signal, subprocess, sys, time

from . import settings, botfiles

CODE = settings.BOT_DIR            # bot.py + start/stop/supervisor .sh
B = settings.BOT_DATA_DIR          # runtime files: pids, markers, state, logs (= CODE unless R1_BOT_DATA_DIR set)
AUDIT = settings.DATA_DIR / "audit.jsonl"
IS_WIN = os.name == "nt"
_ENV = {**os.environ, "R1_BOT_DATA_DIR": str(B), "R1FAST_ROOT": str(B)}   # bot/scripts write runtime files here


def audit(user, action, ok=True, detail=None):
    rec = dict(t=time.time(), user=user, action=action, ok=ok, detail=detail)
    with open(AUDIT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    return rec


def audit_tail(n=30):
    rows = []
    try:
        with open(AUDIT, encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    except FileNotFoundError:
        pass
    return list(reversed(rows[-n:]))


def _python_bin():
    pb = settings.PYTHON_BIN
    if pb and pb != "python3":        # explicit override wins
        return pb
    return sys.executable or "python"  # same interpreter that runs the backend (bot needs only the stdlib)


# ---------------- Linux: bash scripts ----------------
def _run(script, timeout=30):
    path = CODE / script
    os.chmod(path, os.stat(path).st_mode | 0o111)
    r = subprocess.run(["bash", str(path)], cwd=CODE, env=_ENV, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


# ---------------- Windows: direct detached child ----------------
def _win_start():
    if botfiles.bot_pid() is not None:
        return 0, f"bot đã chạy pid {botfiles.bot_pid()}"
    out = open(B / "stdout.log", "ab")
    flags = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen([_python_bin(), "-u", str(CODE / "bot.py")], cwd=str(B), env=_ENV,
                            stdout=out, stderr=out, stdin=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    (B / "bot.pid").write_text(str(proc.pid))
    time.sleep(1.2)
    if botfiles.bot_pid() is None:
        return 1, "bot thoát ngay sau khi khởi động; xem bot/stdout.log"
    return 0, f"bot started pid {proc.pid}"


def _kill(pid):
    """Force-kill a PID (and its children on Windows). Used for Windows stop and for emergency on either OS."""
    if pid is None:
        return
    if IS_WIN:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass


def _win_stop():
    pid = botfiles.bot_pid()
    if pid is None:
        (B / "bot.pid").unlink(missing_ok=True)
        return 0, "bot không chạy"
    _kill(pid)
    for _ in range(6):
        time.sleep(0.4)
        if botfiles.bot_pid() is None:
            break
    (B / "bot.pid").unlink(missing_ok=True)
    return (0, "stopped") if botfiles.bot_pid() is None else (1, "không dừng được bot")


# ---------------- public API (cross-platform) ----------------
def start(user, force=False):
    em = B / ".emergency.json"
    if em.exists():
        if not force:
            return False, "Bot đang bị khoá do dừng khẩn cấp. Xác nhận gỡ khoá để khởi động."
        em.unlink()
    (B / ".stopped").unlink(missing_ok=True)
    rc, out = _win_start() if IS_WIN else _run("start.sh")
    ok = rc == 0
    audit(user, "start", ok, out)
    return ok, out


def stop(user, reason="stop"):
    (B / ".stopped").write_text(str(time.time()))
    rc, out = _win_stop() if IS_WIN else _run("stop.sh")
    ok = rc == 0 and botfiles.bot_pid() is None
    audit(user, reason, ok, out)
    return ok, out


def restart(user):
    ok1, out1 = stop(user, "restart:stop")
    time.sleep(1)
    ok2, out2 = start(user)
    return ok1 and ok2, f"{out1}\n{out2}"


def emergency(user):
    (B / ".emergency.json").write_text(json.dumps(dict(t=time.time(), by=user)))
    ok, out = stop(user, "emergency-stop")
    # belt and braces: if anything survived, kill the recorded PIDs
    for pid in (botfiles.supervisor_pid(), botfiles.bot_pid()):
        _kill(pid)
    ok = botfiles.bot_pid() is None and botfiles.supervisor_pid() is None
    return ok, out


def report(user, hours=24.0, offline=False):
    if not (B / "state.json").exists():
        return False, "Chưa có state.json: bot chưa chạy lần nào nên chưa có gì để báo cáo."
    cmd = [_python_bin(), "daily_report.py", "--hours", str(float(hours))]
    if offline:
        cmd.append("--offline")
    try:
        r = subprocess.run(cmd, cwd=CODE, env=_ENV, capture_output=True, text=True, timeout=90)
        out, ok = (r.stdout + ("\n" + r.stderr if r.stderr.strip() else "")).strip(), r.returncode == 0
    except subprocess.TimeoutExpired:
        out, ok = "Hết thời gian chờ (90 s).", False
    audit(user, "report", ok, f"hours={hours} offline={offline}")
    return ok, out


# ---------------- ledger (sổ lệnh) management ----------------
def _raw_stop():
    """Stop the bot without writing the .stopped marker (so the following start is not blocked)."""
    _win_stop() if IS_WIN else _run("stop.sh")
    t0 = time.time()
    while time.time() - t0 < 8:
        if botfiles.bot_pid() is None:
            break
        time.sleep(0.3)
    return botfiles.bot_pid() is None


def _raw_start():
    (B / ".stopped").unlink(missing_ok=True)
    return (_win_start() if IS_WIN else _run("start.sh"))


def _archive(name):
    """Move bot/<name> to bot/<name>.bak-<ts> if present. Returns the backup's name or None."""
    src = B / name
    if not src.exists():
        return None
    dst = B / f"{name}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
    src.replace(dst)
    return dst.name


def reset_books(user):
    """Archive the current books (state/equity/evals) and restart the bot so it creates fresh books
    from the configured bank/cap/fee_reserve/sizes."""
    if (B / ".emergency.json").exists():
        return False, "Bot đang bị khoá (dừng khẩn cấp). Hãy gỡ khoá trước khi tạo lại sổ."
    if not _raw_stop():
        return False, "Không dừng được bot để tạo lại sổ; thử lại sau."
    archived = [a for a in (_archive("state.json"), _archive("equity.jsonl"), _archive("evals.jsonl")) if a]
    rc, out = _raw_start()
    ok = rc == 0
    from .schema import current_values
    cv = current_values()
    audit(user, "reset_books", ok, dict(archived=archived, bank=cv.get("bank"), sizes=cv.get("sizes")))
    if not ok:
        return False, out
    return True, f"Đã tạo lại sổ mới với vốn {cv.get('bank')}$ (sizes {cv.get('sizes')}). Sao lưu sổ cũ: {', '.join(archived) or 'không có'}."


def rebase_books(user):
    """Keep every trade but shift each book's capital to the configured bank: add (new_cap − start_cap) to
    trade_cash and (new_fee_reserve − start_fee) to fee_cash. Books created before this feature fall back to the
    code defaults (bank 150 / cap 140 / fee 10)."""
    if (B / ".emergency.json").exists():
        return False, "Bot đang bị khoá (dừng khẩn cấp). Hãy gỡ khoá trước khi dời vốn."
    if not (B / "state.json").exists():
        return False, "Chưa có sổ nào (state.json) để dời vốn. Hãy tạo lại sổ trước."
    from .schema import current_values, defaults
    cv, dfl = current_values(), defaults()
    new_bank, new_cap, new_fee = float(cv["bank"]), float(cv["cap"]), float(cv["fee_reserve"])
    def_cap, def_fee = float(dfl["cap"]), float(dfl["fee_reserve"])
    if not _raw_stop():
        return False, "Không dừng được bot để dời vốn; thử lại sau."
    try:
        st = json.loads((B / "state.json").read_text())
    except (OSError, json.JSONDecodeError) as e:
        _raw_start()
        return False, f"Không đọc được state.json: {e}"
    if not st.get("ledgers"):
        _raw_start()
        return False, "state.json không có sổ nào."
    shutil.copy2(B / "state.json", B / f"state.json.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    books = {}
    for key, L in st["ledgers"].items():
        old_cap = float(L.get("start_cap", def_cap))
        old_fee = float(L.get("start_fee", def_fee))
        L["trade_cash"] = round(float(L.get("trade_cash", 0)) + (new_cap - old_cap), 6)
        L["fee_cash"] = round(float(L.get("fee_cash", 0)) + (new_fee - old_fee), 6)
        L["start_cap"], L["start_fee"], L["start_bank"] = new_cap, new_fee, new_bank
        books[key] = round(L["trade_cash"] + L["fee_cash"], 2)
    tmp = B / "state.json.tmp"
    tmp.write_text(json.dumps(st))
    tmp.replace(B / "state.json")
    rc, out = _raw_start()
    ok = rc == 0
    audit(user, "rebase_books", ok, dict(bank=new_bank, cap=new_cap, fee_reserve=new_fee, books=books))
    if not ok:
        return False, out
    return True, f"Đã dời vốn các sổ sang {new_bank:g}$ (giữ nguyên lệnh). Tiền mặt mỗi sổ: {books}."


def autostart():
    if not settings.BOT_AUTOSTART:
        return
    if (B / ".stopped").exists() or (B / ".emergency.json").exists():
        return
    running = botfiles.bot_pid() is not None if IS_WIN else botfiles.supervisor_pid() is not None
    if running:
        return
    rc, out = _win_start() if IS_WIN else _run("start.sh")
    audit("system", "autostart", rc == 0, out)
