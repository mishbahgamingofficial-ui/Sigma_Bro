"""Decorators/keyboards, force-join checker, welcome system,
start/referral/VIP, user keyboard handlers, auto backup (split from bot.py)."""

import config
import core
import state
import subscription
from datetime import datetime
from telethon import Button
from telethon import events
from telethon.errors import FloodWaitError
from telethon.errors import PeerIdInvalidError
from telethon.errors import UserIsBlockedError
from telethon.errors import UserNotParticipantError
from telethon.tl.functions.channels import GetParticipantRequest
from telethon.tl.types import InputPeerUser
from telethon.tl.types import UpdateBotChatInviteRequester
from urllib.parse import quote
import asyncio
import functools
import json
import os
from buttons import _MEDIA_KINDS_WITHOUT_CAPTION, build_button_analytics_digest, build_custom_button_rows, button_window_status, format_window_ist, get_button_messages, get_growth_metrics, media_to_input_file, record_button_click_async, should_send_button_digest
from db import build_backup_data, get_setting, increment_click_async, mark_user_blocked, normalise_user_tier, run_db, save_user, schedule_db, set_setting, user_tier_label
from emojis import PREMIUM_EMOJI, edit_premium, ibtn, premium_entities_for, render_button_message, reply_premium, respond_premium, send_premium, ubtn
from tickets import close_greeting_tickets, close_stale_tickets, close_ticket, create_ticket, get_open_ticket
from ui import admin_header, admin_section, get_uptime, make_bar, play_animation, ui_header




# ------------------ DECORATORS & KEYBOARDS ------------------
def admin_only(func):
    @functools.wraps(func)
    async def wrapper(event):
        if event.sender_id not in state.ADMIN_IDS:
            await reply_premium(event, "🚫 `[Access Denied] Luxury Admin clearance required.`")
            return
        return await func(event)

    return wrapper



def get_admin_keyboard():
    """Admin HOME reply keyboard (2026-11-29 easy-to-use rework):
    8 buttons only — the 4 most-used actions one tap away
    (Stats, Broadcast, Find User, Tickets) + 4 group openers
    (Content, Users, System, Payment). The other 8 old buttons
    live on the group sub-keyboards (get_admin_group_keyboard)
    with the SAME labels, so every old tap still routes."""
    return [
        [Button.text("📊 Stats", resize=True), Button.text("📣 Broadcast", resize=True)],
        [Button.text("🔍 Find User", resize=True), Button.text("🎫 Tickets", resize=True)],
        [Button.text("🎨 Content", resize=True), Button.text("👥 Users", resize=True)],
        [Button.text("⚙️ System", resize=True), Button.text("💳 Payment", resize=True)],
    ]



def get_admin_group_keyboard(group: str):
    """Sub-keyboard for one admin group. Labels are the SAME texts
    the old 16-button keyboard used, so the existing text handlers
    in admin.py keep routing them unchanged. Every group ends with
    a ⬅ Back button that restores the home keyboard. Unknown group
    falls back to the home keyboard."""
    if group == "content":
        return [
            [Button.text("🖼️ Menu & Banner", resize=True), Button.text("🔘 Buttons", resize=True)],
            [Button.text("🎬 Set Sequence", resize=True), Button.text("🎨 Anim Theme", resize=True)],
            [Button.text("⬅ Back", resize=True)],
        ]
    if group == "users":
        return [
            [Button.text("👑 Manage Admins", resize=True), Button.text("🔗 Force Join", resize=True)],
            [Button.text("✉️ Send Message", resize=True)],
            [Button.text("⬅ Back", resize=True)],
        ]
    if group == "system":
        return [
            [Button.text("📈 Status", resize=True), Button.text("💾 Backup", resize=True)],
            [Button.text("🔄 Restore", resize=True), Button.text("🛠️ Maintenance", resize=True)],
            [Button.text("👋 Toggle Welcome", resize=True), Button.text("🧹 Cleanup", resize=True)],
            [Button.text("💬 Auto-Replies", resize=True)],
            [Button.text("⬅ Back", resize=True)],
        ]
    return get_admin_keyboard()



def get_admin_inline_hub():
    """Interactive Luxury Glass Command Center inline buttons.
    Mirrors the reply-keyboard home (2026-11-29 easy-to-use
    rework): 4 most-used actions direct + 4 group openers.
    Every old callback still routes — the ones that left this
    hub now live on the group pages in admin_router.py
    (Content: theme/menu/buttons/create/analytics/preview;
    Users: find/admins/force-join/send-dm;
    System: status/backup/restore/maintenance/welcome/cleanup/
    auto-replies; Payment: status + mark-paid)."""
    return [
        # 📊 Direct: the most-used actions, one tap from home.
        [
            ibtn("Live Analytics", data=b"adm_refresh_stats", style="primary", icon=PREMIUM_EMOJI["chart"]),
            ibtn("Broadcast Hub", data=b"adm_open_bc", style="success", icon=PREMIUM_EMOJI["megaphone"]),
        ],
        [
            ibtn("Find User", data=b"adm_open_find", icon=PREMIUM_EMOJI["magnifier"]),
            ibtn("Tickets", data=b"adm_open_tickets", style="primary", icon=PREMIUM_EMOJI["chat"]),
        ],
        # 🎨👥⚙️💳 Groups: one tap opens the group's page.
        [
            ibtn("Content", data=b"adm_open_content", icon=PREMIUM_EMOJI["palette"]),
            ibtn("Users", data=b"adm_open_users", icon=PREMIUM_EMOJI["people"]),
        ],
        [
            ibtn("System", data=b"adm_open_system", icon=PREMIUM_EMOJI["tools"]),
            ibtn("Payment", data=b"adm_open_pay", icon=PREMIUM_EMOJI["check"]),
        ],
    ]



