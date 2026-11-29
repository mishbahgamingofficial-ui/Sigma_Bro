"""Monthly subscription / payment reminders for Sigma_Bro.

Business rule (Mishbah, 29 Nov 2026): Sigma pays Mishbah Rs 300/month
(postpaid) for the bot. Cycle starts 2026-11-29, BUT the first Rs 300
is due 2026-12-29 — Mishbah 29 Nov 13:59 IST: "Abhi nahe 29 dec ko hi
bhejna" (do NOT send the first reminder now). Every paid month moves
the due date 30 days forward from the later of (old due date, today).

Payers (TWO, since 29 Nov 15:24 IST — Mishbah: "7056291013 payer
bana isko bhi"): Telegram users **9123256058 AND 7056291013**.
Model "dono me se ek" (confirmed 29 Nov 15:24 IST): EITHER one's
₹300 payment covers the month — NOT ₹300 each. Reminders, month
choice, QR and the "I Paid" UTR flow go to BOTH payers; a payment
from either one marks the month paid and both payers + Mishbah are
notified. The payer list is configurable via env
SUBSCRIPTION_PAYER_IDS (comma-separated); the old single
SUBSCRIPTION_PAYER_ID still works as a fallback. 7056291013 is a
confirmed Telegram ID (Mishbah 29 Nov 15:24 IST). The other
external admin 6097181868 does NOT pay, and Mishbah himself
8455891912 is NOT a payer. Do NOT send payment reminders to
7132153590 (that ID was never confirmed as a payer).

Sigma's real name is LAXMAN KUMAR (confirmed by Mishbah 29 Nov
14:26 IST). FamApp receipt emails show the sender as "LAXMAN KUMAR"
(sometimes a UPI ID instead of a name — matching accepts the name,
or a configured UPI handle via SUBSCRIPTION_PAYER_UPI).

AUTO-CONFIRM — TWO paths (both live since 29 Nov 14:33 IST,
Mishbah: "utr hi wala rakhte hai"):
1. UTR flow in the bot: either payer taps "Maine Payment Kar
Diya" under the QR, sends the 12-digit UTR, and Mishbah taps
Approve/Reject once — Approve marks paid like /paid.
2. Gmail checker (separate, outside this bot): reads FamApp "You
received ₹X" receipt emails and calls POST /subscription/confirm
with the sender + amount + 12-digit UTR from the mail.
match_famapp_receipt() is the matching rule for path 2:
sender must be LAXMAN KUMAR, amount exactly ₹300/600/900, UTR
exactly 12 digits, date on/after cycle start 2026-11-29.
CAUTION — the ₹1000 from LAXMAN KUMAR on 28 Nov 2026 (UTR
789204033688) arrived BEFORE the cycle started, so it is NOT a
subscription payment (amount is not 300/600/900 and the date is
before 2026-11-29); the matcher rejects it on both counts.
The ₹300 from 9973109786@axl on 28 Nov 2026 is NOT Sigma either
(Mishbah 29 Nov 14:25 IST) — wrong sender, rejected.

Copies: every reminder / month-choice / QR also goes to Mishbah
(8455891912) as a clearly labelled preview copy ("[COPY — payer ko
bheja gaya]") so he can see what the payers got. The copy NEVER asks
Mishbah to pay. /paid, /substatus and /subremind are Mishbah-only
(they live in admin_slash.py, behind @admin_only). /subdemo is also
Mishbah-only: it sends a DEMO month-choice + sample Rs 300 QR ONLY
to Mishbah (8455891912) so he can see how it looks — NEITHER payer
(9123256058, 7056291013) gets anything from /subdemo.

OWNER-ONLY CONFIRMATION PAGE (29 Nov 15:50 IST — LIVE BUG FIX):
a non-owner admin saw the admin Payment page and tapped "3 Month",
wrongly marking 3 months paid (due 2027-03-29) with NO payment
received — first real due is 2026-12-29, paid 0. The SUBSCRIPTION
status + 1/2/3 Months Paid buttons are now visible ONLY to the
owner (8455891912). Any other admin/payer tapping Payment gets the
PAYER payment flow instead (month-choice + QR). The mark-paid
callbacks and /paid reject non-owners and change nothing.
Custom months (payer flow only): a payer can pick any 1–12 months
— QR is months×300, UTR + Approve advance the due date by that
many months; the FamApp matcher + webhook accept 1–12 months too.
/setdue (owner-only, admin_slash.py) repairs a wrong due date:
`/setdue 2026-12-29 0` puts the live state back to first-due /
0 paid months.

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


def _parse_payer_ids(raw) -> list[int]:
    """Parse a comma-separated payer list ("9123256058,7056291013")
    into a deduped list of ints, preserving order. Non-numeric
    parts are ignored."""
    out: list[int] = []
    for part in str(raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit() and int(part) not in out:
            out.append(int(part))
    return out


# Payers: 9123256058 AND 7056291013 (second added 29 Nov 15:24 IST,
# confirmed Telegram ID; model "dono me se ek" — either one's
# payment covers the month). Set SUBSCRIPTION_PAYER_IDS in Render
# env vars to change the list without a code edit; the old single
# SUBSCRIPTION_PAYER_ID still works as a fallback (it becomes the
# whole list). Read live in resolve_payer_ids(), so tests can patch
# the env; this module-level default is only the import-time value.
DEFAULT_PAYER_IDS = (
    _parse_payer_ids(os.environ.get("SUBSCRIPTION_PAYER_IDS", ""))
    or (
        [int(os.environ["SUBSCRIPTION_PAYER_ID"])]
        if os.environ.get("SUBSCRIPTION_PAYER_ID", "").strip().isdigit()
        else []
    )
    or [9123256058, 7056291013]
)
# Sigma's real name (confirmed by Mishbah 29 Nov 14:26 IST) — the
# sender shown on FamApp receipt emails. A UPI handle may be set
# via SUBSCRIPTION_PAYER_UPI if his mails ever show that instead
# of the name; empty means name-only matching.
PAYER_NAME = os.environ.get("SUBSCRIPTION_PAYER_NAME", "LAXMAN KUMAR")
PAYER_UPI = os.environ.get("SUBSCRIPTION_PAYER_UPI", "").strip()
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
    # "payer_id" is kept as the FIRST payer for backwards compat
    # (old rows / old code read it); "payer_ids" is authoritative.
    # A stored row WITHOUT payer_ids means "no list saved yet" —
    # it does NOT fall back to [payer_id] (that would silently drop
    # the second payer after the multi-payer migration); the
    # default list applies instead (see get_subscription()).
    "payer_id": DEFAULT_PAYER_IDS[0],
    "payer_ids": list(DEFAULT_PAYER_IDS),
    "cycle_start": CYCLE_START,
    # First payment due 2026-12-29, NOT on cycle start day. The hourly
    # daily check only fires 3 days before the due date (2026-12-26),
    # so nothing is sent to the payers before then. /paid advances it
    # by 30 days per month paid.
    "due_date": FIRST_DUE_DATE,
    "last_paid_date": "",
    "last_paid_by": 0,  # Telegram ID of the payer who paid last (0 = unknown)
    "months_paid": 0,
    "status": "active",  # active | overdue | suspended
    "last_reminder_date": "",
    "last_reminder_kind": "",
    # Pending UTR (29 Nov 2026): a payer tapped "I Paid" and sent a
    # 12-digit UTR; Mishbah Approve/Reject karne tak pending rehta
    # hai. Approve -> mark_paid + UTR seen-store me; Reject -> clear.
    # pending_payer_id records WHICH payer sent it.
    "pending_utr": "",
    "pending_amount": 0,
    "pending_months": 0,
    "pending_at": "",
    "pending_payer_id": 0,
}


# ------------------------------------------------------------------
# Pure helpers (no Telegram, no DB — unit-tested)
# ------------------------------------------------------------------
def resolve_payer_ids(sub: dict | None = None) -> list[int]:
    """The payer list. Precedence: SUBSCRIPTION_PAYER_IDS env
    (comma-separated) > legacy SUBSCRIPTION_PAYER_ID env (single,
    becomes the whole list) > the stored row's payer_ids > the
    default [9123256058, 7056291013]. Never falls back to another
    admin ID. Env is read live so tests can patch it."""
    parsed = _parse_payer_ids(os.environ.get("SUBSCRIPTION_PAYER_IDS", ""))
    if parsed:
        return parsed
    legacy = os.environ.get("SUBSCRIPTION_PAYER_ID", "").strip()
    if legacy.isdigit():
        return [int(legacy)]
    if sub is not None:
        stored = sub.get("payer_ids")
        if isinstance(stored, str):
            parsed = _parse_payer_ids(stored)
            if parsed:
                return parsed
        elif isinstance(stored, (list, tuple)):
            parsed = []
            for pid in stored:
                try:
                    pid = int(pid)
                except (TypeError, ValueError):
                    continue
                if pid and pid not in parsed:
                    parsed.append(pid)
            if parsed:
                return parsed
    return list(DEFAULT_PAYER_IDS)


def resolve_payer_id() -> int:
    """Backwards compat: the FIRST payer ID (old single-payer
    callers). Prefer resolve_payer_ids() for new code."""
    return resolve_payer_ids()[0]


def is_owner(uid) -> bool:
    """True ONLY for Mishbah (8455891912) — the only person who may
    see the mark-paid confirmation page or run /paid / /setdue.
    Every other admin/payer gets the payer payment flow instead."""
    try:
        return int(uid) == OWNER_ID
    except (TypeError, ValueError):
        return False


# Custom months (payer flow): a payer may pick any 1–12 months.
MAX_CUSTOM_MONTHS = 12


def amount_for_months(months: int) -> int:
    """Rs due for `months` months at Rs 300/month (1->300, 2->600, 3->900)."""
    months = int(months)
    if months < 1:
        raise ValueError("months must be >= 1")
    return PRICE_PER_MONTH * months


def validate_utr(utr) -> bool:
    """A UPI UTR is exactly 12 digits (leading/trailing spaces ok)."""
    if utr is None:
        return False
    text = str(utr).strip()
    return len(text) == 12 and text.isdigit()


def match_famapp_receipt(sender, amount, utr, receipt_date) -> tuple | None:
    """Match a FamApp receipt email against the subscription rule.

    sender: the "from ..." name/UPI shown in the mail body.
    amount: rupees received. utr: the 12-digit UTR from the mail.
    receipt_date: "YYYY-MM-DD" string or a date (mail date).
    Returns (months, amount) on a match, else None. Pure function.

    Rules: sender must contain "LAXMAN KUMAR" (case-insensitive)
    or the configured PAYER_UPI handle; amount must be exactly
    Rs months×300 for 1–12 months (300/600/900, or a custom
    1200+ for 4–12 months); UTR exactly 12 digits; date on
    or after cycle start 2026-11-29 (so the pre-cycle Rs 1000 from
    LAXMAN KUMAR on 28 Nov 2026 is rejected, as is any Rs 300 from
    a different sender such as 9973109786@axl)."""
    if sender is None or amount is None or receipt_date is None:
        return None
    name = str(sender).strip().lower()
    name_ok = bool(name) and PAYER_NAME.lower() in name
    if not name_ok and PAYER_UPI:
        name_ok = PAYER_UPI.lower() in name
    if not name_ok:
        return None
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return None
    if amount % PRICE_PER_MONTH != 0:
        return None
    months = amount // PRICE_PER_MONTH
    if months < 1 or months > MAX_CUSTOM_MONTHS:
        return None
    if not validate_utr(utr):
        return None
    if isinstance(receipt_date, str):
        try:
            receipt_date = _parse_date(receipt_date.strip()[:10])
        except (ValueError, TypeError):
            return None
    try:
        if receipt_date < _parse_date(CYCLE_START):
            return None
    except (TypeError, AttributeError):
        return None
    return (amount // PRICE_PER_MONTH, amount)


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
    Never raises on a missing/partial stored row. payer_ids is
    always a non-empty list; payer_id is its first element."""
    stored = state.subscription if isinstance(state.subscription, dict) else {}
    sub = dict(DEFAULT_SUBSCRIPTION)
    sub["payer_ids"] = list(DEFAULT_SUBSCRIPTION["payer_ids"])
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
        if key == "payer_ids":
            if isinstance(value, str):
                value = _parse_payer_ids(value)
            elif isinstance(value, (list, tuple)):
                parsed = []
                for pid in value:
                    try:
                        pid = int(pid)
                    except (TypeError, ValueError):
                        continue
                    if pid and pid not in parsed:
                        parsed.append(pid)
                value = parsed
            else:
                continue
            if not value:
                continue
        sub[key] = value
    if not sub.get("payer_ids"):
        sub["payer_ids"] = resolve_payer_ids(stored)
    sub["payer_id"] = int(sub["payer_ids"][0])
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


