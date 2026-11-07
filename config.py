"""Environment, constants and paths (split from bot.py)."""

from datetime import timedelta
from datetime import timezone
from dotenv import load_dotenv
from pathlib import Path
import logging
import os
import time



# ------------------ ENVIRONMENT ------------------
load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger("ProBotX")


API_ID = int(os.environ.get("API_ID", 0))

API_HASH = os.environ.get("API_HASH", "")

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")

PORT = int(os.environ.get("PORT", 10000))

SESSION_STRING = os.environ.get("SESSION_STRING", "")

DASHBOARD_TOKEN = os.environ.get("DASHBOARD_TOKEN", "")


START_TIME = time.time()



def parse_admin_ids(env_string):
    ids = []
    for uid in env_string.split(","):
        uid = uid.strip()
        if uid.lstrip("-").isdigit():
            ids.append(int(uid))
    return ids



ROOT_ADMINS = parse_admin_ids(os.environ.get("ADMIN_IDS", "0"))


# ------------------ DATABASE & STATE ------------------
DB_PATH = Path("bot_data.db")



# ------------------ BUTTON CLICKS & ACTIVE WINDOWS ------------------
# Advance (2026-11-07): every tap on a custom button is counted
# (clicks, persisted in the DB), and an admin can set a live window
# (live_from / live_until) per button. TIMEZONE RULE: the admin types
# the window in IST (Asia/Kolkata, UTC+5:30, no daylight saving); it
# is stored as UTC ISO-8601 with a "Z" suffix and compared against
# datetime.now(timezone.utc). Display converts back to IST. No window
# set = always live, exactly the old behaviour.
IST = timezone(timedelta(hours=5, minutes=30))
