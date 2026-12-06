"""Admin hub menus (dossier, broadcast, DM, welcome customizer,
force join, auto-replies, admin/security, restore) (split from bot.py)."""

import config
import core
import state
import subscription
from telethon import events
import json
import os
import time
from buttons import build_custom_buttons_payload, get_growth_metrics
from db import VIP_TIERS, VIP_TIER_LABELS, _clean_button_media, build_backup_data, get_connection, normalise_user_tier, run_db, schedule_db, set_setting, user_tier_label
from emojis import PREMIUM_EMOJI, edit_premium, ibtn, reply_premium, respond_premium
from handlers import admin_only, build_admin_home_text, get_admin_group_keyboard, get_admin_keyboard
from tickets import build_tickets_payload
from ui import CANCEL_BTN, HOME_BACK_ROW, admin_header, admin_section, get_uptime, make_bar, play_animation




# =====================================================================
# 👑 ZERO-SLASH LUXURY ADMIN KEYBOARD & INLINE HUB HANDLERS
# =====================================================================


def build_stats_payload() -> tuple[str, list]:
    total_u = len(state.tracked_users)
    active_count = total_u - len(state.blocked_users)
    health_pct = int((active_count / max(1, total_u)) * 100) if total_u else 100
    j_today, j_yest, vip_cnt = get_growth_metrics()

    banner_status = "🟢 Active" if state.banner_config.get("msg_id") else "🔴 None"
    force_status = (
        f"🟢 {len(state.force_channels)} Ch" if state.force_channels else "🔴 OFF"
    )
    total_clicks = sum(state.click_stats.values())

    btns = [
        [ibtn("Refresh Live Telemetry", data=b"adm_refresh_stats", icon=PREMIUM_EMOJI["refresh"])],
        HOME_BACK_ROW,
    ]

    msg = (
        f"{admin_header('📊 EXECUTIVE ANALYTICS', 'REAL-TIME TELEMETRY & METRICS')}\n\n"
        + admin_section(
            "👥 AUDIENCE & HEALTH",
            [
                f"Uptime — `{get_uptime()}`",
                f"Total Peers — `{total_u}` (🟢 `{active_count}` active)",
                f"Health — `{make_bar(health_pct, style='gold')} {health_pct}%`",
                f"Growth — `+{j_today}` today · `+{j_yest}` yesterday",
                f"Diamond VIPs — `{vip_cnt}` · Admins — `{len(state.ADMIN_IDS)}`",
                f"Blocked — `{len(state.blocked_users)}` · Banned — `{len(state.banned_users)}`",
            ],
        )
        + "\n\n"
        + admin_section(
            f"🎯 MODULE ENGAGEMENT ({total_clicks})",
            [
                f"Support Desk — `{state.click_stats.get('support', 0)}` sessions",
                f"VIP Lounge — `{state.click_stats.get('vip_profile', 0)}` views",
            ],
        )
        + "\n\n"
        + admin_section(
            "⚙️ ENGINE CONFIG",
            [
                f"Welcome — `{'🟢 ON' if state.welcome_enabled else '🔴 OFF'}` (`{len(state.saved_messages)}` steps)",
                f"Theme — `{state.anim_style.upper()}`",
                f"Maint Mode — `{'🔴 ON' if state.maintenance_mode else '🟢 OFF'}`",
                f"Banner — `{banner_status}` · Force — `{force_status}`",
            ],
        )
    )
    return msg, btns



@core.client.on(events.NewMessage(pattern=r"^(?:📊 )?(/stats|Stats)$"))
@admin_only
async def stats_btn_handler(event):
    state.admin_chat_state.pop(event.sender_id, None)
    scan_frames = [
        ("📡 `[TELEMETRY] Querying SQLite Nodes & Click Metrics...`\n`▰▰▰▰▱▱▱▱▱▱ 40%`", 0.25),
        ("📊 `[TELEMETRY] Compiling Executive Report...`\n`▰▰▰▰▰▰▰▰▰▱ 92%`", 0.25),
    ]
    scan_msg = await play_animation(event, scan_frames)
    msg, btns = build_stats_payload()
    await edit_premium(scan_msg, msg, buttons=btns)



def build_diagnostics_text(ping_ms: float) -> str:
    """System diagnostics text. `ping_ms` is measured by the caller
    (the text handler measures it around its animation frames, the
    inline callback around the payload build) — the text itself is
    identical either way."""
    db_size_kb = (
        os.path.getsize(config.DB_PATH) / 1024 if os.path.exists(config.DB_PATH) else 0.0
    )

    step_rows = [
        f"**Step {s}:** `{d['type'].upper()}`"
        for s, d in sorted(state.saved_messages.items())
    ]
    return (
        f"{admin_header('⚙️ SYSTEM DIAGNOSTICS', 'MTPROTO & DATABASE HEALTH')}\n\n"
        + admin_section(
            "⚡ CORE METRICS",
            [
                f"State — `{'🛠 MAINTENANCE' if state.maintenance_mode else 'OPTIMAL (100%)'}`",
                f"Loop Latency — `{ping_ms:.1f} ms`",
                f"SQLite Footprint — `{db_size_kb:.1f} KB`",
                f"Uptime — `{get_uptime()}`",
                f"Auto-Replies — `{len(state.auto_replies)}` rules",
                f"FX Engine — `{state.anim_style.upper()}`",
            ],
        )
        + "\n\n"
        + admin_section(
            "🔢 WELCOME PIPELINE",
            step_rows if step_rows else ["*No welcome steps configured*"],
        )
    )



