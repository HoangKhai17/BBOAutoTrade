"""Settings from environment / .env (project root). Standard library only."""
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent


def _load_dotenv(path: Path):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        os.environ.setdefault(k, v)


_load_dotenv(Path(os.environ.get("R1_ENV_FILE", PROJECT_DIR / ".env")))


def _bool(name, default=False):
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


ADMIN_USER = os.environ.get("R1_ADMIN_USER", "admin")
ADMIN_PASSWORD_HASH = os.environ.get("R1_ADMIN_PASSWORD_HASH", "")
SECRET_KEY = os.environ.get("R1_SECRET_KEY", "")
SESSION_HOURS = float(os.environ.get("R1_SESSION_HOURS", "12"))
COOKIE_SECURE = _bool("R1_COOKIE_SECURE", False)       # set true behind HTTPS
BOT_DIR = Path(os.environ.get("R1_BOT_DIR", PROJECT_DIR / "bot")).resolve()            # code: bot.py + *.sh
# Bot runtime files (state.json, config.json, *.jsonl, logs, pids). Default = BOT_DIR (unchanged behaviour);
# set R1_BOT_DATA_DIR to keep data/config separate from code so updates/re-setup never touch them.
BOT_DATA_DIR = Path(os.environ.get("R1_BOT_DATA_DIR", BOT_DIR)).resolve()
DATA_DIR = Path(os.environ.get("R1_DATA_DIR", BACKEND_DIR / "data")).resolve()         # backend's own data (audit)
WEB_DIR = Path(os.environ.get("R1_WEB_DIR", PROJECT_DIR / "frontend" / "web-static")).resolve()
BOT_AUTOSTART = _bool("R1_BOT_AUTOSTART", False)       # start the bot when the backend boots (unless stopped by user)
PYTHON_BIN = os.environ.get("R1_PYTHON", "python3")
# LIVE: only the secret lives in .env; all other live params are in the Config tab (config.json).
LIVE_PRIVATE_KEY = os.environ.get("R1_LIVE_PRIVATE_KEY", "").strip()   # dedicated hot-wallet key (chmod 600); never sent to UI/logged

DATA_DIR.mkdir(parents=True, exist_ok=True)
BOT_DATA_DIR.mkdir(parents=True, exist_ok=True)
