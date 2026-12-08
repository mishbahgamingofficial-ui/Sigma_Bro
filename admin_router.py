"""Admin callback router + execute_broadcast + admin chat state
(split from bot.py)."""

import config
import core
import state
import subscription
from telethon import events
from telethon.errors import FloodWaitError, PeerIdInvalidError, UserIsBlockedError
from telethon.tl.types import InputPeerUser
import asyncio
import json
import secrets
import time
from admin import BROADCAST_AUDIENCES, _cb_more_prompt, _cb_state_messages, _cb_style_buttons, broadcast_targets, build_auto_replies_payload, build_broadcast_audience_payload, build_broadcast_hub_payload, build_content_group_payload, build_cleanup_confirmation, build_find_user_prompt, build_force_join_payload, build_manage_admins_payload, build_menu_banner_payload, build_restore_payload, build_send_dm_prompt, build_sequence_payload, build_set_tier_payload, build_stats_payload, build_diagnostics_text, build_system_group_payload, build_theme_studio_payload, build_users_group_payload, deliver_backup, purge_blocked_users, render_user_dossier
from buttons import _media_tag, build_button_analytics_payload, build_button_click_detail_payload, build_custom_button_detail_payload, build_custom_buttons_payload, button_window_line, create_custom_button, delete_custom_button, extract_media_reference, get_button_messages, parse_button_window, preview_custom_button_multi, render_text_with_button_entities, set_button_window, validate_button_colour
from db import VIP_TIERS, VIP_TIER_LABELS, get_connection, mark_user_blocked, normalise_user_tier, restore_from_dict, run_db, validate_backup, get_setting, save_message_step, save_user, schedule_db, set_setting, set_user_tier
from emojis import PREMIUM_EMOJI, _shift_entity_objects, _utf16_len, button_icon_from_entities, edit_premium, extract_entities_for_text, ibtn, prepare_button_text, render_premium_with_name, reply_premium, respond_premium, send_premium
from handlers import build_admin_home_text, get_admin_inline_hub, send_user_menu
from tickets import build_ticket_detail_payload, build_tickets_payload, close_greeting_tickets, close_stale_tickets, close_ticket, reopen_ticket
from ui import ADMIN_KB_LABELS, ADMIN_RULE, CANCEL_BTN, HOME_BACK_ROW, SPINNER_FRAMES, admin_header, admin_section, format_eta, make_bar, play_animation, ui_divider




async def preview_restore(event, data, *, edit=False):
    validate_backup(data)
    confirm = f"adm_res_confirm_{secrets.token_hex(8)}"
    state.admin_chat_state[event.sender_id] = {
        "step": "restore_confirm", "confirm": confirm, "backup": data,
    }
    show = edit_premium if edit else reply_premium
    await show(
        event,
        f"**Review backup restore**\n\n"
        f"Current users: {len(state.tracked_users):,}\n"
        f"Users in backup: {len(data['tracked']):,}\n\n"
        "Confirm to replace the user list, admins, and settings from this backup.",
        buttons=[[ibtn("Restore backup", data=confirm.encode(), style="danger", icon=PREMIUM_EMOJI["refresh"])], *CANCEL_BTN],
    )


async def preview_restore_upload(event, source):
    try:
        raw = await core.client.download_media(source.media, file=bytes)
        await preview_restore(event, json.loads(raw))
    except (TypeError, ValueError, OSError) as exc:
        await reply_premium(event, f"Could not read backup: {exc}", buttons=CANCEL_BTN)


_SCHEDULE_KEY = "scheduled_broadcast"
_active_broadcast = None


async def preview_broadcast(
    event, should_pin, *, manual_text=None, reply_msg_obj=None, delay_minutes=0, audience="all"
):
    count = len(broadcast_targets(audience))
    if not count:
        return await reply_premium(event, "No reachable users in this audience.", buttons=CANCEL_BTN)
    source = reply_msg_obj or event
    content = manual_text if manual_text is not None else source.raw_text
    media_label = f"\nAttachment: {type(source.media).__name__}" if source.media else ""
    if not (content or source.media):
        return await reply_premium(event, "Send text or an attachment.", buttons=CANCEL_BTN)
    confirm = f"adm_bc_confirm_{secrets.token_hex(8)}"
    state.admin_chat_state[event.sender_id] = {
        "step": "broadcast_confirm", "confirm": confirm, "event": event,
        "should_pin": should_pin, "manual_text": manual_text, "reply_msg_obj": reply_msg_obj,
        "delay_minutes": delay_minutes, "audience": audience,
    }
    timing = f"In {delay_minutes} minutes" if delay_minutes else "Send now"
    audience_label = BROADCAST_AUDIENCES[audience][0]
    preview = (
        f"Broadcast preview\n\nAudience: {audience_label} ({count:,} users)\n"
        f"When: {timing}\nPin: {'Yes' if should_pin else 'No'}\n\n"
        f"{(content or '')[:1500]}{media_label}"
    )
    await event.reply(preview, formatting_entities=[],
        parse_mode=None, link_preview=False,
        buttons=[[ibtn("Confirm broadcast", data=confirm.encode(), style="success", icon=PREMIUM_EMOJI["check"])], *CANCEL_BTN],
    )


def _remove_scheduled_broadcast(raw):
    with get_connection() as conn:
        result = conn.execute(
            "DELETE FROM settings WHERE `key`=? AND value=?", (_SCHEDULE_KEY, raw)
        )
        return result.rowcount == 1


def cancel_broadcast(admin_id, token=None):
    if _active_broadcast and _active_broadcast[0] == admin_id:
        if token is None or token == _active_broadcast[1]:
            state.broadcast_cancel_flag = True
            return "Stopping broadcast."
    raw = get_setting(_SCHEDULE_KEY)
    if raw:
        job = json.loads(raw)
        if job["admin_id"] == admin_id and (token is None or token == job["id"]):
            if _remove_scheduled_broadcast(raw):
                return "Scheduled broadcast cancelled."
    return None


def _queue_broadcast(admin_id, draft):
    event = draft["event"]
    job = {
        "id": secrets.token_hex(8), "admin_id": admin_id,
        "chat_id": event.chat_id, "message_id": event.id,
        "edit_date": str(event.edit_date),
        "due": time.time() + draft["delay_minutes"] * 60,
        "audience": draft["audience"], "should_pin": draft["should_pin"],
    }
    with get_connection() as conn:
        result = conn.execute(
            "INSERT OR IGNORE INTO settings (`key`, value) VALUES (?,?)",
            (_SCHEDULE_KEY, json.dumps(job)),
        )
        if result.rowcount != 1:
            return None
    return job["id"]


async def run_due_broadcast():
    raw = await run_db(get_setting, _SCHEDULE_KEY)
    if not raw or _active_broadcast is not None:
        return
    job = json.loads(raw)
    if job["due"] > time.time():
        return

    admin_id = job["admin_id"]
    source = None
    if admin_id in state.ADMIN_IDS:
        source = await core.client.get_messages(job["chat_id"], ids=job["message_id"])
    if _active_broadcast is not None or not _remove_scheduled_broadcast(raw):
        return
    if admin_id not in state.ADMIN_IDS:
        return
    if not source or str(source.edit_date) != job["edit_date"]:
        await send_premium(admin_id, "Scheduled broadcast skipped. Its source message was deleted or edited.")
        return
    await execute_broadcast(
        source, job["should_pin"], audience=job["audience"],
        admin_id=admin_id, run_id=job["id"],
    )


async def scheduled_broadcast_worker():
    while True:
        try:
            await run_due_broadcast()
        except Exception:
            config.logger.exception("Scheduled broadcast check failed")
        await asyncio.sleep(5)


