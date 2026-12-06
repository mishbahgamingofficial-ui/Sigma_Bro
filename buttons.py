"""Custom message buttons + media + clicks/windows + analytics
(split from bot.py)."""

import config
import state
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from telethon.tl.types import DocumentAttributeAnimated
from telethon.tl.types import DocumentAttributeAudio
from telethon.tl.types import DocumentAttributeSticker
from telethon.tl.types import DocumentAttributeVideo
from telethon.tl.types import InputDocument
from telethon.tl.types import InputPhoto
import asyncio
import base64
import json
import sqlite3
from db import _clean_button_media, _utc_iso, get_connection, list_custom_buttons, normalise_user_tier
from emojis import BUTTON_STYLE_BY_COLOUR, PREMIUM_EMOJI, PREMIUM_PLACEHOLDERS, VALID_COLOUR_NAMES, _shift_and_merge_entities, _utf16_len, _utf16_to_char_index, button_name_render_entities, entity_from_dict, entity_to_dict, ibtn, render_button_message, render_premium, shift_entities
from ui import HOME_BACK_ROW, admin_empty, admin_header, admin_section




def render_text_with_button_entities(text: str, btn: dict, preview: str | None = None) -> tuple[str, list]:
    """render_premium(text), then re-apply a stored button's name
    entities (at the name) and its first message's entities (at the
    preview — defaulting to the full first message, or the given
    preview substring). Originals win on overlap, like
    render_premium_with_name. Use this anywhere a stored button's
    name/message is echoed in a normal message (delete confirm,
    list lines) — render_premium alone would show the custom
    emoji's alt character as plain Unicode."""
    plain, entities = render_premium(text)
    entities, pos = _shift_and_merge_entities(
        entities, plain, btn.get("name") or "", button_name_render_entities(btn), 0
    )
    first = get_button_messages(btn)[0]
    preview_text = preview if preview is not None else first["text"]
    preview_ents = shift_entities(
        first.get("entities") or [], 0, _utf16_len(preview_text)
    )
    entities, _ = _shift_and_merge_entities(
        entities, plain, preview_text, preview_ents, pos
    )
    return plain, entities



def _apply_stored_button_entities(plain, entities, buttons) -> list:
    """Re-apply each stored button's name + first-message-preview
    entities onto `plain` (already rendered by render_premium).
    Buttons are matched in order, so repeated text can't attach to
    the wrong button. The preview is the 40-char form the Manage
    list and /listbuttons show."""
    pos = 0
    for btn in buttons:
        preview = btn["text"].replace("\n", " ")[:40]
        entities, pos = _shift_and_merge_entities(
            entities, plain, btn.get("name") or "", button_name_render_entities(btn), pos
        )
        first = get_button_messages(btn)[0]
        preview_ents = shift_entities(
            first.get("entities") or [], 0, _utf16_len(preview)
        )
        entities, pos = _shift_and_merge_entities(
            entities, plain, preview, preview_ents, pos
        )
    return entities



def preview_custom_button_multi(name: str, colour: str, messages) -> tuple[str, list]:
    """The cb_confirm preview for a button with one or more messages,
    rendered on the SAME path as the tap: header via render_premium,
    each message via render_button_message, entities shifted into
    place. Preview and tap can no longer diverge. With exactly one
    message the text is identical to preview_custom_button's old
    layout (header + message, no label), so the single-message
    preview is unchanged. `messages` are (text, entities) pairs or
    (text, entities, media) triples or {"text","entities","media"}
    dicts; a media message shows its tag (🎬 Video / 🖼 Photo / 📁 File
    / 🎵 Audio / 🎙 Voice / ✨ Sticker / 🎞 GIF) after its caption
    (or alone when there is no caption)."""
    norm = []
    for m in (messages or []):
        if isinstance(m, dict):
            norm.append(
                (
                    m.get("text") or "",
                    m.get("entities") or [],
                    _clean_button_media(m.get("media")),
                )
            )
        elif isinstance(m, (list, tuple)):
            norm.append(
                (
                    m[0] or "",
                    m[1] if len(m) > 1 else [],
                    _clean_button_media(m[2]) if len(m) > 2 else None,
                )
            )
    msgs = [(t, e, md) for (t, e, md) in norm if t or md]
    if not msgs:
        msgs = [("", [], None)]
    header = (
        f"{admin_header('🔘 PREVIEW MESSAGE BUTTON', 'STEP 4/4: CONFIRM')}\n\n"
        f"**Button** — `{name}`\n"
        f"**Colour** — `{colour}`\n"
    )
    if len(msgs) == 1:
        header += "💬 **Tap karne par ye message dikhega:**\n"
    else:
        header += (
            f"💬 **Tap karne par ye {len(msgs)} messages dikhenge (is order me):**\n"
        )
    header_plain, header_ents = render_premium(header)
    plain = header_plain
    all_dicts = [d for d in (entity_to_dict(e) for e in header_ents) if d is not None]
    for i, (text, entities, media) in enumerate(msgs):
        btn_plain, btn_ents = render_button_message(text, entities)
        if media is not None:
            # Tag goes AFTER the caption, so the caption's entity
            # offsets stay valid.
            tag = _media_tag(media)
            btn_plain = (btn_plain + "\n" + tag) if btn_plain else tag
        if len(msgs) > 1:
            plain += f"\n\n💬 Message {i + 1}:\n"
        shift = _utf16_len(plain)
        plain += btn_plain
        for d in (entity_to_dict(e) for e in btn_ents):
            if d is None:
                continue
            nd = dict(d)
            nd["offset"] = int(nd["offset"]) + shift
            all_dicts.append(nd)
    all_dicts.sort(key=lambda d: (d["offset"], d["length"]))
    return plain, [
        e for e in (entity_from_dict(d) for d in all_dicts) if e is not None
    ]



