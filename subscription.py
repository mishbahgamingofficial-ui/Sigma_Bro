"""Monthly subscription / payment reminders for Sigma_Bro.

Business rule (Mishbah, 29 Nov 2026): Sigma pays Mishbah Rs 300/month
(postpaid) for the bot. Cycle starts 2026-11-29, BUT the first Rs 300
is due 2026-12-29 — Mishbah 29 Nov 13:59 IST: "Abhi nahe 29 dec ko hi
bhejna" (do NOT send the first reminder now). Every paid month moves
the due date 30 days forward from the later of (old due date, today).

Payer: Telegram user 8669862297 (CONFIRMED by Mishbah 29 Nov 13:50 IST
— single payer; the other external admin 6097181868 does NOT pay, and
Mishbah himself 8455891912 is NOT the payer). The payer ID is still
configurable via env SUBSCRIPTION_PAYER_ID so it can change without a
code edit. Do NOT send payment reminders to 7132153590 (that ID was
never confirmed as the payer) and do NOT send them to both external
admins.

Copies: every reminder / month-choice / QR also goes to Mishbah
(8455891912) as a clearly labelled preview copy ("[COPY — payer ko
bheja gaya]") so he can see what the payer got. The copy NEVER asks
Mishbah to pay. /paid, /substatus and /subremind are Mishbah-only
(they live in admin_slash.py, behind @admin_only). /subdemo is also
Mishbah-only: it sends a DEMO month-choice + sample Rs 300 QR ONLY
to Mishbah (8455891912) so he can see how it looks — the payer
(8669862297) gets NOTHING from /subdemo.

Telegram limits, stated honestly in code and to the user:
- A bot CANNOT bypass mute: if the payer muted the bot, no
  notification sound/vibration is forced. The message is still
  delivered and re-sent daily while unpaid.
- Pinning only works in a group/supergroup/channel where the bot is
  an admin. In a private DM the Bot API pin call fails; we attempt it,
  catch the failure, log it and carry on — never crash, never claim
  the pin succeeded.

Persistence: one row (id=1) in the `subscription` table (see db.py),
loaded into state.subscription at boot and saved on every change.
No restore/replace logic is touched.
"""

import asyncio
import io
import os
from datetime import date, datetime, timedelta

import config
import core
import state
from telethon import events

# ------------------------------------------------------------------
# Config (env-overridable; UPI ID + Rs 300/mo are business config,
# not secrets — no token/key/password lives here).
# ------------------------------------------------------------------
PRICE_PER_MONTH = int(os.environ.get("SUBSCRIPTION_PRICE_PER_MONTH", "300"))
UPI_ID = os.environ.get("SUBSCRIPTION_UPI_ID", "mishbahahmad09@fam")
PAYEE_NAME = os.environ.get("SUBSCRIPTION_PAYEE_NAME", "Mishbah Ahmad")
OWNER_ID = int(os.environ.get("SUBSCRIPTION_OWNER_ID", "8455891912"))
# TODO (confirmed 29 Nov 13:50 IST): payer is 8669862297 (Sigma).
# If Sigma ever changes Telegram account, set SUBSCRIPTION_PAYER_ID
# in Render env vars — no code change needed.
DEFAULT_PAYER_ID = int(os.environ.get("SUBSCRIPTION_PAYER_ID", "8669862297"))
CYCLE_DAYS = 30
GRACE_DAYS = 2
CYCLE_START = "2026-11-29"  # cycle starts this day
# First Rs 300 due 2026-12-29 (Mishbah 29 Nov 13:59 IST: "Abhi nahe
# 29 dec ko hi bhejna"). First reminder is 3 days before: 2026-12-26.
FIRST_DUE_DATE = "2026-12-29"

SUSPENDED_NOTICE = (
    "🔧 **Bot maintenance — payment pending, wapas jaldi aayega.**"
)

