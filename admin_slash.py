"""Admin slash commands (split from bot.py)."""

import config
import core
import state
import subscription
from telethon import events
from telethon.errors import UserIsBlockedError
from telethon.tl.types import InputPeerUser
import asyncio
from admin_router import preview_broadcast, preview_restore_upload, cancel_broadcast
from buttons import _apply_stored_button_entities, create_custom_button, delete_custom_button, get_button_messages, parse_createbutton_args, resolve_custom_button
from db import get_connection, list_custom_buttons, save_message_step, save_user, schedule_db
from emojis import _utf16_len, button_icon_from_entities, extract_message_entities, pipe_part_starts, prepare_button_text, render_premium, render_premium_with_name, reply_premium, respond_premium, send_premium, shift_entities
from handlers import admin_only, get_admin_inline_hub
from ui import admin_header, get_uptime
from buttons import get_growth_metrics
from tickets import build_tickets_payload




def build_ops_snapshot():
    """Read-only operational overview; never includes IDs or secrets."""
    tracked = len(state.tracked_users)
    blocked = sum(uid in state.blocked_users for uid in state.tracked_users)
    today, yesterday, _ = get_growth_metrics()
    return (
        f"{admin_header('⚙️ Sigma Bro · Ops', 'AURORA / QUICK REPORT')}\n\n"
        f"**System** — {'Maintenance' if state.maintenance_mode else 'Online'}\n"
        f"**Uptime** — `{get_uptime()}`\n"
        f"**Tracked members** — `{tracked:,}`\n"
        f"**Not marked blocked** — `{tracked - blocked:,}`\n"
        f"**New today / yesterday** — `{today:,} / {yesterday:,}`\n\n"
        f"**Welcome** — {'On' if state.welcome_enabled else 'Off'}\n"
        f"**Animations** — {'On' if state.animations_enabled else 'Off'}\n"
        f"**Membership channels** — `{len(state.force_channels)}`\n"
        f"**Configured menu actions** — `{len(state.custom_buttons)}`\n"
        f"**Configured auto-replies** — `{len(state.auto_replies)}`\n\n"
        "Stored block status is not a live delivery check."
    )


@core.client.on(events.NewMessage(pattern=r"^/ops$", incoming=True, func=lambda e: e.is_private))
@admin_only
async def ops_snapshot_cmd(event):
    await reply_premium(event, build_ops_snapshot(), buttons=get_admin_inline_hub())


# =====================================================================
# 🛠 LEGACY SLASH COMMANDS (BACKWARD COMPATIBILITY)
# =====================================================================
@core.client.on(events.NewMessage(pattern=r"^/cancel$"))
@admin_only
async def cancel_state_cmd(event):
    if state.admin_chat_state.pop(event.sender_id, None) is not None:
        return await reply_premium(event, "Draft cancelled.")
    result = cancel_broadcast(event.sender_id)
    await reply_premium(event, result or "No pending operation.")



@core.client.on(events.NewMessage(pattern=r"^/del$"))
@admin_only
async def global_delete_cmd(event):
    if not event.is_reply:
        return await reply_premium(event, 
            "❌ `[Error] Please reply to the user's message with /del to wipe it.`"
        )
    replied = await event.get_reply_message()
    key = (event.chat_id, replied.id)
    if key in state.admin_msg_map:
        target_msgs = state.admin_msg_map[key]
        for adm_id, msg_id in target_msgs:
            try:
                await core.client.delete_messages(adm_id, [msg_id])
            except Exception:
                pass
            state.admin_msg_map.pop((adm_id, msg_id), None)
        del_confirm = await respond_premium(event, 
            "✅ `[sys] Message wiped globally from all Admin panels.`"
        )
        try:
            await event.delete()
        except Exception:
            pass
        await asyncio.sleep(3)
        try:
            await del_confirm.delete()
        except Exception:
            pass
    else:
        warn = await reply_premium(event, 
            "⚠️ `[Notice] Cannot wipe. Message not found in active global registry.`"
        )
        await asyncio.sleep(3)
        try:
            await warn.delete()
        except Exception:
            pass