def preview_custom_button(name: str, colour: str, text: str, entities: list | None) -> tuple[str, list]:
    """Single-message preview — the multi preview with one message."""
    return preview_custom_button_multi(name, colour, [(text, entities)])



# ------------------ CUSTOM MESSAGE BUTTONS ------------------
# NEW system (2026-11-07): admin-created inline MESSAGE buttons.
# Tapping one shows that button's own stored text to the user —
# nothing is forwarded, no URL, no web app. This is NOT the removed
# forward system: the message text lives in the custom_buttons table,
# written by the admin at creation time. Button names keep any emoji
# the admin typed (premium or Unicode) — names are never stripped.
def validate_button_colour(colour: str | None) -> str | None:
    """Normalised colour name ('blue'/'green'/'red'/'grey') or None."""
    if colour is None:
        return None
    cleaned = str(colour).strip().lower()
    return cleaned if cleaned in VALID_COLOUR_NAMES else None



def parse_createbutton_args(arg_text: str) -> tuple[str, list, str]:
    """Parse `/createbutton <name> | <msg1> [| <msg2> ...] [| colour]`.

    Returns (name, [messages...], style). Every pipe part after the
    name is a message, in order, except a trailing colour word
    (blue/green/red/grey) — a trailing word that is not a colour is
    a message, not an error. Colour defaults to 'blue'. Raises
    ValueError with a user-facing message on bad input."""
    parts = [p.strip() for p in (arg_text or "").split("|")]
    if len(parts) < 2 or not parts[0]:
        raise ValueError(
            "❌ Format: `/createbutton <name> | <message text>` — "
            "optional `| blue|green|red|grey` at the end, aur zyada "
            "messages ke liye `| <message 2> | <message 3>`."
        )
    name = parts[0]
    if len(name) > 30:
        raise ValueError("❌ Button name 30 characters se zyada nahi ho sakta.")
    rest = parts[1:]
    style = "blue"
    if len(rest) >= 2 and validate_button_colour(rest[-1]) is not None:
        style = validate_button_colour(rest[-1])
        rest = rest[:-1]
    texts = rest
    for text in texts:
        if not text:
            raise ValueError("❌ Koi message khaali nahi ho sakta.")
        if len(text) > 4000:
            raise ValueError("❌ Message text 4000 characters se zyada nahi ho sakta.")
    return name, texts, style


# Caption rules per kind (Telegram Bot API / MTProto): voice notes
# and stickers take no caption; everything else does.
_MEDIA_KINDS_WITHOUT_CAPTION = ("voice", "sticker")


_MEDIA_TAGS = {
    "video": "🎬 Video",
    "photo": "🖼 Photo",
    "document": "📁 File",
    "audio": "🎵 Audio",
    "voice": "🎙 Voice",
    "sticker": "✨ Sticker",
    "gif": "🎞 GIF",
}



def _media_tag(media) -> str:
    """The preview/list tag for a stored button media dict ("" when
    there is no media)."""
    if not isinstance(media, dict):
        return ""
    return _MEDIA_TAGS.get(media.get("kind"), "")



def _classify_document(doc) -> str:
    """'video' | 'audio' | 'voice' | 'sticker' | 'gif' | 'document'
    for a Telethon Document, from its attributes first (a GIF is a
    document with DocumentAttributeAnimated AND a Video attribute,
    so attributes decide before the mime type does) and its mime
    type second. A video sent as a plain document (video mime, no
    Video attribute) stays kind "video" — never reclassified."""
    for attr in getattr(doc, "attributes", None) or []:
        if isinstance(attr, DocumentAttributeSticker):
            return "sticker"
        if isinstance(attr, DocumentAttributeAudio):
            return "voice" if getattr(attr, "voice", False) else "audio"
        if isinstance(attr, DocumentAttributeAnimated):
            return "gif"
        if isinstance(attr, DocumentAttributeVideo):
            return "video"
    if str(getattr(doc, "mime_type", "") or "").startswith("video/"):
        return "video"
    return "document"



def _doc_media_dict(kind: str, doc) -> dict | None:
    """A Telethon Document as a clean stored media dict, or None."""
    try:
        return _clean_button_media(
            {
                "kind": kind,
                "id": int(doc.id),
                "access_hash": int(doc.access_hash),
                "file_reference": base64.b64encode(
                    bytes(getattr(doc, "file_reference", b"") or b"")
                ).decode(),
                "mime_type": str(getattr(doc, "mime_type", "") or ""),
            }
        )
    except (AttributeError, TypeError, ValueError):
        return None



def extract_media_reference(event) -> dict | None:
    """The media reference of an incoming event, or None for a
    text-only message. Reads Telethon's typed attributes first —
    .gif BEFORE .video (a GIF carries a Video attribute too), then
    .photo, .sticker, .voice, .audio, .document — then falls back
    to .media (MessageMediaDocument/Photo) and classifies the raw
    document from its attributes/mime, so a file that arrives with
    no typed attribute still captures (as "document", or "video"
    for a video-mime plain document). A text message with only a
    link web-preview is NOT captured: the fallback reads
    media.document, which only exists on a real media document."""
    gif = getattr(event, "gif", None)
    if gif is not None:
        ref = _doc_media_dict("gif", gif)
        if ref is not None:
            return ref
    video = getattr(event, "video", None)
    if video is not None:
        ref = _doc_media_dict("video", video)
        if ref is not None:
            return ref
    photo = getattr(event, "photo", None)
    if photo is not None:
        try:
            return _clean_button_media(
                {
                    "kind": "photo",
                    "id": int(photo.id),
                    "access_hash": int(photo.access_hash),
                    "file_reference": base64.b64encode(
                        bytes(getattr(photo, "file_reference", b"") or b"")
                    ).decode(),
                }
            )
        except (AttributeError, TypeError, ValueError):
            pass
    sticker = getattr(event, "sticker", None)
    if sticker is not None:
        ref = _doc_media_dict("sticker", sticker)
        if ref is not None:
            return ref
    voice = getattr(event, "voice", None)
    if voice is not None:
        ref = _doc_media_dict("voice", voice)
        if ref is not None:
            return ref
    audio = getattr(event, "audio", None)
    if audio is not None:
        ref = _doc_media_dict("audio", audio)
        if ref is not None:
            return ref
    media = getattr(event, "media", None)
    if media is not None:
        doc = getattr(media, "document", None)
        if doc is not None:
            ref = _doc_media_dict(_classify_document(doc), doc)
            if ref is not None:
                return ref
        ph = getattr(media, "photo", None)
        if ph is not None:
            try:
                return _clean_button_media(
                    {
                        "kind": "photo",
                        "id": int(ph.id),
                        "access_hash": int(ph.access_hash),
                        "file_reference": base64.b64encode(
                            bytes(getattr(ph, "file_reference", b"") or b"")
                        ).decode(),
                    }
                )
            except (AttributeError, TypeError, ValueError):
                pass
    return None