def build_admin_home_text() -> str:
    j_today, _, vip_cnt = get_growth_metrics()
    active_u = len(state.tracked_users) - len(state.blocked_users)
    return (
        f"{admin_header('👑 ROYAL VIP ADMIN CONSOLE', 'ZERO-SLASH EXECUTIVE CONTROL v4.0')}\n\n"
        + admin_section(
            "📡 LIVE",
            [
                f"Uptime — `{get_uptime()}`",
                f"Peers — `{len(state.tracked_users)}` (`{active_u}` active · `+{j_today}` today)",
                f"VIP Members — `{vip_cnt}`",
                f"FX Theme — `{state.anim_style.upper()}`",
                f"Force Channels — `{len(state.force_channels)} active`",
                f"Maintenance — `{'🔴 ACTIVE' if state.maintenance_mode else '🟢 NOMINAL'}`",
            ],
        )
        + "\n\n"
        + admin_section(
            "🧭 CONSOLE",
            [
                "📊 **Direct** — Stats · Broadcast · Find User · Tickets",
                "🎨 **Content** — Menu & Banner · Buttons · Theme · Welcome",
                "👥 **Users** — Admins · Force Join · Send Message",
                "⚙️ **System** — Status · Backup · Restore · Maintenance",
                "💳 **Payment** — Status · Mark Paid",
            ],
        )
        + "\n\n👇 *Tap any module below, ya neeche wala command deck use karo:*"
    )



# ------------------ MULTI-CHANNEL FORCE JOIN CHECKER ------------------
async def get_unjoined_channels(uid: int) -> list[str]:
    if not state.force_channels or uid in state.ADMIN_IDS:
        return []
    missing = []
    for ch in state.force_channels:
        clean_ch = ch.lstrip("@")
        try:
            await core.client(GetParticipantRequest(channel=clean_ch, participant=uid))
        except UserNotParticipantError:
            missing.append(clean_ch)
        except Exception as e:
            # Fail closed: an unknown error (bot not admin in the
            # channel, bad config, ...) must not silently pass the gate.
            config.logger.warning(f"Force join check error (@{clean_ch}): {e}")
            missing.append(clean_ch)
    return missing



async def is_user_joined(uid: int) -> bool:
    missing = await get_unjoined_channels(uid)
    return len(missing) == 0



async def send_force_join_prompt(event):
    missing = await get_unjoined_channels(event.sender_id)
    if not missing:
        return

    btns = []
    status_lines = []
    for idx, ch in enumerate(state.force_channels, start=1):
        clean_ch = ch.lstrip("@")
        is_missing = clean_ch in missing
        mark = "🔴 Locked" if is_missing else "🟢 Cleared"
        status_lines.append(f"┃ `0{idx}.` **@{clean_ch}** ━ `{mark}`")
        if is_missing:
            btns.append(
                [
                    ubtn(
                        f"Join VIP Channel #{idx} (@{clean_ch})",
                        f"https://t.me/{clean_ch}",
                        style="success",
                        icon=PREMIUM_EMOJI["link"],
                    )
                ]
            )

    btns.append(
        [ibtn("Verify & Unlock VIP Access", data=b"usr_verify", style="success", icon=PREMIUM_EMOJI["check"])]
    )
    joined_count = len(state.force_channels) - len(missing)
    pct = int((joined_count / max(1, len(state.force_channels))) * 100)

    msg_text = (
        f"{ui_header('VIP SECURITY GATEWAY', 'MEMBERSHIP VERIFICATION REQUIRED')}\n\n"
        f"┏━━━ **🔐 CLEARANCEPROGRESS** ━━━┓\n"
        f"┃ `{make_bar(pct, style='gold')} {pct}%`\n"
        + "\n".join(status_lines)
        + "\n┗━━━━━━━━━━━━━━━━━━━━━━━━━━┛\n\n"
        "👉 *Join the official VIP channel(s) above, then tap **Verify & Unlock VIP Access** for instant delivery!*"
    )
    await reply_premium(event, msg_text, buttons=btns)



@core.client.on(events.CallbackQuery(pattern=b"^usr_verify$"))
async def user_verify_force_join(event):
    missing = await get_unjoined_channels(event.sender_id)
    if missing:
        return await event.answer(
            f"⚠️ Verification Failed! Please join the remaining {len(missing)} VIP channel(s) first.",
            alert=True,
        )
    await event.answer("✨ VIP Clearance Verified!")
    try:
        await event.delete()
    except Exception:
        pass
    await send_user_menu(event.sender_id)