def mark_paid(sub: dict, months: int, today: date | None = None,
              paid_by: int | None = None) -> dict:
    """Record a payment of `months` months. Due date advances 30 days
    per month from the later of (old due date, today) so a late payment
    never leaves the next due date already in the past. Clears the
    suspension and the reminder throttle. `paid_by` (optional) is the
    Telegram ID of the payer who paid — stored as last_paid_by so the
    admin Payment page can show which payer paid last. Mutates +
    returns `sub`."""
    today = today or _today_ist()
    months = int(months)
    if months < 1:
        raise ValueError("months must be >= 1")
    base = max(_parse_date(sub["due_date"]), today)
    sub["due_date"] = (base + timedelta(days=CYCLE_DAYS * months)).isoformat()
    sub["last_paid_date"] = today.isoformat()
    if paid_by:
        sub["last_paid_by"] = int(paid_by)
    sub["months_paid"] = int(sub.get("months_paid") or 0) + months
    sub["status"] = "active"
    sub["last_reminder_date"] = ""
    sub["last_reminder_kind"] = ""
    # A payment also settles any pending UTR review.
    sub["pending_utr"] = ""
    sub["pending_amount"] = 0
    sub["pending_months"] = 0
    sub["pending_at"] = ""
    sub["pending_payer_id"] = 0
    return sub