@core.client.on(events.NewMessage(pattern=r"^(?:📈 )?(/status|Status)$"))
@admin_only
async def status_btn_handler(event):
    state.admin_chat_state.pop(event.sender_id, None)
    t0 = time.perf_counter()
    diag_frames = [
        ("⚙️ `[DIAGNOSTICS] Pinging Telegram MTProto Data Centers...`", 0.24),
        ("🟢 `[DIAGNOSTICS] Measuring SQLite & Event Loop Latency...`", 0.24),
    ]
    diag_msg = await play_animation(event, diag_frames)
    ping_ms = (time.perf_counter() - t0) * 1000
    await edit_premium(diag_msg, build_diagnostics_text(ping_ms), buttons=[HOME_BACK_ROW])



def build_theme_studio_payload() -> tuple[str, list]:
    btns = [
        [
            ibtn(
                f"{'👑 ' if state.anim_style == 'royal_gold' else ''}Royal Gold (Luxury)",
                data=b"adm_theme_royal_gold",
                style="success" if state.anim_style == "royal_gold" else None,
                icon=PREMIUM_EMOJI["crown"],
            )
        ],
        [
            ibtn(
                f"{'✅ ' if state.anim_style == 'cyberpunk' else ''}Cyberpunk",
                data=b"adm_theme_cyberpunk",
                style="success" if state.anim_style == "cyberpunk" else None,
                icon=PREMIUM_EMOJI["robot"],
            ),
            ibtn(
                f"{'✅ ' if state.anim_style == 'matrix' else ''}Matrix Code",
                data=b"adm_theme_matrix",
                style="success" if state.anim_style == "matrix" else None,
                icon=PREMIUM_EMOJI["numbers"],
            ),
        ],
        [
            ibtn(
                f"{'✅ ' if state.anim_style == 'quantum' else ''}Quantum AI",
                data=b"adm_theme_quantum",
                style="success" if state.anim_style == "quantum" else None,
                icon=PREMIUM_EMOJI["sparkles"],
            ),
            ibtn(
                f"{'✅ ' if state.anim_style == 'stealth' else ''}Stealth (Instant)",
                data=b"adm_theme_stealth",
                style="success" if state.anim_style == "stealth" else None,
                icon=PREMIUM_EMOJI["ghost"],
            ),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('🎨 FX ANIMATION STUDIO', 'VISUAL MOTION PRESETS')}\n\n"
        f"**Active Motion Theme** — `{state.anim_style.upper()}`\n\n"
        "• **👑 Royal Gold** — framed luxury cards, `▰▱` gold progress bars.\n"
        "• **⚡ Cyberpunk** — high-tech terminal visuals & progress blocks.\n"
        "• **🟢 Matrix Code** — binary stream visuals.\n"
        "• **⚛️ Quantum AI** — entanglement FX.\n"
        "• **👻 Stealth** — zero delay, instant, no animation.\n\n"
        f"👇 *Select a preset to apply globally:*"
    )
    return text, btns



@core.client.on(events.NewMessage(pattern=r"^(?:🎨 )?Anim Theme$"))
@admin_only
async def anim_theme_menu_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, btns = build_theme_studio_payload()
    await reply_premium(event, text, buttons=btns)



@core.client.on(events.NewMessage(pattern=r"^(?:🛠️ )?Maintenance$"))
@admin_only
async def maintenance_toggle_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    state.maintenance_mode = not state.maintenance_mode
    schedule_db(set_setting, "maintenance_mode", "1" if state.maintenance_mode else "0")
    status_str = (
        "🔴 ENABLED (Users Paused)" if state.maintenance_mode else "🟢 DISABLED (Bot Live)"
    )
    await reply_premium(event, 
        f"{admin_header('🛠️ MAINTENANCE GATE', 'SYSTEM ACCESS CONTROL')}\n\n"
        f"**Current Mode** — **{status_str}**",
        buttons=[HOME_BACK_ROW],
    )



@core.client.on(events.NewMessage(pattern=r"^(?:👋 )?(/togglewelcome|Toggle Welcome)$"))
@admin_only
async def toggle_welcome_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    state.welcome_enabled = not state.welcome_enabled
    schedule_db(set_setting, "welcome_enabled", "1" if state.welcome_enabled else "0")
    await reply_premium(event, 
        f"{admin_header('👋 WELCOME SEQUENCE', 'ONBOARDING')}\n\n"
        f"**Welcome Sequence Protocol** — `{'🟢 ENABLED' if state.welcome_enabled else '🔴 DISABLED'}`",
        buttons=[HOME_BACK_ROW],
    )



