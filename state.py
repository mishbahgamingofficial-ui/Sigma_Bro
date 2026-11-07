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


# Default "👇" रखा है जैसा तेरे इस कोड में था (Admin Panel से बदल भी सकते हो)
user_menu_text = "👇"

support_username = "@SAHILOFFICIAL_0"

force_channels: list[str] = []  # Supports multiple channels!

banner_config = {"msg_id": 0, "chat_id": 0}

click_stats = {"support": 0, "vip_profile": 0}

anim_style = "royal_gold"  # royal_gold | cyberpunk | matrix | quantum | stealth


recently_welcomed: set[int] = set()

user_chat_state: dict[int, bool] = {}

admin_chat_state: dict[int, dict] = {}

auto_replies: dict[str, str] = {}

custom_buttons: dict[int, dict] = {}  # {id: {"name","text","style","created_by","created_at"}}

admin_msg_map: dict[tuple, list] = {}

rate_limit_bucket: dict[int, list[float]] = {}  # Anti-flood tracking