COPY_PREFIX = "[COPY — payer ko bheja gaya]\n"
COPY_NOTE = (
    "\n\n_(Ye copy sirf dekhne ke liye hai — payment aapko nahi karna hai.)_"
)

DEFAULT_SUBSCRIPTION = {
    "payer_id": DEFAULT_PAYER_ID,
    "cycle_start": CYCLE_START,
    # First payment due 2026-12-29, NOT on cycle start day. The hourly
    # daily check only fires 3 days before the due date (2026-12-26),
    # so nothing is sent to the payer before then. /paid advances it
    # by 30 days per month paid.
    "due_date": FIRST_DUE_DATE,
    "last_paid_date": "",
    "months_paid": 0,
    "status": "active",  # active | overdue | suspended
    "last_reminder_date": "",
    "last_reminder_kind": "",
}


# ------------------------------------------------------------------
# Pure helpers (no Telegram, no DB — unit-tested)
# ------------------------------------------------------------------
def resolve_payer_id() -> int:
    """Single payer ID. Env override wins; otherwise the confirmed
    default (8669862297). Never falls back to another admin ID."""
    try:
        return int(os.environ.get("SUBSCRIPTION_PAYER_ID", "") or DEFAULT_PAYER_ID)
    except ValueError:
        return DEFAULT_PAYER_ID


def amount_for_months(months: int) -> int:
    """Rs due for `months` months at Rs 300/month (1->300, 2->600, 3->900)."""
    months = int(months)
    if months < 1:
        raise ValueError("months must be >= 1")
    return PRICE_PER_MONTH * months


def upi_string(amount: int) -> str:
    """Exact UPI payment string for `amount` rupees."""
    from urllib.parse import quote

    return (
        f"upi://pay?pa={UPI_ID}"
        f"&pn={quote(PAYEE_NAME)}"
        f"&am={int(amount)}&cu=INR"
    )


def make_qr_png(upi_text: str) -> bytes | None:
    """Clean dynamic QR PNG for a UPI string, or None if the `qrcode`
    library is unavailable/broken. Never raises — callers fall back
    to sending the upi:// link as text."""
    try:
        import qrcode

        qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M)
        qr.add_data(upi_text)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception as exc:  # library missing, Pillow missing, etc.
        config.logger.warning(f"Subscription QR generation failed: {exc}")
        return None


def _parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def advance_due_date(due_iso: str, months: int) -> str:
    """due_date + 30 days per paid month. 2026-11-29 + 1 -> 2026-12-29."""
    return (_parse_date(due_iso) + timedelta(days=CYCLE_DAYS * int(months))).isoformat()


def _today_ist() -> date:
    return datetime.now(config.IST).date()


def get_subscription() -> dict:
    """Current subscription state (in-memory copy), defaults filled in.
    Never raises on a missing/partial stored row."""
    stored = state.subscription if isinstance(state.subscription, dict) else {}
    sub = dict(DEFAULT_SUBSCRIPTION)
    for key, value in stored.items():
        if value is None:
            continue
        if key == "payer_id":
            try:
                value = int(value)
            except (TypeError, ValueError):
                continue
            if not value:
                continue
        sub[key] = value
    if not sub.get("payer_id"):
        sub["payer_id"] = resolve_payer_id()
    return sub


def months_overdue(sub: dict, today: date | None = None) -> int:
    """Whole unpaid 30-day cycles past the due date (0 if not overdue)."""
    today = today or _today_ist()
    delta = (today - _parse_date(sub["due_date"])).days
    if delta <= 0:
        return 0
    return 1 + (delta - 1) // CYCLE_DAYS


def amount_due(sub: dict, today: date | None = None) -> int:
    """Rs currently due: Rs 300 x unpaid cycles (min 1 month)."""
    return amount_for_months(max(1, months_overdue(sub, today)))