def media_to_input_file(media: dict | None):
    """A stored button-media dict as a Telethon InputDocument /
    InputPhoto for sending, or None when there is no usable media."""
    clean = _clean_button_media(media)
    if clean is None:
        return None
    ref = base64.b64decode(clean["file_reference"])
    if clean["kind"] == "photo":
        return InputPhoto(clean["id"], clean["access_hash"], ref)
    return InputDocument(clean["id"], clean["access_hash"], ref)



def _normalise_button_messages(messages, text: str, entities) -> list[dict]:
    """Normalise a button's messages to [{"text", "entities",
    "media"}] in order. Accepts (text, entities) or (text, entities,
    media) tuples or {"text","entities","media"} dicts; without
    `messages`, the single stored text is the only message."""
    if not messages:
        return [{"text": text, "entities": list(entities or []), "media": None}]
    out = []
    for m in messages:
        if isinstance(m, dict):
            out.append(
                {
                    "text": m.get("text") or "",
                    "entities": list(m.get("entities") or []),
                    "media": _clean_button_media(m.get("media")),
                }
            )
        else:
            mtext = m[0] if len(m) > 0 else ""
            ments = m[1] if len(m) > 1 else []
            mmedia = m[2] if len(m) > 2 else None
            out.append(
                {
                    "text": mtext or "",
                    "entities": list(ments or []),
                    "media": _clean_button_media(mmedia),
                }
            )
    return out



def get_button_messages(btn: dict) -> list[dict]:
    """A button's messages in tap order. Buttons stored before
    multi-messages (no "messages" key, or no rows in the table)
    fall back to their single stored text. A message counts when it
    has text OR media — a video-only message has no text and must
    not be dropped."""
    msgs = btn.get("messages")
    if isinstance(msgs, list) and msgs:
        return [
            {
                "text": m.get("text") or "",
                "entities": m.get("entities") or [],
                "media": _clean_button_media(m.get("media")),
            }
            for m in msgs
            if isinstance(m, dict) and (m.get("text") or m.get("media"))
        ]
    return [
        {"text": btn["text"], "entities": btn.get("entities") or [], "media": None}
    ]



def _parse_window_dt(text: str, end_of_day: bool = False) -> datetime:
    """One side of a window ("YYYY-MM-DD HH:MM" or "YYYY-MM-DD"),
    as an aware UTC datetime. Date-only means 00:00 IST for a start
    and 23:59 IST for an end. Raises ValueError on bad input."""
    text = (text or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if fmt == "%Y-%m-%d" and end_of_day:
            dt = dt.replace(hour=23, minute=59)
        return dt.replace(tzinfo=config.IST).astimezone(timezone.utc)
    raise ValueError(
        "❌ Time galat hai — format: `YYYY-MM-DD HH:MM` (IST), "
        "jaise `2026-11-08 18:00`."
    )



def parse_button_window(text: str) -> tuple[str | None, str | None]:
    """Parse "FROM | UNTIL" (IST) into (live_from, live_until) UTC
    ISO strings. Either side may be empty (open-ended). Raises
    ValueError with a user-facing message on bad input, or when
    from >= until."""
    raw = (text or "").strip()
    if "|" not in raw:
        raise ValueError(
            "❌ Format: `FROM | UNTIL` — jaise "
            "`2026-11-08 18:00 | 2026-11-10 18:00` (IST). Koi ek side "
            "khaali bhi ho sakti hai."
        )
    from_s, until_s = (p.strip() for p in raw.split("|", 1))
    if not from_s and not until_s:
        raise ValueError("❌ Dono side khaali hain — kam se kam ek time do.")
    live_from = _parse_window_dt(from_s) if from_s else None
    live_until = _parse_window_dt(until_s, end_of_day=True) if until_s else None
    if (
        live_from is not None
        and live_until is not None
        and live_from >= live_until
    ):
        raise ValueError("❌ 'From' time 'Until' se pehle hona chahiye.")
    return (
        _utc_iso(live_from) if live_from else None,
        _utc_iso(live_until) if live_until else None,
    )



def _parse_stored_window(iso) -> datetime | None:
    """A stored window bound ("...Z", or a naive "YYYY-MM-DD HH:MM"
    treated as UTC) as an aware UTC datetime, or None."""
    if not iso:
        return None
    text = str(iso).strip()
    try:
        if text.endswith("Z"):
            return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc
            )
        return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return None



def format_window_ist(iso) -> str:
    """A stored window bound as "08 Nov 2026, 18:00 IST" ("—" when
    empty or unparseable)."""
    dt = _parse_stored_window(iso)
    if dt is None:
        return "—"
    return dt.astimezone(config.IST).strftime("%d %b %Y, %H:%M") + " IST"