@core.client.on(events.CallbackQuery(pattern=b"^adm_"))
async def admin_callback_router(event):
    if event.sender_id not in state.ADMIN_IDS:
        return await event.answer("❌ Access Denied!", alert=True)

    admin_id = event.sender_id
    data = event.data.decode("utf-8")

    if admin_id not in config.ROOT_ADMINS and (
        data in {"adm_sec_addadmin", "adm_sec_deladmin", "adm_open_restore"}
        or data.startswith(("adm_secdelid_", "adm_res_"))
    ):
        return await event.answer("Root admin access required.", alert=True)

    if data.startswith("adm_bc_stop_"):
        result = cancel_broadcast(admin_id, data.removeprefix("adm_bc_stop_"))
        await event.answer(result or "This broadcast is no longer pending.", alert=True)
        return

    if data.startswith("adm_bc_confirm_"):
        draft = state.admin_chat_state.get(admin_id, {})
        if draft.get("step") != "broadcast_confirm" or data != draft.get("confirm"):
            return await event.answer("Broadcast preview expired.", alert=True)
        state.admin_chat_state.pop(admin_id, None)
        await event.answer()
        if draft["delay_minutes"]:
            job_id = _queue_broadcast(admin_id, draft)
            if not job_id:
                return await edit_premium(event, "A broadcast is already scheduled.", buttons=[HOME_BACK_ROW])
            await edit_premium(
                event, f"Broadcast scheduled in {draft['delay_minutes']} minutes.",
                buttons=[[ibtn("Cancel schedule", data=f"adm_bc_stop_{job_id}".encode(), style="danger", icon=PREMIUM_EMOJI["stop"])],
                         HOME_BACK_ROW],
            )
        else:
            await edit_premium(event, "Broadcast confirmed.", buttons=[HOME_BACK_ROW])
            await execute_broadcast(
                draft["event"], draft["should_pin"], manual_text=draft["manual_text"],
                reply_msg_obj=draft["reply_msg_obj"], audience=draft["audience"],
            )
        return

    if data == "adm_home":
        state.admin_chat_state.pop(admin_id, None)
        await event.answer("🏠 Console Home")
        try:
            await edit_premium(
                event, build_admin_home_text(), buttons=get_admin_inline_hub()
            )
        except Exception:
            await respond_premium(
                event, build_admin_home_text(), buttons=get_admin_inline_hub()
            )
        return

    if data == "adm_cancel":
        state.admin_chat_state.pop(admin_id, None)
        await event.answer("Dismissed")
        try:
            await event.delete()
        except Exception:
            try:
                await edit_premium(event, "🚫 **Operation Dismissed.**")
            except Exception:
                pass
        return

    if data == "adm_open_bc":
        await event.answer()
        text, btns = build_broadcast_hub_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_theme":
        await event.answer()
        text, btns = build_theme_studio_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_mb":
        await event.answer()
        text, btns = build_menu_banner_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_fj":
        await event.answer()
        text, btns = build_force_join_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_ar":
        await event.answer()
        text, btns = build_auto_replies_payload()
        await edit_premium(event, text, buttons=btns)
        return

    # --- Admin group pages (2026-11-29 easy-to-use rework): the
    # inline hub's Content / Users / System / Payment openers.
    # Every button on these pages reuses callback data that already
    # existed — these branches only gather them in one place.
    if data == "adm_open_content":
        await event.answer()
        text, btns = build_content_group_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_users":
        await event.answer()
        text, btns = build_users_group_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_system":
        await event.answer()
        text, btns = build_system_group_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_pay":
        await event.answer()
        # Owner-only confirmation page (29 Nov 15:50 IST fix): any
        # other admin/payer gets the payer payment flow instead.
        text, btns = subscription.build_payment_admin_payload(
            viewer_id=admin_id
        )
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_pay_"):
        # Defense in depth: the mark-paid buttons are owner-only.
        # A non-owner tapping a stale in-flight button changes
        # NOTHING — they get an alert + the payer payment flow.
        if event.sender_id != subscription.OWNER_ID:
            await event.answer(
                "Ye sirf owner ke liye hai.", alert=True
            )
            text, btns = subscription.build_payment_admin_payload(
                viewer_id=event.sender_id
            )
            await edit_premium(event, text, buttons=btns)
            return
        try:
            months = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad button.", alert=True)
        if months < 1 or months > 3:
            return await event.answer("❌ 1, 2 ya 3 months chuno.", alert=True)
        sub = subscription.get_subscription()
        subscription.mark_paid(sub, months)
        await run_db(subscription.save_subscription, dict(sub))
        # Either payer paying covers the month — tell BOTH payers
        # (best-effort, never breaks the button).
        try:
            await subscription.notify_payers(
                f"✅ **Payment confirmed — {months} month"
                f"{'s' if months > 1 else ''} "
                f"(₹{subscription.amount_for_months(months)}).**\n\n"
                f"Next due date: **{sub['due_date']}**"
            )
        except Exception:
            pass
        await event.answer(
            f"✅ {months} month paid — next due {sub['due_date']}.", alert=True
        )
        text, btns = subscription.build_payment_admin_payload(
            viewer_id=event.sender_id
        )
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_find":
        await event.answer()
        state.admin_chat_state[admin_id] = {"step": "inspect_user_id"}
        await edit_premium(event, build_find_user_prompt(), buttons=CANCEL_BTN)
        return

    if data == "adm_open_admins":
        await event.answer()
        text, btns = build_manage_admins_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_seq":
        await event.answer()
        text, btns = build_sequence_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_senddm":
        await event.answer()
        text, chat_state = build_send_dm_prompt()
        state.admin_chat_state[admin_id] = chat_state
        await edit_premium(event, text, buttons=CANCEL_BTN)
        return

    if data == "adm_open_status":
        await event.answer("⚡ Checking status...")
        t0 = time.perf_counter()
        text = build_diagnostics_text((time.perf_counter() - t0) * 1000)
        await edit_premium(event, text, buttons=[HOME_BACK_ROW])
        return

    if data == "adm_open_backup":
        await event.answer("📦 Backup ban raha hai...")
        result = await deliver_backup(admin_id)
        if result == "sent":
            await edit_premium(
                event,
                "✅ **Backup bhej diya gaya.**\n\n"
                "backup.json upar aaya hoga — save karke rakh lo.",
                buttons=[HOME_BACK_ROW],
            )
        else:
            await edit_premium(event, result, buttons=[HOME_BACK_ROW])
        return

    if data == "adm_open_restore":
        await event.answer()
        text, btns = build_restore_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_welcome":
        state.welcome_enabled = not state.welcome_enabled
        schedule_db(set_setting, "welcome_enabled", "1" if state.welcome_enabled else "0")
        await event.answer(
            f"👋 Welcome Sequence: {'ON' if state.welcome_enabled else 'OFF'}",
            alert=True,
        )
        text, btns = build_system_group_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_cleanup":
        await event.answer()
        text, buttons = build_cleanup_confirmation()
        await edit_premium(event, text, buttons=buttons)
        return

    if data == "adm_confirm_cleanup":
        await event.answer()
        removed = purge_blocked_users()
        await edit_premium(event, f"Removed {removed:,} blocked user records.", buttons=[HOME_BACK_ROW])
        return

    # --- Custom message buttons: manage / create / delete ---
    if data == "adm_open_cb":
        await event.answer()
        text, ents, btns = await run_db(build_custom_buttons_payload)
        await event.edit(text, formatting_entities=ents, buttons=btns)
        return

    if data.startswith("adm_cb_detail_"):
        try:
            target_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad button.", alert=True)
        payload = await run_db(build_custom_button_detail_payload, target_id)
        if payload is None:
            return await event.answer("❌ Ye button ab nahi hai.", alert=True)
        await event.answer()
        text, ents, btns = payload
        await event.edit(text, formatting_entities=ents, buttons=btns)
        return

    if data.startswith("adm_cb_sched_"):
        try:
            target_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad button.", alert=True)
        if target_id not in state.custom_buttons:
            return await event.answer("❌ Ye button ab nahi hai.", alert=True)
        await event.answer()
        state.admin_chat_state[admin_id] = {
            "step": "cb_step_schedule",
            "btn_id": target_id,
        }
        btn = state.custom_buttons[target_id]
        current = button_window_line(btn) or "Always live (koi window nahi)"
        await edit_premium(event,
            f"{admin_header('📅 BUTTON SCHEDULE', f'#{target_id} · ' + btn['name'])}\n\n"
            f"**Abhi:** {current}\n\n"
            "👉 **Window bhejo — `FROM | UNTIL` (IST), jaise:**\n"
            "`2026-11-08 18:00 | 2026-11-10 18:00`\n\n"
            "• Sirf date bhi chalegi (`2026-11-08` = us din 00:00 se, `2026-11-10` = us din 23:59 tak).\n"
            "• Ek side khaali rakh sakte ho (`2026-11-08 18:00 |` = us time se hamesha live).\n"
            "• Window hatane ke liye `clear` bhejo.",
            buttons=CANCEL_BTN,
        )
        return

    if data == "adm_cb_create":
        await event.answer()
        state.admin_chat_state[admin_id] = {"step": "cb_step_name"}
        await edit_premium(event,
            f"{admin_header('🔘 CREATE MESSAGE BUTTON', 'STEP 1/4: NAME')}\n\n"
            "👉 **Button ka naam bhejo (1–30 characters)** — yehi naam user ko button par dikhega:",
            buttons=CANCEL_BTN,
        )
        return

    if data == "adm_cb_add_more":
        chat_state = state.admin_chat_state.get(admin_id)
        if chat_state is None or chat_state.get("step") != "cb_step_more":
            return await event.answer("❌ Pehle naam aur message text do.", alert=True)
        chat_state["step"] = "cb_step_text_more"
        n = len(chat_state.get("messages") or [])
        await event.answer()
        await edit_premium(event,
            f"{admin_header('💬 ADD MESSAGE', f'STEP 3/4: MESSAGE {n + 1}')}\n\n"
            f"👉 **Message {n + 1} bhejo (text ya koi media) — ye tap karne par {n + 1} number par dikhega:**",
            buttons=CANCEL_BTN,
        )
        return

    if data == "adm_cb_done_msgs":
        chat_state = state.admin_chat_state.get(admin_id)
        if chat_state is None or chat_state.get("step") != "cb_step_more":
            return await event.answer("❌ Pehle naam aur message text do.", alert=True)
        chat_state["step"] = "cb_step_style"
        await event.answer()
        await edit_premium(event,
            f"{admin_header('🎨 COLOUR CHUNO', 'STEP 4/4: COLOUR')}\n\n"
            "👉 **Button ka COLOUR chuno — neeche wale coloured button par tap karo, ya colour ka naam type karo (blue / green / red / grey):**",
            buttons=_cb_style_buttons(),
        )
        return

    if data.startswith("adm_cb_style_"):
        chosen = data.replace("adm_cb_style_", "")
        chat_state = state.admin_chat_state.get(admin_id)
        if chat_state is None or chat_state.get("step") != "cb_step_style":
            return await event.answer("❌ Pehle naam aur message text do.", alert=True)
        if validate_button_colour(chosen) is None:
            return await event.answer("❌ Colour: blue, green, red ya grey.", alert=True)
        chat_state["style"] = chosen
        chat_state["step"] = "cb_confirm"
        await event.answer(f"Colour: {chosen}")
        preview_btns = [
            [
                ibtn("✅ Confirm & Create", data=b"adm_cb_confirm", style="success", icon=PREMIUM_EMOJI["check"]),
                ibtn("❌ Cancel", data=b"adm_cb_cancel", style="danger", icon=PREMIUM_EMOJI["cross"]),
            ]
        ]
        # Preview on the SAME rendering path as the tap, so what the
        # admin sees here is exactly what users will get — all messages.
        preview_text, preview_ents = preview_custom_button_multi(
            chat_state["name"], chosen, _cb_state_messages(chat_state)
        )
        await event.edit(preview_text, formatting_entities=preview_ents, buttons=preview_btns)
        return

    if data == "adm_cb_confirm":
        chat_state = state.admin_chat_state.get(admin_id)
        if chat_state is None or chat_state.get("step") != "cb_confirm":
            return await event.answer("❌ Koi button create nahi ho raha.", alert=True)
        state.admin_chat_state.pop(admin_id, None)
        msgs = _cb_state_messages(chat_state)
        try:
            btn_id = create_custom_button(
                chat_state["name"],
                msgs[0][0],
                chat_state.get("style", "blue"),
                admin_id,
                entities=msgs[0][1],
                icon=chat_state.get("name_icon"),
                messages=msgs,
                name_entities=chat_state.get("name_entities"),
            )
        except ValueError as e:
            await event.answer(str(e), alert=True)
            text, ents, btns = await run_db(build_custom_buttons_payload)
            await event.edit(text, formatting_entities=ents, buttons=btns)
            return
        await event.answer("✅ Button created!", alert=True)
        text, payload_ents, btns = await run_db(build_custom_buttons_payload)
        # Echo the name with the admin's OWN premium emoji, same as
        # BUTTON NAME LOCKED — not the map's version of it. The
        # payload's own entities (every button's name + preview)
        # are shifted in after the header.
        done_plain, done_ents = render_premium_with_name(
            f"✅ **Button ban gaya!** `#{btn_id}` **{chat_state['name']}** (`{chat_state.get('style', 'blue')}`) • {len(msgs)} message{'s' if len(msgs) != 1 else ''}\n\n",
            chat_state["name"],
            chat_state.get("name_entities"),
        )
        shift = _utf16_len(done_plain)
        done_ents_all = list(done_ents) + _shift_entity_objects(payload_ents, shift)
        await event.edit(done_plain + text, formatting_entities=done_ents_all, buttons=btns)
        return

    if data == "adm_cb_cancel":
        state.admin_chat_state.pop(admin_id, None)
        await event.answer("Cancelled")
        text, ents, btns = await run_db(build_custom_buttons_payload)
        await event.edit(text, formatting_entities=ents, buttons=btns)
        return

    if data.startswith("adm_cb_del_"):
        try:
            target_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        btn = state.custom_buttons.get(target_id)
        if not btn:
            return await event.answer("❌ Ye button ab nahi hai.", alert=True)
        await event.answer()
        confirm_btns = [
            [
                ibtn("🗑 Yes, Delete", data=f"adm_cb_delok_{target_id}".encode(), style="danger", icon=PREMIUM_EMOJI["trash"]),
                ibtn("Cancel", data=b"adm_open_cb", icon=PREMIUM_EMOJI["cross"]),
            ]
        ]
        # The name + message preview render with the button's OWN
        # stored premium emojis, not their plain alt characters.
        # A video-only first message has no text — show its media tag.
        _first = get_button_messages(btn)[0]
        _del_preview = _first["text"][:120]
        if not _del_preview and _first.get("media") is not None:
            _del_preview = _media_tag(_first["media"])
        del_plain, del_ents = render_text_with_button_entities(
            f"{admin_header('🗑 DELETE BUTTON?', 'CONFIRM')}\n\n"
            f"**Button** — `{btn['name']}`\n"
            f"💬 _{_del_preview}_",
            btn,
            preview=_del_preview,
        )
        await event.edit(del_plain, formatting_entities=del_ents, buttons=confirm_btns)
        return

    if data.startswith("adm_cb_delok_"):
        try:
            target_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        gone = state.custom_buttons.get(target_id)
        name = gone.get("name", str(target_id)) if gone else str(target_id)
        gone_name_ents = gone.get("name_entities") if gone else None
        if delete_custom_button(target_id):
            await event.answer("🗑 Button deleted!", alert=True)
        else:
            await event.answer("❌ Ye button ab nahi hai.", alert=True)
        text, payload_ents, btns = await run_db(build_custom_buttons_payload)
        head_plain, head_ents = render_premium_with_name(
            f"🗑 **Button delete ho gaya:** `{name}`\n\n",
            name,
            gone_name_ents,
        )
        shift = _utf16_len(head_plain)
        head_ents_all = list(head_ents) + _shift_entity_objects(payload_ents, shift)
        await event.edit(head_plain + text, formatting_entities=head_ents_all, buttons=btns)
        return

    if data == "adm_toggle_maint_inline":
        state.maintenance_mode = not state.maintenance_mode
        schedule_db(set_setting, "maintenance_mode", "1" if state.maintenance_mode else "0")
        await event.answer(
            f"🔴 Maintenance: {'ON' if state.maintenance_mode else 'OFF'}", alert=True
        )
        try:
            await edit_premium(
                event, build_admin_home_text(), buttons=get_admin_inline_hub()
            )
        except Exception:
            pass
        return

    if data == "adm_refresh_stats":
        await event.answer("⚡ Refreshing live telemetry...")
        msg, btns = build_stats_payload()
        try:
            await edit_premium(event, msg, buttons=btns)
        except Exception:
            pass
        return

    if data == "adm_open_btn_analytics":
        await event.answer()
        text, btns = await run_db(build_button_analytics_payload)
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_btn_analytics_"):
        try:
            btn_id = int(data.replace("adm_btn_analytics_", ""))
        except ValueError:
            return await event.answer("❌ Bad button.", alert=True)
        await event.answer()
        text, btns = await run_db(build_button_click_detail_payload, btn_id)
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_theme_"):
        chosen = data.replace("adm_theme_", "")
        if chosen in ("royal_gold", "cyberpunk", "matrix", "quantum", "stealth"):
            state.anim_style = chosen
            state.animations_enabled = chosen != "stealth"
            schedule_db(set_setting, "anim_style", state.anim_style)
            schedule_db(set_setting, "animations_enabled", "1" if state.animations_enabled else "0")
            await event.answer(f"🎬 Theme set to {state.anim_style.upper()}!", alert=True)
            text, btns = build_theme_studio_payload()
            try:
                await edit_premium(event, text, buttons=btns)
            except Exception:
                pass
        return

    if data == "adm_mb_toggle_anim":
        state.animations_enabled = not state.animations_enabled
        schedule_db(set_setting, "animations_enabled", "1" if state.animations_enabled else "0")
        anim_stat = "🟢 ON" if state.animations_enabled else "🔴 OFF"
        await event.answer(f"🎬 Animations: {anim_stat}", alert=True)
        text, btns = build_menu_banner_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_dossier_"):
        try:
            target_uid = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        await event.answer("Opening VIP Dossier...")
        await render_user_dossier(event, target_uid, is_edit=False)
        return

    if data.startswith("adm_settier_"):
        # adm_settier_<uid> -> tier picker; adm_settier_<uid>_<tier>
        # -> set that tier and re-render the dossier.
        parts = data.split("_")
        try:
            target_uid = int(parts[2])
        except (ValueError, IndexError):
            return await event.answer("❌ Bad callback data.", alert=True)
        if len(parts) == 3:
            await event.answer()
            text, btns = build_set_tier_payload(target_uid)
            await edit_premium(event, text, buttons=btns)
            return
        tier = parts[3] if len(parts) > 3 else ""
        if tier not in VIP_TIERS:
            return await event.answer("❌ Bad tier.", alert=True)
        set_user_tier(target_uid, tier)
        await event.answer(
            f"🎖 Tier set: {VIP_TIER_LABELS[tier]}!", alert=True
        )
        await render_user_dossier(event, target_uid, is_edit=True)
        return

    if data.startswith("adm_togglevip_"):
        # Legacy toggle (old dossier keyboards in flight): diamond
        # on / off. Kept working; the dossier now shows Set Tier.
        try:
            target_uid = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        meta = state.user_meta.get(target_uid, {})
        new_tier = "none" if normalise_user_tier(meta) == "diamond" else "diamond"
        set_user_tier(target_uid, new_tier)
        await event.answer(
            f"💎 VIP {'Granted' if new_tier == 'diamond' else 'Revoked'}!", alert=True
        )
        await render_user_dossier(event, target_uid, is_edit=True)
        return

    # --- Support tickets: list / detail / close / reopen ---
    if data == "adm_open_tickets":
        await event.answer()
        text, btns = await run_db(build_tickets_payload)
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_tickets_page_"):
        # adm_tickets_page_<filter>_<n>, e.g. adm_tickets_page_open_2.
        # Old in-flight keyboards (adm_tickets_page_<n>) still parse:
        # they default to the open filter.
        parts = data.split("_")
        try:
            page = int(parts[-1])
        except ValueError:
            return await event.answer("❌ Bad page.", alert=True)
        status_filter = (
            parts[3] if len(parts) > 4 and parts[3] in ("open", "all") else "open"
        )
        await event.answer()
        text, btns = await run_db(build_tickets_payload, page=page, status_filter=status_filter)
        await edit_premium(event, text, buttons=btns)
        return

    if data in ("adm_tickets_filter_open", "adm_tickets_filter_all"):
        status_filter = "open" if data == "adm_tickets_filter_open" else "all"
        await event.answer()
        text, btns = await run_db(build_tickets_payload, page=0, status_filter=status_filter)
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_tickets_cleanup":
        # Manual flood cleanup (2026-11-08): 2,000+ tickets, most
        # just greetings. Runs the stale + greeting closes NOW
        # instead of waiting for the 09:00 digest.
        stale_n = await run_db(close_stale_tickets, days=3)
        greet_n = await run_db(close_greeting_tickets)
        await event.answer(
            f"🧹 {stale_n} purane + {greet_n} greeting tickets band kiye.",
            alert=True,
        )
        text, btns = await run_db(build_tickets_payload)
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_ticket_"):
        try:
            ticket_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad ticket.", alert=True)
        await event.answer()
        text, btns = await run_db(build_ticket_detail_payload, ticket_id)
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_close_ticket_"):
        try:
            ticket_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad ticket.", alert=True)
        ticket = await run_db(close_ticket, ticket_id)
        if not ticket:
            return await event.answer("❌ Ticket nahi mila.", alert=True)
        state.user_chat_state[ticket["user_id"]] = False
        try:
            await send_premium(
                ticket["user_id"],
                f"🎫 **Ticket #{ticket['id']} band ho gaya.**\n\n"
                "👉 *Naya message bhejoge to naya ticket khul jayega.*",
            )
        except Exception:
            pass
        await event.answer(f"🎫 Ticket #{ticket['id']} closed.")
        text, btns = await run_db(build_ticket_detail_payload, ticket_id)
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_reopen_ticket_"):
        try:
            ticket_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad ticket.", alert=True)
        ticket = await run_db(reopen_ticket, ticket_id)
        if not ticket:
            return await event.answer("❌ Ticket nahi mila.", alert=True)
        if ticket["id"] != ticket_id:
            return await event.answer(f"Ticket #{ticket['id']} is already open.", alert=True)
        state.user_chat_state[ticket["user_id"]] = True
        try:
            await send_premium(
                ticket["user_id"],
                f"🎫 **Ticket #{ticket['id']} phir se khul gaya.**\n\n"
                "👉 *Apna message yahin bhejo.*",
            )
        except Exception:
            pass
        await event.answer(f"🎫 Ticket #{ticket['id']} reopened.")
        text, btns = await run_db(build_ticket_detail_payload, ticket_id)
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_quickdm_"):
        try:
            target_uid = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        await event.answer()
        prompt = await respond_premium(event, 
            f"{admin_header('✉️ DIRECT VIP DISPATCH', f'TARGET UID: {target_uid}')}\n\n"
            f"✍️ **Send your Message, Photo, Video, or Voice Note below:**",
            buttons=CANCEL_BTN,
        )
        state.admin_chat_state[admin_id] = {
            "step": "waiting_for_msg",
            "target_id": target_uid,
            "prompt_id": prompt.id,
        }
        return

    if data.startswith("adm_quickban_"):
        try:
            target_uid = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        if target_uid in state.ADMIN_IDS:
            return await event.answer("❌ Cannot ban an Admin!", alert=True)
        state.banned_users.add(target_uid)
        with get_connection() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO banned (user_id) VALUES (?)", (target_uid,)
            )
        await event.answer(f"🚫 User {target_uid} Banned!", alert=True)
        await respond_premium(event, 
            f"🚫 **User `{target_uid}` has been permanently BANNED.**",
            buttons=[HOME_BACK_ROW],
        )
        return

    if data == "adm_wipemsg":
        key = (event.chat_id, event.message_id)
        if key in state.admin_msg_map:
            target_msgs = state.admin_msg_map[key]
            for adm_id_item, msg_id_item in target_msgs:
                try:
                    await core.client.delete_messages(adm_id_item, [msg_id_item])
                except Exception:
                    pass
                state.admin_msg_map.pop((adm_id_item, msg_id_item), None)
            await event.answer("✅ Wiped from all Admin panels!")
        else:
            try:
                await event.delete()
            except Exception:
                pass
            await event.answer("🗑 Message deleted!")
        return

    if data == "adm_bc_hub":
        await event.answer()
        text, btns = build_broadcast_hub_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data in ("adm_bc_normal", "adm_bc_pin", "adm_bc_sched"):
        # Mode tap -> audience picker first; the payload comes
        # after the audience is chosen (step "broadcast_audience").
        mode = {
            "adm_bc_normal": "normal",
            "adm_bc_pin": "pin",
            "adm_bc_sched": "sched",
        }[data]
        await event.answer()
        state.admin_chat_state[admin_id] = {"step": "broadcast_audience", "mode": mode}
        text, btns = build_broadcast_audience_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_bc_aud_"):
        # Audience picked: carry the mode + audience on. Scheduled
        # broadcasts go to the timer step next; the others go
        # straight to the payload prompt.
        audience = data.split("_")[-1]
        if audience not in BROADCAST_AUDIENCES:
            audience = "all"
        chat_state = state.admin_chat_state.get(admin_id, {})
        mode = chat_state.get("mode", "normal")
        if mode not in ("normal", "pin", "sched"):
            mode = "normal"
        count = len(broadcast_targets(audience))
        aud_label = BROADCAST_AUDIENCES[audience][0]
        await event.answer()
        if mode == "sched":
            state.admin_chat_state[admin_id] = {
                "step": "broadcast_sched_time",
                "audience": audience,
            }
            await edit_premium(event,
                f"{admin_header('⏱ SCHEDULED BROADCAST', 'STEP 1/2: COUNTDOWN TIMER')}\n\n"
                f"👥 **Audience:** `{aud_label} — {count} users`\n\n"
                "👉 **Enter the delay in minutes before firing (e.g., `10`, `30`, `60`):**",
                buttons=CANCEL_BTN,
            )
            return
        should_pin = mode == "pin"
        mode_str = "📌 Broadcast + Auto-Pin" if should_pin else "📨 Standard Broadcast"
        await edit_premium(event,
            f"{admin_header('📣 ' + mode_str.upper(), 'READY FOR PAYLOAD')}\n\n"
            f"👥 **Audience:** `{aud_label} — {count} users`\n\n"
            f"👉 **Send or forward the Message, Photo, Video, or Post to transmit to `{count}` users:**",
            buttons=CANCEL_BTN,
        )
        state.admin_chat_state[admin_id] = {
            "step": "broadcast_send",
            "pin": should_pin,
            "delay_min": 0,
            "audience": audience,
        }
        return

    if data.startswith("adm_seq_set_"):
        step_num = int(data.split("_")[-1])
        await event.answer()
        await edit_premium(event, 
            f"{admin_header(f'🎬 WELCOME STEP {step_num}', 'ONBOARDING CONFIGURATOR')}\n\n"
            f"👉 **Send the Text, Photo, Video, or Forwarded Post for Step {step_num}:**",
            buttons=CANCEL_BTN,
        )
        state.admin_chat_state[admin_id] = {"step": "set_seq_step", "seq_step": step_num}
        return

    if data.startswith("adm_seq_del_"):
        target = data.split("_")[-1]
        if target == "all":
            state.saved_messages.clear()
            with get_connection() as conn:
                conn.execute("DELETE FROM messages")
            await event.answer("🗑 All sequence steps cleared!", alert=True)
            await edit_premium(event, 
                "🗑 **All Welcome Sequence steps have been wiped!**",
                buttons=[HOME_BACK_ROW],
            )
        else:
            step_num = int(target)
            state.saved_messages.pop(step_num, None)
            with get_connection() as conn:
                conn.execute("DELETE FROM messages WHERE step=?", (step_num,))
            await event.answer(f"🗑 Step {step_num} deleted!", alert=True)
            await edit_premium(event, 
                f"🗑 **Welcome Sequence Step {step_num} removed!**",
                buttons=[HOME_BACK_ROW],
            )
        return

    if data == "adm_mb_text":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('✍️ EDIT MENU PROMPT', 'USER KEYBOARD CAPTION')}\n\n"
            f"📌 **Current text**\n{state.custom_menu_prompt() or 'Default member menu'}\n"
            f"{ui_divider()}\n"
            "👉 **Naya menu text bhejo. Default member menu ke liye `👇` bhejo.**",
            buttons=CANCEL_BTN,
        )
        state.admin_chat_state[admin_id] = {"step": "set_menu_text"}
        return

    if data == "adm_mb_setbanner":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('🖼️ UPLOAD VIP BANNER', 'MENU MEDIA HEADER')}\n\n"
            "👉 **Send any Photo, Video, or GIF to display above the user keyboard menu:**",
            buttons=CANCEL_BTN,
        )
        state.admin_chat_state[admin_id] = {"step": "set_banner_media"}
        return

    if data == "adm_mb_delbanner":
        state.banner_config = {"msg_id": 0, "chat_id": 0}
        schedule_db(set_setting, "banner_config", json.dumps(state.banner_config))
        await event.answer("🗑 Banner Removed!", alert=True)
        text, btns = build_menu_banner_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_mb_support":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('🎧 CONCIERGE HANDLE', 'SUPPORT CONTACT CONFIG')}\n\n"
            f"📌 **Current Handle:** `{state.support_username}`\n\n"
            "👉 **Send the new `@username` for user support inquiries:**",
            buttons=CANCEL_BTN,
        )
        state.admin_chat_state[admin_id] = {"step": "set_support_id"}
        return

    if data == "adm_mb_preview":
        await event.answer("👁 Generating live user menu preview...")
        await send_user_menu(admin_id)
        await respond_premium(event, 
            "💡 *Tip: Type `panel` or `/start` anytime to restore your Executive Admin Keyboard.*",
            buttons=[HOME_BACK_ROW],
        )
        return

    if data == "adm_fj_set":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('🔗 CONFIGURE FORCE JOIN', 'CHANNEL GATEWAY SETUP')}\n\n"
            "👉 **Send your channel `@username` or `https://t.me/...` link:**\n"
            "💡 *For multiple channels, separate with commas (e.g. `@vip_ch1, @vip_ch2`)*\n\n"
            "⚠️ *Ensure the bot is promoted to Admin in each channel first!*",
            buttons=CANCEL_BTN,
        )
        state.admin_chat_state[admin_id] = {"step": "set_force_ch"}
        return

    if data == "adm_fj_clear":
        state.force_channels = []
        schedule_db(set_setting, "force_channel", "")
        await event.answer("🔓 Force Join Disabled!", alert=True)
        text, btns = build_force_join_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_ar_add":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('💬 NEW AUTO-REPLY RULE', 'STEP 1/2: TRIGGER KEYWORD')}\n\n"
            "👉 **Send the trigger keyword (e.g., `price`, `help`, `vip`):**",
            buttons=CANCEL_BTN,
        )
        state.admin_chat_state[admin_id] = {"step": "ar_step_keyword"}
        return

    if data == "adm_ar_list":
        await event.answer()
        if not state.auto_replies:
            return await edit_premium(event, 
                "📭 **No Auto-Reply rules configured yet.**",
                buttons=[HOME_BACK_ROW],
            )
        msg = f"{admin_header('💬 ACTIVE AUTO-REPLIES', f'{len(state.auto_replies)} RULES LOADED')}\n\n"
        for kw, resp in state.auto_replies.items():
            short_resp = resp[:35] + "..." if len(resp) > 35 else resp
            msg += f"🔹 `{kw}` ➔ {short_resp}\n"
        await edit_premium(event, msg, buttons=[HOME_BACK_ROW])
        return

    if data == "adm_ar_del":
        await event.answer()
        if not state.auto_replies:
            return await edit_premium(event, 
                "📭 **No Auto-Reply rules to delete.**", buttons=[HOME_BACK_ROW]
            )
        kw_btns = []
        for kw in list(state.auto_replies.keys())[:15]:
            kw_btns.append(
                [ibtn(f"Delete '{kw}'", data=f"adm_ardelkw_{kw}".encode(), style="danger", icon=PREMIUM_EMOJI["trash"])]
            )
        kw_btns.append(HOME_BACK_ROW)
        await edit_premium(event, 
            f"{admin_header('🗑 DELETE AUTO-REPLY', 'TAP RULE TO REMOVE')}\n\n"
            "👇 *Tap any keyword below to delete it immediately:*",
            buttons=kw_btns,
        )
        return

    if data.startswith("adm_ardelkw_"):
        kw = data.replace("adm_ardelkw_", "", 1)
        state.auto_replies.pop(kw, None)
        with get_connection() as conn:
            conn.execute("DELETE FROM auto_replies WHERE keyword=?", (kw,))
        await event.answer(f"🗑 Deleted: {kw}", alert=True)
        text, btns = build_auto_replies_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_sec_addadmin":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('👑 PROMOTE NEW ADMIN', 'GRANT EXECUTIVE ACCESS')}\n\n"
            "👉 **Send the Numeric Telegram UID of the new Admin:**",
            buttons=CANCEL_BTN,
        )
        state.admin_chat_state[admin_id] = {"step": "sec_add_admin"}
        return

    if data == "adm_sec_deladmin":
        await event.answer()
        sub_admins = [a for a in state.ADMIN_IDS if a not in config.ROOT_ADMINS]
        if not sub_admins:
            return await edit_premium(event, 
                "⚠️ **No Sub-Admins found (Root Admins cannot be removed).**",
                buttons=[HOME_BACK_ROW],
            )
        adm_btns = [
            [ibtn(f"Revoke Admin {aid}", data=f"adm_secdelid_{aid}".encode(), style="danger", icon=PREMIUM_EMOJI["cross"])]
            for aid in sub_admins
        ]
        adm_btns.append(HOME_BACK_ROW)
        await edit_premium(event, 
            f"{admin_header('👑 REVOKE ADMIN', 'SELECT SUB-ADMIN')}\n\n"
            "👇 *Tap an Admin ID below to revoke their privileges:*",
            buttons=adm_btns,
        )
        return

    if data.startswith("adm_secdelid_"):
        try:
            target_aid = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        if target_aid in config.ROOT_ADMINS:
            return await event.answer("❌ Cannot remove Root Admin!", alert=True)
        if target_aid in state.ADMIN_IDS:
            state.ADMIN_IDS.remove(target_aid)
        with get_connection() as conn:
            conn.execute("DELETE FROM admins WHERE user_id=?", (target_aid,))
        await event.answer("🗑 Admin Removed!", alert=True)
        await edit_premium(event, 
            f"🗑 **Admin `{target_aid}` privileges revoked!**",
            buttons=[HOME_BACK_ROW],
        )
        return

    if data == "adm_sec_listadmins":
        await event.answer()
        msg = f"{admin_header('👑 EXECUTIVE ROSTER', 'AUTHORIZED ADMINISTRATORS')}\n\n"
        for aid in state.ADMIN_IDS:
            role = "👑 **Root Admin**" if aid in config.ROOT_ADMINS else "🔹 **Sub Admin**"
            msg += f"• {role} — `{aid}`\n"
        await edit_premium(event, msg, buttons=[HOME_BACK_ROW])
        return

    if data == "adm_sec_ban":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('🚫 BLACKLIST USER', 'SECURITY RESTRICTION')}\n\n"
            "👉 **Send the Numeric UID of the user to Ban:**",
            buttons=CANCEL_BTN,
        )
        state.admin_chat_state[admin_id] = {"step": "sec_ban_user"}
        return

    if data == "adm_sec_unban":
        await event.answer()
        if not state.banned_users:
            return await edit_premium(event, 
                "✅ **Blacklist is currently empty.**", buttons=[HOME_BACK_ROW]
            )
        ub_btns = [
            [ibtn(f"Unban {uid}", data=f"adm_secunbanid_{uid}".encode(), style="success", icon=PREMIUM_EMOJI["check"])]
            for uid in list(state.banned_users)[:15]
        ]
        ub_btns.append(HOME_BACK_ROW)
        await edit_premium(event, 
            f"{admin_header('✅ UNBAN USER', 'RESTORE ACCESS')}\n\n"
            "👇 *Tap a User ID below to unban immediately (or type UID):*",
            buttons=ub_btns,
        )
        state.admin_chat_state[admin_id] = {"step": "sec_unban_user"}
        return

    if data.startswith("adm_secunbanid_"):
        try:
            target_uid = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        state.banned_users.discard(target_uid)
        with get_connection() as conn:
            conn.execute("DELETE FROM banned WHERE user_id=?", (target_uid,))
        state.admin_chat_state.pop(admin_id, None)
        await event.answer(f"✅ Unbanned {target_uid}!", alert=True)
        await edit_premium(event, 
            f"✅ **User `{target_uid}` has been restored!**",
            buttons=[HOME_BACK_ROW],
        )
        return

    if data == "adm_res_auto":
        await event.answer()
        try:
            with open("auto_backup.json", encoding="utf-8") as snapshot:
                await preview_restore(event, json.load(snapshot), edit=True)
        except (OSError, ValueError) as exc:
            await edit_premium(event, f"Could not read backup: {exc}", buttons=[HOME_BACK_ROW])
        return

    if data.startswith("adm_res_confirm_"):
        draft = state.admin_chat_state.get(admin_id, {})
        if draft.get("step") != "restore_confirm" or data != draft.get("confirm"):
            return await event.answer("Restore preview expired.", alert=True)
        state.admin_chat_state.pop(admin_id, None)
        await event.answer()
        try:
            extra_admins = await run_db(restore_from_dict, draft["backup"])
        except Exception as exc:
            await edit_premium(event, f"Restore failed: {exc}", buttons=[HOME_BACK_ROW])
        else:
            await edit_premium(
                event, f"Restored {len(state.tracked_users):,} users and {extra_admins:,} additional admins.",
                buttons=[HOME_BACK_ROW],
            )
        return

    if data == "adm_res_upload":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('📥 UPLOAD SNAPSHOT', 'JSON DATABASE RESTORE')}\n\n"
            "👉 **Upload and send your `.json` backup file below:**",
            buttons=CANCEL_BTN,
        )
        state.admin_chat_state[admin_id] = {"step": "restore_upload_json"}
        return