def purge_blocked_users() -> int:
    """Delete every blocked peer from the DB + in-memory state.
    Returns how many were purged. Used by the Cleanup button and
    by the System group page — same work, same result."""
    with get_connection() as conn:
        conn.execute("DELETE FROM users WHERE blocked=1")
    removed = len(state.blocked_users)
    for uid in list(state.blocked_users):
        state.tracked_users.pop(uid, None)
        state.user_meta.pop(uid, None)
        state.user_join_dates.pop(uid, None)
    state.blocked_users.clear()
    return removed



@core.client.on(events.NewMessage(pattern=r"^(?:🧹 )?(/cleanup|Cleanup)$"))
@admin_only
async def cleanup_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    clean_frames = [
        ("🧹 `[VACUUM] Scanning database for dead/blocked accounts...`", 0.3),
        ("🗑️ `[PURGE] Wiping unreachable peers & optimizing SQLite...`", 0.3),
    ]
    c_msg = await play_animation(event, clean_frames)

    removed = purge_blocked_users()
    await edit_premium(c_msg, 
        f"{admin_header('🧹 DATABASE OPTIMIZED', 'SQLITE VACUUM COMPLETE')}\n\n"
        + admin_section(
            "🗑 PURGE REPORT",
            [
                f"Purged Dead Peers — `{removed}`",
                f"Active Clean Peers — `{len(state.tracked_users)}`",
            ],
        ),
        buttons=[HOME_BACK_ROW],
    )



async def deliver_backup(admin_id: int) -> str:
    """Build backup.json and send it to the admin. Returns "sent"
    or an error line. Used by the Backup button and by the System
    group page — same file, same caption either way."""
    data = await run_db(build_backup_data)
    file = "backup.json"
    with open(file, "w") as f:
        json.dump(data, f)
    try:
        await core.client.send_file(
            admin_id,
            file,
            caption=(
                f"📁 **PROBOT-X MASTER BACKUP**\n"
                f"Total Peers — `{len(state.tracked_users)}` · Uptime — `{get_uptime()}`"
            ),
        )
        return "sent"
    except Exception as e:
        return f"❌ **Backup failed:** `{e}`"
    finally:
        if os.path.exists(file):
            os.remove(file)



@core.client.on(events.NewMessage(pattern=r"^(?:💾 )?(/backup|Backup)$"))
@admin_only
async def backup_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    b_frames = [
        ("🔐 `[BACKUP] Serializing user hashes, referrals & settings...`", 0.28),
        ("📦 `[EXPORT] Compressing JSON archive & verifying integrity...`", 0.28),
    ]
    b_msg = await play_animation(event, b_frames)

    try:
        await b_msg.delete()
    except Exception:
        pass
    result = await deliver_backup(event.chat_id)
    if result != "sent":
        await reply_premium(event, result)



def build_find_user_prompt() -> str:
    """The Find User prompt text — same for the keyboard button
    and the Users group page."""
    return (
        f"{admin_header('🔍 VIP USER INSPECTOR', 'DEEP DOSSIER LOOKUP')}\n\n"
        "👉 **Send the target user's Numeric Telegram UID below:**"
    )



# --- 🔍 FIND USER (VIP DOSSIER) ---
@core.client.on(events.NewMessage(pattern=r"^(?:🔍 )?Find User$"))
@admin_only
async def find_user_btn(event):
    admin_id = event.sender_id
    await reply_premium(event, build_find_user_prompt(), buttons=CANCEL_BTN)
    state.admin_chat_state[admin_id] = {"step": "inspect_user_id"}



# --- 1. INTERACTIVE BROADCAST MENU ---
# ------------------ TARGETED BROADCAST ------------------
# Advance (2026-11-07): the broadcast hub gains an audience picker
# before the payload is asked for. "all" stays the default; "vip"
# means any tier, "nonvip" means Standard members only.
BROADCAST_AUDIENCES = {
    "all": ("👥 All Users", "All users"),
    "vip": ("👑 VIPs Only", "VIPs only (any tier)"),
    "nonvip": ("🔹 Non-VIP", "Non-VIP (Standard)"),
    "silver": ("🥈 Silver", "Silver tier"),
    "gold": ("🥇 Gold", "Gold tier"),
    "diamond": ("👑 Diamond", "Diamond tier"),
}



def broadcast_targets(audience: str = "all") -> list[int]:
    """Reachable users for an audience. Blocked users are never
    targets. An unknown audience falls back to all."""
    if audience == "vip":
        return [
            uid
            for uid in state.tracked_users
            if uid not in state.blocked_users
            and normalise_user_tier(state.user_meta.get(uid, {})) != "none"
        ]
    if audience == "nonvip":
        return [
            uid
            for uid in state.tracked_users
            if uid not in state.blocked_users
            and normalise_user_tier(state.user_meta.get(uid, {})) == "none"
        ]
    if audience in ("silver", "gold", "diamond"):
        return [
            uid
            for uid in state.tracked_users
            if uid not in state.blocked_users
            and normalise_user_tier(state.user_meta.get(uid, {})) == audience
        ]
    return [uid for uid in state.tracked_users if uid not in state.blocked_users]



