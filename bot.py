"""Sigma_Bro entrypoint (split from bot.py).

Thin facade: imports the submodules in handler-registration order,
defines main() and re-exports every public name the old monolithic
bot.py exposed, so `import bot` keeps working (see _FACADE below).
"""

import sys as _sys
import types as _types

import config
import state
import core
import emojis
import db
import ui
import tickets
import buttons
import dashboard
import handlers
import admin
import admin_router
import admin_slash
import subscription  # noqa: F401  (registers the sub_pay_* callback)
import chat
import asyncio
from dashboard import start_web
from db import init_db, load_from_db
from handlers import daily_button_analytics_digest, periodic_backup




# ------------------ MAIN ------------------
async def main():
    if (
        not config.BOT_TOKEN
        or config.API_ID == 0
        or not config.API_HASH
        or not state.ADMIN_IDS
        or state.ADMIN_IDS == [0]
    ):
        config.logger.error(
            "Missing config: set API_ID, API_HASH, BOT_TOKEN and ADMIN_IDS "
            "env vars (see .env.example) before starting."
        )
        raise SystemExit(1)
    await core.client.start(bot_token=config.BOT_TOKEN)
    me = await core.client.get_me()
    state.bot_username_cache = getattr(me, "username", "") or "bot"
    init_db()
    load_from_db()
    await start_web()
    asyncio.create_task(periodic_backup())
    asyncio.create_task(daily_button_analytics_digest())
    # Subscription reminders (2026-11-29): hourly self-check, at most
    # one reminder per day (3-day / 1-day / due / daily while overdue).
    asyncio.create_task(subscription.subscription_daily_check())
    config.logger.info(
        f"ProBot-X v4.0 Luxury Edition (@{state.bot_username_cache}) is online..."
    )
    await core.client.run_until_disconnected()



if __name__ == "__main__":
    try:
        core.client.loop.run_until_complete(main())
    except KeyboardInterrupt:
        config.logger.info("Bot stopped.")
    except Exception as e:
        config.logger.error(f"Fatal error: {e}")


