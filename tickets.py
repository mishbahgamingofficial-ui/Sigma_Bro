"""Support ticket system (split from bot.py)."""

import threading
import re
import state
from datetime import datetime, timedelta
from db import VIP_TIER_LABELS, _ticket_row_to_dict, get_connection, get_ticket_messages
from emojis import PREMIUM_EMOJI, ibtn
from ui import HOME_BACK_ROW, admin_empty, admin_header, admin_section




# ------------------ SUPPORT TICKETS ------------------
# Contact Support works as a ticket system (2026-11-07): every user
# gets ONE open ticket at a time. A tap on Contact Support or a first
# DM opens (or reuses) it; every user/admin message in the ticket is
# stored, admins see "Ticket #N" on the intercept card and in the
# Tickets list, and closing it notifies the user. A later DM opens a
# NEW ticket. All helpers are plain SQLite — no Telegram needed.
def _ticket_now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# Greeting matching (moved here from chat.py 2026-11-08 so the
# ticket-cleanup code can share it without a chat<->tickets import
# cycle — chat.py imports this module).
_GREETINGS = {
    "hi", "hii", "hy", "hyy", "hello", "helloo", "helo", "hellow",
    "hallo", "hey", "heyy", "namaste", "namaskar", "salam", "salaam",
    "assalamualaikum", "assalamu alaikum", "good morning",
    "good afternoon", "good evening", "goodmorning", "goodafternoon",
    "goodevening", "ram ram", "pranam", "sat sri akal",
}

# One trailing address word is allowed after a bare greeting —
# in this audience almost nobody writes a bare "hello", they write
# "hy bro", "hello sir", "hi bhai", "good morning sir".
_ADDRESS_WORDS = {
    "bro", "sir", "bhai", "bhaiya", "boss", "dost", "yaar",
    "didi", "madam", "ji",
}


def is_greeting(text: str) -> bool:
    """True ONLY for a greeting — a bare greeting, or a greeting
    followed by at most ONE address word. Normalises (lowercase,
    strips punctuation/emoji, collapses 3+ repeated letters to 2)
    then matches the set above. Strict on purpose: "hello mujhe
    hack chahiye" and "hello sir mujhe hack chahiye" are real
    requests and must still open a ticket; "helloooo" / "hiii 👋" /
    "hy bro" / "good morning sir" are just greetings."""
    if not text:
        return False
    s = text.lower()
    s = re.sub(r"[^a-z ]", " ", s)
    s = re.sub(r"(.)\1{2,}", r"\1\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    if s in _GREETINGS:
        return True
    words = s.split(" ")
    if len(words) > 1 and words[-1] in _ADDRESS_WORDS:
        return " ".join(words[:-1]) in _GREETINGS
    return False



def get_open_ticket(user_id: int) -> dict | None:
    """The user's open ticket, if any — one open ticket per user."""
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT id, user_id, status, created_at, closed_at, last_message_at "
                "FROM support_tickets WHERE user_id=? AND status='open' "
                "ORDER BY id DESC LIMIT 1",
                (int(user_id),),
            ).fetchone()
    except Exception:
        return None
    return _ticket_row_to_dict(row) if row else None



def get_ticket(ticket_id: int) -> dict | None:
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT id, user_id, status, created_at, closed_at, last_message_at "
                "FROM support_tickets WHERE id=?",
                (int(ticket_id),),
            ).fetchone()
    except Exception:
        return None
    return _ticket_row_to_dict(row) if row else None



def list_tickets(status: str | None = None) -> list[dict]:
    """All tickets — open first, then closed, newest first. With a
    status, only that status."""
    try:
        with get_connection() as conn:
            if status:
                rows = conn.execute(
                    "SELECT id, user_id, status, created_at, closed_at, last_message_at "
                    "FROM support_tickets WHERE status=? ORDER BY id DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, user_id, status, created_at, closed_at, last_message_at "
                    "FROM support_tickets ORDER BY "
                    "CASE status WHEN 'open' THEN 0 ELSE 1 END, id DESC"
                ).fetchall()
    except Exception:
        return []
    return [_ticket_row_to_dict(r) for r in rows]



_ticket_open_lock = threading.Lock()


def create_ticket(user_id: int) -> tuple[dict, bool]:
    with _ticket_open_lock:
        return _create_ticket(user_id)


