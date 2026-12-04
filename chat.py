"""Two-way chat & auto-reply (split from bot.py)."""

import core
import state
import subscription
from telethon import events
from telethon.errors import UserIsBlockedError
from telethon.tl.types import InputPeerUser
import asyncio
import re
from db import increment_click_async, normalise_user_tier, run_db, save_user, schedule_db
from emojis import PREMIUM_EMOJI, edit_premium, ibtn, reply_premium, send_premium
from tickets import (
    add_ticket_message,
    build_intercept_caption,
    create_ticket,
    get_open_ticket,
    is_greeting,
)
from ui import ADMIN_KB_LABELS, check_rate_limit




# ------------------ TWO-WAY CHAT & AUTO-REPLY ------------------
# is_greeting() lives in tickets.py (shared with the ticket
# cleanup) — see there for the greeting set + address words.

GREETING_REPLY = (
    "👋 **Hey!** Main **Harsh Bhai Help** bot hoon.\n\n"
    "👉 *Menu dekhne ke liye /start dabao, ya apna sawal yahin likh do — "
    "admin jald jawab dega.*"
)


@core.client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
async def seamless_chat_handler(event):
    if event.sender_id in state.banned_users or event.sender_id in state.admin_chat_state:
        return

    # Subscription suspended (2026-11-29): non-admin DMs get the short
    # notice instead of opening tickets / auto-replies. Admins pass.
    if subscription.is_suspended_for(event.sender_id):
        try:
            from emojis import send_premium as _send_premium

            await _send_premium(event.sender_id, subscription.SUSPENDED_NOTICE)
        except Exception:
            pass
        return

    text = event.raw_text.strip().lower() if event.raw_text else ""

    # Ignore admin commands & labels.
    if text.startswith("/") or text in ADMIN_KB_LABELS:
        return

    # DM forward capture (2026-12-04): a tracked user's first private
    # message (not just /start) is forwarded to the owner so the DM
    # userbot can reach users who never /start. Only for tracked users
    # with no forward id yet; at most once per user. Local import
    # avoids a top-level cycle (handlers imports subscription).
    # Placed before the rate-limit / greeting early returns so even a
    # first "hi" gets forwarded. Never raises.
    if event.sender_id not in state.ADMIN_IDS:
        from handlers import _forward_user_message_for_dm, store_dm_forward_id

        if event.sender_id in state.tracked_users and not (
            state.user_meta.get(event.sender_id) or {}
        ).get("dm_forward_msg_id"):
            _fid = await _forward_user_message_for_dm(event)
            if _fid:
                store_dm_forward_id(event.sender_id, _fid)

    if event.sender_id not in state.ADMIN_IDS:
        if check_rate_limit(event.sender_id):
            return
        # --- USER TO ADMIN ---
        # Greeting flood guard (2026-11-08): most DMs are just "hy" /
        # "hello sir" — each one opened a ticket (2,000+ and counting).
        # A greeting (bare, or + one address word: "hy bro", "hello
        # sir") with NO open ticket gets this short auto-reply and
        # opens nothing; the next real message opens a ticket as usual.
        # A greeting inside an open ticket still goes to the admins.
        if is_greeting(text) and not await run_db(get_open_ticket, event.sender_id):
            try:
                await send_premium(event.sender_id, GREETING_REPLY)
            except Exception:
                pass
            return
        # No Contact Support button anymore: a user's first DM opens
        # the support session by itself, then the message is relayed.
        if not state.user_chat_state.get(event.sender_id):
            state.user_chat_state[event.sender_id] = True
            asyncio.create_task(increment_click_async("support"))
        if True:
            bot_auto_replied = False
            for kw, resp in state.auto_replies.items():
                if kw in text:
                    try:
                        await send_premium(event.sender_id, resp)
                        bot_auto_replied = True
                        break
                    except Exception:
                        pass

            # Support ticket: a first DM (or a DM after the last
            # ticket was closed) opens a NEW ticket; a DM inside an
            # open ticket reuses it. Every user message is stored.
            # Perf (2026-11-08): sync MySQL on the loop — run it in
            # a worker thread so one DM never stalls other users.
            ticket, _ = await run_db(create_ticket, event.sender_id)
            await run_db(
                add_ticket_message,
                ticket["id"], "user", event.raw_text or "(media)"
            )

            user = await event.get_sender()
            name = user.first_name or "User"
            tier = normalise_user_tier(state.user_meta.get(event.sender_id, {}))

            caption = build_intercept_caption(
                name,
                event.sender_id,
                tier,
                bot_auto_replied,
                event.raw_text or "",
                ticket,
            )

            intercept_btns = [
                [
                    ibtn(
                        "Quick Reply",
                        data=f"adm_quickdm_{event.sender_id}".encode(), style="primary", icon=PREMIUM_EMOJI["mail"],
                    ),
                    ibtn(
                        "Dossier",
                        data=f"adm_dossier_{event.sender_id}".encode(),
                        icon=PREMIUM_EMOJI["search"],
                    ),
                ],
                [
                    ibtn("Wipe Global", data=b"adm_wipemsg", style="danger", icon=PREMIUM_EMOJI["broom"]),
                    ibtn(
                        "Ban", data=f"adm_quickban_{event.sender_id}".encode(), style="danger",
                        icon=PREMIUM_EMOJI["no_entry"],
                    ),
                ],
                [
                    ibtn(
                        f"Close Ticket #{ticket['id']}",
                        data=f"adm_close_ticket_{ticket['id']}".encode(),
                        style="danger",
                        icon=PREMIUM_EMOJI["lock"],
                    ),
                ],
            ]

            sent_admin_msgs = []
            for admin_id in state.ADMIN_IDS:
                try:
                    sent_msg = await send_premium(
                        admin_id, caption, file=event.media, buttons=intercept_btns
                    )
                    sent_admin_msgs.append((admin_id, sent_msg.id))
                except Exception:
                    pass

            if sent_admin_msgs:
                for adm_id, msg_id in sent_admin_msgs:
                    state.admin_msg_map[(adm_id, msg_id)] = sent_admin_msgs

            try:
                if not bot_auto_replied:
                    feedback_msg = await reply_premium(event, 
                        "📡 `Routing message to VIP Concierge...`"
                    )
                    await asyncio.sleep(0.4)
                    await edit_premium(feedback_msg, 
                        "✨ **Delivered to Executive Support!** *An admin will reply shortly.*"
                    )
                    await asyncio.sleep(2.5)
                    await feedback_msg.delete()
            except Exception:
                pass
    else:
        # --- ADMIN TO USER ---
        if event.is_reply:
            replied_msg = await event.get_reply_message()
            replied_text = replied_msg.raw_text or ""

            match = re.search(r"🆔 `(\d+)`", replied_text)
            if match:
                target_uid = int(match.group(1))
                try:
                    access_hash = state.tracked_users.get(target_uid, 0)
                    peer = (
                        InputPeerUser(target_uid, access_hash)
                        if access_hash
                        else target_uid
                    )

                    if event.raw_text:
                        await send_premium(
                            peer, event.raw_text, file=event.media
                        )
                    elif event.media:
                        await send_premium(peer, file=event.media)

                    # Store the admin reply on the user's ticket.
                    admin_ticket, _ = await run_db(create_ticket, target_uid)
                    await run_db(
                        add_ticket_message,
                        admin_ticket["id"],
                        "admin",
                        event.raw_text or "(media)",
                    )

                    state.user_chat_state[target_uid] = True
                    admin_feedback = await reply_premium(event, "⚡ `Encrypting & dispatching...`")
                    await asyncio.sleep(0.3)
                    await admin_feedback.edit("✨ **Dispatched to User!**")
                    await asyncio.sleep(2)
                    try:
                        await admin_feedback.delete()
                    except Exception:
                        pass

                except UserIsBlockedError:
                    state.blocked_users.add(target_uid)
                    schedule_db(
                        save_user,
                        target_uid, state.tracked_users.get(target_uid, 0), blocked=True
                    )
                    await reply_premium(event, 
                        "❌ `[Error] Transmission failed: User blocked the bot.`"
                    )
                except Exception as e:
                    await reply_premium(event, f"❌ **Error:** `{e}`")
