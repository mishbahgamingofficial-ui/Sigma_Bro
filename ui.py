"""Luxury UI box, admin console design system, animation engine
(split from bot.py)."""

import config
import state
from telethon.errors import FloodWaitError
import asyncio
import time
from emojis import PREMIUM_EMOJI, ibtn



# Bare labels (typed) + emoji-prefixed labels (tapped on the reply
# keyboard, which now carries a Unicode emoji per button). Both must
# stay in sync with get_admin_keyboard() / get_admin_group_keyboard().
# The home keyboard (2026-11-29 easy-to-use rework) shows only 8
# buttons — Stats, Broadcast, Find User, Tickets, Content, Users,
# System, Payment — the other 8 old labels live on the Content /
# Users / System sub-keyboards, so every old label stays routable.
ADMIN_KB_LABELS = {
    "stats", "status", "broadcast", "send message",
    "set sequence", "menu & banner",
    "force join", "auto-replies", "manage admins", "toggle welcome",
    "backup", "restore", "cleanup", "find user", "maintenance",
    "anim theme", "panel", "menu", "admin",
    "tickets", "content", "users", "system", "payment", "back",
    "buttons",
    "📊 stats", "📈 status", "📣 broadcast", "✉️ send message",
    "🎬 set sequence", "🖼️ menu & banner",
    "🔗 force join", "💬 auto-replies", "👑 manage admins",
    "👋 toggle welcome",
    "💾 backup", "🔄 restore", "🧹 cleanup", "🔍 find user",
    "🛠️ maintenance", "🎨 anim theme",
    "🎫 tickets", "🎨 content", "👥 users", "⚙️ system",
    "💳 payment", "⬅ back", "🔘 buttons",
}


HOME_BACK_ROW = [
    ibtn("Console Home", data=b"adm_home", icon=PREMIUM_EMOJI["left"]),
    ibtn("Dismiss", data=b"adm_cancel", icon=PREMIUM_EMOJI["cross"]),
]

CANCEL_BTN = [
    [
        ibtn("Back to Console", data=b"adm_home", icon=PREMIUM_EMOJI["left"]),
        ibtn("Cancel", data=b"adm_cancel", icon=PREMIUM_EMOJI["cross"]),
    ]
]

SPINNER_FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]



# ------------------ LUXURY UI BOX & PROGRESS HELPERS ------------------
def ui_header(title: str, subtitle: str = "PROBOT-X LUXURY SUITE") -> str:
    return (
        f"╭━━━✦ **💎 {title}** ✦━━━╮\n"
        f"┆  *{subtitle}*\n"
        f"╰━━━━━━━━━━━━━━━━━━━━━━━╯"
    )



def ui_divider() -> str:
    return "━━━━━━━━━━━━━━━━━━━━━━━"



# ------------------ ADMIN CONSOLE DESIGN SYSTEM ------------------
# ONE look for every admin screen (2026-11-07 admin UI upgrade):
# slim header, light section labels, bullet key-value rows, thin
# rules. The old heavy ASCII boxes (╭━━━✦ ... ┏━━━ ... ┗━━━)
# rendered noisy on phone screens. ui_header() is left untouched —
# user-facing screens still use it; only admin screens use these.
ADMIN_RULE = "─────────────────────"



def admin_header(title: str, subtitle: str = "") -> str:
    """Slim admin header: bold title, small subtitle, thin rule."""
    head = f"**{title}**"
    if subtitle:
        head += f"\n*{subtitle}*"
    return f"{head}\n{ADMIN_RULE}"



def admin_section(label: str, rows: list[str]) -> str:
    """A labelled section of bullet rows, e.g.
    **👥 AUDIENCE**
    • Total Peers — `4,884`
    Rows are pre-formatted strings (label + value)."""
    return f"**{label}**\n" + "\n".join(f"• {r}" for r in rows)



def admin_empty(text: str) -> str:
    """Standard empty state for admin lists."""
    return f"📭 *{text}*"



def make_bar(pct: int, length: int = 10, style: str = "modern") -> str:
    pct = max(0, min(100, pct))
    filled = int((pct / 100) * length)
    if style == "gold":
        return "▰" * filled + "▱" * (length - filled)
    elif style == "dots":
        return "⬤" * filled + "○" * (length - filled)
    return "█" * filled + "░" * (length - filled)



def get_uptime():
    seconds = int(time.time() - config.START_TIME)
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if days > 0:
        return f"{days}d {hours}h {minutes}m"
    elif hours > 0:
        return f"{hours}h {minutes}m {seconds}s"
    return f"{minutes}m {seconds}s"



def format_eta(seconds: float) -> str:
    if seconds <= 0 or seconds > 86400:
        return "Calculating..."
    m, s = divmod(int(seconds), 60)
    if m > 0:
        return f"{m}m {s}s"
    return f"{s}s"



def check_rate_limit(uid: int, max_events: int = 7, window: float = 4.0) -> bool:
    """Returns True if user is flooding and should be throttled."""
    if uid in state.ADMIN_IDS:
        return False
    now = time.time()
    history = [t for t in state.rate_limit_bucket.get(uid, []) if now - t < window]
    history.append(now)
    state.rate_limit_bucket[uid] = history
    # Prune stale buckets so the dict cannot grow forever as new
    # users arrive (previously entries were never removed).
    if len(state.rate_limit_bucket) > 1000:
        for old_uid in [
            u for u, h in state.rate_limit_bucket.items() if not h or now - h[-1] >= window
        ]:
            state.rate_limit_bucket.pop(old_uid, None)
    return len(history) > max_events



# ------------------ ANIMATION ENGINE ------------------
async def play_animation(
    event_or_msg,
    frames: list[tuple[str, float]],
    is_edit: bool = False,
    use_reply: bool = True,
):
    """Plays a multi-frame animation smoothly with FloodWait protection."""
    if is_edit:
        msg = event_or_msg
    else:
        msg = await (
            event_or_msg.reply(frames[0][0])
            if use_reply
            else event_or_msg.respond(frames[0][0])
        )

    if not state.animations_enabled or state.anim_style == "stealth":
        return msg

    start_idx = 0 if is_edit else 1
    for i in range(start_idx, len(frames)):
        text_frame, delay = frames[i]
        await asyncio.sleep(delay)
        try:
            await msg.edit(text_frame)
        except FloodWaitError as e:
            await asyncio.sleep(min(e.seconds, 2))
        except Exception:
            pass
    return msg