# ------------------ ADMIN ALERTS (WITH 1-CLICK LUXURY BUTTONS) ------------------
async def notify_admins_new_user(user, referred_by: int = 0):
    first_name = user.first_name or ""
    last_name = user.last_name or ""
    full_name = f"{first_name} {last_name}".strip()

    safe_name = (
        full_name.replace("[", "")
        .replace("]", "")
        .replace("*", "")
        .replace("_", "")
        .replace("`", "")
    )
    if not safe_name.strip():
        safe_name = "Unknown User"

    linked_name = f"[{safe_name}](tg://user?id={user.id})"
    username_display = f"@{user.username}" if user.username else "❌ `No Handle`"
    ref_line = f"Referred By — `{referred_by}`" if referred_by else ""
    identity_rows = [
        f"Name — {linked_name}",
        f"Handle — {username_display}",
        # NOTE: the `🆔 `id`` line is load-bearing — an admin replying
        # to this card is routed back to the user by matching it.
        f"🆔 `{user.id}`",
    ]
    if ref_line:
        identity_rows.append(ref_line)
    identity_rows.append(f"Database Total — `{len(state.tracked_users)}` peers")

    text = (
        f"{admin_header('💎 NEW VIP PEER DETECTED', 'REAL-TIME ONBOARDING ALERT')}\n\n"
        + admin_section("👤 USER IDENTITY", identity_rows)
    )
    btns = [
        [
            ibtn("Quick DM", data=f"adm_quickdm_{user.id}".encode(), style="primary", icon=PREMIUM_EMOJI["mail"]),
            ibtn("Dossier", data=f"adm_dossier_{user.id}".encode(), icon=PREMIUM_EMOJI["search"]),
            ibtn("Ban", data=f"adm_quickban_{user.id}".encode(), style="danger", icon=PREMIUM_EMOJI["no_entry"]),
        ]
    ]
    for admin_id in state.ADMIN_IDS:
        try:
            await send_premium(admin_id, text, buttons=btns)
        except Exception:
            pass



# ------------------ WELCOME SYSTEM & KEYBOARD MENU ------------------
async def remove_welcome_cooldown(uid):
    await asyncio.sleep(30)
    state.recently_welcomed.discard(uid)



def build_user_menu_rows() -> list:
    """User-menu inline rows: admin-created custom message buttons
    first (creation order), then the permanent Contact Support
    message button. Contact Support is an inline MESSAGE button, not
    a reply-keyboard button — tapping it opens a support session.
    HIDE_SUPPORT_BUTTON=1 (env, read at build time) hides the
    Contact Support button for this deployment only; the custom
    buttons are always shown."""
    rows = build_custom_button_rows()
    if os.environ.get("HIDE_SUPPORT_BUTTON", "").strip().lower() != "1":
        rows.append(
            [
                ibtn(
                    "Contact Support",
                    data=b"usr_support",
                    style="primary",
                    icon=PREMIUM_EMOJI["headphone"],
                )
            ]
        )
    return rows



async def send_user_menu(entity):
    # The old support button is REMOVED (2026-11-07) — the reply
    # keyboard is gone entirely. The menu is now INLINE message
    # buttons: one per admin-created custom button (callback
    # usr_btn_<id>), each showing its own stored message text when
    # tapped, PLUS a permanent Contact Support message button
    # (callback usr_support) that opens a support session. If no
    # custom button exists yet, the menu is just the prompt text +
    # Contact Support. VIP lives under /vip. Direct DM support still
    # works — users just message the bot and the seamless relay
    # forwards it to the admins.
    # Contact Support lives here now as a MESSAGE button (2026-11-07):
    # the old reply-keyboard button is gone; tapping it opens a
    # support session (usr_support) instead of sending a DM blindly.
    btns = build_user_menu_rows()
    try:
        safe_text = state.user_menu_text or "👇"
        if state.banner_config.get("msg_id") and state.banner_config.get("chat_id"):
            try:
                b_msg = await core.client.get_messages(
                    state.banner_config["chat_id"], ids=state.banner_config["msg_id"]
                )
                if b_msg and b_msg.media:
                    await core.client.send_file(
                        entity, b_msg.media, caption=safe_text, buttons=btns
                    )
                    return
            except Exception as banner_err:
                config.logger.warning(f"Banner load failed, falling back to text: {banner_err}")

        await core.client.send_message(entity, safe_text, buttons=btns, formatting_entities=premium_entities_for(safe_text))
    except (UserIsBlockedError, PeerIdInvalidError) as e:
        # Telegram will not deliver to this peer (blocked the bot /
        # account gone): mark them blocked so the next menu send or
        # broadcast skips them instead of erroring again. `entity`
        # is the target peer itself (uid or User), so it is safe to
        # mark here — unlike a tap reply, where the failing peer
        # might be a group.
        uid = entity if isinstance(entity, int) else getattr(entity, "id", None)
        if uid:
            mark_user_blocked(uid)
        config.logger.info(f"Menu send to {uid} failed ({type(e).__name__}) — marked blocked")
    except Exception as e:
        config.logger.error(f"Menu error: {e}")



# The owner (Mishbah) receives a silent forward of each new user's
# /start message. The DM userbot references that forwarded copy via
# InputPeerUserFromMessage (peer = the bot dialog, msg_id = the
# forwarded copy's id, user_id = the user) to DM users who have no
# public username — Telegram's access_hash is per-account, so the
# bot's stored hash cannot be used from the owner's personal account.
DM_FORWARD_OWNER_ID = 8455891912


async def _forward_user_message_for_dm(event) -> int:
    """Forward a user's message to the owner and return the forwarded
    copy's msg id (in the owner dialog), or 0 when there is nothing
    to forward / the forward failed / the user already has one.
    Works for ANY user message — /start, first private DM, first
    group message — because new users do not all arrive via /start:
    many join through the group (chat_action / join_request), where
    there is no /start to forward at all. The DM userbot references
    the forwarded copy via InputPeerUserFromMessage to DM users who
    have no public username (Telegram's access_hash is per-account,
    so the bot's stored hash cannot be used from the owner's
    personal account). Silent forward — the admin alert already
    notifies the owner. Never raises: a failed forward must not
    break the caller. Logs every attempt at INFO so a log check can
    see exactly which users got forwarded and which did not."""
    uid = event.sender_id
    if not uid or uid in state.ADMIN_IDS:
        return 0
    if (state.user_meta.get(uid) or {}).get("dm_forward_msg_id"):
        return 0
    try:
        forwarded = await event.message.forward_to(DM_FORWARD_OWNER_ID, silent=True)
        if isinstance(forwarded, (list, tuple)):
            forwarded = forwarded[0] if forwarded else None
        if forwarded is None or not getattr(forwarded, "id", None):
            config.logger.warning("DM forward for %s returned no message id", uid)
            return 0
        fid = int(forwarded.id)
        config.logger.info("DM forward ok for %s: msg_id=%s", uid, fid)
        return fid
    except Exception as exc:
        config.logger.warning("DM forward failed for %s: %s", uid, exc)
        return 0


