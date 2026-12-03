"""Bot process control.

Linux: through the bot's own start.sh / stop.sh (supervisor keep-alive; they only touch PIDs recorded in this folder).
Windows: launch bot.py directly as a detached child process (no supervisor); stop/kill the recorded PID with taskkill.
"""
import json, os, signal, subprocess, sys, time

from . import settings, botfiles

B = settings.BOT_DIR
AUDIT = settings.DATA_DIR / "audit.jsonl"
IS_WIN = os.name == "nt"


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
    path = B / script
    os.chmod(path, os.stat(path).st_mode | 0o111)
    r = subprocess.run(["bash", str(path)], cwd=B, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


# ---------------- Windows: direct detached child ----------------
def _win_start():
    if botfiles.bot_pid() is not None:
        return 0, f"bot đã chạy pid {botfiles.bot_pid()}"
    out = open(B / "stdout.log", "ab")
    flags = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen([_python_bin(), "-u", str(B / "bot.py")], cwd=str(B),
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
        r = subprocess.run(cmd, cwd=B, capture_output=True, text=True, timeout=90)
        out, ok = (r.stdout + ("\n" + r.stderr if r.stderr.strip() else "")).strip(), r.returncode == 0
    except subprocess.TimeoutExpired:
        out, ok = "Hết thời gian chờ (90 s).", False
    audit(user, "report", ok, f"hours={hours} offline={offline}")
    return ok, out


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