@core.client.on(events.NewMessage(pattern=r"^/send\s+(\d+)(?:\s+(.+))?"))
@admin_only
async def send_dm_manual(event):
    target_uid = int(event.pattern_match.group(1))
    text_msg = event.pattern_match.group(2)
    try:
        _hash = state.tracked_users.get(target_uid, 0)
        peer = InputPeerUser(target_uid, _hash) if _hash else target_uid
        if event.is_reply:
            reply_msg = await event.get_reply_message()
            await send_premium(
                peer, text_msg or reply_msg.text or "", file=reply_msg.media
            )
        elif text_msg:
            await send_premium(peer, text_msg.strip())
        else:
            return await reply_premium(event, "Message text bhejo ya kisi message par reply karo.")
        state.user_chat_state[target_uid] = True
        await reply_premium(event, f"✅ **Message successfully delivered to `{target_uid}`!**")
    except UserIsBlockedError:
        state.blocked_users.add(target_uid)
        schedule_db(save_user, target_uid, state.tracked_users.get(target_uid, 0), blocked=True)
        await reply_premium(event, "❌ `[Error] Delivery Failed: User blocked the bot.`")
    except Exception:
        await reply_premium(event, "❌ `[Error] Delivery Failed:` System issue ya invalid ID.")



@core.client.on(events.NewMessage(pattern=r"^/broadcast(_pin)?(?:\s+([\s\S]+))?$"))
@admin_only
async def broadcast_slash(event):
    should_pin = bool(event.pattern_match.group(1))
    text = (event.pattern_match.group(2) or "").strip()
    if not text and not event.is_reply:
        return await reply_premium(event, 
            "❌ Message text dein ya kisi message par reply karein."
        )
    reply_msg = await event.get_reply_message() if event.is_reply else None
    await preview_broadcast(
        event,
        should_pin,
        manual_text=text if not reply_msg else None,
        reply_msg_obj=reply_msg,
    )



@core.client.on(events.NewMessage(pattern=r"^/setmsg(\d+)(?:\s+(.+))?"))
@admin_only
async def setmsg_slash(event):
    step = int(event.pattern_match.group(1))
    extra = event.pattern_match.group(2)
    if event.is_reply:
        reply_msg = await event.get_reply_message()
        data = {"type": "forward", "msg_id": reply_msg.id, "from_chat": event.chat_id}
    elif extra is not None:
        data = {"type": "text", "text": extra.strip()}
    else:
        if step in state.saved_messages:
            del state.saved_messages[step]
            with get_connection() as conn:
                conn.execute("DELETE FROM messages WHERE step=?", (step,))
            return await reply_premium(event, f"🗑 Sequence step {step} hata diya gaya hai.")
        return await reply_premium(event, 
            "❌ Text provide karein ya kisi message par reply karein."
        )
    state.saved_messages[step] = data
    save_message_step(step, data)
    await reply_premium(event, f"✅ Sequence Step {step} save ho gaya hai.")



@core.client.on(events.NewMessage(pattern=r"^/addadmin\s+(\d+)"))
@admin_only
async def add_admin_slash(event):
    if event.sender_id not in config.ROOT_ADMINS:
        return await reply_premium(event, "Root admin access required.")
    new_admin_id = int(event.pattern_match.group(1))
    if new_admin_id in state.ADMIN_IDS:
        return await reply_premium(event, f"⚠️ User `{new_admin_id}` pehle se hi admin hai.")
    state.ADMIN_IDS.append(new_admin_id)
    with get_connection() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (new_admin_id,)
        )
    await reply_premium(event, f"✅ Naya admin add ho gaya hai: `{new_admin_id}`")



@core.client.on(events.NewMessage(pattern=r"^/deladmin\s+(\d+)"))
@admin_only
async def del_admin_slash(event):
    if event.sender_id not in config.ROOT_ADMINS:
        return await reply_premium(event, "Root admin access required.")
    target_admin_id = int(event.pattern_match.group(1))
    if target_admin_id in config.ROOT_ADMINS:
        return await reply_premium(event, "❌ Root Admin ko remove nahi kiya ja sakta.")
    if target_admin_id in state.ADMIN_IDS:
        state.ADMIN_IDS.remove(target_admin_id)
    with get_connection() as conn:
        conn.execute("DELETE FROM admins WHERE user_id=?", (target_admin_id,))
    await reply_premium(event, f"🗑 Admin privileges hata di gayi hain: `{target_admin_id}`")