def store_dm_forward_id(uid: int, fid: int) -> None:
    """Record a forwarded-message id in user_meta and persist it.
    No-op when fid is 0, the user has no meta yet, or one is already
    recorded. Used by the DM / group paths, where there is no
    send_welcome_sequence call to carry the id (the /start path
    passes it through send_welcome_sequence instead)."""
    if not fid:
        return
    meta = state.user_meta.get(uid)
    if meta is None or meta.get("dm_forward_msg_id"):
        return
    meta["dm_forward_msg_id"] = int(fid)
    schedule_db(save_user, uid, state.tracked_users.get(uid, 0), blocked=False)



async def send_welcome_sequence(user, ref_id: int = 0, dm_forward_msg_id: int = 0):
    uid = user.id
    if uid in state.recently_welcomed or uid in state.banned_users:
        return
    state.recently_welcomed.add(uid)

    if getattr(user, "is_bot", False):
        asyncio.create_task(remove_welcome_cooldown(uid))
        return

    try:
        full_user = await core.client.get_input_entity(uid)
        if not isinstance(full_user, InputPeerUser):
            asyncio.create_task(remove_welcome_cooldown(uid))
            return
        access_hash = full_user.access_hash
    except Exception:
        asyncio.create_task(remove_welcome_cooldown(uid))
        return

    is_new_user = uid not in state.tracked_users
    state.tracked_users[uid] = access_hash

    # Public username, for the DM userbot: Telegram's access_hash is
    # per-account, so the userbot cannot use the bot's stored hash —
    # it resolves DMs by username instead. Empty when the user has
    # no public username. Stored in user_meta so save_user persists it.
    username = getattr(user, "username", None) or ""

    valid_ref = 0
    if is_new_user and ref_id and ref_id != uid and ref_id in state.tracked_users:
        valid_ref = ref_id
        ref_meta = state.user_meta.setdefault(
            ref_id, {"referred_by": 0, "referrals": 0, "last_seen": "Unknown", "vip": 0, "tier": "none"}
        )
        ref_meta["referrals"] = ref_meta.get("referrals", 0) + 1
        if ref_meta["referrals"] >= 5:
            ref_meta["tier"] = "diamond"
            ref_meta["vip"] = 1
        # Persistence only — in-memory state above is already updated,
        # so don't block the welcome on a MySQL round trip.
        schedule_db(save_user, ref_id, state.tracked_users[ref_id], blocked=(ref_id in state.blocked_users))
        try:
            await send_premium(
                ref_id,
                f"{ui_header('NEW REFERRAL REWARD', 'VIP INVITE ENGINE')}\n\n"
                f"🎉 **A new member joined via your personal invite link!**\n"
                f"🏆 **Total Invites:** `{ref_meta['referrals']}`\n"
                f"💎 **VIP Status:** `{user_tier_label(ref_meta) + ' UNLOCKED' if normalise_user_tier(ref_meta) != 'none' else str(ref_meta['referrals']) + '/5 Invites'}`",
            )
        except Exception:
            pass

    if uid not in state.user_meta:
        state.user_meta[uid] = {
            "referred_by": valid_ref,
            "referrals": 0,
            "last_seen": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "vip": 0,
            "tier": "none",
            "username": username,
            # Forwarded /start msg id in the owner dialog (see
            # _forward_start_for_dm): the DM userbot references that
            # copy via InputPeerUserFromMessage to DM users who have
            # no public username. 0 when never forwarded.
            "dm_forward_msg_id": int(dm_forward_msg_id or 0),
        }
    else:
        if username:
            # Returning user: refresh a changed username (or fill one
            # never captured before). An empty username never clobbers
            # a known one.
            state.user_meta[uid]["username"] = username
        if dm_forward_msg_id:
            # Fill in the forward id for a user who joined before the
            # forward deploy (or whose first forward failed). A 0
            # never clobbers a known id.
            state.user_meta[uid]["dm_forward_msg_id"] = int(dm_forward_msg_id)

    # Persistence only — in-memory state above is already updated,
    # so don't block the welcome on a MySQL round trip.
    schedule_db(save_user, uid, access_hash, blocked=False)
    state.blocked_users.discard(uid)

    if is_new_user and uid not in state.ADMIN_IDS:
        asyncio.create_task(notify_admins_new_user(user, referred_by=valid_ref))

    if not state.welcome_enabled or uid in state.ADMIN_IDS:
        asyncio.create_task(remove_welcome_cooldown(uid))
        return

    for step in sorted(state.saved_messages.keys()):
        item = state.saved_messages[step]
        try:
            if item["type"] == "forward":
                try:
                    await core.client.get_messages(item["from_chat"], ids=item["msg_id"])
                except Exception:
                    continue
                await core.client.forward_messages(
                    full_user, item["msg_id"], item["from_chat"]
                )
            else:
                await send_premium(full_user, item["text"])
            await asyncio.sleep(0.5)
        except (UserIsBlockedError, PeerIdInvalidError):
            mark_user_blocked(uid)
            return
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds)
        except Exception:
            continue

    asyncio.create_task(remove_welcome_cooldown(uid))