def set_due_date(sub: dict, due_iso: str, months_paid=None,
                 today: date | None = None) -> dict:
    """Owner correction (used by /setdue): set the due date
    explicitly, and the paid-months total if given. Status is
    recomputed from the new due date, so a future due date clears
    a suspension. Setting paid months to 0 also clears the last
    payment record (last_paid_date / last_paid_by) — that is the
    repair for a wrongly marked payment. Returns {"ok": True,
    "due_date", "months_paid", "status"} or {"ok": False, "error"}.
    Pure (no DB writes — the caller saves)."""
    today = today or _today_ist()
    try:
        due = _parse_date(str(due_iso).strip())
    except (ValueError, TypeError, AttributeError):
        return {"ok": False,
                "error": "Date galat hai — YYYY-MM-DD format me bhejo."}
    if months_paid is not None:
        try:
            months_paid = int(months_paid)
        except (TypeError, ValueError):
            return {"ok": False,
                    "error": "Paid months number hona chahiye."}
        if months_paid < 0:
            return {"ok": False,
                    "error": "Paid months 0 ya zyada hona chahiye."}
    sub["due_date"] = due.isoformat()
    if months_paid is not None:
        sub["months_paid"] = months_paid
        if months_paid == 0:
            sub["last_paid_date"] = ""
            sub["last_paid_by"] = 0
    update_status(sub, today)
    return {"ok": True, "due_date": sub["due_date"],
            "months_paid": int(sub.get("months_paid") or 0),
            "status": sub["status"]}


def set_pending_utr(sub: dict, utr: str, amount: int, months: int,
                    today: date | None = None, payer_id: int = 0) -> dict:
    """Store a payer-submitted UTR as pending review. `payer_id`
    records WHICH payer sent it. Pure (no DB)."""
    today = today or _today_ist()
    if not validate_utr(utr):
        raise ValueError("UTR must be exactly 12 digits.")
    sub["pending_utr"] = str(utr).strip()
    sub["pending_amount"] = int(amount)
    sub["pending_months"] = int(months)
    sub["pending_at"] = today.isoformat()
    sub["pending_payer_id"] = int(payer_id or 0)
    return sub


def clear_pending_utr(sub: dict) -> dict:
    """Drop the pending UTR review. Pure (no DB)."""
    sub["pending_utr"] = ""
    sub["pending_amount"] = 0
    sub["pending_months"] = 0
    sub["pending_at"] = ""
    sub["pending_payer_id"] = 0
    return sub