def update_status(sub: dict, today: date | None = None) -> str:
    """Recompute status from the due date and store it on `sub`:
    active (due in future/today) | overdue (past due, in grace) |
    suspended (past due + 2-day grace). Returns the status."""
    today = today or _today_ist()
    overdue_days = (today - _parse_date(sub["due_date"])).days
    if overdue_days <= 0:
        sub["status"] = "active"
    elif overdue_days <= GRACE_DAYS:
        sub["status"] = "overdue"
    else:
        sub["status"] = "suspended"
    return sub["status"]


def is_suspended(sub: dict | None = None, today: date | None = None) -> bool:
    """True when non-admin users must be gated. Computed live from
    the due date, so it works even if the daily loop has not run."""
    return update_status(sub or get_subscription(), today) == "suspended"


def is_suspended_for(uid: int, today: date | None = None) -> bool:
    """Gating check for one user: admins are never gated."""
    if uid in state.ADMIN_IDS:
        return False
    return is_suspended(today=today)


def mark_paid(sub: dict, months: int, today: date | None = None) -> dict:
    """Record a payment of `months` months. Due date advances 30 days
    per month from the later of (old due date, today) so a late payment
    never leaves the next due date already in the past. Clears the
    suspension and the reminder throttle. Mutates + returns `sub`."""
    today = today or _today_ist()
    months = int(months)
    if months < 1:
        raise ValueError("months must be >= 1")
    base = max(_parse_date(sub["due_date"]), today)
    sub["due_date"] = (base + timedelta(days=CYCLE_DAYS * months)).isoformat()
    sub["last_paid_date"] = today.isoformat()
    sub["months_paid"] = int(sub.get("months_paid") or 0) + months
    sub["status"] = "active"
    sub["last_reminder_date"] = ""
    sub["last_reminder_kind"] = ""
    return sub


def reminder_kind(sub: dict, today: date | None = None) -> str | None:
    """Which reminder (if any) is due today: 3 days before, 1 day
    before, on the due date, or daily while overdue. At most one
    reminder per day (last_reminder_date throttle)."""
    today = today or _today_ist()
    if sub.get("last_reminder_date") == today.isoformat():
        return None
    delta = (_parse_date(sub["due_date"]) - today).days
    if delta == 3:
        return "3day"
    if delta == 1:
        return "1day"
    if delta == 0:
        return "due"
    if delta < 0:
        return "overdue"
    return None


def build_month_choice_text() -> str:
    return (
        "💳 **Bot Subscription — Payment**\n\n"
        "Bot ka monthly charge **₹300/month** hai.\n\n"
        "Kitne month ka payment karna hai?\n"
        "• 1 month — **₹300**\n"
        "• 2 months — **₹600**\n"
        "• 3 months — **₹900**\n\n"
        "Neeche button dabao — us amount ka QR aa jayega.\n"
        f"UPI ID: `{UPI_ID}` ({PAYEE_NAME})"
    )


def month_choice_buttons() -> list:
    from emojis import PREMIUM_EMOJI, ibtn

    # Every ibtn() call site must carry a literal icon=PREMIUM_EMOJI[...]
    # (repo style test counts call sites vs icon= occurrences).
    return [
        [ibtn("1 Month — ₹300", data=b"sub_pay_1", style="primary",
              icon=PREMIUM_EMOJI["calendar"])],
        [ibtn("2 Months — ₹600", data=b"sub_pay_2", style="primary",
              icon=PREMIUM_EMOJI["calendar"])],
        [ibtn("3 Months — ₹900", data=b"sub_pay_3", style="success",
              icon=PREMIUM_EMOJI["calendar"])],
    ]