def button_window_status(btn: dict, now=None) -> tuple[str, str | None]:
    """("live", None) | ("future", live_from) | ("expired",
    live_until) for a button's stored window."""
    now = now or datetime.now(timezone.utc)
    live_from = _parse_stored_window((btn or {}).get("live_from"))
    live_until = _parse_stored_window((btn or {}).get("live_until"))
    if live_from is not None and now < live_from:
        return ("future", (btn or {}).get("live_from"))
    if live_until is not None and now > live_until:
        return ("expired", (btn or {}).get("live_until"))
    return ("live", None)



def button_is_live(btn: dict, now=None) -> bool:
    """True when a button is inside its live window (or has none)."""
    return button_window_status(btn, now)[0] == "live"



def button_window_line(btn: dict, now=None) -> str:
    """One short window-status line for the Manage list / detail,
    or "" when no window is set."""
    live_from = (btn or {}).get("live_from")
    live_until = (btn or {}).get("live_until")
    if not live_from and not live_until:
        return ""
    status, _when = button_window_status(btn, now)
    if live_from and live_until:
        label = {"expired": "⏰ Expired", "future": "⏳ Scheduled", "live": "🗓 Live"}[status]
        return f"{label} · `{format_window_ist(live_from)}` → `{format_window_ist(live_until)}`"
    if status == "expired":
        return f"⏰ Expired — `{format_window_ist(live_until)}` tak live tha"
    if status == "future":
        return f"⏳ Live hoga — `{format_window_ist(live_from)}` se"
    if live_from:
        return f"🗓 `{format_window_ist(live_from)}` se live"
    return f"🗓 `{format_window_ist(live_until)}` tak live"



def increment_button_clicks(btn_id: int) -> None:
    """Count one tap, in memory and in the DB. Never raises — a
    failed count must not break the tap."""
    btn = state.custom_buttons.get(btn_id)
    if btn is None:
        return
    btn["clicks"] = int(btn.get("clicks") or 0) + 1
    try:
        with get_connection() as conn:
            conn.execute(
                "UPDATE custom_buttons SET clicks=? WHERE id=?",
                (btn["clicks"], btn_id),
            )
    except Exception:
        pass



def record_button_tap(btn_id: int, user_id: int, user_name: str = "", when=None) -> bool:
    """Record one tap event. `when` is an aware UTC datetime (now by
    default). Returns True on success. Never raises — a failed record
    must not break the tap."""
    if when is None:
        when = datetime.now(timezone.utc)
    elif when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO button_click_events "
                "(button_id, user_id, user_name, clicked_at) VALUES (?,?,?,?)",
                (int(btn_id), int(user_id), str(user_name or ""), _utc_iso(when)),
            )
        return True
    except Exception:
        return False



def _record_button_click_db(btn_id: int, user_id: int, user_name: str = "",
                            when=None, clicks: int | None = None) -> bool:
    """The DB half of record_button_click: counter UPDATE + event
    INSERT in one connection. Sync — call via run_db() /
    record_button_click_async() from async code, never directly
    from a handler: one tap used to pay 2 MySQL round trips
    (~0.3-0.65s each) on the event loop before its reply went out.
    Returns True when the event row was recorded. Never raises."""
    if when is None:
        when = datetime.now(timezone.utc)
    elif when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    try:
        with get_connection() as conn:
            if clicks is not None:
                try:
                    conn.execute(
                        "UPDATE custom_buttons SET clicks=? WHERE id=?",
                        (clicks, btn_id),
                    )
                except Exception:
                    pass
            try:
                conn.execute(
                    "INSERT INTO button_click_events "
                    "(button_id, user_id, user_name, clicked_at) VALUES (?,?,?,?)",
                    (int(btn_id), int(user_id), str(user_name or ""), _utc_iso(when)),
                )
                return True
            except Exception:
                pass
    except Exception:
        pass
    return False



def record_button_click(btn_id: int, user_id: int, user_name: str = "", when=None) -> bool:
    """Count one tap AND record its analytics event in a single DB
    block (perf, 2026-11-07): the tap handler used to call
    increment_button_clicks() then record_button_tap(), two separate
    `with get_connection()` blocks — two borrows and (before
    autocommit) two commits, ~2x the round trips for one tap. The
    two writes stay independent best-effort, exactly as before: a
    failed counter update must not drop the event, and vice versa.
    Returns True when the event row was recorded. Never raises.
    The two older helpers stay for tests/other callers.

    Sync — async handlers must use record_button_click_async()
    instead, so the tap reply never waits on MySQL (see below).
    """
    btn = state.custom_buttons.get(btn_id)
    if when is None:
        when = datetime.now(timezone.utc)
    elif when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    clicks = None
    if btn is not None:
        btn["clicks"] = int(btn.get("clicks") or 0) + 1
        clicks = btn["clicks"]
    return _record_button_click_db(btn_id, user_id, user_name, when, clicks)



async def record_button_click_async(btn_id: int, user_id: int, user_name: str = "",
                                   when=None) -> bool:
    """Async record_button_click: the in-memory counter updates
    synchronously (instant, so rapid taps still count in order),
    the MySQL UPDATE + INSERT run in a worker thread. Never raises.
    The tap handler fires this as a background task and replies
    immediately — the analytics write is best-effort and must never
    delay what the user sees."""
    btn = state.custom_buttons.get(btn_id)
    if when is None:
        when = datetime.now(timezone.utc)
    elif when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    clicks = None
    if btn is not None:
        btn["clicks"] = int(btn.get("clicks") or 0) + 1
        clicks = btn["clicks"]
    try:
        return await asyncio.to_thread(
            _record_button_click_db, btn_id, user_id, user_name, when, clicks
        )
    except Exception:
        return False



def _ist_window_bounds(now_utc: datetime) -> tuple[str, str]:
    """(today_start, week_start) as UTC ISO strings — the start of
    today (IST calendar day) and of 6 days ago, i.e. the last 7 IST
    days including today."""
    ist_now = now_utc.astimezone(config.IST)
    today_start = datetime(
        ist_now.year, ist_now.month, ist_now.day, tzinfo=config.IST
    ).astimezone(timezone.utc)
    week_start = today_start - timedelta(days=6)
    return _utc_iso(today_start), _utc_iso(week_start)