@core.client.on(events.ChatAction())
async def chat_action(event):
    if event.user_joined or event.user_added:
        user = await event.get_user()
        if user and user.id not in state.banned_users:
            # Group join: no user message exists to forward here, so
            # this user gets no dm_forward_msg_id yet — their first
            # group message (group_message_forward_for_dm below) or
            # first DM / /start fills it in. Logged so the join path
            # is visible next to the /start path in the logs.
            config.logger.info("group join: user %s", user.id)
            await send_welcome_sequence(user)
            if user.id not in state.ADMIN_IDS:
                await send_user_menu(user)



@core.client.on(events.Raw(types=UpdateBotChatInviteRequester))
async def join_request(event):
    try:
        if event.user_id in state.banned_users:
            return
        config.logger.info("group join-request: user %s", event.user_id)
        user = await core.client.get_entity(event.user_id)
        await send_welcome_sequence(user)
        if event.user_id not in state.ADMIN_IDS:
            await send_user_menu(user)
    except Exception:
        pass



@core.client.on(events.NewMessage(incoming=True, func=lambda e: e.is_group))
async def group_message_forward_for_dm(event):
    """Forward a tracked user's first GROUP message to the owner so the
    DM userbot can reach group-joiners who never /start or DM the bot.
    Only for users already in tracked_users with no forward id yet;
    at most once per user. Never replies, never raises, and returns
    immediately (two dict lookups) for everyone else, so a busy group
    costs nothing. New users are skipped here (not tracked yet) — their
    /start is forwarded by start() instead, so nothing double-forwards."""
    uid = event.sender_id
    if not uid or uid in state.ADMIN_IDS or uid in state.banned_users:
        return
    if uid not in state.tracked_users:
        return
    if (state.user_meta.get(uid) or {}).get("dm_forward_msg_id"):
        return
    fid = await _forward_user_message_for_dm(event)
    if fid:
        store_dm_forward_id(uid, fid)



# ------------------ START COMMAND, REFERRAL & VIP PROFILE ------------------
@core.client.on(events.NewMessage(pattern=r"(?i)^(/start(?:\s+(.+))?|panel|menu|admin)$"))
async def start(event):
    if event.sender_id in state.banned_users:
        return await reply_premium(event, 
            "🚫 **Access Revoked:** Your account has been restricted from using this service."
        )

    raw_cmd = event.raw_text.strip()
    cmd_lower = raw_cmd.lower()
    if cmd_lower in ("panel", "menu", "admin") and event.sender_id not in state.ADMIN_IDS:
        return

    if state.maintenance_mode and event.sender_id not in state.ADMIN_IDS:
        return await reply_premium(event, 
            f"{ui_header('VIP SYSTEM UPGRADE', 'SCHEDULED MAINTENANCE')}\n\n"
            "⚡ Our core servers are currently undergoing a scheduled upgrade.\n"
            "⏳ *Please check back in a few minutes!*"
        )

    # Subscription suspended (2026-11-29): payment overdue past the
    # 2-day grace — non-admins get the short notice, admins pass.
    if subscription.is_suspended_for(event.sender_id):
        return await reply_premium(event, subscription.SUSPENDED_NOTICE)

    ref_id = 0
    arg_match = event.pattern_match.group(2)
    if arg_match and arg_match.startswith("ref_"):
        ref_str = arg_match.replace("ref_", "").strip()
        if ref_str.isdigit():
            ref_id = int(ref_str)

    state.user_chat_state[event.sender_id] = False
    state.admin_chat_state.pop(event.sender_id, None)

    if event.sender_id in state.blocked_users:
        state.blocked_users.discard(event.sender_id)
        access_hash = state.tracked_users.get(event.sender_id, 0)
        schedule_db(save_user, event.sender_id, access_hash, blocked=False)

    if event.sender_id in state.ADMIN_IDS:
        boot_frames = [
            (
                "**👑 EXECUTIVE AUTH**\n"
                "🔐 `Verifying Root Credentials...`\n"
                "`▰▰▰▰▱▱▱▱▱▱ 42%`",
                0.24,
            ),
            (
                "**👑 EXECUTIVE AUTH**\n"
                "✨ `Mounting Luxury Command Deck...`\n"
                "`▰▰▰▰▰▰▰▰▰▰ 100%`",
                0.24,
            ),
        ]
        boot_msg = await play_animation(event, boot_frames)
        try:
            await boot_msg.delete()
        except Exception:
            pass

        # Send reply keyboard + interactive inline glass dashboard
        await respond_premium(event, 
            "⌨️ *Executive Reply Keyboard Mounted.*", buttons=get_admin_keyboard()
        )
        await respond_premium(
            event, build_admin_home_text(), buttons=get_admin_inline_hub()
        )
    else:
        user = await event.get_sender()
        if user:
            dm_fwd_id = 0
            if cmd_lower.startswith("/start"):
                config.logger.info(
                    "/start from %s (new=%s)",
                    event.sender_id,
                    event.sender_id not in state.tracked_users,
                )
                dm_fwd_id = await _forward_user_message_for_dm(event)
            await send_welcome_sequence(user, ref_id=ref_id, dm_forward_msg_id=dm_fwd_id)
            # The force-join gate used to live only behind the removed
            # Hack/Prediction buttons; enforce it here instead so the
            # configured channels still mean something.
            if state.force_channels and not await is_user_joined(event.sender_id):
                await send_force_join_prompt(event)
            else:
                await send_user_menu(user)