# =====================================================================
# 🚀 BROADCAST ENGINE 4.0 (LUXURY TELEMETRY + EVERY 3 USERS + SCHEDULER)
# =====================================================================
# Broadcast send tuning (2026-11-28): the old loop sent 1-by-1
# with a 0.25s sleep after every send and a live status edit every
# 3 users — ~4 msg/s, so 9,426 users took ~40 min, and every edit
# was another API round trip in the hot loop. Now: up to 5 parallel
# sends, no per-send sleep (the semaphore + network RTT pace it),
# and live edits at most once a second. FloodWait backoff is the
# rate-limit guard — never removed.
_BC_CONCURRENCY = 5
_BC_CHUNK = 25
_BC_PROGRESS_MIN_INTERVAL = 1.0
_BC_FLOOD_MAX_RETRIES = 2


async def _bc_send_one(uid, *, should_pin, reply_msg_obj, manual_text, event, sem):
    """Send one broadcast message. Returns 'sent' | 'blocked' |
    'failed' | 'flood' | 'cancelled'. Never raises: one bad peer
    must never kill a broadcast or spam a traceback into the logs.
    A peer Telegram will not deliver to (blocked the bot / invalid)
    is marked blocked, so future broadcasts skip it instead of
    retrying it forever."""
    if state.broadcast_cancel_flag:
        return "cancelled"
    async with sem:
        if state.broadcast_cancel_flag:
            return "cancelled"
        for attempt in range(_BC_FLOOD_MAX_RETRIES + 1):
            if state.broadcast_cancel_flag:
                return "cancelled"
            try:
                peer = await core.client.get_input_entity(uid)
                if reply_msg_obj:
                    sent = await core.client.forward_messages(
                        peer, reply_msg_obj.id, reply_msg_obj.chat_id
                    )
                elif manual_text is not None:
                    sent = await send_premium(peer, manual_text)
                elif event.fwd_from:
                    sent = await core.client.forward_messages(peer, event.id, event.chat_id)
                else:
                    sent = await send_premium(
                        peer, event.text or "", file=event.media
                    )

                if should_pin and sent:
                    try:
                        msg_to_pin = sent[0].id if isinstance(sent, list) else sent.id
                        await core.client.pin_message(peer, msg_to_pin, notify=True)
                    except Exception:
                        pass

                return "sent"
            except FloodWaitError as e:
                wait = max(int(getattr(e, "seconds", 0) or 0), 1)
                if attempt < _BC_FLOOD_MAX_RETRIES:
                    config.logger.warning(
                        f"Broadcast: FloodWait {wait}s for {uid} — backing off, "
                        f"retry {attempt + 1}/{_BC_FLOOD_MAX_RETRIES}"
                    )
                    await asyncio.sleep(wait)
                    continue
                config.logger.warning(
                    f"Broadcast: FloodWait for {uid} still failing after {wait}s — skipping"
                )
                return "flood"
            except (UserIsBlockedError, PeerIdInvalidError):
                mark_user_blocked(uid)
                config.logger.info(
                    f"Broadcast: peer {uid} unreachable — marked blocked"
                )
                return "blocked"
            except Exception as e:
                config.logger.warning(
                    f"Broadcast: send to {uid} failed "
                    f"({type(e).__name__}: {e})"
                )
                return "failed"
    return "cancelled"