@core.client.on(events.NewMessage(pattern=r"^/listadmins"))
@admin_only
async def list_admins_slash(event):
    msg = "👑 **CURRENT ADMINS:**\n➖➖➖➖➖➖➖➖➖➖➖➖\n"
    for aid in state.ADMIN_IDS:
        role = "⭐ (Root Admin)" if aid in config.ROOT_ADMINS else "🔹 (Sub Admin)"
        msg += f"{role} `{aid}`\n"
    await reply_premium(event, msg)



# =====================================================================
# 💳 SUBSCRIPTION — Mishbah-only (2026-11-29)
# /paid [months] — mark payment received, advance due date 30d/month.
# /setdue YYYY-MM-DD [paid_months] — owner-only due-date correction
#   (repairs a wrongly marked payment, e.g. /setdue 2026-12-29 0).
# /substatus — payer / due date / amount / status.
# /subremind — send the reminder + month-choice + QR now (testing).
# /subdemo — DEMO month-choice + sample Rs 300 QR ONLY to Mishbah;
#   the payer gets NOTHING. First real reminder: 26 Dec 2026
#   (first due date 29 Dec 2026).
# =====================================================================
@core.client.on(events.NewMessage(pattern=r"^/paid(?:\s+(\d+))?$"))
@admin_only
async def paid_cmd(event):
    from db import run_db

    # Owner-only (29 Nov 15:50 IST fix): a non-owner admin tapped
    # the mark-paid buttons and wrongly marked 3 months paid.
    # Non-owners change NOTHING here.
    if event.sender_id != subscription.OWNER_ID:
        return await reply_premium(
            event,
            "❌ **Ye sirf owner (Mishbah) ke liye hai.**\n\n"
            "Payment confirm sirf owner kar sakta hai — "
            "payer QR se pay kare, phir UTR bheje.",
        )
    months = int(event.pattern_match.group(1) or 1)
    months = max(1, min(months, 12))
    sub = subscription.get_subscription()
    subscription.mark_paid(sub, months)
    await run_db(subscription.save_subscription, dict(sub))
    # Either payer paying covers the month — tell BOTH payers the
    # payment is confirmed (best-effort, never breaks /paid).
    try:
        await subscription.notify_payers(
            f"✅ **Payment confirmed — {months} month"
            f"{'s' if months > 1 else ''} "
            f"(₹{subscription.amount_for_months(months)}).**\n\n"
            f"Next due date: **{sub['due_date']}**"
        )
    except Exception:
        pass
    await reply_premium(
        event,
        f"✅ **Payment received — {months} month{'s' if months > 1 else ''} "
        f"(₹{subscription.amount_for_months(months)}).**\n\n"
        + subscription.build_status_text(sub),
    )



@core.client.on(events.NewMessage(pattern=r"^/substatus$"))
@admin_only
async def substatus_cmd(event):
    await reply_premium(
        event, subscription.build_status_text(subscription.get_subscription())
    )



@core.client.on(events.NewMessage(pattern=r"^/setdue(?:\s+(.+))?$"))
@admin_only
async def setdue_cmd(event):
    """Owner-only correction for a wrong due date (29 Nov 15:50 IST:
    a non-owner admin wrongly marked 3 months paid — live state
    showed due 2027-03-29 / paid 3 with no payment received).

    Usage: /setdue YYYY-MM-DD [paid_months]
    Example repair: /setdue 2026-12-29 0  (first due date, 0 paid)
    A future due date clears any suspension; paid_months 0 also
    clears the last-payment record."""
    from db import run_db

    if event.sender_id != subscription.OWNER_ID:
        return await reply_premium(
            event,
            "❌ **Ye sirf owner (Mishbah) ke liye hai.**",
        )
    arg = (event.pattern_match.group(1) or "").strip()
    parts = arg.split() if arg else []
    if not parts or len(parts) > 2:
        return await reply_premium(
            event,
            "Usage: `/setdue YYYY-MM-DD [paid_months]`\n\n"
            "Jaise: `/setdue 2026-12-29 0` — due date 29 Dec 2026, "
            "paid months 0.",
        )
    sub = subscription.get_subscription()
    result = subscription.set_due_date(
        sub, parts[0], months_paid=parts[1] if len(parts) > 1 else None
    )
    if not result.get("ok"):
        return await reply_premium(
            event,
            f"❌ {result['error']}\n\n"
            "Usage: `/setdue YYYY-MM-DD [paid_months]`",
        )
    await run_db(subscription.save_subscription, dict(sub))
    await reply_premium(
        event,
        "✅ **Due date set kar diya.**\n\n"
        + subscription.build_status_text(sub),
    )