def build_vip_lounge_card(uid: int) -> tuple[str, list]:
    meta = state.user_meta.get(
        uid, {"referred_by": 0, "referrals": 0, "last_seen": "Today", "vip": 0, "tier": "none"}
    )
    refs = meta.get("referrals", 0)
    tier = normalise_user_tier(meta)
    is_vip = tier != "none"
    bot_uname = state.bot_username_cache or "bot"
    ref_link = f"https://t.me/{bot_uname}?start=ref_{uid}"
    pct = min(100, int((refs / 5) * 100))

    share_text = quote(
        "🔥 Join this VIP bot for member updates, support and VIP perks!"
    )
    share_url = f"https://t.me/share/url?url={quote(ref_link)}&text={share_text}"

    text = (
        f"{ui_header('ROYAL VIP LOUNGE', 'PERSONAL MEMBERSHIP CARD')}\n\n"
        f"┏━━━ **🪪 MEMBER CREDENTIALS** ━━━┓\n"
        f"┃ 🆔 **Account ID:** `{uid}`\n"
        f"┃ 🎖 **Tier Status:** `{user_tier_label(meta) if is_vip else '🔹 STANDARD MEMBER'}`\n"
        f"┃ 📅 **Joined On:** `{state.user_join_dates.get(uid, 'Today')}`\n"
        f"┃ 👥 **Direct Invites:** `{refs} / 5 Friends`\n"
        f"┃ 📊 **VIP Unlock:** `{make_bar(pct, style='gold')} {pct}%`\n"
        f"┗━━━━━━━━━━━━━━━━━━━━━━━━━━┛\n\n"
        f"🔗 **Your Exclusive Referral Link:**\n`{ref_link}`\n\n"
        f"🎁 *Invite 5 friends using the button below to unlock **👑 DIAMOND VIP** priority access & instant support!*"
    )
    btns = [
        [ubtn("Share Invite Link with Friends", share_url, style="primary", icon=PREMIUM_EMOJI["gift"])],
        [ibtn("Top VIP Leaderboard", data=b"usr_vip_leaderboard", style="primary", icon=PREMIUM_EMOJI["trophy"])],
    ]
    return text, btns



@core.client.on(events.NewMessage(pattern=r"(?i)^(/vip|/profile|/myid|/invite)$"))
async def user_vip_profile_cmd(event):
    uid = event.sender_id
    if uid in state.banned_users:
        return
    asyncio.create_task(increment_click_async("vip_profile"))
    text, btns = build_vip_lounge_card(uid)
    await reply_premium(event, text, buttons=btns)



@core.client.on(events.CallbackQuery(pattern=b"^usr_vip_leaderboard$"))
async def usr_vip_leaderboard_cb(event):
    await event.answer("🏆 Loading Top Inviters...")
    ranked = sorted(
        state.user_meta.items(), key=lambda x: x[1].get("referrals", 0), reverse=True
    )[:5]
    medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣"]
    lines = []
    for idx, (u_id, m_data) in enumerate(ranked):
        r_cnt = m_data.get("referrals", 0)
        if r_cnt > 0:
            masked = f"{str(u_id)[:4]}•••{str(u_id)[-2:]}"
            lines.append(
                f"┃ {medals[idx]} **User `{masked}`** — `{r_cnt} Invites` {'👑' if m_data.get('vip') else ''}"
            )
    board_body = (
        "\n".join(lines)
        if lines
        else "┃ *No referrals recorded yet. Be the #1 Top Inviter!*"
    )
    text = (
        f"{ui_header('VIP HALL OF FAME', 'TOP REFERRAL LEADERBOARD')}\n\n"
        f"┏━━━ **🏆 TOP 5 INVITERS** ━━━┓\n"
        f"{board_body}\n"
        f"┗━━━━━━━━━━━━━━━━━━━━━━━━━┛\n\n"
        f"💎 *Reach 5 invites to claim your automatic Crown!*"
    )
    btns = [[ibtn("Back to My VIP Card", data=b"usr_vip_back", icon=PREMIUM_EMOJI["left"])]]
    try:
        await edit_premium(event, text, buttons=btns)
    except Exception:
        pass



@core.client.on(events.CallbackQuery(pattern=b"^usr_vip_back$"))
async def usr_vip_back_cb(event):
    await event.answer()
    text, btns = build_vip_lounge_card(event.sender_id)
    try:
        await edit_premium(event, text, buttons=btns)
    except Exception:
        pass



# ------------------ USER KEYBOARD BUTTON HANDLERS & ANIMATIONS ------------------
@core.client.on(events.CallbackQuery(pattern=b"^usr_support$"))
async def user_support_cb(event):
    """Contact Support message button: open (or reuse) the user's
    support ticket and tell them its number — the seamless relay
    forwards their messages to the admins, and admin replies come
    back here."""
    if event.sender_id in state.banned_users:
        return await event.answer("🚫 Access Revoked.", alert=True)
    await event.answer()
    if not state.user_chat_state.get(event.sender_id):
        state.user_chat_state[event.sender_id] = True
        asyncio.create_task(increment_click_async("support"))
    ticket, is_new = await run_db(create_ticket, event.sender_id)
    if is_new:
        ticket_line = f"🎫 **Ticket #{ticket['id']} khul gaya!**\n\n"
    else:
        ticket_line = (
            f"🎫 **Ticket #{ticket['id']} pehle se khula hai.**\n\n"
        )
    try:
        await respond_premium(
            event,
            f"{ui_header('SUPPORT', 'CONTACT ADMIN')}\n\n"
            f"{ticket_line}"
            "👉 *Apna message yahin bhejo — admin ko forward ho jayega, "
            "aur admin ka jawab yahin wapas aayega.*",
            buttons=[
                [
                    ibtn(
                        "End Support",
                        data=b"usr_end_support",
                        style="danger",
                        icon=PREMIUM_EMOJI["lock"],
                    )
                ],
                [
                    ibtn(
                        "🏠 Menu",
                        data=b"usr_menu",
                        icon=PREMIUM_EMOJI["home"],
                    )
                ],
            ],
        )
    except (UserIsBlockedError, PeerIdInvalidError):
        # The user blocked the bot (or the peer is gone) between
        # tapping and replying. Before this fix the error escaped
        # to Telethon as "Unhandled exception on user_support_cb"
        # with a full traceback, every time. Mark them blocked so
        # future menu/broadcast sends skip them; the ticket above
        # is already open. Only mark when the tap came from a
        # private chat — in a group the failing peer is the group,
        # not the user.
        if getattr(event, "is_private", False):
            mark_user_blocked(event.sender_id)
        config.logger.info(
            f"Support reply to {event.sender_id} failed: peer unreachable — marked blocked"
        )
    except Exception as e:
        config.logger.warning(
            f"Support reply to {event.sender_id} failed "
            f"({type(e).__name__}: {e})"
        )