async def execute_broadcast(
    event, should_pin, manual_text=None, reply_msg_obj=None, delay_minutes=0,
    audience="all", *, admin_id=None, run_id=None,
):
    global _active_broadcast
    if _active_broadcast is not None:
        return await reply_premium(event, "A broadcast is already running. Try again after it finishes.")
    run_id = run_id or secrets.token_hex(8)
    _active_broadcast = (admin_id or getattr(event, "sender_id", None), run_id)
    try:
        return await _execute_broadcast(
            event, should_pin, manual_text, reply_msg_obj, delay_minutes, audience, run_id
        )
    finally:
        _active_broadcast = None


async def _execute_broadcast(
    event,
    should_pin: bool,
    manual_text: str = None,
    reply_msg_obj=None,
    delay_minutes: int = 0,
    audience: str = "all",
    run_id: str = "",
):
    if not state.tracked_users:
        return await reply_premium(event, "❌ No tracked users in database.")

    # Audience filter (default "all"): only the matched, reachable
    # users are ever sent to. An empty audience is reported, not
    # launched with zero targets.
    targets = broadcast_targets(audience)
    aud_label = BROADCAST_AUDIENCES.get(audience, BROADCAST_AUDIENCES["all"])[0]
    if not targets:
        return await reply_premium(
            event,
            f"❌ Is audience ({aud_label}) me koi reachable user nahi hai.",
        )

    state.broadcast_cancel_flag = False
    if delay_minutes > 0:
        sched_msg = await reply_premium(event, 
            f"{admin_header('⏱ BROADCAST QUEUED', 'TIMER COUNTDOWN ACTIVE')}\n\n"
            + admin_section(
                "⏳ SCHEDULE",
                [
                    f"Scheduled Launch — `In {delay_minutes} minutes`",
                    f"Audience — `{aud_label}`",
                    f"Target Audience — `{len(targets)}` peers",
                ],
            )
            + "\n\n💡 *Transmission will initiate automatically when countdown completes.*"
        )
        await asyncio.sleep(delay_minutes * 60)
        try:
            await sched_msg.delete()
        except Exception:
            pass

    total_targets = len(targets)
    stop_btn = [[ibtn("Abort Transmission", data=f"adm_bc_stop_{run_id}".encode(), style="danger", icon=PREMIUM_EMOJI["stop"])]]

    launch_frames = [
        (
            "**📡 BROADCAST ENGINE**\n"
            "⚡ `Locking peer database & warming threads...`\n"
            "`▰▰▰▰▱▱▱▱▱▱ 40%`",
            0.26,
        ),
        (
            "**📡 BROADCAST ENGINE**\n"
            f"🚀 `Igniting transmission to {total_targets} peers...`\n"
            "`▰▰▰▰▰▰▰▰▰▰ 100%`",
            0.26,
        ),
    ]
    status_msg = await play_animation(event, launch_frames)
    try:
        await edit_premium(status_msg, f"Broadcast started for {total_targets:,} users.", buttons=stop_btn)
    except Exception:
        pass

    # Counters: sent / failed / blocked / flood-limited / skipped.
    success = fail = skip = blocked_n = flood_n = 0
    processed = 0
    bc_start_time = time.time()
    spin_idx = 0
    last_progress_edit = 0.0
    sem = asyncio.Semaphore(_BC_CONCURRENCY)

    async def _update_progress():
        # Live telemetry, but at most once a second: the old code
        # edited the status message every 3 users, and every edit is
        # an awaited API round trip in the hot loop — that alone
        # capped the broadcast at a few msg/s.
        nonlocal spin_idx, last_progress_edit
        now = time.time()
        if now - last_progress_edit < _BC_PROGRESS_MIN_INTERVAL:
            return
        last_progress_edit = now
        pct = int((processed / total_targets) * 100) if total_targets else 100
        bar = make_bar(pct, style="gold")
        spinner = SPINNER_FRAMES[spin_idx % len(SPINNER_FRAMES)]
        spin_idx += 1

        elapsed = max(time.time() - bc_start_time, 0.1)
        speed = processed / elapsed
        remaining_users = total_targets - processed
        eta_str = format_eta(remaining_users / speed) if speed > 0 else "..."

        try:
            await edit_premium(status_msg,
                f"**{spinner} LIVE TRANSMISSION**\n"
                f"`{bar} {pct}%`\n"
                f"{ADMIN_RULE}\n\n"
                + admin_section(
                    "📊 TELEMETRY STREAM",
                    [
                        f"Processed — `{processed} / {total_targets}`",
                        f"Delivered — `{success}`",
                        f"Failed — `{fail}`",
                        f"Blocked — `{blocked_n}`",
                        f"Flood-limited — `{flood_n}`",
                        f"Skipped — `{skip}`",
                        f"Velocity — `{speed:.1f} peers/s` · ETA — `{eta_str}`",
                    ],
                ),
                buttons=stop_btn,
            )
        except Exception:
            pass

    # Sends go out in chunks of _BC_CHUNK with at most
    # _BC_CONCURRENCY in flight. The Abort button stays responsive:
    # the flag is checked before every chunk and inside every send,
    # so a stop lands within one chunk (seconds), never at the end.
    for start in range(0, total_targets, _BC_CHUNK):
        if state.broadcast_cancel_flag:
            break
        chunk = targets[start:start + _BC_CHUNK]
        # broadcast_targets() already filters blocked users, but a
        # user can be marked blocked mid-run (e.g. by a tap handler)
        # — skip them here instead of sending.
        pending = []
        for uid in chunk:
            if uid in state.blocked_users:
                skip += 1
                processed += 1
            else:
                pending.append(uid)
        if not pending:
            await _update_progress()
            continue
        results = await asyncio.gather(
            *(
                _bc_send_one(
                    uid,
                    should_pin=should_pin,
                    reply_msg_obj=reply_msg_obj,
                    manual_text=manual_text,
                    event=event,
                    sem=sem,
                )
                for uid in pending
            )
        )
        for result in results:
            if result == "cancelled":
                # Not counted: the run stops after this chunk.
                continue
            processed += 1
            if result == "sent":
                success += 1
            elif result == "blocked":
                blocked_n += 1
            elif result == "flood":
                flood_n += 1
            else:  # "failed"
                fail += 1
        if state.broadcast_cancel_flag:
            break
        await _update_progress()

    total_time = format_eta(time.time() - bc_start_time)
    header_title = (
        "🛑 TRANSMISSION ABORTED"
        if state.broadcast_cancel_flag
        else "✅ TRANSMISSION COMPLETE"
    )
    await edit_premium(status_msg,
        f"{admin_header(header_title, 'BROADCAST SUMMARY REPORT')}\n\n"
        + admin_section(
            "📈 FINAL METRICS",
            [
                f"Audience — `{aud_label}`",
                f"Matched — `{total_targets}`",
                f"Processed — `{processed} / {total_targets}`",
                f"Delivered — `{success}`",
                f"Failed — `{fail}`",
                f"Blocked — `{blocked_n}`",
                f"Flood-limited — `{flood_n}`",
                f"Skipped — `{skip}`",
                f"Elapsed Time — `{total_time}`",
                f"Auto-Pinned — `{'Yes' if should_pin else 'No'}`",
            ],
        ),
        buttons=[HOME_BACK_ROW],
    )