def approve_pending_utr(sub: dict, utr: str, today: date | None = None) -> dict:
    """Approve the pending UTR: marks paid exactly like /paid
    (due date advances 30 days/month, suspension cleared) and
    clears the pending review. Returns {"ok": True, "next_due",
    "months", "amount", "paid_by"} or {"ok": False, "error": ...}.
    Pure (no DB writes — the caller saves + records the UTR)."""
    today = today or _today_ist()
    pending = str(sub.get("pending_utr") or "")
    if not pending or pending != str(utr).strip():
        return {"ok": False, "error": "Ye UTR ab pending nahi hai."}
    months = int(sub.get("pending_months") or 0)
    amount = int(sub.get("pending_amount") or 0)
    if months < 1 or amount != amount_for_months(months):
        return {"ok": False, "error": "Pending payment ka amount galat hai."}
    paid_by = int(sub.get("pending_payer_id") or 0) or None
    mark_paid(sub, months, today, paid_by=paid_by)
    return {"ok": True, "next_due": sub["due_date"], "months": months,
            "amount": amount, "paid_by": paid_by}


def reject_pending_utr(sub: dict, utr: str) -> dict:
    """Reject the pending UTR: clears it WITHOUT moving the due
    date. Returns {"ok": True} or {"ok": False, "error": ...}."""
    pending = str(sub.get("pending_utr") or "")
    if not pending or pending != str(utr).strip():
        return {"ok": False, "error": "Ye UTR ab pending nahi hai."}
    clear_pending_utr(sub)
    return {"ok": True}


# ------------------------------------------------------------------
# Seen UTRs + payment confirmation (sync — run via run_db, like
# _submit_uid_once in dashboard.py). The UTR comes from the FamApp
# receipt EMAIL, never from the payer typing in the bot.
# ------------------------------------------------------------------
def is_utr_used(utr: str) -> bool:
    """True if this UTR already confirmed a payment (anti-replay)."""
    from db import get_connection

    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM subscription_utrs WHERE utr = ?", (str(utr).strip(),))
        return cur.fetchone() is not None


def record_utr(utr: str, amount: int, months: int, sender: str) -> None:
    """Record a used UTR. Raises on a duplicate (utr is the PK)."""
    from db import get_connection

    with get_connection() as conn:
        conn.execute(
            "INSERT INTO subscription_utrs (utr, amount, months, sender, used_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                str(utr).strip(),
                int(amount),
                int(months),
                str(sender or "")[:120],
                datetime.now(config.IST).strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )


def confirm_payment_sync(months, utr, amount, sender, today: date | None = None) -> dict:
    """Confirm a payment from a FamApp receipt (the Gmail checker's
    path, via POST /subscription/confirm). Validates months/amount/
    UTR, rejects a UTR that already confirmed a payment, then marks
    paid exactly like /paid does. Returns {"ok": True, "next_due",
    "months", "amount"} or {"ok": False, "error": ...}. Never raises."""
    today = today or _today_ist()
    try:
        months = int(months)
        amount = int(amount)
    except (TypeError, ValueError):
        return {"ok": False, "error": "months/amount must be numbers."}
    if months < 1 or months > MAX_CUSTOM_MONTHS:
        return {"ok": False, "error": "months must be 1 to 12."}
    if amount != amount_for_months(months):
        return {"ok": False, "error": "amount does not match months."}
    if not validate_utr(utr):
        return {"ok": False, "error": "UTR must be exactly 12 digits."}
    try:
        if is_utr_used(utr):
            return {"ok": False, "error": "UTR already used."}
    except Exception as exc:
        config.logger.error(f"Subscription UTR lookup failed: {exc}")
        return {"ok": False, "error": "UTR check failed, try again."}
    sub = get_subscription()
    mark_paid(sub, months, today)
    try:
        save_subscription(sub)
    except Exception as exc:
        config.logger.error(f"Subscription save after confirm failed: {exc}")
        return {"ok": False, "error": "Could not save payment, try again."}
    try:
        record_utr(utr, amount, months, sender)
    except Exception as exc:
        # Payment is already applied + saved; a failed UTR record only
        # loses the replay-guard for this one UTR — log, do not fail.
        config.logger.error(f"Subscription UTR record failed: {exc}")
    return {
        "ok": True,
        "next_due": sub["due_date"],
        "months": months,
        "amount": amount,
    }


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
        "• 3 months — **₹900**\n"
        "• Custom — **jitne month chaho (1–12)** — neeche "
        "'Custom Months' dabao.\n\n"
        "Neeche button dabao — us amount ka QR aa jayega.\n"
        f"UPI ID: `{UPI_ID}` ({PAYEE_NAME})"
    )