def build_reminder_text(sub: dict, today: date | None = None, kind: str | None = None) -> str:
    """Hinglish reminder: amount, due date, and the stop warning."""
    today = today or _today_ist()
    kind = kind or reminder_kind(sub, today) or "due"
    due = sub["due_date"]
    amount = amount_due(sub, today)
    heads = {
        "3day": "⏰ **Payment Reminder — 3 din baaki hai**",
        "1day": "⏰ **Payment Reminder — kal last date hai**",
        "due": "⏰ **Payment Due — Aaj last date hai**",
        "overdue": "⚠️ **Payment OVERDUE hai**",
    }
    return (
        f"{heads.get(kind, heads['due'])}\n\n"
        f"Bot ka monthly payment **₹{amount}** due hai.\n"
        f"Due date: **{due}**\n"
        f"UPI ID: `{UPI_ID}` ({PAYEE_NAME})\n\n"
        "⚠️ **Payment nahi hua to bot ruk jayega** — users ko bot "
        "jawab dena band kar dega.\n\n"
        "Neeche se kitne month ka payment karna hai wo chuno — "
        "us amount ka QR aa jayega."
    )


def build_status_text(sub: dict, today: date | None = None) -> str:
    """Admin-only status readout for /substatus."""
    today = today or _today_ist()
    status = update_status(dict(sub), today)
    delta = (_parse_date(sub["due_date"]) - today).days
    when = (
        f"{delta} din baaki"
        if delta > 0
        else ("aaj due hai" if delta == 0 else f"{-delta} din overdue")
    )
    return (
        "💳 **Subscription Status**\n\n"
        f"Payer ID: `{sub['payer_id']}`\n"
        f"Owner (Mishbah): `{OWNER_ID}`\n"
        f"Monthly: **₹{PRICE_PER_MONTH}**\n"
        f"Due date: **{sub['due_date']}** ({when})\n"
        f"Amount due: **₹{amount_due(sub, today)}**\n"
        f"Last paid: **{sub.get('last_paid_date') or '—'}**\n"
        f"Months paid total: **{sub.get('months_paid') or 0}**\n"
        f"Status: **{status.upper()}**\n"
        f"UPI ID: `{UPI_ID}`"
    )


# ------------------------------------------------------------------
# Persistence (follows db.py patterns: one row, INSERT OR REPLACE,
# translated to MySQL REPLACE by _translate_sql)
# ------------------------------------------------------------------
def save_subscription(sub: dict | None = None) -> None:
    """Persist the subscription row (sync — call via run_db off the
    event loop, exactly like set_setting)."""
    from db import get_connection

    sub = sub or get_subscription()
    state.subscription = dict(sub)
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO subscription "
            "(id, payer_id, due_date, cycle_start, last_paid_date, "
            "months_paid, status, last_reminder_date, last_reminder_kind) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                1,
                int(sub["payer_id"]),
                sub["due_date"],
                sub.get("cycle_start") or CYCLE_START,
                sub.get("last_paid_date") or "",
                int(sub.get("months_paid") or 0),
                sub.get("status") or "active",
                sub.get("last_reminder_date") or "",
                sub.get("last_reminder_kind") or "",
            ),
        )


def load_subscription_row(conn) -> None:
    """Read the subscription row into state.subscription. Called from
    db.load_from_db(); tolerates a missing table (pre-migration DB)."""
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT payer_id, due_date, cycle_start, last_paid_date, "
            "months_paid, status, last_reminder_date, last_reminder_kind "
            "FROM subscription WHERE id = 1"
        )
        row = cur.fetchone()
    except Exception:
        return
    if not row:
        return
    (payer_id, due_date, cycle_start, last_paid, months_paid, status,
     last_rem_date, last_rem_kind) = row
    state.subscription = {
        "payer_id": int(payer_id or 0) or resolve_payer_id(),
        "cycle_start": cycle_start or CYCLE_START,
        "due_date": due_date or FIRST_DUE_DATE,
        "last_paid_date": last_paid or "",
        "months_paid": int(months_paid or 0),
        "status": status or "active",
        "last_reminder_date": last_rem_date or "",
        "last_reminder_kind": last_rem_kind or "",
    }


# ------------------------------------------------------------------
# Sending (async; Telethon)
# ------------------------------------------------------------------
def _recipients(sub: dict) -> list[tuple[int, bool]]:
    """[(payer, False), (owner, True)] — owner gets a labelled copy.
    If payer == owner (should never happen), send once."""
    payer = int(sub["payer_id"])
    if payer == OWNER_ID:
        return [(payer, False)]
    return [(payer, False), (OWNER_ID, True)]