# =====================================================================
# 🧠 MASTER INTERACTIVE STATE PROCESSOR (HANDLES ALL ADMIN INPUTS)
# =====================================================================
@core.client.on(
    events.NewMessage(
        func=lambda e: e.is_private
        and e.sender_id in state.ADMIN_IDS
        and e.sender_id in state.admin_chat_state
    )
)
async def handle_admin_chat_state(event):
    admin_id = event.sender_id
    raw_txt = (event.raw_text or "").strip()

    if raw_txt.lower() in ADMIN_KB_LABELS or raw_txt.startswith("/"):
        return

    chat_state = state.admin_chat_state.get(admin_id)
    if chat_state is None:
        return
    step = chat_state.get("step")

    if step in {"sec_add_admin", "restore_upload_json"} and admin_id not in config.ROOT_ADMINS:
        state.admin_chat_state.pop(admin_id, None)
        return await reply_premium(event, "Root admin access required.")

    # 0. Inspect User ID
    if step == "inspect_user_id":
        if not raw_txt.lstrip("-").isdigit():
            return await reply_premium(event, 
                "❌ **Invalid UID!** Please send a numeric Telegram ID:",
                buttons=CANCEL_BTN,
            )
        target_uid = int(raw_txt)
        state.admin_chat_state.pop(admin_id, None)
        scan_msg = await play_animation(
            event,
            [("🔍 `[DOSSIER] Querying peer profile & database records...`", 0.28)],
        )
        await render_user_dossier(scan_msg, target_uid, is_edit=True)

    # 1. Direct Message: Waiting for UID
    elif step == "waiting_for_id":
        if raw_txt.lstrip("-").isdigit():
            target_id = int(raw_txt)
            chat_state["target_id"] = target_id
            chat_state["step"] = "waiting_for_msg"
            await respond_premium(event, 
                f"{admin_header('🎯 TARGET LOCKED', f'UID: {target_id}')}\n\n"
                f"✍️ **Now send the Message, Photo, or Video to deliver:**",
                buttons=CANCEL_BTN,
            )
        else:
            await reply_premium(event, 
                "❌ **Invalid UID!** Please send a numeric ID:", buttons=CANCEL_BTN
            )

    # 2. Direct Message: Waiting for Message Content
    elif step == "waiting_for_msg":
        target_id = chat_state["target_id"]
        state.admin_chat_state.pop(admin_id, None)
        try:
            access_hash = state.tracked_users.get(target_id, 0)
            peer = InputPeerUser(target_id, access_hash) if access_hash else target_id
            if event.text:
                await send_premium(peer, event.text, file=event.media)
            elif event.media:
                await send_premium(peer, file=event.media)
            state.user_chat_state[target_id] = True
            await respond_premium(event, 
                f"✅ **VIP Dispatch successfully delivered to `{target_id}`!**",
                buttons=[HOME_BACK_ROW],
            )
        except UserIsBlockedError:
            state.blocked_users.add(target_id)
            schedule_db(save_user, target_id, state.tracked_users.get(target_id, 0), blocked=True)
            await respond_premium(event, 
                "❌ **Delivery Failed:** User has blocked the bot.",
                buttons=[HOME_BACK_ROW],
            )
        except Exception as e:
            await respond_premium(event, 
                f"❌ **Delivery Failed:** `{e}`", buttons=[HOME_BACK_ROW]
            )

    # 3A. Scheduled Broadcast Step 1 (Minutes)
    elif step == "broadcast_sched_time":
        if not raw_txt.isdecimal() or len(raw_txt) > 5 or not 1 <= int(raw_txt) <= 10080:
            return await reply_premium(event, 
                "❌ **Invalid Time!** Enter 1 to 10,080 minutes:",
                buttons=CANCEL_BTN,
            )
        mins = int(raw_txt)
        chat_state["delay_min"] = mins
        chat_state["pin"] = False
        chat_state["step"] = "broadcast_send"
        await reply_premium(event, 
            f"{admin_header('⏱ TIMER LOCKED', f'{mins} MINUTES DELAY')}\n\n"
            f"👉 **Now send the Message, Photo, or Video to broadcast in `{mins}m`:**",
            buttons=CANCEL_BTN,
        )

    # 3B. Broadcast Execution
    elif step == "broadcast_send":
        should_pin = chat_state.get("pin", False)
        delay_min = chat_state.get("delay_min", 0)
        audience = chat_state.get("audience", "all")
        await preview_broadcast(event, should_pin, delay_minutes=delay_min, audience=audience)

    # 4. Set Welcome Sequence Step
    elif step == "set_seq_step":
        seq_step = chat_state["seq_step"]
        state.admin_chat_state.pop(admin_id, None)
        if event.media or event.fwd_from:
            data = {"type": "forward", "msg_id": event.id, "from_chat": event.chat_id}
        else:
            data = {"type": "text", "text": raw_txt}
        state.saved_messages[seq_step] = data
        save_message_step(seq_step, data)
        await reply_premium(event, 
            f"✅ **Welcome Pipeline Step {seq_step} Saved!**",
            buttons=[HOME_BACK_ROW],
        )

    # 5. Edit User Menu Text
    elif step == "set_menu_text":
        if not raw_txt:
            return await reply_premium(event, 
                "❌ Prompt text cannot be empty! Try again:", buttons=CANCEL_BTN
            )
        state.admin_chat_state.pop(admin_id, None)
        state.user_menu_text = raw_txt
        schedule_db(set_setting, "user_menu_text", state.user_menu_text)
        await reply_premium(event, 
            "✅ **Menu text saved.** Menu & Banner mein **Preview Menu** se dekho.",
            buttons=[HOME_BACK_ROW],
        )

    # 6. Set Menu Banner Media
    elif step == "set_banner_media":
        if not event.media:
            return await reply_premium(event, 
                "❌ **Error:** Please send a Photo, Video, or GIF!",
                buttons=CANCEL_BTN,
            )
        state.admin_chat_state.pop(admin_id, None)
        state.banner_config = {"msg_id": event.id, "chat_id": event.chat_id}
        schedule_db(set_setting, "banner_config", json.dumps(state.banner_config))
        await reply_premium(event, 
            "🖼️ **VIP Menu Banner Media Updated Successfully!**",
            buttons=[HOME_BACK_ROW],
        )

    # 7. Set Support Username
    elif step == "set_support_id":
        if not raw_txt:
            return await reply_premium(event, 
                "❌ Send a valid `@username`:", buttons=CANCEL_BTN
            )
        state.admin_chat_state.pop(admin_id, None)
        state.support_username = raw_txt if raw_txt.startswith("@") else f"@{raw_txt}"
        schedule_db(set_setting, "support_username", state.support_username)
        await reply_premium(event, 
            f"✅ **Concierge Handle Updated:** `{state.support_username}`",
            buttons=[HOME_BACK_ROW],
        )

    # 8. Set Force Join Channel(s)
    elif step == "set_force_ch":
        if not raw_txt:
            return await reply_premium(event, 
                "❌ Send channel `@username`:", buttons=CANCEL_BTN
            )
        state.admin_chat_state.pop(admin_id, None)
        parsed_channels = []
        for part in raw_txt.split(","):
            ch = part.strip()
            if "t.me/" in ch:
                ch = ch.split("t.me/")[-1].split("/")[0]
            ch = ch.lstrip("@").strip()
            if ch and ch not in parsed_channels:
                parsed_channels.append(ch)
        state.force_channels = parsed_channels
        schedule_db(set_setting, "force_channel", json.dumps(state.force_channels))
        ch_display = ", ".join(f"@{c}" for c in state.force_channels)
        await reply_premium(event, 
            f"🔒 **Force Subscribe Gate Enabled for:** `{ch_display}`",
            buttons=[HOME_BACK_ROW],
        )

    # 9. Auto-Reply Step 1 (Keyword)
    elif step == "ar_step_keyword":
        if not raw_txt:
            return await reply_premium(event, 
                "❌ Send a trigger keyword:", buttons=CANCEL_BTN
            )
        kw = raw_txt.lower()
        chat_state["keyword"] = kw
        chat_state["step"] = "ar_step_response"
        await reply_premium(event, 
            f"{admin_header('🔑 KEYWORD LOCKED', f'TRIGGER: {kw}')}\n\n"
            f"👉 **Step 2/2: Now send the automated response text for `{kw}`:**",
            buttons=CANCEL_BTN,
        )

    # 10. Auto-Reply Step 2 (Response)
    elif step == "ar_step_response":
        if not raw_txt:
            return await reply_premium(event, 
                "❌ Response text cannot be empty!", buttons=CANCEL_BTN
            )
        kw = chat_state["keyword"]
        state.admin_chat_state.pop(admin_id, None)
        state.auto_replies[kw] = raw_txt
        with get_connection() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO auto_replies (keyword, response) VALUES (?, ?)",
                (kw, raw_txt),
            )
        await reply_premium(event, 
            f"✅ **Auto-Reply Rule Saved!**\n🔑 `{kw}` ➔ {raw_txt}",
            buttons=[HOME_BACK_ROW],
        )

    # 11. Security: Add Admin
    elif step == "sec_add_admin":
        if not raw_txt.isdigit():
            return await reply_premium(event, 
                "❌ Send a numeric Telegram UID:", buttons=CANCEL_BTN
            )
        new_aid = int(raw_txt)
        state.admin_chat_state.pop(admin_id, None)
        if new_aid not in state.ADMIN_IDS:
            state.ADMIN_IDS.append(new_aid)
            with get_connection() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (new_aid,)
                )
        await reply_premium(event, 
            f"👑 **New Admin Promoted:** `{new_aid}`", buttons=[HOME_BACK_ROW]
        )

    # 12. Security: Ban User
    elif step == "sec_ban_user":
        if not raw_txt.isdigit():
            return await reply_premium(event, 
                "❌ Send a numeric Telegram UID:", buttons=CANCEL_BTN
            )
        b_uid = int(raw_txt)
        state.admin_chat_state.pop(admin_id, None)
        if b_uid in state.ADMIN_IDS:
            return await reply_premium(event, "❌ Cannot ban an Admin!")
        state.banned_users.add(b_uid)
        with get_connection() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO banned (user_id) VALUES (?)", (b_uid,)
            )
        await reply_premium(event, 
            f"🚫 **User `{b_uid}` has been BANNED!**", buttons=[HOME_BACK_ROW]
        )

    # 13. Security: Unban User
    elif step == "sec_unban_user":
        if not raw_txt.isdigit():
            return await reply_premium(event, 
                "❌ Send a numeric Telegram UID:", buttons=CANCEL_BTN
            )
        ub_uid = int(raw_txt)
        state.admin_chat_state.pop(admin_id, None)
        state.banned_users.discard(ub_uid)
        with get_connection() as conn:
            conn.execute("DELETE FROM banned WHERE user_id=?", (ub_uid,))
        await reply_premium(event, 
            f"✅ **User `{ub_uid}` has been UNBANNED!**", buttons=[HOME_BACK_ROW]
        )

    # CB-1. Custom Button: Name (1–30 chars, unique)
    elif step == "cb_step_name":
        if not raw_txt or len(raw_txt) > 30:
            return await reply_premium(event, 
                "❌ Button name 1–30 characters ka hona chahiye. Dobara bhejo:",
                buttons=CANCEL_BTN,
            )
        if any(b["name"].lower() == raw_txt.lower() for b in state.custom_buttons.values()):
            return await reply_premium(event, 
                f"❌ Button `{raw_txt}` pehle se hai — koi aur naam do:",
                buttons=CANCEL_BTN,
            )
        chat_state["name"] = raw_txt
        # The button's icon is the admin's OWN premium emoji from the
        # name (first custom-emoji entity); None = default label icon.
        # Keep the full entity list too: BUTTON NAME LOCKED echoes the
        # name, and render_premium alone would render a 🌟 (or any
        # emoji not in the map) as plain Unicode, and a mapped 👑 as
        # our pack instead of the admin's own pack.
        chat_state["name_entities"] = extract_entities_for_text(event, raw_txt)
        chat_state["name_icon"] = button_icon_from_entities(chat_state["name_entities"])
        chat_state["step"] = "cb_step_text"
        locked_plain, locked_ents = render_premium_with_name(
            f"{admin_header('🔘 BUTTON NAME LOCKED', f'NAME: {raw_txt}')}\n\n"
            "👉 **Step 2/4: Ab wo MESSAGE bhejo jo user ko button tap karne par dikhega — text, photo, video, file, audio, voice note, sticker ya GIF (caption ke saath bhi chalega):**",
            raw_txt,
            chat_state["name_entities"],
        )
        await event.reply(locked_plain, formatting_entities=locked_ents, buttons=CANCEL_BTN)

    # CB-2. Custom Button: Message text (shown when tapped)
    elif step == "cb_step_text":
        # A media-only message has NO raw_text — it is still a valid
        # button message (2026-11-07 video bug: the old code rejected
        # it here and the flow stalled). Text, any media, or media + caption.
        media = extract_media_reference(event)
        if len(raw_txt) > 4000:
            return await reply_premium(event,
                "❌ Message text 4000 characters se zyada nahi ho sakta. Dobara bhejo:",
                buttons=CANCEL_BTN,
            )
        if not raw_txt and media is None:
            return await reply_premium(event,
                "❌ Message khaali nahi ho sakta — text bhejo ya koi media (photo/video/file/audio/voice/sticker/GIF). Dobara bhejo:",
                buttons=CANCEL_BTN,
            )
        # Capture the admin's ORIGINAL premium emojis (entities) NOW —
        # storing only the text would lose their document IDs forever.
        if raw_txt:
            chat_state["text"], chat_state["text_entities"] = prepare_button_text(
                raw_txt, extract_entities_for_text(event, raw_txt)
            )
        else:
            chat_state["text"], chat_state["text_entities"] = "", []
        chat_state["messages"] = [
            {
                "text": chat_state["text"],
                "entities": chat_state["text_entities"],
                "media": media,
            }
        ]
        chat_state["step"] = "cb_step_more"
        more_text, more_btns = _cb_more_prompt(chat_state)
        await reply_premium(event, more_text, buttons=more_btns)

    # CB-2b. Custom Button: an extra message for the same button.
    elif step == "cb_step_text_more":
        media = extract_media_reference(event)
        if len(raw_txt) > 4000:
            return await reply_premium(event,
                "❌ Message text 4000 characters se zyada nahi ho sakta. Dobara bhejo:",
                buttons=CANCEL_BTN,
            )
        if not raw_txt and media is None:
            return await reply_premium(event,
                "❌ Message khaali nahi ho sakta — text bhejo ya koi media (photo/video/file/audio/voice/sticker/GIF). Dobara bhejo:",
                buttons=CANCEL_BTN,
            )
        if raw_txt:
            ptext, pents = prepare_button_text(
                raw_txt, extract_entities_for_text(event, raw_txt)
            )
        else:
            ptext, pents = "", []
        chat_state.setdefault("messages", []).append(
            {"text": ptext, "entities": pents, "media": media}
        )
        chat_state["step"] = "cb_step_more"
        more_text, more_btns = _cb_more_prompt(chat_state)
        await reply_premium(event, more_text, buttons=more_btns)

    # CB-3. Custom Button: Colour typed as text (tap is the main way)
    elif step == "cb_step_style":
        colour = validate_button_colour(raw_txt)
        if colour is None:
            return await reply_premium(event,
                "❌ Colour sirf ye ho sakta hai: blue, green, red, grey — ya neeche wale coloured button par tap karo:",
                buttons=CANCEL_BTN,
            )
        chat_state["style"] = colour
        chat_state["step"] = "cb_confirm"
        preview_btns = [
            [
                ibtn("✅ Confirm & Create", data=b"adm_cb_confirm", style="success", icon=PREMIUM_EMOJI["check"]),
                ibtn("❌ Cancel", data=b"adm_cb_cancel", style="danger", icon=PREMIUM_EMOJI["cross"]),
            ]
        ]
        preview_text, preview_ents = preview_custom_button_multi(
            chat_state["name"], colour, _cb_state_messages(chat_state)
        )
        await event.reply(preview_text, formatting_entities=preview_ents, buttons=preview_btns)

    # CB-4. Custom Button: Schedule window (live-from / live-until, IST).
    elif step == "cb_step_schedule":
        btn_id = chat_state.get("btn_id")
        if btn_id not in state.custom_buttons:
            state.admin_chat_state.pop(admin_id, None)
            return await reply_premium(event,
                "❌ Ye button ab nahi hai.", buttons=[HOME_BACK_ROW]
            )
        if raw_txt.strip().lower() == "clear":
            set_button_window(btn_id, None, None)
            state.admin_chat_state.pop(admin_id, None)
            payload = await run_db(build_custom_button_detail_payload, btn_id)
            text, ents, btns = payload
            return await event.reply(text, formatting_entities=ents, buttons=btns)
        try:
            live_from, live_until = parse_button_window(raw_txt)
        except ValueError as e:
            return await reply_premium(event, str(e), buttons=CANCEL_BTN)
        set_button_window(btn_id, live_from, live_until)
        state.admin_chat_state.pop(admin_id, None)
        payload = await run_db(build_custom_button_detail_payload, btn_id)
        text, ents, btns = payload
        await event.reply(text, formatting_entities=ents, buttons=btns)

    # 14. Restore via JSON Upload
    elif step == "restore_upload_json":
        if not event.file or not (event.file.name or "").endswith(".json"):
            return await reply_premium(event, 
                "❌ Please upload a valid `.json` backup file:", buttons=CANCEL_BTN
            )
        await preview_restore_upload(event, event)

    raise events.StopPropagation