def build_payment_admin_payload(viewer_id=None) -> tuple[str, list]:
    """Admin Payment page — OWNER-ONLY confirmation (29 Nov 15:50
    IST fix: a non-owner admin saw this page and tapped '3 Month',
    wrongly marking 3 months paid with no payment received).

    viewer_id == OWNER_ID (8455891912) -> the SUBSCRIPTION status
    + 1/2/3 Months Paid buttons (same work as /substatus + /paid,
    without typing a command).
    ANY other viewer (payer, admin, anyone — and viewer_id=None,
    the SAFE default) -> the PAYER payment flow instead:
    month-choice (1/2/3/custom) + QR, never the mark-paid buttons.
    Callers MUST pass the real viewer id to show the owner page."""
    from emojis import PREMIUM_EMOJI, ibtn
    from ui import HOME_BACK_ROW, admin_header, admin_section

    if viewer_id is not None and is_owner(viewer_id):
        sub = get_subscription()
        today = date.today().isoformat()
        state_label = "✅ Paid" if sub["due_date"] > today else "⚠️ Due"
        payer_ids = ", ".join(str(p) for p in resolve_payer_ids(sub))
        last_by = int(sub.get("last_paid_by") or 0)
        return (
            f"{admin_header('💳 SUBSCRIPTION', 'PAYMENT STATUS')}\n\n"
            + admin_section(
                "📅 CURRENT CYCLE",
                [
                    f"Status — `{state_label}`",
                    f"Due date — `{sub['due_date']}`",
                    f"Paid months — `{sub['months_paid']}`",
                    f"Suspended — `{'YES' if sub.get('status') == 'suspended' else 'NO'}`",
                    f"Payers — `{payer_ids}`",
                    f"Last paid by — `{last_by or '—'}`",
                ],
            )
            + "\n\n👇 *Payment aa gaya ho to months chuno:*",
            [
                [
                    ibtn("✅ 1 Month Paid", data=b"adm_pay_1", style="success", icon=PREMIUM_EMOJI["check"]),
                    ibtn("✅ 2 Months Paid", data=b"adm_pay_2", style="success", icon=PREMIUM_EMOJI["check"]),
                    ibtn("✅ 3 Months Paid", data=b"adm_pay_3", style="success", icon=PREMIUM_EMOJI["check"]),
                ],
                [
                    ibtn(
                        "🔄 Status Refresh",
                        data=b"adm_open_pay",
                        style="primary",
                        icon=PREMIUM_EMOJI["refresh"],
                    )
                ],
                HOME_BACK_ROW,
            ],
        )
    # Non-owner (or unknown viewer): the payer payment flow only —
    # month-choice + QR. Mark-paid buttons must NEVER reach them.
    return (build_month_choice_text(), month_choice_buttons())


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
        [ibtn("✏️ Custom Months", data=b"sub_pay_custom", style="primary",
              icon=PREMIUM_EMOJI["pencil"])],
        [ibtn("⬅ Back", data=b"sub_back_home",
              icon=PREMIUM_EMOJI["left"])],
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
    base = (
        "💳 **Subscription Status**\n\n"
        f"Payer IDs: `{', '.join(str(p) for p in resolve_payer_ids(sub))}`\n"
        f"Owner (Mishbah): `{OWNER_ID}`\n"
        f"Monthly: **₹{PRICE_PER_MONTH}**\n"
        f"Due date: **{sub['due_date']}** ({when})\n"
        f"Amount due: **₹{amount_due(sub, today)}**\n"
        f"Last paid: **{sub.get('last_paid_date') or '—'}**"
        f" (by `{sub.get('last_paid_by') or '—'}`)\n"
        f"Months paid total: **{sub.get('months_paid') or 0}**\n"
        f"Status: **{status.upper()}**\n"
        f"UPI ID: `{UPI_ID}`"
    )
    if sub.get("pending_utr"):
        return base + (
            f"\n\n⏳ **Pending UTR review:** `{sub['pending_utr']}` — "
            f"₹{sub.get('pending_amount') or 0} "
            f"({sub.get('pending_months') or 0} month) — "
            f"payer `{sub.get('pending_payer_id') or '—'}` — "
            "Mishbah Approve/Reject karega."
        )
    return base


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
    payer_ids = ",".join(str(p) for p in resolve_payer_ids(sub))
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO subscription "
            "(id, payer_id, payer_ids, due_date, cycle_start, last_paid_date, "
            "last_paid_by, months_paid, status, last_reminder_date, "
            "last_reminder_kind, pending_utr, pending_amount, "
            "pending_months, pending_at, pending_payer_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                1,
                int(sub["payer_id"]),
                payer_ids,
                sub["due_date"],
                sub.get("cycle_start") or CYCLE_START,
                sub.get("last_paid_date") or "",
                int(sub.get("last_paid_by") or 0),
                int(sub.get("months_paid") or 0),
                sub.get("status") or "active",
                sub.get("last_reminder_date") or "",
                sub.get("last_reminder_kind") or "",
                str(sub.get("pending_utr") or ""),
                int(sub.get("pending_amount") or 0),
                int(sub.get("pending_months") or 0),
                str(sub.get("pending_at") or ""),
                int(sub.get("pending_payer_id") or 0),
            ),
        )


def load_subscription_row(conn) -> None:
    """Read the subscription row into state.subscription. Called from
    db.load_from_db(); tolerates a missing table (pre-migration DB)."""
    try:
        from db import table_columns

        cur = conn.cursor()
        _cols = table_columns(conn, "subscription")
        _has_pending = {"pending_utr", "pending_amount",
                        "pending_months", "pending_at"} <= _cols
        _has_multi = {"payer_ids", "last_paid_by",
                      "pending_payer_id"} <= _cols
        _select = ["payer_id", "due_date", "cycle_start", "last_paid_date",
                   "months_paid", "status", "last_reminder_date",
                   "last_reminder_kind"]
        if _has_pending:
            _select += ["pending_utr", "pending_amount",
                        "pending_months", "pending_at"]
        if _has_multi:
            _select += ["payer_ids", "last_paid_by", "pending_payer_id"]
        cur.execute(
            "SELECT " + ", ".join(_select)
            + " FROM subscription WHERE id = 1"
        )
        row = cur.fetchone()
    except Exception:
        return
    if not row:
        return
    data = dict(zip(_select, row))
    state.subscription = {
        "payer_id": int(data.get("payer_id") or 0) or resolve_payer_id(),
        "payer_ids": _parse_payer_ids(data.get("payer_ids") or ""),
        "cycle_start": data.get("cycle_start") or CYCLE_START,
        "due_date": data.get("due_date") or FIRST_DUE_DATE,
        "last_paid_date": data.get("last_paid_date") or "",
        "last_paid_by": int(data.get("last_paid_by") or 0),
        "months_paid": int(data.get("months_paid") or 0),
        "status": data.get("status") or "active",
        "last_reminder_date": data.get("last_reminder_date") or "",
        "last_reminder_kind": data.get("last_reminder_kind") or "",
        "pending_utr": data.get("pending_utr") or "",
        "pending_amount": int(data.get("pending_amount") or 0),
        "pending_months": int(data.get("pending_months") or 0),
        "pending_at": data.get("pending_at") or "",
        "pending_payer_id": int(data.get("pending_payer_id") or 0),
    }
    # A row saved before the multi-payer change has no payer_ids —
    # get_subscription() fills the default list (both payers) on
    # first read; do NOT fall back to the single stored payer_id
    # here, that would silently drop the second payer.