def _fetch_button_events():
    """All tap events, oldest first: (button_id, user_id, user_name,
    clicked_at). Empty list when the table is missing or unreadable."""
    try:
        with get_connection() as conn:
            return conn.execute(
                "SELECT button_id, user_id, user_name, clicked_at "
                "FROM button_click_events ORDER BY id"
            ).fetchall()
    except Exception:
        return []



def get_button_analytics(now=None) -> dict:
    """Tap aggregates: totals all-time / today / last 7 IST days, and
    one row per custom button (zero-tap buttons included, showing 0),
    ranked by total taps desc. `now` is an aware datetime (UTC now by
    default) — tests pass a fixed one. Each row also carries its last
    5 tappers, newest first."""
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    today_start, week_start = _ist_window_bounds(now_utc)
    events = _fetch_button_events()
    total_all = len(events)
    total_today = sum(1 for e in events if e[3] >= today_start)
    total_7d = sum(1 for e in events if e[3] >= week_start)
    by_button: dict[int, dict] = {}
    for bid, uid, uname, clicked_at in events:
        row = by_button.setdefault(
            bid,
            {
                "total": 0,
                "today": 0,
                "last7": 0,
                "users": set(),
                "last": None,
                "recent": [],
            },
        )
        row["total"] += 1
        if clicked_at >= today_start:
            row["today"] += 1
        if clicked_at >= week_start:
            row["last7"] += 1
        row["users"].add(uid)
        if row["last"] is None or clicked_at > row["last"]:
            row["last"] = clicked_at
        row["recent"].append(
            {"user_id": int(uid), "user_name": str(uname or ""), "clicked_at": str(clicked_at)}
        )
    buttons = []
    for btn in list_custom_buttons():
        bid = btn["id"]
        stats = by_button.get(bid)
        recent = (
            sorted(stats["recent"], key=lambda t: t["clicked_at"], reverse=True)[:5]
            if stats
            else []
        )
        buttons.append(
            {
                "id": bid,
                "name": btn["name"],
                "total": stats["total"] if stats else 0,
                "today": stats["today"] if stats else 0,
                "last7": stats["last7"] if stats else 0,
                "unique_users": len(stats["users"]) if stats else 0,
                "last_tapped_at": stats["last"] if stats else None,
                "recent": recent,
            }
        )
    buttons.sort(key=lambda r: (-r["total"], r["name"]))
    return {
        "total_all": total_all,
        "total_today": total_today,
        "total_7d": total_7d,
        "buttons": buttons,
    }



def build_button_analytics_payload(now=None) -> tuple[str, list]:
    """Admin Button Analytics: totals + top buttons ranked by taps.
    Every custom button shows, even with zero taps (0, not a blank)."""
    data = get_button_analytics(now)
    text = (
        f"{admin_header('📊 BUTTON ANALYTICS', 'TAPS · TOP BUTTONS')}\n\n"
        + admin_section(
            "📊 OVERVIEW",
            [
                f"Total — `{data['total_all']}`",
                f"Aaj — `{data['total_today']}`",
                f"Last 7 din — `{data['total_7d']}`",
            ],
        )
    )
    if data["total_all"] == 0:
        text += "\n\n" + admin_empty("Abhi koi button tap nahi hua hai.")
    btns = []
    rows = data["buttons"]
    if rows:
        lines = []
        for i, r in enumerate(rows[:10], start=1):
            lines.append(
                f"{i}. **{r['name']}** — `{r['total']}` taps · "
                f"Aaj `{r['today']}` · 7 din `{r['last7']}` · `{r['unique_users']}` users"
            )
            btns.append(
                [
                    ibtn(
                        f"{r['name']} • {r['total']} taps",
                        data=f"adm_btn_analytics_{r['id']}".encode(),
                        icon=PREMIUM_EMOJI["chart"],
                    )
                ]
            )
        text += "\n\n**🏆 TOP BUTTONS**\n" + "\n".join(lines)
        if len(rows) > 10:
            text += f"\n\n*+{len(rows) - 10} aur buttons hain.*"
    btns.append(HOME_BACK_ROW)
    return text, btns



def build_button_click_detail_payload(btn_id: int, now=None) -> tuple[str, list]:
    """One button's analytics detail: totals, unique users, last tap
    and the last 5 tappers (admin-only: names/IDs never leave here)."""
    data = get_button_analytics(now)
    row = next((r for r in data["buttons"] if r["id"] == btn_id), None)
    if row is None:
        return "⚠️ *Button nahi mila.*", [HOME_BACK_ROW]
    last = (
        format_window_ist(row["last_tapped_at"])
        if row["last_tapped_at"]
        else "—"
    )
    text = (
        f"{admin_header('📊 BUTTON DETAIL', row['name'].upper())}\n\n"
        + admin_section(
            "📊 TAPS",
            [
                f"Button — `{row['name']}`",
                f"Total — `{row['total']}`",
                f"Aaj — `{row['today']}`",
                f"Last 7 din — `{row['last7']}`",
                f"Unique users — `{row['unique_users']}`",
                f"Last tap — `{last}`",
            ],
        )
    )
    if row["recent"]:
        lines = []
        for t in row["recent"]:
            who = (
                f"[{t['user_name']}](tg://user?id={t['user_id']})"
                if t["user_name"]
                else f"`{t['user_id']}`"
            )
            lines.append(
                f"• {who} — `{t['user_id']}` · "
                f"`{format_window_ist(t['clicked_at'])}`"
            )
        text += "\n\n**👥 Last tappers:**\n" + "\n".join(lines)
    else:
        text += "\n\n" + admin_empty("Is button pe abhi koi tap nahi hua hai.")
    btns = [
        [
            ibtn(
                "Button Analytics",
                data=b"adm_open_btn_analytics",
                icon=PREMIUM_EMOJI["chart"],
            )
        ],
        HOME_BACK_ROW,
    ]
    return text, btns



