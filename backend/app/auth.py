"""Single admin user. Password hash: pbkdf2_sha256$iterations$salt_hex$hash_hex. Session: HMAC-signed cookie."""
import base64, hashlib, hmac, json, os, secrets, sys, time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, WebSocket

from . import settings

COOKIE = "r1_session"
_ITER = 260_000


def hash_password(pw: str, iterations: int = _ITER) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        algo, it, salt, h = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(dk.hex(), h)
    except Exception:
        return False


def _secret() -> bytes:
    if settings.SECRET_KEY:
        return settings.SECRET_KEY.encode()
    # no secret configured: per-process random key (sessions die on restart) - install.sh always writes one
    global _EPHEMERAL
    try:
        return _EPHEMERAL
    except NameError:
        _EPHEMERAL = secrets.token_bytes(32)
        return _EPHEMERAL


def make_token(user: str) -> str:
    payload = json.dumps({"u": user, "exp": int(time.time() + settings.SESSION_HOURS * 3600)}, separators=(",", ":")).encode()
    p = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    sig = hmac.new(_secret(), p.encode(), hashlib.sha256).hexdigest()
    return f"{p}.{sig}"


def read_token(tok: str | None):
    if not tok or "." not in tok:
        return None
    p, sig = tok.rsplit(".", 1)
    good = hmac.new(_secret(), p.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, good):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
    except Exception:
        return None
    if data.get("exp", 0) < time.time() or data.get("u") != settings.ADMIN_USER:
        return None
    return data["u"]


def require_user(request: Request) -> str:
    u = read_token(request.cookies.get(COOKIE))
    if not u:
        raise HTTPException(401, "Chưa đăng nhập")
    return u


def ws_user(ws: WebSocket):
    return read_token(ws.cookies.get(COOKIE))


# --- naive login rate limit: 8 failures / 5 min per IP ---
_fails: dict[str, deque] = defaultdict(deque)


def check_rate(ip: str):
    q = _fails[ip]
    now = time.time()
    while q and q[0] < now - 300:
        q.popleft()
    if len(q) >= 8:
        raise HTTPException(429, "Đăng nhập sai quá nhiều lần, thử lại sau 5 phút")


def note_fail(ip: str):
    _fails[ip].append(time.time())


if __name__ == "__main__":   # python -m app.auth  -> prints a hash for R1_ADMIN_PASSWORD_HASH
    import getpass
    pw = sys.argv[1] if len(sys.argv) > 1 else getpass.getpass("Mật khẩu admin: ")
    print(hash_password(pw))