# ------------------------------------------------------------------
# Sending (async; Telethon)
# ------------------------------------------------------------------
def _recipients(sub: dict, only_payer: int | None = None) -> list[tuple[int, bool]]:
    """[(payer, False), ...] + [(owner, True)] — every payer gets the
    plain message, the owner gets ONE labelled copy. `only_payer`
    restricts to a single payer (used when one payer tapped a
    month button — the other payer does not need that QR). If a
    payer somehow equals the owner (should never happen), send once
    with no copy."""
    payers = (
        [int(only_payer)] if only_payer is not None
        else resolve_payer_ids(sub)
    )
    recipients: list[tuple[int, bool]] = []
    for pid in payers:
        if pid == OWNER_ID:
            continue
        if (pid, False) not in recipients:
            recipients.append((pid, False))
    if not recipients:
        return [(OWNER_ID, False)]
    recipients.append((OWNER_ID, True))
    return recipients


async def notify_payers(text: str) -> None:
    """Best-effort notice to EVERY payer (e.g. payment confirmed).
    Never raises — a failed send to one payer must not block the
    other payer or the caller."""
    from emojis import send_premium

    for pid in resolve_payer_ids():
        try:
            await send_premium(pid, text)
        except Exception as exc:
            config.logger.error(
                f"Subscription payer notify to {pid} failed: {exc}"
            )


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


async def _send_qr_photo(peer: int, amount: int, caption: str,
                       buttons=None):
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
            return await core.client.send_file(
                peer, bio, caption=caption, buttons=buttons
            )
        except Exception as exc:
            config.logger.warning(f"Subscription QR send failed: {exc}")
    # Fallback: never crash, never leave the payer without a way to pay.
    try:
        return await send_premium(
            peer, f"{caption}\n\n🔗 UPI link: `{upi}`", buttons=buttons
        )
    except Exception as exc:
        config.logger.error(f"Subscription fallback send failed: {exc}")
        return None


# Transient (in-memory only) UTR flow state. The pending UTR itself
# lives in the subscription DB row once submitted; these dicts only
# remember which QR the payer last got (months/amount) and whether
# we are waiting for their UTR text. A restart clears them — the
# payer just taps "I Paid" again.
_last_qr: dict[int, dict] = {}
_awaiting_utr: dict[int, dict] = {}


def paid_button() -> list:
    """'I Paid' button under a payer QR photo, plus a Back row
    to the main menu so the payer is never stuck on the QR."""
    from emojis import PREMIUM_EMOJI, ibtn

    # Every ibtn() call site must carry a literal icon=PREMIUM_EMOJI[...]
    # (repo style test counts call sites vs icon= occurrences).
    return [
        [ibtn("✅ Maine Payment Kar Diya", data=b"sub_paid",
              style="success", icon=PREMIUM_EMOJI["check"])],
        [ibtn("⬅ Back", data=b"sub_back_home",
              icon=PREMIUM_EMOJI["left"])],
    ]


def utr_review_buttons(utr: str) -> list:
    """Approve / Reject buttons on the UTR review sent to Mishbah."""
    from emojis import PREMIUM_EMOJI, ibtn

    # Every ibtn() call site must carry a literal icon=PREMIUM_EMOJI[...]
    # (repo style test counts call sites vs icon= occurrences).
    return [[
        ibtn("✅ Approve", data=f"sub_utr_ok:{utr}".encode(),
             style="success", icon=PREMIUM_EMOJI["check"]),
        ibtn("❌ Reject", data=f"sub_utr_no:{utr}".encode(),
             style="danger", icon=PREMIUM_EMOJI["cross"]),
    ]]


async def send_month_choice(payer_id: int | None = None) -> bool:
    """Send the 1/2/3-month choice to the payer(s) + a labelled copy
    to Mishbah. `payer_id` given → only that payer; None → BOTH
    payers. Returns True if a payer message was sent."""
    from emojis import send_premium

    sub = get_subscription()
    text = build_month_choice_text()
    sent = False
    for peer, is_copy in _recipients(sub, only_payer=payer_id):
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
        + "\n\n_(Demo hai — payers (9123256058, 7056291013) ko kuch nahi bheja gaya. "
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
    """Send today's due reminder (QR photo + text) to BOTH payers and
    a labelled copy to Mishbah. Records last_reminder_date/kind so the
    daily loop never double-sends. Returns True if sent to a payer."""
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
        # The payer's QR carries the "I Paid" button; copies don't.
        buttons = None if is_copy else paid_button()
        msg = await _send_qr_photo(peer, amount, body, buttons=buttons)
        if msg is not None and not is_copy:
            sent_to_payer = True
            _last_qr[peer] = {
                "months": max(1, months_overdue(sub, today)),
                "amount": amount,
            }
            await _try_pin(peer, msg)  # group-only; DM failure is fine
    if sent_to_payer:
        sub["last_reminder_date"] = today.isoformat()
        sub["last_reminder_kind"] = kind
        await run_db(save_subscription, dict(sub))
    return sent_to_payer


