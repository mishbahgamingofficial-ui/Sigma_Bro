"""Runtime-mutable shared state (split from bot.py).

Every module reads/writes state ONLY via `state.<name>` attribute access
so the in-memory stores are never duplicated. `client` lives in core.py.
"""

import config


ADMIN_IDS = list(config.ROOT_ADMINS)


tracked_users: dict[int, int] = {}

blocked_users: set[int] = set()

banned_users: set[int] = set()

user_join_dates: dict[int, str] = {}

user_meta: dict[int, dict] = {}  # {uid: {"referred_by": int, "referrals": int, "last_seen": str, "vip": int, "tier": str}}

saved_messages: dict[int, dict] = {}


welcome_enabled = True

animations_enabled = True

maintenance_mode = False

broadcast_cancel_flag = False

bot_username_cache = ""


# The original arrow still selects the built-in menu in settings and backups.
user_menu_text = "👇"


def custom_menu_prompt() -> str | None:
    return None if user_menu_text == "👇" else user_menu_text or None


support_username = "@SAHILOFFICIAL_0"

force_channels: list[str] = []  # Supports multiple channels!

banner_config = {"msg_id": 0, "chat_id": 0}

click_stats = {"support": 0, "vip_profile": 0}

anim_style = "royal_gold"  # royal_gold | cyberpunk | matrix | quantum | stealth


recently_welcomed: set[int] = set()

# Monthly subscription (subscription.py): single row, keys payer_id /
# payer_ids / due_date / last_paid_by / cycle_start / last_paid_date /
# months_paid / status / last_reminder_date / last_reminder_kind.
# Defaults live in subscription.DEFAULT_SUBSCRIPTION;
# db.load_from_db() fills this.
subscription: dict = {}

user_chat_state: dict[int, bool] = {}

admin_chat_state: dict[int, dict] = {}

auto_replies: dict[str, str] = {}

custom_buttons: dict[int, dict] = {}  # {id: {"name","text","style","created_by","created_at"}}

admin_msg_map: dict[tuple, list] = {}

rate_limit_bucket: dict[int, list[float]] = {}  # Anti-flood tracking
