"""Environment, constants, and startup configuration validation."""

from datetime import timedelta, timezone
from pathlib import Path
import logging
import os
import time

from dotenv import load_dotenv


# ------------------ ENVIRONMENT ------------------
load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger("ProBotX")


def _env_int(name: str, default: int = 0) -> int:
    """Read an integer env var safely.

    Blank or non-numeric values (such as an unfilled `.env` copied from
    `.env.example`) return `default` instead of crashing at import time,
    allowing `main()` to report all missing settings cleanly.
    """
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def parse_admin_ids(env_string: str) -> list[int]:
    ids: list[int] = []
    for uid in (env_string or "").split(","):
        uid = uid.strip()
        if uid.lstrip("-").isdigit():
            ids.append(int(uid))
    return ids


API_ID = _env_int("API_ID", 0)
API_HASH = os.environ.get("API_HASH", "").strip()
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
PORT = _env_int("PORT", 10000)
SESSION_STRING = os.environ.get("SESSION_STRING", "").strip()
DASHBOARD_TOKEN = os.environ.get("DASHBOARD_TOKEN", "").strip()

START_TIME = time.time()

ROOT_ADMINS = parse_admin_ids(os.environ.get("ADMIN_IDS", "0"))


def validate_config(admin_ids: list[int] | None = None) -> list[str]:
    """Return a list of missing or invalid required env var names."""
    missing: list[str] = []
    if API_ID <= 0:
        missing.append("API_ID")
    if not API_HASH:
        missing.append("API_HASH")
    if not BOT_TOKEN:
        missing.append("BOT_TOKEN")
    effective_admins = ROOT_ADMINS if admin_ids is None else admin_ids
    if not effective_admins or effective_admins == [0]:
        missing.append("ADMIN_IDS")
    return missing


# ------------------ DATABASE & STATE ------------------
DB_PATH = Path("bot_data.db")


# ------------------ BUTTON CLICKS & ACTIVE WINDOWS ------------------
# Every tap on a custom button is counted (clicks, persisted in the DB),
# and an admin can set a live window (live_from / live_until) per button.
# TIMEZONE RULE: the admin types the window in IST (Asia/Kolkata,
# UTC+5:30, no daylight saving); it is stored as UTC ISO-8601 with a
# "Z" suffix and compared against datetime.now(timezone.utc). Display
# converts back to IST. No window set = always live.
IST = timezone(timedelta(hours=5, minutes=30))