def build_button_analytics_digest(now=None) -> str | None:
    """Yesterday's (IST calendar day) button digest, or None when
    there were zero taps yesterday — the loop then sends nothing."""
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    ist_now = now_utc.astimezone(config.IST)
    yday = ist_now.date() - timedelta(days=1)
    y_start = _utc_iso(
        datetime(yday.year, yday.month, yday.day, tzinfo=config.IST).astimezone(timezone.utc)
    )
    y_end = _utc_iso(
        datetime(
            ist_now.year, ist_now.month, ist_now.day, tzinfo=config.IST
        ).astimezone(timezone.utc)
    )
    events = [e for e in _fetch_button_events() if y_start <= e[3] < y_end]
    if not events:
        return None
    names = {b["id"]: b["name"] for b in list_custom_buttons()}
    counts: dict[int, int] = {}
    for bid, _uid, _uname, _when in events:
        counts[bid] = counts.get(bid, 0) + 1
    top = sorted(counts.items(), key=lambda kv: (-kv[1], names.get(kv[0], "")))[:3]
    top_txt = " · ".join(
        f"`{names.get(bid, f'Deleted button #{bid}')} ({n})`" for bid, n in top
    )
    earliest: dict[int, str] = {}
    for bid, _uid, _uname, clicked_at in _fetch_button_events():
        if bid not in earliest or clicked_at < earliest[bid]:
            earliest[bid] = clicked_at
    first_ever = sorted(
        names.get(bid, f"Deleted button #{bid}")
        for bid in counts
        if earliest.get(bid, "") >= y_start
    )
    rows = [
        f"Total — `{len(events)}`",
        f"Top — {top_txt}",
    ]
    if first_ever:
        rows.append(f"🆕 Pehli baar tap: {', '.join(first_ever)}")
    day_txt = datetime(yday.year, yday.month, yday.day).strftime("%d %b %Y")
    return (
        f"{admin_header('📊 BUTTON DIGEST', 'KAL · ' + day_txt)}\n\n"
        + admin_section("📊 KAL KE TAPS", rows)
    )



def should_send_button_digest(now_ist: datetime, last_sent: str) -> bool:
    """True once a day, from 09:00 IST, unless a digest was already
    sent today (IST date) — so a mid-day restart never double-sends."""
    today = now_ist.strftime("%Y-%m-%d")
    return now_ist.hour >= 9 and last_sent != today



def set_button_window(btn_id: int, live_from, live_until) -> bool:
    """Store a live window (UTC ISO strings or None) on a button, in
    memory and in the DB. Returns False when the button is gone."""
    btn = state.custom_buttons.get(btn_id)
    if btn is None:
        return False
    btn["live_from"] = live_from
    btn["live_until"] = live_until
    try:
        with get_connection() as conn:
            conn.execute(
                "UPDATE custom_buttons SET live_from=?, live_until=? "
                "WHERE id=?",
                (live_from, live_until, btn_id),
            )
    except Exception:
        pass
    return True



def create_custom_button(name: str, text: str, style: str, created_by: int, entities=None, icon=None, messages=None, name_entities=None, clicks: int = 0, live_from=None, live_until=None) -> int:
    """Save a new custom button. Returns its id.

    `text` must already be the stored plain text (see
    prepare_button_text) and `entities` its stored entities in that
    text's UTF-16 coordinates; `icon` is the button's premium icon
    document_id (from the admin's emoji in the name), or None for the
    default label icon. `messages` is the full ordered message list
    (each a (text, entities) or (text, entities, media) tuple or
    {"text","entities","media"} dict) — when omitted, the single
    `text` is the only message. A message may carry any media
    (video/photo/document/audio/voice/sticker/GIF) instead of (or
    with) text: its media reference (document id + access_hash +
    file reference) is stored per message and re-sent on tap. The FIRST
    message is also kept in custom_buttons.text/entities_json, so
    old code and old backups keep working; every message (first
    included) is stored in custom_button_messages in order.
    `name_entities` are the admin's original entities for the NAME
    (same capture as the message entities) — the Manage list and the
    delete confirm re-apply them, so a custom emoji at the end of
    the name shows as the admin's premium emoji there instead of
    its plain alt character (live bug 2026-11-07 2:20 PM: the list
    showed "Bak 🌸" / "Nuvvu🫶" while the admin had sent a ghost).
    Raises ValueError on a bad/duplicate name or bad colour."""
    name = (name or "").strip()
    # `text` arrives already prepared (prepare_button_text strips it);
    # strip again only when no entities ride along, or offsets would drift.
    if not entities:
        text = (text or "").strip()
    else:
        text = text or ""
    style = validate_button_colour(style)
    norm_messages = _normalise_button_messages(messages, text, entities)
    for m in norm_messages:
        # A message is valid with text OR media: a media-only message
        # has no text at all (2026-11-07 video bug).
        if len(m["text"]) > 4000:
            raise ValueError("❌ Message text 4000 characters se zyada nahi ho sakta.")
        if not m["text"] and not m.get("media"):
            raise ValueError(
                "❌ Message khaali nahi ho sakta — text bhejo ya koi media (photo/video/file/audio/voice/sticker/GIF)."
            )
    # The first message is the canonical one on the button row.
    text = norm_messages[0]["text"]
    entities = norm_messages[0]["entities"]
    if not name or len(name) > 30:
        raise ValueError("❌ Button name 1–30 characters ka hona chahiye.")
    if style is None:
        raise ValueError("❌ Colour sirf ye ho sakta hai: blue, green, red, grey.")
    if any(b["name"].lower() == name.lower() for b in state.custom_buttons.values()):
        raise ValueError(f"❌ Button `{name}` pehle se hai — koi aur naam do.")
    stored_entities = []
    for d in entities or []:
        if isinstance(d, dict) and isinstance(d.get("offset"), int) and isinstance(d.get("length"), int):
            stored_entities.append(d)
    stored_name_entities = []
    for d in name_entities or []:
        if isinstance(d, dict) and isinstance(d.get("offset"), int) and isinstance(d.get("length"), int):
            stored_name_entities.append(d)
    if icon is not None:
        try:
            icon = int(icon)
        except (TypeError, ValueError):
            icon = None
        if icon is not None and icon <= 0:
            icon = None
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    try:
        clicks = int(clicks or 0)
    except (TypeError, ValueError):
        clicks = 0
    live_from = live_from if isinstance(live_from, str) and live_from else None
    live_until = live_until if isinstance(live_until, str) and live_until else None
    try:
        with get_connection() as conn:
            cur = conn.execute(
                "INSERT INTO custom_buttons (name, text, style, created_by, created_at, icon, entities_json, name_entities_json, clicks, live_from, live_until) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (name, text, style, created_by, now_str, icon, json.dumps(stored_entities), json.dumps(stored_name_entities), clicks, live_from, live_until),
            )
            btn_id = cur.lastrowid
            for pos, m in enumerate(norm_messages):
                msg_ents = [
                    d
                    for d in (m["entities"] or [])
                    if isinstance(d, dict)
                    and isinstance(d.get("offset"), int)
                    and isinstance(d.get("length"), int)
                ]
                conn.execute(
                    "INSERT INTO custom_button_messages (button_id, position, text, entities_json, media_json) "
                    "VALUES (?,?,?,?,?)",
                    (
                        btn_id,
                        pos,
                        m["text"],
                        json.dumps(msg_ents),
                        json.dumps(m.get("media")) if m.get("media") else "",
                    ),
                )
    except sqlite3.IntegrityError:
        raise ValueError(f"❌ Button `{name}` pehle se hai — koi aur naam do.")
    state.custom_buttons[btn_id] = {
        "name": name,
        "text": text,
        "style": style,
        "created_by": created_by,
        "created_at": now_str,
        "icon": icon,
        "entities": stored_entities,
        "messages": norm_messages,
        "name_entities": stored_name_entities,
        "clicks": clicks,
        "live_from": live_from,
        "live_until": live_until,
    }
    return btn_id