def _create_ticket(user_id: int) -> tuple[dict, bool]:
    """Open a ticket for the user — or reuse their open one.
    Returns (ticket, created_now)."""
    existing = get_open_ticket(user_id)
    if existing:
        return existing, False
    now = _ticket_now()
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO support_tickets "
            "(user_id, status, created_at, last_message_at) "
            "VALUES (?, 'open', ?, ?)",
            (int(user_id), now, now),
        )
        ticket_id = cur.lastrowid
    ticket = get_ticket(ticket_id)
    return ticket, True



def add_ticket_message(ticket_id: int, sender: str, text: str) -> None:
    """Store one message on a ticket and bump last_message_at."""
    sender = "admin" if sender == "admin" else "user"
    now = _ticket_now()
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO support_ticket_messages "
            "(ticket_id, sender, text, created_at) VALUES (?,?,?,?)",
            (int(ticket_id), sender, str(text or ""), now),
        )
        conn.execute(
            "UPDATE support_tickets SET last_message_at=? WHERE id=?",
            (now, int(ticket_id)),
        )



def close_ticket(ticket_id: int) -> dict | None:
    """Close a ticket (sets status + closed_at). Returns the ticket,
    or None when it does not exist."""
    ticket = get_ticket(ticket_id)
    if not ticket:
        return None
    now = _ticket_now()
    with get_connection() as conn:
        conn.execute(
            "UPDATE support_tickets SET status='closed', closed_at=? WHERE id=?",
            (now, int(ticket_id)),
        )
    ticket["status"] = "closed"
    ticket["closed_at"] = now
    return ticket



def reopen_ticket(ticket_id: int) -> dict | None:
    with _ticket_open_lock:
        return _reopen_ticket(ticket_id)


def _reopen_ticket(ticket_id: int) -> dict | None:
    """Reopen a closed ticket. Returns the ticket, or None when it
    does not exist."""
    ticket = get_ticket(ticket_id)
    if not ticket:
        return None
    existing = get_open_ticket(ticket["user_id"])
    if existing and existing["id"] != ticket_id:
        return existing
    now = _ticket_now()
    with get_connection() as conn:
        conn.execute(
            "UPDATE support_tickets SET status='open', closed_at=NULL, "
            "last_message_at=? WHERE id=?",
            (now, int(ticket_id)),
        )
    ticket["status"] = "open"
    ticket["closed_at"] = ""
    ticket["last_message_at"] = now
    return ticket