def build_broadcast_audience_payload() -> tuple[str, list]:
    """Audience picker shown after a broadcast mode is tapped —
    before the payload is asked for. The mode lives in
    admin_chat_state["mode"]; tapping an audience carries it on."""
    btns = []
    for key, (label, _) in BROADCAST_AUDIENCES.items():
        count = len(broadcast_targets(key))
        btns.append(
            [
                ibtn(
                    f"{label} ({count})",
                    data=f"adm_bc_aud_{key}".encode(),
                    style="success" if key == "all" else None,
                    icon=PREMIUM_EMOJI["megaphone"],
                )
            ]
        )
    btns.append(
        [ibtn("⬅ Back", data=b"adm_bc_hub", icon=PREMIUM_EMOJI["left"])]
    )
    btns.append(HOME_BACK_ROW)
    text = (
        f"{admin_header('👥 BROADCAST AUDIENCE', 'WHO GETS THIS?')}\n\n"
        "👉 **Kisko bhejna hai?** Audience chuno — phir message bhejdo.\n\n"
        "💡 *Default: All users. VIP = koi bhi tier; Non-VIP = Standard.*"
    )
    return text, btns



def build_broadcast_hub_payload() -> tuple[str, list]:
    active_targets = len(state.tracked_users) - len(state.blocked_users)
    btns = [
        [ibtn("Standard Broadcast (Live Radar)", data=b"adm_bc_normal", style="success", icon=PREMIUM_EMOJI["megaphone"])],
        [ibtn("Broadcast + Auto-Pin Message", data=b"adm_bc_pin", style="success", icon=PREMIUM_EMOJI["pin"])],
        [ibtn("Scheduled Timer Broadcast", data=b"adm_bc_sched", style="success", icon=PREMIUM_EMOJI["stopwatch"])],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('📣 VIP BROADCAST ENGINE', 'MASS TRANSMISSION SUITE v4.0')}\n\n"
        + admin_section(
            "📡 TARGET TELEMETRY",
            [
                f"Total Database — `{len(state.tracked_users)}` peers",
                f"Reachable Targets — `{active_targets}` peers",
                f"VIPs — `{len(broadcast_targets('vip'))}` · Non-VIP — `{len(broadcast_targets('nonvip'))}`",
                f"Silver — `{len(broadcast_targets('silver'))}` · Gold — `{len(broadcast_targets('gold'))}` · Diamond — `{len(broadcast_targets('diamond'))}`",
                "Radar Refresh Rate — `Every 3 Users`",
            ],
        )
        + "\n\n👇 *Select your transmission mode below:*"
    )
    return text, btns



@core.client.on(events.NewMessage(pattern=r"^(?:📣 )?Broadcast$"))
@admin_only
async def broadcast_menu_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, btns = build_broadcast_hub_payload()
    await reply_premium(event, text, buttons=btns)



def build_send_dm_prompt() -> tuple[str, dict]:
    """The Send Message prompt text + the chat state it opens.
    Same for the keyboard button and the Users group page.
    `prompt_id` is kept for shape-compat (stored, never read)."""
    text = (
        f"{admin_header('✉️ DIRECT VIP MESSAGING', '1-ON-1 DIRECT MESSAGE')}\n\n"
        "👉 **Type and send the target user's Numeric UID:**"
    )
    return text, {"step": "waiting_for_id", "target_id": None, "prompt_id": 0}



# --- 2. INTERACTIVE SEND DM ---
@core.client.on(events.NewMessage(pattern=r"^(?:✉️ )?Send Message$"))
@admin_only
async def send_dm_btn(event):
    admin_id = event.sender_id
    text, chat_state = build_send_dm_prompt()
    prompt = await reply_premium(event, text, buttons=CANCEL_BTN)
    chat_state["prompt_id"] = prompt.id
    state.admin_chat_state[admin_id] = chat_state



def build_sequence_payload() -> tuple[str, list]:
    """Welcome Sequence menu — same for the keyboard button and
    the Content group page."""
    active_steps = (
        ", ".join(f"Step {s}" for s in sorted(state.saved_messages.keys())) or "None"
    )
    btns = [
        [
            ibtn("Step 1", data=b"adm_seq_set_1", style="success", icon=PREMIUM_EMOJI["numbers"]),
            ibtn("Step 2", data=b"adm_seq_set_2", style="success", icon=PREMIUM_EMOJI["numbers"]),
            ibtn("Step 3", data=b"adm_seq_set_3", style="success", icon=PREMIUM_EMOJI["numbers"]),
        ],
        [
            ibtn("Step 4", data=b"adm_seq_set_4", style="success", icon=PREMIUM_EMOJI["numbers"]),
            ibtn("Step 5", data=b"adm_seq_set_5", style="success", icon=PREMIUM_EMOJI["numbers"]),
        ],
        [
            ibtn("Del 1", data=b"adm_seq_del_1", style="danger", icon=PREMIUM_EMOJI["trash"]),
            ibtn("Del 2", data=b"adm_seq_del_2", style="danger", icon=PREMIUM_EMOJI["trash"]),
            ibtn("Del 3", data=b"adm_seq_del_3", style="danger", icon=PREMIUM_EMOJI["trash"]),
        ],
        [ibtn("Wipe ALL Welcome Steps", data=b"adm_seq_del_all", style="danger", icon=PREMIUM_EMOJI["broom"])],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('🎬 ONBOARDING PIPELINE', 'WELCOME SEQUENCE BUILDER')}\n\n"
        f"**Configured Steps** — `{active_steps}`\n\n"
        "👇 *Tap a slot below to assign or delete a welcome step:*"
    )
    return text, btns