async def _try_pin(peer: int, message) -> None:
    """Best-effort pin. Pinning only works in a group/supergroup/
    channel where the bot is admin; in a private DM the Bot API call
    fails. That failure is EXPECTED — log it, never crash, never
    claim the pin worked."""
    try:
        msg_id = message[0].id if isinstance(message, list) else message.id
        await core.client.pin_message(peer, msg_id, notify=True)
    except Exception as exc:
        config.logger.info(
            f"Subscription pin skipped/failed for {peer} "
            f"(expected in private DM): {exc}"
        )


async def _send_qr_photo(peer: int, amount: int, caption: str):
    """Send the UPI QR as a photo; fall back to a text message with
    the upi:// link if QR generation or the upload fails. Returns
    the sent message (or None on total failure)."""
    from emojis import send_premium

    upi = upi_string(amount)
    png = make_qr_png(upi)
    if png is not None:
        try:
            bio = io.BytesIO(png)
            bio.name = f"upi-qr-{amount}.png"
            return await core.client.send_file(peer, bio, caption=caption)
        except Exception as exc:
            config.logger.warning(f"Subscription QR send failed: {exc}")
    # Fallback: never crash, never leave the payer without a way to pay.
    try:
        return await send_premium(
            peer, f"{caption}\n\n🔗 UPI link: `{upi}`"
        )
    except Exception as exc:
        config.logger.error(f"Subscription fallback send failed: {exc}")
        return None


async def send_month_choice(payer_id: int | None = None) -> bool:
    """Send the 1/2/3-month choice to the payer + a labelled copy to
    Mishbah. Returns True if the payer message was sent."""
    from emojis import send_premium

    sub = get_subscription()
    payer = int(payer_id or sub["payer_id"])
    text = build_month_choice_text()
    sent = False
    for peer, is_copy in _recipients({**sub, "payer_id": payer}):
        body = (COPY_PREFIX + text + COPY_NOTE) if is_copy else text
        try:
            await send_premium(peer, body, buttons=month_choice_buttons())
            if not is_copy:
                sent = True
        except Exception as exc:
            config.logger.error(
                f"Subscription month-choice send to {peer} failed: {exc}"
            )
    return sent


DEMO_PREFIX = "🧪 **DEMO — ye sirf preview hai**\n\n"


def build_demo_text() -> str:
    """Demo copy of the month-choice message, clearly labelled so
    Mishbah knows it is NOT a real payment request to him."""
    return (
        DEMO_PREFIX
        + build_month_choice_text()
        + "\n\n_(Demo hai — payer (8669862297) ko kuch nahi bheja gaya. "
        "Asli reminder pehli baar 26 Dec 2026 ko jayega.)_"
    )


async def send_demo_to_owner() -> bool:
    """Send the month-choice + a sample Rs 300 QR ONLY to Mishbah
    (OWNER_ID). The payer gets NOTHING. Used by /subdemo so Mishbah
    can see how the payment message looks without messaging the
    payer. Returns True if the demo QR was sent to the owner."""
    from emojis import send_premium

    demo_text = build_demo_text()
    try:
        await send_premium(
            OWNER_ID, demo_text, buttons=month_choice_buttons()
        )
    except Exception as exc:
        config.logger.error(f"Subscription demo text send failed: {exc}")
        return False
    demo_caption = (
        DEMO_PREFIX
        + "💳 **Payment — 1 month — ₹300 (SAMPLE QR)**\n\n"
        "Ye wahi QR hai jo payer ko milega — scan karke ₹300 pay hoga.\n"
        f"UPI ID: `{UPI_ID}` ({PAYEE_NAME})\n\n"
        "_(Demo hai — payer ko kuch nahi bheja gaya.)_"
    )
    msg = await _send_qr_photo(OWNER_ID, amount_for_months(1), demo_caption)
    return msg is not None