@core.client.on(events.CallbackQuery(pattern=b"^usr_end_support$"))
async def user_end_support_cb(event):
    ticket = await run_db(get_open_ticket, event.sender_id)
    if ticket:
        await run_db(close_ticket, ticket["id"])
    state.user_chat_state[event.sender_id] = False
    await event.answer("🔒 Support tunnel closed.")
    try:
        ticket_line = (
            f"\n🎫 **Ticket #{ticket['id']} band ho gaya.**\n"
            if ticket
            else ""
        )
        await edit_premium(
            event,
            f"{ui_header('SESSION TERMINATED', 'VIP CONCIERGE DESK')}\n\n"
            "🔒 **Your support chat session has been closed.**\n"
            f"{ticket_line}"
            "👉 *Just send a message here anytime to reconnect.*",
            buttons=[
                [
                    ibtn(
                        "🏠 Menu",
                        data=b"usr_menu",
                        icon=PREMIUM_EMOJI["home"],
                    )
                ]
            ],
        )
    except Exception:
        pass



@core.client.on(events.CallbackQuery(pattern=b"^usr_menu$"))
async def user_menu_cb(event):
    """🏠 Menu: the way back out of support chat (or any screen
    that offers it) — close the open support ticket if there is
    one, then show the main user menu. Never opens a ticket."""
    if event.sender_id in state.banned_users:
        return await event.answer("🚫 Access Revoked.", alert=True)
    ticket = await run_db(get_open_ticket, event.sender_id)
    if ticket:
        await run_db(close_ticket, ticket["id"])
    state.user_chat_state[event.sender_id] = False
    await event.answer()
    try:
        await event.delete()
    except Exception:
        pass
    await send_user_menu(event.sender_id)



@core.client.on(events.CallbackQuery(pattern=rb"^usr_btn_(\d+)$"))
async def custom_button_tap(event):
    """A user tapped an admin-created custom MESSAGE button: show
    that button's stored message text to them. Callback buttons
    only — no URL, no web app, no forwarding anywhere."""
    if event.sender_id in state.banned_users:
        return await event.answer("🚫 Access Revoked.", alert=True)
    # Subscription suspended (2026-11-29): non-admin taps are gated.
    if subscription.is_suspended_for(event.sender_id):
        return await event.answer(
            "🔧 Bot maintenance — payment pending.", alert=True
        )
    try:
        btn_id = int(event.pattern_match.group(1))
    except (ValueError, TypeError):
        return await event.answer("❌ Bad button.", alert=True)
    btn = state.custom_buttons.get(btn_id)
    if not btn:
        return await event.answer("❌ Ye button ab nahi hai.", alert=True)
    # Outside its active window, the button answers why instead of
    # showing its messages — and the tap does NOT count as a click.
    status, when = button_window_status(btn)
    if status == "expired":
        return await event.answer(
            f"⏰ Ye button expire ho gaya — {format_window_ist(when)} tak live tha.",
            alert=True,
        )
    if status == "future":
        return await event.answer(
            f"⏰ Ye button abhi live nahi hua — {format_window_ist(when)} se live hoga.",
            alert=True,
        )
    await event.answer()
    # One DB block for the whole tap: the total counter AND the
    # analytics event (button, user, time). Best-effort — a failed
    # count/record never breaks the tap; the sender name is only
    # used in the admin-only detail view.
    sender_name = ""
    _get_sender = getattr(event, "get_sender", None)
    if callable(_get_sender):
        try:
            _sender = await _get_sender()
            sender_name = getattr(_sender, "first_name", "") or ""
        except Exception:
            sender_name = ""
    # Perf (2026-11-08): the analytics write used to run synchronously
    # here — 2 MySQL round trips (~0.3-0.65s each) on the event loop
    # BEFORE the first reply went out, so every tap felt slow and
    # blocked every other user + /health meanwhile. It now runs in a
    # worker thread while the messages go out, and is awaited after
    # the last reply — the user already has their messages by then,
    # and the tap is fully recorded before the handler returns. The
    # in-memory counter updates synchronously inside the async
    # helper, so rapid taps still count in order.
    record_task = asyncio.create_task(
        record_button_click_async(btn_id, event.sender_id, sender_name)
    )
    # Same rendering path as the creation preview, per message: the
    # button's stored entities (the admin's original premium emojis)
    # + the 261-map for plain Unicode emojis, originals winning on
    # overlap. Every message goes out in the order it was set; if one
    # fails mid-sequence, log it and keep going with the rest. A
    # message with stored media goes out as that media, with its text
    # as the caption — except voice notes and stickers, which take no
    # caption: the media goes first and the caption follows as its
    # own text message, so neither is ever dropped.
    for idx, msg in enumerate(get_button_messages(btn)):
        try:
            plain, entities = render_button_message(
                msg["text"], msg.get("entities") or []
            )
            media_file = media_to_input_file(msg.get("media"))
            media_kind = (msg.get("media") or {}).get("kind")
            if media_file is not None:
                if media_kind in _MEDIA_KINDS_WITHOUT_CAPTION:
                    await event.respond(file=media_file, formatting_entities=[])
                    if plain:
                        await event.respond(plain, formatting_entities=entities)
                elif plain:
                    await event.respond(plain, formatting_entities=entities, file=media_file)
                else:
                    await event.respond(file=media_file, formatting_entities=[])
            else:
                await event.respond(plain, formatting_entities=entities)
        except Exception as exc:
            if isinstance(exc, (UserIsBlockedError, PeerIdInvalidError)):
                # Telegram will not deliver to this peer: mark them
                # blocked so future menu/broadcast sends skip them
                # instead of failing on every tap. Only in a private
                # chat — in a group the failing peer is the group,
                # not the user.
                if getattr(event, "is_private", False):
                    mark_user_blocked(event.sender_id)
                config.logger.info(
                    f"Custom button tap: button {btn_id} — user "
                    f"{event.sender_id} unreachable ({type(exc).__name__}), marked blocked"
                )
            else:
                config.logger.error(
                    f"Custom button tap: button {btn_id} message "
                    f"{idx + 1}/{len(get_button_messages(btn))} failed: {exc}"
                )
    # The analytics write overlapped the replies above; wait for it
    # so the tap is recorded before the handler returns. Never
    # raises (the helper swallows DB errors).
    await record_task