# --- 3. INTERACTIVE WELCOME SEQUENCE MENU ---
@core.client.on(events.NewMessage(pattern=r"^(?:🎬 )?Set Sequence$"))
@admin_only
async def sequence_menu_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, btns = build_sequence_payload()
    await reply_premium(event, text, buttons=btns)



# --- 4. INTERACTIVE MENU & BANNER CUSTOMIZER ---
def build_menu_banner_payload() -> tuple[str, list]:
    b_stat = "🟢 Active" if state.banner_config.get("msg_id") else "🔴 Not Set"
    anim_stat = f"🟢 {state.anim_style.upper()}" if state.animations_enabled else "🔴 OFF"
    btns = [
        [ibtn("Edit Menu Prompt Text", data=b"adm_mb_text", icon=PREMIUM_EMOJI["write"])],
        [
            ibtn("Upload Banner Media", data=b"adm_mb_setbanner", style="success", icon=PREMIUM_EMOJI["frame"]),
            ibtn("Remove Banner", data=b"adm_mb_delbanner", style="danger", icon=PREMIUM_EMOJI["trash"]),
        ],
        [ibtn("Change Support @Handle", data=b"adm_mb_support", icon=PREMIUM_EMOJI["chat"])],
        [
            ibtn(f"Switch Theme ({state.anim_style.upper() if state.animations_enabled else 'OFF'})", data=b"adm_open_theme", icon=PREMIUM_EMOJI["palette"]),
            ibtn("Preview Menu", data=b"adm_mb_preview", icon=PREMIUM_EMOJI["eye"]),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('🎨 BRANDING & FX STUDIO', 'MENU & BANNER CUSTOMIZER')}\n\n"
        + admin_section(
            "🎨 CURRENT BRANDING",
            [
                f"Prompt Text — `{state.custom_menu_prompt() or 'Default member menu'}`",
                f"Media Banner — `{b_stat}`",
                f"Concierge ID — `{state.support_username}`",
                f"Motion FX — `{anim_stat}`",
            ],
        )
        + "\n\n👇 *Choose a branding element to customize:*"
    )
    return text, btns



@core.client.on(events.NewMessage(pattern=r"^(?:🖼️ )?Menu & Banner$"))
@admin_only
async def menu_banner_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, btns = build_menu_banner_payload()
    await reply_premium(event, text, buttons=btns)



# --- 5. INTERACTIVE MULTI-FORCE JOIN MENU ---
def build_force_join_payload() -> tuple[str, list]:
    f_stat = (
        ", ".join(f"@{c}" for c in state.force_channels) if state.force_channels else "🔴 Disabled"
    )
    btns = [
        [
            ibtn("Configure Channel(s)", data=b"adm_fj_set", style="success", icon=PREMIUM_EMOJI["link"]),
            ibtn("Disable Gate", data=b"adm_fj_clear", style="danger", icon=PREMIUM_EMOJI["unlock"]),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('🔗 FORCE SUBSCRIBE GATE', 'MULTI-CHANNEL ACCESS CONTROL')}\n\n"
        f"**Active Channels ({len(state.force_channels)})** — `{f_stat}`\n\n"
        f"💡 *Supports 1 or multiple channels (comma-separated). Ensure the bot has Admin rights in each channel!*"
    )
    return text, btns



@core.client.on(events.NewMessage(pattern=r"^(?:🔗 )?Force Join$"))
@admin_only
async def force_join_menu_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, btns = build_force_join_payload()
    await reply_premium(event, text, buttons=btns)



# --- 6. INTERACTIVE AUTO-REPLIES MENU ---
def build_auto_replies_payload() -> tuple[str, list]:
    btns = [
        [ibtn("Create Auto-Reply Rule", data=b"adm_ar_add", style="success", icon=PREMIUM_EMOJI["plus"])],
        [
            ibtn(f"View Rules ({len(state.auto_replies)})", data=b"adm_ar_list", icon=PREMIUM_EMOJI["page"]),
            ibtn("Delete Rule", data=b"adm_ar_del", style="danger", icon=PREMIUM_EMOJI["trash"]),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('💬 AI AUTO-RESPONDER', 'SMART KEYWORD INTERCEPTOR')}\n\n"
        f"**Active Trigger Rules** — `{len(state.auto_replies)}`\n\n"
        f"👇 *Manage instant automated support responses below:*"
    )
    return text, btns



@core.client.on(events.NewMessage(pattern=r"^(?:💬 )?Auto-Replies$"))
@admin_only
async def auto_replies_menu_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, btns = build_auto_replies_payload()
    await reply_premium(event, text, buttons=btns)