async def _send_payer_qr(sender: int, months: int, amount: int) -> None:
    """Send a payer their UPI QR for `months` months (₹months×300)
    with the 'I Paid' button, plus a labelled copy to Mishbah.
    Remembers the QR in _last_qr so 'I Paid' knows the amount."""
    caption = (
        f"💳 **Payment — {months} month{'s' if months > 1 else ''} — ₹{amount}**\n\n"
        f"👉 **QR scan karo → ₹{amount} pay karo → neeche "
        "'Maine Payment Kar Diya' dabao → 12-digit UTR bhejo.**\n\n"
        f"UPI ID: `{UPI_ID}` ({PAYEE_NAME})\n\n"
        "_(Mishbah confirm karte hi due date aage badh jayegi.)_"
    )
    _last_qr[sender] = {"months": months, "amount": amount}
    msg = await _send_qr_photo(sender, amount, caption,
                               buttons=paid_button())
    if msg is not None and sender != OWNER_ID:
        # Labelled copy for Mishbah (he is not the payer).
        copy_caption = COPY_PREFIX + caption + COPY_NOTE
        await _send_qr_photo(OWNER_ID, amount, copy_caption)


@core.client.on(events.CallbackQuery(pattern=rb"^sub_pay_([123])$"))
async def subscription_pay_cb(event):
    """Payer tapped 1/2/3 months: generate that amount's QR and send
    it to them (+ a labelled copy to Mishbah). Only a payer or an
    admin may tap."""
    sender = event.sender_id
    sub = get_subscription()
    if sender not in resolve_payer_ids(sub) and sender not in state.ADMIN_IDS:
        return await event.answer(
            "Sirf payer ye button use kar sakta hai.", alert=True
        )
    try:
        months = int(event.pattern_match.group(1))
    except (ValueError, TypeError):
        return await event.answer("❌ Bad button.", alert=True)
    await event.answer()
    await _send_payer_qr(sender, months, amount_for_months(months))


# Transient (in-memory only) custom-months flow state: a payer
# tapped "Custom Months" and we are waiting for their 1–12 number.
# A restart clears it — the payer just taps the button again.
_awaiting_custom_months: dict[int, bool] = {}


@core.client.on(events.CallbackQuery(pattern=rb"^sub_pay_custom$"))
async def subscription_pay_custom_cb(event):
    """Payer tapped 'Custom Months': ask how many months (1–12).
    Only a payer or an admin may tap."""
    from emojis import send_premium

    sender = event.sender_id
    sub = get_subscription()
    if sender not in resolve_payer_ids(sub) and sender not in state.ADMIN_IDS:
        return await event.answer(
            "Sirf payer ye button use kar sakta hai.", alert=True
        )
    _awaiting_custom_months[sender] = True
    await event.answer()
    await send_premium(
        sender,
        "✏️ **Custom Months**\n\n"
        "Kitne month ka payment karna hai?\n\n"
        "**1 se 12 tak ka number bhejo** — jaise `4` (4 months = ₹1200).\n\n"
        "Us amount ka QR aa jayega.",
    )


@core.client.on(events.NewMessage(
    incoming=True,
    func=lambda e: e.is_private and e.sender_id in _awaiting_custom_months,
))
async def subscription_custom_months_message(event):
    """Payer's reply while we wait for their custom-months number.
    Registered after the UTR handler (import order); a payer is
    never in both waits at once, and this raises StopPropagation
    so the number never opens a support ticket."""
    from emojis import send_premium

    sender = event.sender_id
    text = (event.raw_text or "").strip()
    # A command while waiting is not a number — let other handlers run.
    if text.startswith("/"):
        _awaiting_custom_months.pop(sender, None)
        return
    try:
        months = int(text)
    except (TypeError, ValueError):
        months = 0
    if months < 1 or months > MAX_CUSTOM_MONTHS:
        await send_premium(
            sender,
            "❌ **Number galat hai.**\n\n"
            f"**1 se {MAX_CUSTOM_MONTHS} tak** ka number bhejo — "
            "jaise `4` (4 months = ₹1200).",
        )
        raise events.StopPropagation
    _awaiting_custom_months.pop(sender, None)
    await _send_payer_qr(sender, months, amount_for_months(months))
    raise events.StopPropagation


@core.client.on(events.CallbackQuery(pattern=rb"^sub_back_home$"))
async def subscription_back_home_cb(event):
    """⬅ Back from the payment flow (month choice / QR): clear any
    pending UTR wait, then show the main user menu. Local import
    of handlers avoids a circular import (handlers imports this
    module at top level)."""
    from handlers import send_user_menu

    _awaiting_utr.pop(event.sender_id, None)
    await event.answer()
    try:
        await event.delete()
    except Exception:
        pass
    await send_user_menu(event.sender_id)