def delete_custom_button(btn_id: int) -> bool:
    """Delete a custom button by id, with all its messages. Returns True if one existed."""
    if btn_id not in state.custom_buttons:
        return False
    with get_connection() as conn:
        conn.execute("DELETE FROM custom_button_messages WHERE button_id=?", (btn_id,))
        conn.execute("DELETE FROM custom_buttons WHERE id=?", (btn_id,))
    del state.custom_buttons[btn_id]
    return True



def resolve_custom_button(ref: str) -> int | None:
    """Resolve an id or a name (case-insensitive) to a button id."""
    ref = (ref or "").strip()
    if ref.lstrip("-").isdigit() and int(ref) in state.custom_buttons:
        return int(ref)
    for btn_id, btn in state.custom_buttons.items():
        if btn["name"].lower() == ref.lower():
            return btn_id
    return None



def custom_button_label(name: str, name_entities: list | None) -> str:
    """User-menu label for a custom button: the name WITHOUT its emoji.

    The button's premium emoji already renders as the button `icon`
    (left of the text). Telegram inline-button text is plain Unicode,
    so any emoji character left in the name renders as a NORMAL emoji
    after the text: premium icon first, then the text, then a plain
    emoji at the end. Strip exactly that: characters covered by the
    stored name entities, plus any remaining mapped premium placeholder
    character, plus any remaining emoji-symbol character (category So,
    variation selector, ZWJ). Collapse the gaps and strip. If nothing
    is left (the name was only an emoji), keep the original name so the
    button is never empty. The stored name itself is untouched — the
    Manage list, previews and tap messages still show the full name.
    """
    drop = set()
    for d in name_entities or []:
        if not isinstance(d, dict) or d.get("type") != "MessageEntityCustomEmoji":
            continue
        try:
            start = _utf16_to_char_index(name, int(d["offset"]))
            end = _utf16_to_char_index(name, int(d["offset"]) + int(d["length"]))
        except (TypeError, ValueError):
            continue
        drop.update(range(start, end))
    import unicodedata

    kept = []
    for i, ch in enumerate(name):
        if i in drop:
            continue
        if ch in PREMIUM_PLACEHOLDERS:
            continue
        if unicodedata.category(ch) == "So" or ch in ("\uFE0F", "\u200D"):
            continue
        kept.append(ch)
    label = " ".join("".join(kept).split())
    return label or name



def build_custom_button_rows() -> list:
    """Inline MESSAGE buttons for the user menu — one per custom
    button, in creation order, each in its admin-chosen colour.
    Callback buttons only: no url, no web app, no forwarding. Only
    LIVE buttons show: a button outside its active window is hidden
    here (tapping it via an old message answers that it is expired
    / not live yet)."""
    rows = []
    for btn in list_custom_buttons():
        if not button_is_live(btn):
            continue
        rows.append(
            [
                ibtn(
                    custom_button_label(btn["name"], btn.get("name_entities")),
                    data=f"usr_btn_{btn['id']}".encode(),
                    style=BUTTON_STYLE_BY_COLOUR[btn["style"]],
                    # The admin's own premium emoji from the button
                    # NAME is the icon; only buttons created before
                    # this fix (icon=None) keep the label icon.
                    icon=btn.get("icon") or PREMIUM_EMOJI["label"],
                )
            ]
        )
    return rows