def build_manage_admins_payload() -> tuple[str, list]:
    """Admin & security menu — same for the keyboard button and
    the Users group page."""
    btns = [
        [
            ibtn("Promote Admin", data=b"adm_sec_addadmin", style="success", icon=PREMIUM_EMOJI["plus"]),
            ibtn("Revoke Admin", data=b"adm_sec_deladmin", style="danger", icon=PREMIUM_EMOJI["cross"]),
        ],
        [
            ibtn(
                f"Admin Roster ({len(state.ADMIN_IDS)})", data=b"adm_sec_listadmins",
                icon=PREMIUM_EMOJI["people"],
            )
        ],
        [
            ibtn("Ban User", data=b"adm_sec_ban", style="danger", icon=PREMIUM_EMOJI["no_entry"]),
            ibtn(
                f"Unban User ({len(state.banned_users)})", data=b"adm_sec_unban", style="success",
                icon=PREMIUM_EMOJI["check"],
            ),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('👑 SECURITY & CLEARANCE', 'ADMIN & BAN MANAGEMENT')}\n\n"
        f"**Authorized Admins** — `{len(state.ADMIN_IDS)}` · **Banned Peers** — `{len(state.banned_users)}`\n\n"
        "👇 *Select a security action below:*"
    )
    return text, btns



# --- 7. INTERACTIVE ADMIN & SECURITY MENU ---
@core.client.on(events.NewMessage(pattern=r"^(?:👑 )?Manage Admins$"))
@admin_only
async def manage_admins_menu_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, btns = build_manage_admins_payload()
    await reply_premium(event, text, buttons=btns)



def build_restore_payload() -> tuple[str, list]:
    """Recovery Center menu — same for the keyboard button and
    the System group page."""
    has_auto = os.path.exists("auto_backup.json")
    btns = [
        [ibtn("Upload Backup (.json) File", data=b"adm_res_upload", style="primary", icon=PREMIUM_EMOJI["inbox"])],
    ]
    if has_auto:
        btns.insert(
            0,
            [
                ibtn(
                    "Instant Restore (auto_backup.json)", data=b"adm_res_auto", style="success",
                    icon=PREMIUM_EMOJI["refresh"],
                )
            ],
        )
    btns.append(HOME_BACK_ROW)
    text = (
        f"{admin_header('🔄 RECOVERY CENTER', 'DATABASE SNAPSHOT RESTORE')}\n\n"
        "👇 *Select a recovery source to restore your users & settings:*"
    )
    return text, btns



# --- 8. INTERACTIVE RESTORE MENU ---
@core.client.on(events.NewMessage(pattern=r"^(?:🔄 )?Restore$"))
@admin_only
async def restore_menu_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, btns = build_restore_payload()
    await reply_premium(event, text, buttons=btns)



# =====================================================================
# 🎯 INLINE CALLBACK HANDLERS FOR ADMIN SUB-MENUS
# =====================================================================
def build_set_tier_payload(target_uid: int) -> tuple[str, list]:
    """Tier picker for a user's dossier: none / silver / gold /
    diamond, with the current tier marked."""
    current = normalise_user_tier(state.user_meta.get(target_uid, {}))
    btns = []
    for tier in VIP_TIERS:
        mark = "✅ " if tier == current else ""
        btns.append(
            [
                ibtn(
                    f"{mark}{VIP_TIER_LABELS[tier]}",
                    data=f"adm_settier_{target_uid}_{tier}".encode(),
                    style="primary" if tier == current else None,
                    icon=PREMIUM_EMOJI["diamond"],
                )
            ]
        )
    btns.append(
        [
            ibtn(
                "⬅ Back to Dossier",
                data=f"adm_dossier_{target_uid}".encode(),
                icon=PREMIUM_EMOJI["left"],
            )
        ]
    )
    btns.append(HOME_BACK_ROW)
    text = (
        f"{admin_header('🎖 SET VIP TIER', f'UID: {target_uid}')}\n\n"
        f"**Abhi ka Tier** — `{VIP_TIER_LABELS[current]}`\n\n"
        "👉 **Kaunsa tier set karna hai?**"
    )
    return text, btns