@core.client.on(events.NewMessage(pattern=r"^/subremind$"))
@admin_only
async def subremind_cmd(event):
    from db import run_db

    sub = subscription.get_subscription()
    # Force-send even if the daily throttle already fired today.
    sub["last_reminder_date"] = ""
    sub["last_reminder_kind"] = ""
    await run_db(subscription.save_subscription, dict(sub))
    sent = await subscription.send_subscription_reminder()
    await subscription.send_month_choice()
    await reply_premium(
        event,
        "✅ Reminder bhej diya gaya." if sent else
        "ℹ️ Aaj ka reminder pehle hi bheja ja chuka hai ya due nahi hai — "
        "month-choice phir bhi bhej diya gaya hai.",
    )



@core.client.on(events.NewMessage(pattern=r"^/subdemo$"))
@admin_only
async def subdemo_cmd(event):
    # DEMO ONLY: month-choice + sample Rs 300 QR to Mishbah alone.
    # NEITHER payer (9123256058, 7056291013) gets anything from this.
    sent = await subscription.send_demo_to_owner()
    await reply_premium(
        event,
        "✅ **Demo bhej diya — sirf aapko.**\n\n"
        "Month-choice + ₹300 sample QR upar aaya hoga. "
        "Payer ko kuch nahi bheja gaya.\n"
        "Asli reminder pehli baar **26 Dec 2026** ko jayega "
        "(due date 29 Dec 2026)." if sent else
        "❌ Demo bhejne me problem hui — logs check karo.",
    )



@core.client.on(events.NewMessage(pattern=r"^/setreply\s+(.+?)\s*\|\s*(.+)"))
@admin_only
async def set_auto_reply_slash(event):
    keyword = event.pattern_match.group(1).strip().lower()
    response = event.pattern_match.group(2).strip()
    state.auto_replies[keyword] = response
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO auto_replies (keyword, response) VALUES (?, ?)",
            (keyword, response),
        )
    await reply_premium(event, f"✅ **Auto-Reply Saved:** `{keyword}`")



@core.client.on(events.NewMessage(pattern=r"^/delreply\s+(.+)"))
@admin_only
async def del_auto_reply_slash(event):
    keyword = event.pattern_match.group(1).strip().lower()
    if keyword in state.auto_replies:
        del state.auto_replies[keyword]
        with get_connection() as conn:
            conn.execute("DELETE FROM auto_replies WHERE keyword=?", (keyword,))
        await reply_premium(event, f"🗑 Auto-reply deleted: `{keyword}`")
    else:
        await reply_premium(event, "⚠️ Keyword nahi mila.")



@core.client.on(events.NewMessage(pattern=r"^/listreplies$"))
@admin_only
async def list_auto_replies_slash(event):
    if not state.auto_replies:
        return await reply_premium(event, "📭 Abhi koi auto-replies set nahi hain.")
    msg = "🤖 **ACTIVE AUTO-REPLIES:**\n➖➖➖➖➖➖➖➖➖➖➖➖\n"
    for kw, resp in state.auto_replies.items():
        msg += f"🔹 `{kw}` ➡ {resp[:25]}\n"
    await reply_premium(event, msg)