async def send_subscription_reminder(today: date | None = None) -> bool:
    """Send today's due reminder (QR photo + text) to the payer and a
    labelled copy to Mishbah. Records last_reminder_date/kind so the
    daily loop never double-sends. Returns True if sent to the payer."""
    from db import run_db

    today = today or _today_ist()
    sub = get_subscription()
    kind = reminder_kind(sub, today)
    if kind is None:
        return False
    amount = amount_due(sub, today)
    text = build_reminder_text(sub, today, kind)
    sent_to_payer = False
    for peer, is_copy in _recipients(sub):
        body = (COPY_PREFIX + text + COPY_NOTE) if is_copy else text
        msg = await _send_qr_photo(peer, amount, body)
        if msg is not None and not is_copy:
            sent_to_payer = True
            await _try_pin(peer, msg)  # group-only; DM failure is fine
    if sent_to_payer:
        sub["last_reminder_date"] = today.isoformat()
        sub["last_reminder_kind"] = kind
        await run_db(save_subscription, dict(sub))
    return sent_to_payer


@core.client.on(events.CallbackQuery(pattern=rb"^sub_pay_([123])$"))
async def subscription_pay_cb(event):
    """Payer tapped 1/2/3 months: generate that amount's QR and send
    it to them (+ a labelled copy to Mishbah). Only the payer or an
    admin may tap."""
    sender = event.sender_id
    sub = get_subscription()
    if sender != int(sub["payer_id"]) and sender not in state.ADMIN_IDS:
        return await event.answer(
            "Sirf payer ye button use kar sakta hai.", alert=True
        )
    try:
        months = int(event.pattern_match.group(1))
    except (ValueError, TypeError):
        return await event.answer("❌ Bad button.", alert=True)
    amount = amount_for_months(months)
    await event.answer()
    caption = (
        f"💳 **Payment — {months} month{'s' if months > 1 else ''} — ₹{amount}**\n\n"
        f"Ye QR scan karke ₹{amount} pay karo.\n"
        f"UPI ID: `{UPI_ID}` ({PAYEE_NAME})\n\n"
        "Payment karne ke baad Mishbah ko screenshot bhej do — "
        "wo /paid se confirm karega aur due date aage badha dega."
    )
    msg = await _send_qr_photo(sender, amount, caption)
    if msg is not None and sender != OWNER_ID:
        # Labelled copy for Mishbah (he is not the payer).
        copy_caption = COPY_PREFIX + caption + COPY_NOTE
        await _send_qr_photo(OWNER_ID, amount, copy_caption)


async def subscription_daily_check():
    """Daily loop (same shape as handlers.daily_button_analytics_digest):
    check once an hour; send the due reminder (3-day / 1-day / due /
    daily-overdue), flip status to suspended past the grace period,
    and tell Mishbah when the bot suspends. Never crashes the loop."""
    from db import run_db

    while True:
        try:
            today = _today_ist()
            sub = get_subscription()
            old_status = sub.get("status")
            new_status = update_status(sub, today)
            changed = new_status != old_status
            if new_status == "suspended" and changed:
                from emojis import send_premium

                try:
                    await send_premium(
                        OWNER_ID,
                        "⚠️ **Subscription OVERDUE — bot suspended mode ON.**\n\n"
                        f"Payer `{sub['payer_id']}` ne {sub['due_date']} tak "
                        f"₹{amount_due(sub, today)} pay nahi kiya.\n"
                        "Non-admin users ko ab maintenance message milega.\n"
                        "Payment milte hi `/paid` se clear kar do.",
                    )
                except Exception:
                    pass
            await send_subscription_reminder(today)
            if changed:
                await run_db(save_subscription, dict(sub))
        except Exception as exc:
            config.logger.error(f"Subscription daily check error: {exc}")
        await asyncio.sleep(3600)