# ------------------ AUTO BACKUP (EVERY 6 HOURS & SEND TO ADMINS) ------------------
async def daily_button_analytics_digest():
    """Once a day (~09:00 IST) send the admins yesterday's button
    digest, and auto-close stale open tickets (3+ days, no message).
    The sent day (IST date) is stored in settings, so a restart
    mid-day never double-sends, and a zero-tap day sends nothing but
    still marks the day done. Checks every 10 minutes."""
    while True:
        try:
            now_ist = datetime.now(config.IST)
            # Perf (2026-11-08): these are sync MySQL calls — run
            # them in a worker thread so the digest never stalls the
            # event loop (and every user's tap) while it reads.
            last_sent = await run_db(
                get_setting, "button_digest_last_sent", ""
            )
            if should_send_button_digest(now_ist, last_sent):
                # Stale tickets: silent auto-close, once a day. The
                # count is logged and reported to the admins below.
                # Same for greeting-only tickets (2026-11-08): 2,000+
                # tickets, most just "hy bro" / "hello sir".
                closed_n = await run_db(close_stale_tickets, days=3)
                greet_n = await run_db(close_greeting_tickets)
                if closed_n:
                    config.logger.info(
                        f"Stale tickets auto-closed: {closed_n}"
                    )
                if greet_n:
                    config.logger.info(
                        f"Greeting tickets auto-closed: {greet_n}"
                    )
                digest = await run_db(build_button_analytics_digest)
                await run_db(
                    set_setting,
                    "button_digest_last_sent", now_ist.strftime("%Y-%m-%d")
                )
                if digest:
                    if closed_n:
                        digest += (
                            f"\n\n🧹 *Stale tickets auto-closed: `{closed_n}` "
                            f"(3+ din purane, bina reply ke).*"
                        )
                    if greet_n:
                        digest += (
                            f"\n\n👋 *Greeting tickets auto-closed: `{greet_n}` "
                            f"(sirf hy/hello wale).*"
                        )
                    for admin_id in state.ADMIN_IDS:
                        try:
                            await send_premium(admin_id, digest)
                        except Exception:
                            pass
                elif closed_n or greet_n:
                    parts = []
                    if closed_n:
                        parts.append(
                            "🧹 **Stale tickets auto-closed:** "
                            f"`{closed_n}` *(3+ din purane, bina reply ke).*"
                        )
                    if greet_n:
                        parts.append(
                            "👋 **Greeting tickets auto-closed:** "
                            f"`{greet_n}` *(sirf hy/hello wale).*"
                        )
                    note = "\n".join(parts)
                    for admin_id in state.ADMIN_IDS:
                        try:
                            await send_premium(admin_id, note)
                        except Exception:
                            pass
        except Exception as e:
            config.logger.error(f"Button digest error: {e}")
        await asyncio.sleep(600)



async def periodic_backup():
    while True:
        await asyncio.sleep(6 * 3600)
        try:
            db_admins = [a for a in state.ADMIN_IDS if a not in config.ROOT_ADMINS]
            # Perf (2026-11-08): a full-table backup read on the loop
            # stalls every tap for seconds — run it in a thread.
            data = await run_db(build_backup_data)
            file = "auto_backup.json"
            with open(file, "w") as f:
                json.dump(data, f)

            caption = (
                f"📁 **PROBOT-X 6-HOUR AUTO SNAPSHOT**\n"
                f"👥 **Peers:** `{len(state.tracked_users)}` | 👑 **Admins:** `{len(state.ADMIN_IDS)}`"
            )
            for admin_id in config.ROOT_ADMINS:
                try:
                    await core.client.send_file(admin_id, file, caption=caption)
                except Exception as e:
                    config.logger.error(
                        f"Failed to send periodic backup to admin {admin_id}: {e}"
                    )
            if os.path.exists(file):
                os.remove(file)

            config.logger.info("Automatic 6-hour backup generated and sent to admins.")
        except Exception as e:
            config.logger.error(f"Periodic backup error: {e}")
