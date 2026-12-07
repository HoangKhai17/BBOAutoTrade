import asyncio, os, time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import auth, botfiles, control, live, schema, settings


@asynccontextmanager
async def lifespan(app):
    await asyncio.to_thread(control.autostart)
    yield


app = FastAPI(title="R1 Trader", version="1.0", lifespan=lifespan, docs_url=None, redoc_url=None)
U = Depends(auth.require_user)


# ---------------- auth ----------------
class Login(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def login(body: Login, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    auth.check_rate(ip)
    if not settings.ADMIN_PASSWORD_HASH:
        raise HTTPException(503, "Chưa cấu hình mật khẩu admin (R1_ADMIN_PASSWORD_HASH trong .env)")
    if body.username != settings.ADMIN_USER or not auth.verify_password(body.password, settings.ADMIN_PASSWORD_HASH):
        auth.note_fail(ip)
        control.audit(body.username[:40], "login", False, ip)
        raise HTTPException(401, "Sai tên đăng nhập hoặc mật khẩu")
    response.set_cookie(auth.COOKIE, auth.make_token(body.username), httponly=True, samesite="lax",
                        secure=settings.COOKIE_SECURE, max_age=int(settings.SESSION_HOURS * 3600), path="/")
    control.audit(body.username, "login", True, ip)
    return {"user": body.username}


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
def me(user: str = U):
    return {"user": user}


# ---------------- read ----------------
@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/status")
def status(user: str = U):
    s = botfiles.status()
    cm = schema.config_mtime()
    s["config_pending_restart"] = bool(cm and s["started_ts"] and cm > s["started_ts"])
    return s


@app.get("/api/dashboard")
def dashboard(user: str = U):
    d = botfiles.jload("dashboard.json")
    return d or {"available": False}


@app.get("/api/positions")
def positions(user: str = U):
    return botfiles.books_and_positions()


@app.get("/api/equity")
def equity(hours: float | None = None, user: str = U):
    return {"points": botfiles.equity(hours)}


@app.get("/api/evals")
def evals(limit: int = 200, user: str = U):
    return {"closed": botfiles.closed_trades(limit), "evaluations": botfiles.evaluations(50)}


@app.get("/api/pending")
def pending(user: str = U):
    return botfiles.pending()


@app.get("/api/mempool")
def mempool(user: str = U):
    return botfiles.mempool()


@app.get("/api/live")
def live_wallet(user: str = U):
    return live.wallet_status()


@app.get("/api/live/trades")
def live_trades(limit: int = 200, user: str = U):
    return {"closed": live.trades(limit)}


@app.get("/api/live/equity")
def live_equity(hours: float | None = None, user: str = U):
    return {"points": live.equity(hours)}


@app.get("/api/audit")
def audit(user: str = U):
    return {"items": control.audit_tail(30)}


# ---------------- config ----------------
@app.get("/api/config")
def get_config(user: str = U):
    return schema.schema()


class ConfigIn(BaseModel):
    changes: dict
    restart: bool = False


@app.put("/api/config")
def put_config(body: ConfigIn, user: str = U):
    new, errors = schema.validate(body.changes)
    if errors:
        return JSONResponse({"detail": "Có thông số không hợp lệ", "errors": errors}, status_code=422)
    schema.save(new, user)
    control.audit(user, "config", True, {k: schema.masked(k, v) for k, v in body.changes.items()})
    out = {"ok": True, "restart_required": True, "overrides": len(new)}
    if body.restart and botfiles.supervisor_pid():
        ok, msg = control.restart(user)
        out.update(restarted=ok, message=msg)
    return out


# ---------------- control ----------------
class StartIn(BaseModel):
    force: bool = False


@app.post("/api/bot/start")
def bot_start(body: StartIn | None = None, user: str = U):
    ok, msg = control.start(user, force=bool(body and body.force))
    if not ok and "khoá" in msg:
        raise HTTPException(409, msg)
    return {"ok": ok, "message": msg}


@app.post("/api/bot/stop")
def bot_stop(user: str = U):
    ok, msg = control.stop(user)
    return {"ok": ok, "message": msg}


@app.post("/api/bot/restart")
def bot_restart(user: str = U):
    ok, msg = control.restart(user)
    return {"ok": ok, "message": msg}


@app.post("/api/bot/emergency-stop")
def bot_emergency(user: str = U):
    ok, msg = control.emergency(user)
    return {"ok": ok, "message": msg}


@app.post("/api/bot/reset-books")
def bot_reset_books(user: str = U):
    ok, msg = control.reset_books(user)
    return {"ok": ok, "message": msg}


@app.post("/api/bot/rebase-books")
def bot_rebase_books(user: str = U):
    ok, msg = control.rebase_books(user)
    return {"ok": ok, "message": msg}


class ModeIn(BaseModel):
    mode: str


@app.post("/api/bot/mode")
def bot_mode(body: ModeIn, user: str = U):
    if body.mode.lower() != "paper":
        control.audit(user, "mode", False, body.mode)
        raise HTTPException(400, "Chỉ hỗ trợ chế độ paper. Chế độ live chưa được mở.")
    return {"mode": "paper"}


class ReportIn(BaseModel):
    hours: float = 24
    offline: bool = False


@app.post("/api/report")
def report(body: ReportIn, user: str = U):
    ok, out = control.report(user, body.hours, body.offline)
    return {"ok": ok, "output": out}


# ---------------- websockets ----------------
WATCH = ["dashboard.json", "state.json", "pending.json", "equity.jsonl", "evals.jsonl", "heartbeat.txt", "bot.pid", "supervisor.pid", "config.json"]


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    if not auth.ws_user(ws):
        await ws.close(code=4401)
        return
    await ws.accept()
    seen = {}
    last_status = 0.0
    try:
        while True:
            changed = []
            for n in WATCH:
                m = botfiles.mtime(n)
                if seen.get(n, -1) != m:
                    if n in seen:
                        changed.append(n)
                    seen[n] = m
            now = time.time()
            if changed or now - last_status >= 5:
                st = await asyncio.to_thread(status, "ws")
                await ws.send_json({"type": "update", "changed": changed, "status": st})
                last_status = now
            await asyncio.sleep(1.0)
    except (WebSocketDisconnect, RuntimeError):
        pass


@app.websocket("/ws/logs")
async def ws_logs(ws: WebSocket):
    if not auth.ws_user(ws):
        await ws.close(code=4401)
        return
    await ws.accept()
    path = botfiles.p("bot.log")
    try:
        lines = []
        try:
            with open(path, errors="replace") as f:
                lines = f.readlines()[-200:]
                pos, ino = f.tell(), os.fstat(f.fileno()).st_ino
        except FileNotFoundError:
            pos, ino = 0, None
        await ws.send_json({"type": "init", "lines": [l.rstrip("\n") for l in lines]})
        while True:
            await asyncio.sleep(0.7)
            try:
                stt = path.stat()
            except FileNotFoundError:
                continue
            if stt.st_ino != ino or stt.st_size < pos:   # rotated / truncated
                ino, pos = stt.st_ino, 0
            if stt.st_size > pos:
                with open(path, errors="replace") as f:
                    f.seek(pos)
                    chunk = f.read(256_000)
                    pos = f.tell()
                new = [l for l in chunk.splitlines() if l]
                if new:
                    await ws.send_json({"type": "lines", "lines": new[-500:]})
    except (WebSocketDisconnect, RuntimeError):
        pass


# ---------------- static frontend (SPA) ----------------
WEB = settings.WEB_DIR
if (WEB / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith(("api/", "ws/")):
        raise HTTPException(404)
    f = (WEB / path).resolve()
    if path and f.is_file() and str(f).startswith(str(WEB)):
        return FileResponse(f)
    idx = WEB / "index.html"
    if idx.is_file():
        return FileResponse(idx, headers={"Cache-Control": "no-cache"})
    return JSONResponse({"detail": "Frontend chưa được build (frontend/web-static)"}, status_code=404)