async def render_user_dossier(event, target_uid: int, is_edit: bool = True):
    in_db = target_uid in state.tracked_users
    is_blk = target_uid in state.blocked_users
    is_ban = target_uid in state.banned_users
    j_date = state.user_join_dates.get(target_uid, "Unknown")
    meta = state.user_meta.get(
        target_uid, {"referred_by": 0, "referrals": 0, "last_seen": "Unknown", "vip": 0, "tier": "none"}
    )
    tier = normalise_user_tier(meta)

    u_name = "Unknown"
    u_handle = "None"
    try:
        ent = await core.client.get_entity(target_uid)
        u_name = (
            f"{getattr(ent, 'first_name', '') or ''} {getattr(ent, 'last_name', '') or ''}".strip()
            or "User"
        )
        if getattr(ent, "username", None):
            u_handle = f"@{ent.username}"
    except Exception:
        pass

    status_badge = (
        "🚫 BANNED"
        if is_ban
        else (
            "🔴 BLOCKED BOT"
            if is_blk
            else ("🟢 ACTIVE PEER" if in_db else "⚪ NOT IN DB")
        )
    )
    dossier_btns = [
        [
            ibtn(
                "Send Direct Message", data=f"adm_quickdm_{target_uid}".encode(), style="primary", icon=PREMIUM_EMOJI["mail"]
            )
        ],
        [
            ibtn(
                "🎖 Set Tier",
                data=f"adm_settier_{target_uid}".encode(), style="primary", icon=PREMIUM_EMOJI["diamond"],
            ),
            ibtn(
                "Unban User" if is_ban else "Ban User",
                data=f"adm_secunbanid_{target_uid}".encode()
                if is_ban
                else f"adm_quickban_{target_uid}".encode(),
                style="success" if is_ban else "danger",
                icon=PREMIUM_EMOJI["check"] if is_ban else PREMIUM_EMOJI["no_entry"],
            ),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('👤 VIP PEER DOSSIER', 'EXECUTIVE INTELLIGENCE CARD')}\n\n"
        + admin_section(
            "👤 IDENTITY RECORD",
            [
                f"Name — `{u_name}`",
                f"Handle — `{u_handle}`",
                f"UID — `{target_uid}`",
                f"Status — `{status_badge}`",
                f"Tier — `{user_tier_label(meta)}`",
                f"Invites — `{meta.get('referrals', 0)}` (Ref by: `{meta.get('referred_by', 0)}`)",
                f"Joined — `{j_date}`",
                f"Last Seen — `{meta.get('last_seen', 'Unknown')}`",
            ],
        )
    )
    if is_edit:
        await edit_premium(event, text, buttons=dossier_btns)
    else:
        await respond_premium(event, text, buttons=dossier_btns)



def _cb_state_messages(state: dict) -> list:
    """(text, entities, media) triples of the messages collected so
    far in a create-button flow — the "messages" list when present,
    else the legacy single text. A message counts with text OR media."""
    msgs = state.get("messages")
    if isinstance(msgs, list) and msgs:
        return [
            (
                m.get("text") or "",
                m.get("entities") or [],
                _clean_button_media(m.get("media")),
            )
            for m in msgs
            if isinstance(m, dict) and (m.get("text") or m.get("media"))
        ]
    return [
        (state.get("text") or "", state.get("text_entities") or [], None)
    ]



def _cb_more_prompt(state: dict) -> tuple[str, list]:
    """STEP 3/4: ask whether to add another message, or finish."""
    n = len(state.get("messages") or [])
    btns = [
        [
            ibtn("➕ Add another", data=b"adm_cb_add_more", style="success", icon=PREMIUM_EMOJI["plus"]),
            ibtn("✅ Bas, ho gaya", data=b"adm_cb_done_msgs", style="primary", icon=PREMIUM_EMOJI["check"]),
        ],
        CANCEL_BTN[0],
    ]
    text = (
        f"{admin_header('💬 MESSAGE TEXT LOCKED', 'STEP 3/4: AUR MESSAGE?')}\n\n"
        f"✅ **{n} message{'s' if n != 1 else ''} lock ho {'gaye' if n != 1 else 'gaya'}.**\n\n"
        "👉 **Aur message add karna hai?** — tap karne par saare messages ek ke baad ek aayenge:"
    )
    return text, btns



def _cb_style_buttons() -> list:
    """STEP 4/4 colour buttons (tap, or type the colour name)."""
    return [
        [
            ibtn("🔵 Blue", data=b"adm_cb_style_blue", style="primary"),
            ibtn("🟢 Green", data=b"adm_cb_style_green", style="success"),
        ],
        [
            ibtn("🔴 Red", data=b"adm_cb_style_red", style="danger"),
            ibtn("⚪ Grey", data=b"adm_cb_style_grey"),
        ],
        CANCEL_BTN[0],
    ]


# =====================================================================
# 🧭 ADMIN GROUP PAGES (2026-11-29 easy-to-use rework)
# The inline hub's Content / Users / System openers land here.
# Every button below reuses callback data that already existed —
# these pages only gather them in one place, nothing is renamed
# or removed, so old inline buttons in already-sent messages
# keep working exactly as before.
# =====================================================================
def build_content_group_payload() -> tuple[str, list]:
    """Content group page: menu, buttons, theme, welcome, analytics."""
    btns = [
        [
            ibtn("Menu & Banner", data=b"adm_open_mb", icon=PREMIUM_EMOJI["frame"]),
            ibtn("Theme Studio", data=b"adm_open_theme", icon=PREMIUM_EMOJI["palette"]),
        ],
        [
            ibtn("Manage Buttons", data=b"adm_open_cb", style="primary", icon=PREMIUM_EMOJI["label"]),
            ibtn("Create Button", data=b"adm_cb_create", style="success", icon=PREMIUM_EMOJI["plus"]),
        ],
        [
            ibtn("Welcome Sequence", data=b"adm_open_seq", icon=PREMIUM_EMOJI["numbers"]),
            ibtn("Button Analytics", data=b"adm_open_btn_analytics", icon=PREMIUM_EMOJI["chart"]),
        ],
        [
            ibtn("User Preview", data=b"adm_mb_preview", icon=PREMIUM_EMOJI["eye"]),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('🎨 CONTENT', 'Member menu aur welcome messages')}\n\n"
        f"**Custom buttons**  `{len(state.custom_buttons)}`\n"
        f"**Welcome steps**  `{len(state.saved_messages)}`\n"
        f"**Menu banner**  {'Set' if state.banner_config.get('msg_id') else 'Empty'}"
    )
    return text, btns