def build_tickets_payload(
    page: int = 0, per_page: int = 20, status_filter: str = "open"
) -> tuple[str, list]:
    """Admin Tickets list — OPEN tickets by default (they are the ones
    needing action), newest first, 20 per page, with an "All tickets"
    toggle. Telegram caps a message at 4,096 chars / 100 inline
    buttons, and the old unbounded list broke the section once
    tickets passed ~75 (196 tickets = 9,400 chars and 198 buttons,
    so the edit threw and the tap did nothing). `status_filter` is
    "open" or "all"; page numbers clamp to the valid range, never an
    error. Header counts always cover ALL tickets."""
    tickets = list_tickets()
    open_n = sum(1 for t in tickets if t["status"] == "open")
    shown = tickets if status_filter == "all" else [
        t for t in tickets if t["status"] == "open"
    ]
    try:
        per_page = int(per_page)
    except (TypeError, ValueError):
        per_page = 20
    per_page = max(1, per_page)
    total_pages = max(1, -(-len(shown) // per_page))
    try:
        page = int(page)
    except (TypeError, ValueError):
        page = 0
    page = max(0, min(page, total_pages - 1))
    if status_filter == "all":
        filter_row = [
            ibtn(
                "Open only",
                data=b"adm_tickets_filter_open",
                icon=PREMIUM_EMOJI["check"],
            )
        ]
    else:
        filter_row = [
            ibtn(
                "All tickets",
                data=b"adm_tickets_filter_all",
                icon=PREMIUM_EMOJI["inbox"],
            )
        ]
    cleanup_row = [
        ibtn(
            "🧹 Purane band karo",
            data=b"adm_tickets_cleanup",
            icon=PREMIUM_EMOJI["broom"],
        )
    ]
    text = (
        f"{admin_header('🎫 SUPPORT TICKETS', 'CONTACT SUPPORT')}\n\n"
        f"**Open** — `{open_n}` · **Total** — `{len(tickets)}`\n\n"
    )
    if not shown:
        text += admin_empty(
            "Abhi koi ticket nahi hai."
            if not tickets
            else "Abhi koi OPEN ticket nahi hai."
        )
        return text, [cleanup_row, filter_row, HOME_BACK_ROW]
    if total_pages > 1:
        text += f"Page — `{page + 1} / {total_pages}`\n\n"
    page_tickets = shown[page * per_page:(page + 1) * per_page]
    lines = []
    btns = []
    for t in page_tickets:
        mark = "🟢 OPEN" if t["status"] == "open" else "🔴 CLOSED"
        lines.append(
            f"• `#{t['id']}` — `{t['user_id']}` · {mark} · `{t['created_at']}`"
        )
        btns.append(
            [
                ibtn(
                    f"#{t['id']} • {t['user_id']} • {t['status'].upper()}",
                    data=f"adm_ticket_{t['id']}".encode(),
                    style="primary" if t["status"] == "open" else None,
                    icon=PREMIUM_EMOJI["chat"],
                )
            ]
        )
    text += "\n".join(lines)
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(
                ibtn(
                    "Prev",
                    data=f"adm_tickets_page_{status_filter}_{page - 1}".encode(),
                    icon=PREMIUM_EMOJI["left"],
                )
            )
        if page < total_pages - 1:
            nav.append(
                ibtn(
                    "Next",
                    data=f"adm_tickets_page_{status_filter}_{page + 1}".encode(),
                    icon=PREMIUM_EMOJI["right"],
                )
            )
        btns.append(nav)
    btns.append(cleanup_row)
    btns.append(filter_row)
    btns.append(HOME_BACK_ROW)
    return text, btns



def close_stale_tickets(days: int = 3, now=None) -> int:
    """Auto-close open tickets with no message for `days` days.
    SILENT — no user notification (closing hundreds at once would
    spam users and risk Telegram flood limits). Returns how many
    were closed. Runs once a day from the ~09:00 IST digest job.
    The manual close flow still notifies the user; this one never
    does. A ticket counts as stale by last_message_at (created_at
    when that is missing)."""
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = 3
    days = max(0, days)
    ref = now or datetime.now()
    cutoff = (ref - timedelta(days=days)).strftime("%Y-%m-%d %H:%M")
    closed_at = ref.strftime("%Y-%m-%d %H:%M")
    stale_where = (
        "status='open' AND (last_message_at < ? OR "
        "(last_message_at IS NULL AND created_at < ?))"
    )
    try:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT user_id FROM support_tickets WHERE " + stale_where,
                (cutoff, cutoff),
            ).fetchall()
            if not rows:
                return 0
            conn.execute(
                "UPDATE support_tickets SET status='closed', closed_at=? "
                "WHERE " + stale_where,
                (closed_at, cutoff, cutoff),
            )
    except Exception:
        return 0
    # Mirror a manual close: the user's next DM opens a NEW ticket.
    for (user_id,) in rows:
        try:
            state.user_chat_state.pop(int(user_id), None)
        except Exception:
            pass
    return len(rows)



def close_greeting_tickets() -> int:
    """Close open tickets whose stored messages are ALL greetings
    (2026-11-08: 2,000+ tickets, most just "hy bro" / "hello sir" —
    the greeting guard only matched bare greetings). SILENT — no
    user notification. Tickets with no messages are left alone, so
    an untouched ticket is never closed by this. Returns how many
    were closed. Runs once a day from the ~09:00 IST digest job,
    and on demand from the Tickets screen's cleanup button."""
    try:
        open_tickets = list_tickets("open")
    except Exception:
        return 0
    to_close = []
    for t in open_tickets:
        try:
            msgs = get_ticket_messages(t["id"])
        except Exception:
            continue
        if not msgs:
            continue
        if all(is_greeting((m.get("text") or "")) for m in msgs):
            to_close.append(t)
    if not to_close:
        return 0
    closed_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    try:
        with get_connection() as conn:
            placeholders = ",".join("?" * len(to_close))
            conn.execute(
                "UPDATE support_tickets SET status='closed', closed_at=? "
                f"WHERE id IN ({placeholders}) AND status='open'",
                (closed_at, *[t["id"] for t in to_close]),
            )
    except Exception:
        return 0
    # Mirror a manual close: the user's next DM opens a NEW ticket.
    for t in to_close:
        try:
            state.user_chat_state.pop(int(t["user_id"]), None)
        except Exception:
            pass
    return len(to_close)



def build_ticket_detail_payload(ticket_id: int) -> tuple[str, list]:
    """One ticket's detail: user, status, last messages, and
    Close / Reopen / Quick Reply / back-to-list actions."""
    ticket = get_ticket(ticket_id)
    if not ticket:
        return "⚠️ *Ticket nahi mila.*", [HOME_BACK_ROW]
    mark = "🟢 OPEN" if ticket["status"] == "open" else "🔴 CLOSED"
    rows = [
        f"Ticket — `#{ticket['id']}` · {mark}",
        f"User — `{ticket['user_id']}`",
        f"Khula — `{ticket['created_at']}`",
    ]
    if ticket["status"] == "closed":
        rows.append(f"Band — `{ticket['closed_at']}`")
    text = (
        f"{admin_header('🎫 SUPPORT TICKET', 'TICKET #' + str(ticket['id']))}\n\n"
        + admin_section("🎫 TICKET", rows)
        + "\n"
    )
    msgs = get_ticket_messages(ticket_id)[-10:]
    if msgs:
        text += "\n**💬 Messages:**\n"
        for m in msgs:
            who = "👤 User" if m["sender"] == "user" else "👑 Admin"
            preview = m["text"].replace("\n", " ")
            if len(preview) > 120:
                preview = preview[:117] + "..."
            text += f"• *{who}:* {preview}\n"
    else:
        text += "\n" + admin_empty("Is ticket me abhi koi message nahi hai.") + "\n"
    btns = []
    if ticket["status"] == "open":
        btns.append(
            [
                ibtn(
                    "Close Ticket",
                    data=f"adm_close_ticket_{ticket['id']}".encode(),
                    style="danger",
                    icon=PREMIUM_EMOJI["lock"],
                )
            ]
        )
    else:
        btns.append(
            [
                ibtn(
                    "Reopen Ticket",
                    data=f"adm_reopen_ticket_{ticket['id']}".encode(),
                    style="success",
                    icon=PREMIUM_EMOJI["unlock"],
                )
            ]
        )
    btns.append(
        [
            ibtn(
                "Quick Reply",
                data=f"adm_quickdm_{ticket['user_id']}".encode(),
                style="primary",
                icon=PREMIUM_EMOJI["mail"],
            ),
            ibtn(
                "Back to Tickets",
                data=b"adm_open_tickets",
                icon=PREMIUM_EMOJI["chat"],
            ),
        ]
    )
    btns.append(HOME_BACK_ROW)
    return text, btns



def build_intercept_caption(
    name: str,
    user_id: int,
    tier,
    auto_replied: bool,
    raw_text: str,
    ticket: dict | None,
) -> str:
    """The admin intercept card for a user message — with the ticket
    number in the header so admins always know which ticket it is.
    `tier` is a tier name ("none"/"silver"/"gold"/"diamond"); a
    legacy True/False reads as diamond/none."""
    if tier is True:
        tier = "diamond"
    elif tier is False or tier is None:
        tier = "none"
    ticket_line = ""
    if ticket:
        ticket_line = (
            f"🎫 **Ticket #{ticket['id']}** • "
            f"`{ticket['status'].upper()}`\n\n"
        )
    # NOTE: the `🆔 `id`` line below is load-bearing — an admin
    # replying to this card is routed back to the user by matching
    # that exact pattern. Do not reword it.
    sender_rows = [
        f"From — [{name}](tg://user?id={user_id})",
        f"🆔 `{user_id}`",
    ]
    if tier != "none":
        sender_rows.append(f"Tier — `{VIP_TIER_LABELS.get(tier, tier)}`")
    if auto_replied:
        sender_rows.append("AI Status — `Auto-Replied`")
    caption = (
        f"{admin_header('🎧 CONCIERGE INTERCEPT', 'INCOMING USER TRANSMISSION')}\n\n"
        f"{ticket_line}"
        + admin_section("👤 SENDER", sender_rows)
    )
    if raw_text:
        caption += f"\n\n💬 **Message:**\n> {raw_text}"
    caption += "\n\n👇 *(Reply directly to this card or use quick actions)*"
    return caption