def build_custom_buttons_payload() -> tuple[str, list, list]:
    """Admin Manage Buttons screen: list + create + delete per row.
    Returns (plain_text, entities, buttons). Each button's name
    renders with the admin's OWN stored premium emoji, and its
    first-message preview with its stored entities — render_premium
    alone would show the custom emoji's alt character (e.g. 🌸/🫶)
    as plain Unicode, or the map's pack instead of the admin's
    (live bug 2026-11-07 2:20 PM: the list showed "Bak 🌸" /
    "Nuvvu🫶" while the admin had sent a ghost)."""
    btns = [
        [
            ibtn("Create Button", data=b"adm_cb_create", style="success", icon=PREMIUM_EMOJI["plus"]),
            ibtn("Refresh", data=b"adm_open_cb", icon=PREMIUM_EMOJI["refresh"]),
        ]
    ]
    for btn in list_custom_buttons():
        btns.append(
            [
                ibtn(
                    f"🔘 {btn['name']}",
                    data=f"adm_cb_detail_{btn['id']}".encode(),
                    # The admin's own premium emoji from the button
                    # NAME is the icon; buttons created before the
                    # icon fix (icon=None) keep the label icon.
                    icon=PREMIUM_EMOJI["label"]
                    if not btn.get("icon")
                    else btn.get("icon"),
                )
            ]
        )
    lines = []
    if not state.custom_buttons:
        lines.append(admin_empty("Abhi koi custom button nahi hai."))
    else:
        for btn in list_custom_buttons():
            first = get_button_messages(btn)[0]
            preview = first["text"].replace("\n", " ")[:40]
            if not preview and first.get("media") is not None:
                preview = _media_tag(first["media"])
            n = len(get_button_messages(btn))
            clicks = int(btn.get("clicks") or 0)
            win = button_window_line(btn)
            line = (
                f"• `#{btn['id']}` **{btn['name']}** — `{btn['style']}` · {n} message{'s' if n != 1 else ''} · 👆 {clicks} tap{'s' if clicks != 1 else ''}\n"
                f"  _{preview}{'…' if len(btn['text']) > 40 else ''}_"
            )
            if win:
                line += f"\n  {win}"
            lines.append(line)
    text = (
        f"{admin_header('🔘 CUSTOM MESSAGE BUTTONS', 'ADMIN-CREATED MENU BUTTONS')}\n\n"
        f"**Total Buttons** — `{len(state.custom_buttons)}`\n\n"
        + "\n".join(lines)
        + "\n\n👇 *Create par tap karo — naam, ek ya zyada messages (text ya koi media) aur colour do — "
        "ya kisi button ko delete karne ke liye uske 🗑 button par tap karo.*"
    )
    btns.append(HOME_BACK_ROW)
    plain, entities = render_premium(text)
    entities = _apply_stored_button_entities(plain, entities, list_custom_buttons())
    return plain, entities, btns



def build_custom_button_detail_payload(btn_id: int):
    """One button's detail: colour, tap count, live window and its
    messages in tap order, with Schedule / Delete / back-to-list
    actions. Returns None when the button is gone."""
    btn = state.custom_buttons.get(btn_id)
    if btn is None:
        return None
    msgs = get_button_messages(btn)
    clicks = int(btn.get("clicks") or 0)
    win = button_window_line(btn)
    meta_rows = [
        f"Colour — `{btn['style']}`",
        f"Taps — `👆 {clicks} tap{'s' if clicks != 1 else ''}`",
        f"Window — {win or '`Always live`'}",
    ]
    header = (
        f"{admin_header('🔘 BUTTON DETAIL', f'#{btn_id} · ' + btn['name'])}\n\n"
        + admin_section("📋 DETAILS", meta_rows)
        + "\n\n💬 **Messages (tap order):**"
    )
    header_plain, header_ents = render_premium(header)
    plain = header_plain
    all_dicts = [d for d in (entity_to_dict(e) for e in header_ents) if d is not None]
    for i, m in enumerate(msgs):
        btn_plain, btn_ents = render_button_message(
            m["text"], m.get("entities") or []
        )
        tag = _media_tag(m.get("media"))
        if tag:
            btn_plain = (btn_plain + "\n" + tag) if btn_plain else tag
        if len(msgs) > 1:
            plain += f"\n\n💬 Message {i + 1}:\n"
        else:
            plain += "\n"
        shift = _utf16_len(plain)
        plain += btn_plain
        for d in (entity_to_dict(e) for e in btn_ents):
            if d is None:
                continue
            nd = dict(d)
            nd["offset"] = int(nd["offset"]) + shift
            all_dicts.append(nd)
    all_dicts.sort(key=lambda d: (d["offset"], d["length"]))
    entities = [e for e in (entity_from_dict(d) for d in all_dicts) if e is not None]
    entities = _apply_stored_button_entities(plain, entities, [btn])
    btns = [
        [
            ibtn(
                "📅 Schedule",
                data=f"adm_cb_sched_{btn_id}".encode(),
                icon=PREMIUM_EMOJI["stopwatch"],
            ),
            ibtn(
                "🗑 Delete",
                data=f"adm_cb_del_{btn_id}".encode(),
                style="danger",
                icon=PREMIUM_EMOJI["trash"],
            ),
        ],
        [
            ibtn(
                "⬅ Back to Buttons",
                data=b"adm_open_cb",
                icon=PREMIUM_EMOJI["left"],
            ),
        ],
        HOME_BACK_ROW,
    ]
    return plain, entities, btns





def get_growth_metrics():
    today_str = datetime.now().strftime("%Y-%m-%d")
    yesterday_str = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    joined_today = sum(1 for d in state.user_join_dates.values() if d == today_str)
    joined_yesterday = sum(1 for d in state.user_join_dates.values() if d == yesterday_str)
    # "DIAMOND VIPs" counts the top tier only, not every VIP.
    vip_count = sum(
        1 for m in state.user_meta.values() if normalise_user_tier(m) == "diamond"
    )
    return joined_today, joined_yesterday, vip_count