# ---- compatibility facade (tests + external code use `bot.<name>`) ----
_FACADE = {
    "ADMIN_IDS": "state",
    "ADMIN_KB_LABELS": "ui",
    "ADMIN_RULE": "ui",
    "API_HASH": "config",
    "API_ID": "config",
    "BOT_TOKEN": "config",
    "BROADCAST_AUDIENCES": "admin",
    "BUTTON_STYLES": "emojis",
    "BUTTON_STYLE_BY_COLOUR": "emojis",
    "CANCEL_BTN": "ui",
    "DASHBOARD_TOKEN": "config",
    "DB_PATH": "config",
    "HOME_BACK_ROW": "ui",
    "IST": "config",
    "MYSQL_TABLES": "db",
    "PORT": "config",
    "PREMIUM_EMOJI": "emojis",
    "PREMIUM_PLACEHOLDERS": "emojis",
    "ROOT_ADMINS": "config",
    "SESSION_STRING": "config",
    "SPINNER_FRAMES": "ui",
    "START_TIME": "config",
    "VALID_COLOUR_NAMES": "emojis",
    "VERIFY_PAGE_HTML": "dashboard",
    "VIP_TIERS": "db",
    "VIP_TIER_LABELS": "db",
    "_BUTTON_ANALYTICS_BACKUP_DAYS": "db",
    "_BUTTON_MEDIA_KINDS": "db",
    "_MEDIA_KINDS_WITHOUT_CAPTION": "buttons",
    "_MEDIA_TAGS": "buttons",
    "_MYSQL_DDL": "db",
    "_MYSQL_POOL": "db",
    "_MYSQL_POOL_AUTOCOMMIT": "db",
    "_MYSQL_POOL_SIZE": "db",
    "_MYSQL_SESSION_CONFIGURED": "db",
    "_MySQLConnection": "db",
    "_MySQLCursor": "db",
    "_RESENDABLE_ENTITY_TYPES": "emojis",
    "_align_raw_to_plain": "emojis",
    "_apply_stored_button_entities": "buttons",
    "_bulk_execute": "db",
    "_cb_more_prompt": "admin",
    "_cb_state_messages": "admin",
    "_cb_style_buttons": "admin",
    "_char_to_utf16_offset": "emojis",
    "_classify_document": "buttons",
    "_clean_button_media": "db",
    "_configure_mysql_session": "db",
    "_cover_leading_plus": "emojis",
    "_ddl_col_def": "db",
    "_ddl_for": "db",
    "_doc_media_dict": "buttons",
    "_entities_overlap": "emojis",
    "_fetch_button_events": "buttons",
    "_get_mysql_pool": "db",
    "_ist_window_bounds": "buttons",
    "_media_tag": "buttons",
    "_mysql_config": "db",
    "_new_mysql_cursor": "db",
    "_normalise_button_messages": "buttons",
    "_parse_stored_window": "buttons",
    "_parse_window_dt": "buttons",
    "_record_button_click_db": "buttons",
    "_remap_entities_through_markdown": "emojis",
    "_reset_mysql_pool": "db",
    "_shift_and_merge_entities": "emojis",
    "_shift_entity_objects": "emojis",
    "_ticket_now": "tickets",
    "_ticket_row_to_dict": "db",
    "_translate_sql": "db",
    "_utc_iso": "db",
    "_utf16_len": "emojis",
    "_utf16_to_char_index": "emojis",
    "add_admin_slash": "admin_slash",
    "add_ticket_message": "tickets",
    "admin_callback_router": "admin_router",
    "admin_chat_state": "state",
    "admin_empty": "ui",
    "admin_header": "ui",
    "admin_msg_map": "state",
    "admin_only": "handlers",
    "admin_section": "ui",
    "anim_style": "state",
    "anim_theme_menu_btn": "admin",
    "animations_enabled": "state",
    "auto_replies": "state",
    "auto_replies_menu_btn": "admin",
    "backup_btn": "admin",
    "banned_users": "state",
    "banner_config": "state",
    "blocked_users": "state",
    "bot_username_cache": "state",
    "broadcast_cancel_flag": "state",
    "broadcast_menu_btn": "admin",
    "broadcast_slash": "admin_slash",
    "broadcast_targets": "admin",
    "build_admin_home_text": "handlers",
    "build_auto_replies_payload": "admin",
    "build_backup_data": "db",
    "build_broadcast_audience_payload": "admin",
    "build_broadcast_hub_payload": "admin",
    "build_button_analytics_digest": "buttons",
    "build_button_analytics_payload": "buttons",
    "build_button_click_detail_payload": "buttons",
    "build_custom_button_detail_payload": "buttons",
    "build_custom_button_rows": "buttons",
    "build_custom_buttons_payload": "buttons",
    "build_force_join_payload": "admin",
    "build_intercept_caption": "tickets",
    "build_menu_banner_payload": "admin",
    "build_set_tier_payload": "admin",
    "build_stats_payload": "admin",
    "build_theme_studio_payload": "admin",
    "build_ticket_detail_payload": "tickets",
    "build_tickets_payload": "tickets",
    "build_user_menu_rows": "handlers",
    "build_vip_lounge_card": "handlers",
    "button_icon_from_entities": "emojis",
    "button_is_live": "buttons",
    "button_name_render_entities": "emojis",
    "button_style": "emojis",
    "button_window_line": "buttons",
    "button_window_status": "buttons",
    "cancel_state_cmd": "admin_slash",
    "chat_action": "handlers",
    "check_rate_limit": "ui",
    "cleanup_btn": "admin",
    "click_stats": "state",
    "client": "core",
    "close_ticket": "tickets",
    "close_greeting_tickets": "tickets",
    "close_stale_tickets": "tickets",
    "create_button_slash": "admin_slash",
    "create_custom_button": "buttons",
    "create_ticket": "tickets",
    "custom_button_label": "buttons",
    "custom_button_tap": "handlers",
    "custom_buttons": "state",
    "daily_button_analytics_digest": "handlers",
    "dashboard_authorized": "dashboard",
    "del_admin_slash": "admin_slash",
    "del_auto_reply_slash": "admin_slash",
    "del_button_slash": "admin_slash",
    "delete_custom_button": "buttons",
    "drop_all_tables": "db",
    "edit_premium": "emojis",
    "entity_from_dict": "emojis",
    "entity_to_dict": "emojis",
    "execute_broadcast": "admin_router",
    "extract_entities_for_text": "emojis",
    "extract_media_reference": "buttons",
    "extract_message_entities": "emojis",
    "find_user_btn": "admin",
    "force_channels": "state",
    "force_join_menu_btn": "admin",
    "format_eta": "ui",
    "format_window_ist": "buttons",
    "get_admin_inline_hub": "handlers",
    "get_admin_keyboard": "handlers",
    "get_button_analytics": "buttons",
    "get_button_messages": "buttons",
    "get_connection": "db",
    "get_growth_metrics": "buttons",
    "get_open_ticket": "tickets",
    "get_setting": "db",
    "get_ticket": "tickets",
    "get_ticket_messages": "db",
    "get_unjoined_channels": "handlers",
    "get_uptime": "ui",
    "global_delete_cmd": "admin_slash",
    "handle_admin_chat_state": "admin_router",
    "health_json_handler": "dashboard",
    "ibtn": "emojis",
    "increment_button_clicks": "buttons",
    "increment_click": "db",
    "increment_click_async": "db",
    "init_db": "db",
    "is_greeting": "tickets",
    "is_user_joined": "handlers",
    "join_request": "handlers",
    "list_admins_slash": "admin_slash",
    "list_auto_replies_slash": "admin_slash",
    "list_button_click_events": "db",
    "list_buttons_slash": "admin_slash",
    "list_custom_buttons": "db",
    "list_support_tickets": "db",
    "list_tables": "db",
    "list_tickets": "tickets",
    "list_uid_submissions": "db",
    "load_from_db": "db",
    "logger": "config",
    "maintenance_mode": "state",
    "maintenance_toggle_btn": "admin",
    "make_bar": "ui",
    "manage_admins_menu_btn": "admin",
    "mark_user_blocked": "db",
    "media_to_input_file": "buttons",
    "menu_banner_btn": "admin",
    "mysql_enabled": "db",
    "normalise_user_tier": "db",
    "notify_admins_new_user": "handlers",
    "parse_admin_ids": "config",
    "parse_button_window": "buttons",
    "parse_createbutton_args": "buttons",
    "periodic_backup": "handlers",
    "pipe_part_starts": "emojis",
    "play_animation": "ui",
    "premium_emoji_id": "emojis",
    "premium_entities_for": "emojis",
    "prepare_button_text": "emojis",
    "preview_custom_button": "buttons",
    "preview_custom_button_multi": "buttons",
    "rate_limit_bucket": "state",
    "recently_welcomed": "state",
    "record_button_click": "buttons",
    "record_button_click_async": "buttons",
    "record_button_tap": "buttons",
    "remove_welcome_cooldown": "handlers",
    "render_button_message": "emojis",
    "render_premium": "emojis",
    "render_premium_with_name": "emojis",
    "render_text_with_button_entities": "buttons",
    "render_user_dossier": "admin",
    "reopen_ticket": "tickets",
    "reply_premium": "emojis",
    "resolve_custom_button": "buttons",
    "respond_premium": "emojis",
    "restore_from_dict": "db",
    "restore_menu_btn": "admin",
    "restore_slash": "admin_slash",
    "run_db": "db",
    "save_message_step": "db",
    "save_user": "db",
    "saved_messages": "state",
    "schedule_db": "db",
    "seamless_chat_handler": "chat",
    "send_dm_btn": "admin",
    "send_dm_manual": "admin_slash",
    "send_force_join_prompt": "handlers",
    "send_premium": "emojis",
    "send_user_menu": "handlers",
    "send_welcome_sequence": "handlers",
    "sequence_menu_btn": "admin",
    "set_auto_reply_slash": "admin_slash",
    "set_button_window": "buttons",
    "set_setting": "db",
    "set_user_tier": "db",
    "setmsg_slash": "admin_slash",
    "shift_entities": "emojis",
    "should_send_button_digest": "buttons",
    "start": "handlers",
    "start_web": "dashboard",
    "stats_btn_handler": "admin",
    "status_btn_handler": "admin",
    "submit_uid_handler": "dashboard",
    "support_username": "state",
    "table_columns": "db",
    "tickets_slash": "admin_slash",
    "toggle_welcome_btn": "admin",
    "tracked_users": "state",
    "ubtn": "emojis",
    "ui_divider": "ui",
    "ui_header": "ui",
    "user_chat_state": "state",
    "user_end_support_cb": "handlers",
    "user_join_dates": "state",
    "user_menu_text": "state",
    "user_meta": "state",
    "user_support_cb": "handlers",
    "user_tier_label": "db",
    "user_verify_force_join": "handlers",
    "user_vip_profile_cmd": "handlers",
    "usr_vip_back_cb": "handlers",
    "usr_vip_leaderboard_cb": "handlers",
    "validate_button_colour": "buttons",
    "validate_init_data": "dashboard",
    "verify_page_handler": "dashboard",
    "web_handler": "dashboard",
    "welcome_enabled": "state",
}
_IMPORTERS = {
    "ADMIN_KB_LABELS": ["admin_router", "chat"],
    "ADMIN_RULE": ["admin_router"],
    "BROADCAST_AUDIENCES": ["admin_router"],
    "BUTTON_STYLE_BY_COLOUR": ["buttons"],
    "CANCEL_BTN": ["admin", "admin_router"],
    "HOME_BACK_ROW": ["tickets", "buttons", "admin", "admin_router"],
    "PREMIUM_EMOJI": ["ui", "tickets", "buttons", "handlers", "admin", "admin_router", "chat"],
    "PREMIUM_PLACEHOLDERS": ["buttons"],
    "SPINNER_FRAMES": ["admin_router"],
    "VALID_COLOUR_NAMES": ["db", "buttons"],
    "VIP_TIERS": ["admin", "admin_router"],
    "VIP_TIER_LABELS": ["tickets", "admin", "admin_router"],
    "_MEDIA_KINDS_WITHOUT_CAPTION": ["handlers"],
    "_apply_stored_button_entities": ["admin_slash"],
    "_cb_more_prompt": ["admin_router"],
    "_cb_state_messages": ["admin_router"],
    "_cb_style_buttons": ["admin_router"],
    "_clean_button_media": ["buttons", "admin"],
    "_media_tag": ["admin_router"],
    "_shift_and_merge_entities": ["buttons"],
    "_shift_entity_objects": ["admin_router"],
    "_ticket_row_to_dict": ["tickets"],
    "_utc_iso": ["buttons", "dashboard"],
    "_utf16_len": ["buttons", "admin_router", "admin_slash"],
    "_utf16_to_char_index": ["buttons"],
    "add_ticket_message": ["chat"],
    "admin_empty": ["tickets", "buttons"],
    "admin_header": ["tickets", "buttons", "dashboard", "handlers", "admin", "admin_router"],
    "admin_only": ["admin", "admin_slash"],
    "admin_section": ["tickets", "buttons", "dashboard", "handlers", "admin", "admin_router"],
    "broadcast_targets": ["admin_router"],
    "build_admin_home_text": ["admin_router"],
    "build_auto_replies_payload": ["admin_router"],
    "build_backup_data": ["handlers", "admin"],
    "build_broadcast_audience_payload": ["admin_router"],
    "build_broadcast_hub_payload": ["admin_router"],
    "build_button_analytics_digest": ["handlers"],
    "build_button_analytics_payload": ["admin_router"],
    "build_button_click_detail_payload": ["admin_router"],
    "build_custom_button_detail_payload": ["admin_router"],
    "build_custom_button_rows": ["handlers"],
    "build_custom_buttons_payload": ["admin_router"],
    "build_force_join_payload": ["admin_router"],
    "build_intercept_caption": ["chat"],
    "build_menu_banner_payload": ["admin_router"],
    "build_set_tier_payload": ["admin_router"],
    "build_stats_payload": ["admin_router"],
    "build_theme_studio_payload": ["admin_router"],
    "build_ticket_detail_payload": ["admin_router"],
    "build_tickets_payload": ["admin_router", "admin_slash"],
    "button_icon_from_entities": ["admin_router", "admin_slash"],
    "button_name_render_entities": ["buttons"],
    "button_window_line": ["admin_router"],
    "button_window_status": ["handlers"],
    "check_rate_limit": ["chat"],
    "close_ticket": ["handlers", "admin_router"],
    "close_greeting_tickets": ["admin_router", "handlers"],
    "close_stale_tickets": ["handlers"],
    "create_custom_button": ["admin_router", "admin_slash"],
    "create_ticket": ["handlers", "chat"],
    "delete_custom_button": ["admin_router", "admin_slash"],
    "edit_premium": ["handlers", "admin", "admin_router", "chat"],
    "entity_from_dict": ["buttons"],
    "entity_to_dict": ["buttons"],
    "execute_broadcast": ["admin_slash"],
    "extract_entities_for_text": ["admin_router"],
    "extract_media_reference": ["admin_router"],
    "extract_message_entities": ["admin_slash"],
    "format_eta": ["admin_router"],
    "format_window_ist": ["handlers"],
    "get_admin_inline_hub": ["admin_router"],
    "get_button_messages": ["handlers", "admin_router", "admin_slash"],
    "get_connection": ["tickets", "buttons", "dashboard", "admin", "admin_router", "admin_slash"],
    "get_growth_metrics": ["dashboard", "handlers", "admin"],
    "get_open_ticket": ["handlers"],
    "get_setting": ["handlers"],
    "get_ticket_messages": ["tickets"],
    "get_uptime": ["dashboard", "handlers", "admin"],
    "ibtn": ["ui", "tickets", "buttons", "handlers", "admin", "admin_router", "chat"],
    "increment_click": ["handlers", "chat"],
    "increment_click_async": ["handlers", "chat"],
    "is_greeting": ["chat"],
    "list_custom_buttons": ["buttons", "admin_slash"],
    "make_bar": ["handlers", "admin", "admin_router"],
    "mark_user_blocked": ["handlers", "admin_router"],
    "media_to_input_file": ["handlers"],
    "normalise_user_tier": ["buttons", "handlers", "admin", "admin_router", "chat"],
    "parse_button_window": ["admin_router"],
    "parse_createbutton_args": ["admin_slash"],
    "pipe_part_starts": ["admin_slash"],
    "play_animation": ["handlers", "admin", "admin_router"],
    "premium_entities_for": ["handlers"],
    "prepare_button_text": ["admin_router", "admin_slash"],
    "preview_custom_button_multi": ["admin_router"],
    "record_button_click": ["handlers"],
    "record_button_click_async": ["handlers"],
    "render_button_message": ["buttons", "handlers"],
    "render_premium": ["buttons", "admin_slash"],
    "render_premium_with_name": ["admin_router", "admin_slash"],
    "render_text_with_button_entities": ["admin_router"],
    "render_user_dossier": ["admin_router"],
    "reopen_ticket": ["admin_router"],
    "reply_premium": ["handlers", "admin", "admin_router", "admin_slash", "chat"],
    "resolve_custom_button": ["admin_slash"],
    "respond_premium": ["handlers", "admin", "admin_router", "admin_slash"],
    "restore_from_dict": ["admin_router", "admin_slash"],
    "run_db": ["handlers", "admin"],
    "save_message_step": ["admin_router", "admin_slash"],
    "save_user": ["handlers", "admin_router", "admin_slash", "chat"],
    "schedule_db": ["handlers", "chat", "admin", "admin_router", "admin_slash"],
    "send_premium": ["dashboard", "handlers", "admin_router", "admin_slash", "chat"],
    "send_user_menu": ["admin_router"],
    "set_button_window": ["admin_router"],
    "set_setting": ["handlers", "admin", "admin_router"],
    "set_user_tier": ["admin_router"],
    "shift_entities": ["buttons", "admin_slash"],
    "should_send_button_digest": ["handlers"],
    "ubtn": ["handlers"],
    "ui_divider": ["admin_router"],
    "ui_header": ["handlers"],
    "advance_due_date": ["subscription"],
    "amount_due": ["subscription"],
    "amount_for_months": ["subscription"],
    "approve_pending_utr": ["subscription"],
    "build_month_choice_text": ["subscription"],
    "build_reminder_text": ["subscription"],
    "build_status_text": ["subscription"],
    "confirm_payment_sync": ["subscription"],
    "clear_pending_utr": ["subscription"],
    "get_subscription": ["subscription"],
    "is_suspended": ["subscription"],
    "is_suspended_for": ["subscription"],
    "is_utr_used": ["subscription"],
    "load_subscription_row": ["subscription"],
    "make_qr_png": ["subscription"],
    "mark_paid": ["subscription"],
    "match_famapp_receipt": ["subscription"],
    "months_overdue": ["subscription"],
    "paid_button": ["subscription"],
    "record_utr": ["subscription"],
    "reject_pending_utr": ["subscription"],
    "reminder_kind": ["subscription"],
    "resolve_payer_id": ["subscription"],
    "save_subscription": ["subscription"],
    "send_demo_to_owner": ["subscription"],
    "send_month_choice": ["subscription"],
    "send_subscription_reminder": ["subscription"],
    "set_pending_utr": ["subscription"],
    "subscription_daily_check": ["subscription"],
    "subscription_confirm_handler": ["dashboard"],
    "update_status": ["subscription"],
    "upi_string": ["subscription"],
    "utr_review_buttons": ["subscription"],
    "validate_utr": ["subscription"],
    "user_tier_label": ["handlers", "admin"],
    "validate_button_colour": ["admin_router"],
}


class _BotModule(_types.ModuleType):
    """Module subclass: attribute reads/writes delegate to the
    owning submodule, so `bot.<name>` behaves exactly like the
    old monolithic bot.py."""

    def __getattr__(self, name):
        mod = _FACADE.get(name)
        if mod is None:
            raise AttributeError(f"module 'bot' has no attribute {name!r}")
        return getattr(_sys.modules[mod], name)

    def __setattr__(self, name, value):
        mod = _FACADE.get(name)
        if mod is None:
            super().__setattr__(name, value)
        else:
            setattr(_sys.modules[mod], name, value)
            # keep every from-importer in sync: in the old
            # monolith there was one binding; a from-import
            # freezes the reference, so propagate the write.
            for _m in _IMPORTERS.get(name, ()): 
                setattr(_sys.modules[_m], name, value)

    def __dir__(self):
        return sorted(set(super().__dir__()) | set(_FACADE))


_sys.modules[__name__].__class__ = _BotModule