@core.client.on(events.CallbackQuery(pattern=rb"^sub_paid$"))
async def subscription_paid_cb(event):
    """Payer tapped 'Maine Payment Kar Diya': ask for the 12-digit
    UTR. Only a payer or an admin may tap."""
    from emojis import send_premium

    sender = event.sender_id
    sub = get_subscription()
    if sender not in resolve_payer_ids(sub) and sender not in state.ADMIN_IDS:
        return await event.answer(
            "Sirf payer ye button use kar sakta hai.", alert=True
        )
    last = _last_qr.get(sender) or {}
    months = int(last.get("months") or max(1, months_overdue(sub)))
    amount = int(last.get("amount") or amount_for_months(months))
    _awaiting_utr[sender] = {"months": months, "amount": amount}
    await event.answer()
    await send_premium(
        sender,
        f"✅ **Payment kar diya — ab UTR bhejo.**\n\n"
        f"Amount: **₹{amount}** ({months} month"
        f"{'s' if months > 1 else ''})\n\n"
        "Apna **12-digit UTR** number yahan type karke bhejo — "
        "wo UPI/FamApp receipt me hota hai.\n\n"
        "Mishbah confirm karte hi due date aage badh jayegi.",
    )


@core.client.on(events.NewMessage(
    incoming=True,
    func=lambda e: e.is_private and e.sender_id in _awaiting_utr,
))
async def subscription_utr_message(event):
    """Payer's reply while we wait for their UTR. Registered before
    chat.seamless_chat_handler (import order), and raises
    StopPropagation so the UTR never opens a support ticket."""
    from db import run_db
    from emojis import send_premium

    sender = event.sender_id
    text = (event.raw_text or "").strip()
    # A command while waiting is not a UTR — let other handlers run.
    if text.startswith("/"):
        _awaiting_utr.pop(sender, None)
        return
    awaiting = _awaiting_utr.get(sender) or {}
    if not validate_utr(text):
        await send_premium(
            sender,
            "❌ **UTR galat hai.**\n\n"
            "UTR exactly **12 digits** ka hota hai (sirf numbers) — "
            "apni UPI/FamApp receipt se copy karke dobara bhejo.",
        )
        raise events.StopPropagation
    _awaiting_utr.pop(sender, None)
    sub = get_subscription()
    set_pending_utr(
        sub, text, int(awaiting.get("amount") or 0),
        int(awaiting.get("months") or 1),
        payer_id=sender,
    )
    await run_db(save_subscription, dict(sub))
    await send_premium(
        sender,
        f"✅ **UTR mil gaya: `{text}`**\n\n"
        f"Amount: **₹{sub['pending_amount']}** "
        f"({sub['pending_months']} month"
        f"{'s' if sub['pending_months'] > 1 else ''})\n\n"
        "Mishbah confirm karte hi due date aage badh jayegi.",
    )
    review = (
        "💳 **Payment UTR — Approve karo?**\n\n"
        f"Payer ID: `{sender}`\n"
        f"UTR: `{text}`\n"
        f"Amount: **₹{sub['pending_amount']}** "
        f"({sub['pending_months']} month"
        f"{'s' if sub['pending_months'] > 1 else ''})\n"
        f"Due date abhi: **{sub['due_date']}**\n\n"
        "Approve = payment confirm, due date aage badhegi.\n"
        "Reject = UTR galat, payer dobara bhejega."
    )
    await send_premium(OWNER_ID, review, buttons=utr_review_buttons(text))
    raise events.StopPropagation


@core.client.on(events.CallbackQuery(pattern=rb"^sub_utr_(ok|no):(\d{12})$"))
async def subscription_utr_review_cb(event):
    """Mishbah-only Approve / Reject on a pending UTR. Anyone else
    tapping gets an alert and nothing happens."""
    from db import run_db
    from emojis import send_premium

    if event.sender_id != OWNER_ID:
        return await event.answer(
            "Sirf Mishbah approve/reject kar sakta hai.", alert=True
        )
    action = event.pattern_match.group(1).decode()
    utr = event.pattern_match.group(2).decode()
    sub = get_subscription()
    # Capture the submitting payer BEFORE approve/reject clears it.
    pending_payer = int(sub.get("pending_payer_id") or 0) or None
    if action == "ok":
        result = approve_pending_utr(sub, utr)
        if not result.get("ok"):
            return await event.answer(result["error"], alert=True)
        await run_db(save_subscription, dict(sub))
        try:
            record_utr(utr, result["amount"], result["months"], PAYER_NAME)
        except Exception as exc:
            # Payment is applied + saved; a failed UTR record only
            # loses the replay-guard for this one UTR.
            config.logger.error(f"Subscription UTR record failed: {exc}")
        await event.answer("✅ Approved.")
        payer_text = (
            f"✅ **Payment confirmed — {result['months']} month"
            f"{'s' if result['months'] > 1 else ''} "
            f"(₹{result['amount']}).**\n\n"
            f"Next due date: **{result['next_due']}**"
        )
        # Either payer paying covers the month — tell BOTH payers.
        await notify_payers(payer_text)
        await send_premium(
            OWNER_ID,
            "✅ **UTR approved.**\n\n" + payer_text,
        )
    else:
        result = reject_pending_utr(sub, utr)
        if not result.get("ok"):
            return await event.answer(result["error"], alert=True)
        await run_db(save_subscription, dict(sub))
        await event.answer("❌ Rejected.")
        # Only the payer who sent this UTR needs to resend.
        reject_target = pending_payer or int(sub["payer_id"])
        await send_premium(
            reject_target,
            "❌ **UTR match nahi hua.**\n\n"
            "Payment ka UTR dobara check karke bhejo — receipt se "
            "12-digit UTR copy karo.",
        )
        await send_premium(
            OWNER_ID,
            f"❌ **UTR rejected:** `{utr}` — payer ko dobara bhejne "
            "ko bola gaya hai.",
        )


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
                        f"Payers `{', '.join(str(p) for p in resolve_payer_ids(sub))}` "
                        f"ne {sub['due_date']} tak "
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