@core.client.on(events.NewMessage(pattern=r"^/createbutton(?:\s+(.+))?$"))
@admin_only
async def create_button_slash(event):
    arg = event.pattern_match.group(1)
    if not arg:
        return await reply_premium(event,
            "❌ Format: `/createbutton <name> | <message text>` — optional `| blue|green|red|grey` at the end, "
            "aur zyada messages ke liye `| <message 2> | <message 3>`."
        )
    try:
        name, texts, style = parse_createbutton_args(arg)
        # Preserve the admin's premium emojis: the command message's
        # entities are in raw_text coordinates — rebase them into the
        # name / text parts of the arg, then prepare each message.
        raw = event.raw_text or ""
        arg_start_utf16 = _utf16_len(raw[: event.pattern_match.start(1)])
        arg_entities = shift_entities(
            extract_message_entities(event), -arg_start_utf16, _utf16_len(arg)
        )
        starts = pipe_part_starts(arg)
        name_entities = shift_entities(
            arg_entities, -_utf16_len(arg[: starts[0]]), _utf16_len(name)
        )
        prepared = []
        for i, text in enumerate(texts):
            part_entities = shift_entities(
                arg_entities,
                -_utf16_len(arg[: starts[1 + i]]),
                _utf16_len(text),
            )
            prepared.append(prepare_button_text(text, part_entities))
        btn_id = create_custom_button(
            name,
            prepared[0][0],
            style,
            event.sender_id,
            entities=prepared[0][1],
            icon=button_icon_from_entities(name_entities),
            messages=prepared,
            name_entities=name_entities,
        )
    except ValueError as e:
        return await reply_premium(event, str(e))
    # Echo the name with the admin's OWN premium emoji, same as
    # BUTTON NAME LOCKED — not the map's version of it.
    done_plain, done_ents = render_premium_with_name(
        f"✅ **Button ban gaya!** `#{btn_id}` **{name}** (`{style}`) — user ke menu me dikhega.",
        name,
        name_entities,
    )
    await event.reply(done_plain, formatting_entities=done_ents)



@core.client.on(events.NewMessage(pattern=r"^/tickets$"))
@admin_only
async def tickets_slash(event):
    text, btns = build_tickets_payload()
    await reply_premium(event, text, buttons=btns)



@core.client.on(events.NewMessage(pattern=r"^/listbuttons$"))
@admin_only
async def list_buttons_slash(event):
    if not state.custom_buttons:
        return await reply_premium(event, 
            "📭 Abhi koi custom button nahi hai. `/createbutton <name> | <message text>` se banao."
        )
    msg = "🔘 **CUSTOM MESSAGE BUTTONS:**\n➖➖➖➖➖➖➖➖➖➖➖➖\n"
    for btn in list_custom_buttons():
        preview = btn["text"].replace("\n", " ")[:40]
        n = len(get_button_messages(btn))
        msg += (
            f"`#{btn['id']}` **{btn['name']}** (`{btn['style']}`) • "
            f"{n} message{'s' if n != 1 else ''} — {preview}\n"
        )
    plain, entities = render_premium(msg)
    entities = _apply_stored_button_entities(plain, entities, list_custom_buttons())
    await event.reply(plain, formatting_entities=entities)



@core.client.on(events.NewMessage(pattern=r"^/delbutton\s+(.+)$"))
@admin_only
async def del_button_slash(event):
    ref = event.pattern_match.group(1).strip()
    btn_id = resolve_custom_button(ref)
    if btn_id is None:
        return await reply_premium(event, f"⚠️ Button nahi mila: `{ref}`")
    name = state.custom_buttons[btn_id]["name"]
    delete_custom_button(btn_id)
    await reply_premium(event, f"🗑 Button delete ho gaya: `{name}`")



@core.client.on(events.NewMessage(pattern=r"^/restore$"))
@admin_only
async def restore_slash(event):
    if event.sender_id not in config.ROOT_ADMINS:
        return await reply_premium(event, "Root admin access required.")
    if not event.is_reply:
        return await reply_premium(event, "❌ Please reply to a `.json` backup file.")
    rep = await event.get_reply_message()
    if not rep or not rep.file or not (rep.file.name or "").endswith(".json"):
        return await reply_premium(event, "❌ Invalid file format.")
    await preview_restore_upload(event, rep)