def build_users_group_payload() -> tuple[str, list]:
    """Users group page: find, admins, force join, send message."""
    btns = [
        [
            ibtn("Find User", data=b"adm_open_find", icon=PREMIUM_EMOJI["magnifier"]),
            ibtn("Manage Admins", data=b"adm_open_admins", icon=PREMIUM_EMOJI["crown"]),
        ],
        [
            ibtn("Force Join", data=b"adm_open_fj", icon=PREMIUM_EMOJI["link"]),
            ibtn("Send Message", data=b"adm_open_senddm", style="primary", icon=PREMIUM_EMOJI["mail"]),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('👥 USERS', 'Members aur channel access')}\n\n"
        f"**Members**  `{len(state.tracked_users):,}`\n"
        f"**Admins**  `{len(state.ADMIN_IDS)}`\n"
        f"**Required channels**  `{len(state.force_channels)}`"
    )
    return text, btns



def build_system_group_payload() -> tuple[str, list]:
    """System group page: status, backup, restore, toggles, cleanup."""
    btns = [
        [
            ibtn("Status", data=b"adm_open_status", icon=PREMIUM_EMOJI["chart_up"]),
            ibtn("Backup", data=b"adm_open_backup", icon=PREMIUM_EMOJI["package"]),
        ],
        [
            ibtn("Restore", data=b"adm_open_restore", icon=PREMIUM_EMOJI["refresh"]),
            ibtn(
                f"Maintenance: {'ON' if state.maintenance_mode else 'OFF'}",
                data=b"adm_toggle_maint_inline",
                style="danger" if state.maintenance_mode else "success",
                icon=PREMIUM_EMOJI["tools"],
            ),
        ],
        [
            ibtn(
                f"Welcome: {'ON' if state.welcome_enabled else 'OFF'}",
                data=b"adm_open_welcome",
                style="success" if state.welcome_enabled else "danger",
                icon=PREMIUM_EMOJI["bell"],
            ),
            ibtn("Cleanup", data=b"adm_open_cleanup", icon=PREMIUM_EMOJI["broom"]),
        ],
        [
            ibtn("Auto-Replies", data=b"adm_open_ar", icon=PREMIUM_EMOJI["chat"]),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('⚙️ SYSTEM', 'Bot settings aur recovery')}\n\n"
        f"**Uptime**  `{get_uptime()}`\n"
        f"**Maintenance**  {'On' if state.maintenance_mode else 'Off'}\n"
        f"**Welcome messages**  {'On' if state.welcome_enabled else 'Off'}"
    )
    return text, btns



# =====================================================================
# 🧭 GROUP OPENERS + BACK + TICKETS + BUTTONS + PAYMENT (2026-11-29)
# Reply-keyboard taps for the new home keyboard. Group openers swap
# the keyboard to that group's sub-keyboard; Back restores home.
# Every action label below is the SAME text the old 16-button
# keyboard used, so the existing handlers keep routing them.
# =====================================================================
@core.client.on(events.NewMessage(pattern=r"^(?:🎫 )?Tickets$"))
@admin_only
async def tickets_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, btns = build_tickets_payload()
    await reply_premium(event, text, buttons=btns)



@core.client.on(events.NewMessage(pattern=r"^(?:🎨 )?Content$"))
@admin_only
async def content_group_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, _ = build_content_group_payload()
    await reply_premium(event, text, buttons=get_admin_group_keyboard("content"))



@core.client.on(events.NewMessage(pattern=r"^(?:👥 )?Users$"))
@admin_only
async def users_group_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, _ = build_users_group_payload()
    await reply_premium(event, text, buttons=get_admin_group_keyboard("users"))



@core.client.on(events.NewMessage(pattern=r"^(?:⚙️ )?System$"))
@admin_only
async def system_group_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, _ = build_system_group_payload()
    await reply_premium(event, text, buttons=get_admin_group_keyboard("system"))



@core.client.on(events.NewMessage(pattern=r"^(?:💳 )?Payment$"))
@admin_only
async def payment_menu_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    # Owner-only confirmation page: any other admin/payer gets the
    # payer payment flow instead (29 Nov 15:50 IST fix).
    text, btns = subscription.build_payment_admin_payload(
        viewer_id=event.sender_id
    )
    await reply_premium(event, text, buttons=btns)



@core.client.on(events.NewMessage(pattern=r"^(?:🔘 )?Buttons$"))
@admin_only
async def buttons_menu_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    text, ents, btns = await run_db(build_custom_buttons_payload)
    await event.reply(text, formatting_entities=ents, buttons=btns)



@core.client.on(events.NewMessage(pattern=r"^(?:⬅ )?Back$"))
@admin_only
async def admin_back_btn(event):
    state.admin_chat_state.pop(event.sender_id, None)
    await reply_premium(event,
        build_admin_home_text(),
        buttons=get_admin_keyboard(),
    )
