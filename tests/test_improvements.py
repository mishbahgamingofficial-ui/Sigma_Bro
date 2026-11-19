"""Unit tests for the Sigma_Bro rebuild improvements and bug fixes.

Stdlib unittest only — no network, no Telegram login, no MySQL server
required. Covers every fix introduced in the clean rebuild.
"""
import asyncio
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("API_ID", "12345")
os.environ.setdefault("API_HASH", "testhash")
os.environ.setdefault("BOT_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("ADMIN_IDS", "111,222")
os.environ.setdefault("DASHBOARD_TOKEN", "test-dashboard-token")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

_TMP = tempfile.mkdtemp(prefix="sigma_bro_improvements_test_")
os.chdir(_TMP)

import bot  # noqa: E402
import config  # noqa: E402
import db  # noqa: E402
import emojis  # noqa: E402
import state  # noqa: E402
from telethon.errors import UserIsBlockedError  # noqa: E402
from telethon.tl.types import InputPeerUser  # noqa: E402


class TestConfigFailFast(unittest.IsolatedAsyncioTestCase):
    def test_env_int_handles_blank_and_invalid(self):
        with patch.dict(os.environ, {"API_ID": "", "PORT": "not-a-number"}):
            self.assertEqual(config._env_int("API_ID", 0), 0)
            self.assertEqual(config._env_int("PORT", 10000), 10000)
        with patch.dict(os.environ, {"API_ID": " 98765 "}):
            self.assertEqual(config._env_int("API_ID", 0), 98765)

    def test_validate_config_reports_exact_missing_keys(self):
        with (
            patch.object(config, "API_ID", 0),
            patch.object(config, "API_HASH", ""),
            patch.object(config, "BOT_TOKEN", ""),
        ):
            missing = config.validate_config([0])
        self.assertEqual(missing, ["API_ID", "API_HASH", "BOT_TOKEN", "ADMIN_IDS"])

    def test_validate_config_passes_when_complete(self):
        with (
            patch.object(config, "API_ID", 12345),
            patch.object(config, "API_HASH", "hash"),
            patch.object(config, "BOT_TOKEN", "123:ABC"),
        ):
            self.assertEqual(config.validate_config([111]), [])

    async def test_main_fails_fast_with_clear_error(self):
        with (
            patch.object(config, "API_ID", 0),
            patch.object(config, "BOT_TOKEN", ""),
            self.assertLogs("ProBotX", level="ERROR") as logs,
            self.assertRaises(SystemExit) as ctx,
        ):
            await bot.main()
        self.assertEqual(ctx.exception.code, 1)
        joined = "\n".join(logs.output)
        self.assertIn("API_ID", joined)
        self.assertIn("BOT_TOKEN", joined)


class TestVerifyPageJsSyntax(unittest.TestCase):
    def test_inline_script_has_balanced_braces_and_closed_go_handler(self):
        m = re.search(r"<script>(.*?)</script>", bot.VERIFY_PAGE_HTML, re.S)
        self.assertIsNotNone(m)
        js = m.group(1)
        # Ensure `go.onclick` handler is closed before `clear.onclick` is assigned.
        self.assertIn("};\ndocument.getElementById('clear').onclick", js)
        self.assertEqual(js.count("{"), js.count("}"))
        self.assertEqual(js.count("("), js.count(")"))


class TestMySQLSessionConfigUnit(unittest.TestCase):
    def test_pool_size_constant_and_physical_session_dedup(self):
        self.assertEqual(bot.MYSQL_POOL_SIZE, 5)
        executed = []

        class _FakeCur:
            def execute(self, sql):
                executed.append(sql)

            def close(self):
                pass

        class _FakePhysical:
            pass

        class _FakeWrapper:
            def __init__(self, phys):
                self._cnx = phys

        phys_conns = [_FakePhysical() for _ in range(bot.MYSQL_POOL_SIZE)]
        old_set = set(db._MYSQL_SESSION_CONFIGURED)
        db._MYSQL_SESSION_CONFIGURED.clear()
        try:
            with patch.object(db, "_new_mysql_cursor", return_value=_FakeCur()):
                # Borrow each physical connection twice via fresh wrappers
                for _round in range(2):
                    for phys in phys_conns:
                        db._configure_mysql_session(_FakeWrapper(phys))
            self.assertEqual(len(executed), bot.MYSQL_POOL_SIZE)
            self.assertEqual(len(db._MYSQL_SESSION_CONFIGURED), bot.MYSQL_POOL_SIZE)
            self.assertTrue(all("wait_timeout = 28800" in s for s in executed))
        finally:
            db._MYSQL_SESSION_CONFIGURED.clear()
            db._MYSQL_SESSION_CONFIGURED.update(old_set)


class TestBatchedTicketBackup(unittest.TestCase):
    def setUp(self):
        self._old_db = config.DB_PATH
        self._tmp_dir = tempfile.TemporaryDirectory()
        config.DB_PATH = Path(self._tmp_dir.name) / "tickets_batch.db"
        bot.init_db()

    def tearDown(self):
        config.DB_PATH = self._old_db
        self._tmp_dir.cleanup()

    def test_list_support_tickets_batches_messages_in_two_queries(self):
        for uid in (1001, 1002, 1003, 1004):
            t, _ = bot.create_ticket(uid)
            bot.add_ticket_message(t["id"], "user", f"hi from {uid}")
            bot.add_ticket_message(t["id"], "admin", f"reply to {uid}")

        query_count = 0
        orig_get_conn = db.get_connection

        class _CountingConn:
            def __init__(self, real):
                self._real = real

            def execute(self, *args, **kwargs):
                nonlocal query_count
                query_count += 1
                return self._real.execute(*args, **kwargs)

            def __enter__(self):
                self._real.__enter__()
                return self

            def __exit__(self, *args):
                return self._real.__exit__(*args)

        with patch.object(db, "get_connection", side_effect=lambda: _CountingConn(orig_get_conn())):
            tickets = db.list_support_tickets()

        self.assertEqual(len(tickets), 4)
        self.assertTrue(all(len(t["messages"]) == 2 for t in tickets))
        # Must be 2 queries total (tickets + messages), NOT 1 + 4 = 5.
        self.assertEqual(query_count, 2)


class TestWelcomeCooldownLeakFix(unittest.IsolatedAsyncioTestCase):
    async def test_cooldown_scheduled_even_on_user_blocked(self):
        uid = 999111
        state.recently_welcomed.discard(uid)
        state.blocked_users.discard(uid)
        state.banned_users.discard(uid)
        old_saved = dict(state.saved_messages)
        old_welcome = state.welcome_enabled
        state.welcome_enabled = True
        state.saved_messages[1] = {"type": "text", "text": "Welcome!"}
        scheduled = []

        async def _fake_cooldown(u):
            scheduled.append(u)
            state.recently_welcomed.discard(u)

        fake_user = SimpleNamespace(
            id=uid, is_bot=False, first_name="Test", last_name="", username=None
        )
        try:
            with (
                patch.object(
                    bot.client,
                    "get_input_entity",
                    new=AsyncMock(return_value=InputPeerUser(uid, 42)),
                ),
                patch("handlers.send_premium", new=AsyncMock(side_effect=UserIsBlockedError(request=None))),
                patch("handlers.remove_welcome_cooldown", side_effect=_fake_cooldown),
                patch("handlers.schedule_db"),
            ):
                await bot.send_welcome_sequence(fake_user)
                await asyncio.sleep(0)
            self.assertIn(uid, scheduled)
            self.assertNotIn(uid, state.recently_welcomed)
            self.assertIn(uid, state.blocked_users)
        finally:
            state.saved_messages.clear()
            state.saved_messages.update(old_saved)
            state.welcome_enabled = old_welcome
            state.blocked_users.discard(uid)
            state.recently_welcomed.discard(uid)


class TestRouterAndRestoreGuards(unittest.IsolatedAsyncioTestCase):
    async def test_bad_seq_callback_data_does_not_crash(self):
        for payload in (b"adm_seq_set_abc", b"adm_seq_del_xyz"):
            answers = []
            ev = SimpleNamespace(
                sender_id=111,
                data=payload,
                answer=AsyncMock(side_effect=lambda *a, **k: answers.append((a, k))),
            )
            await bot.admin_callback_router(ev)
            self.assertTrue(answers)
            self.assertTrue(answers[0][1].get("alert"))

    async def test_restore_slash_handles_none_download_path(self):
        replies = []
        rep = SimpleNamespace(
            file=SimpleNamespace(name="backup.json"),
            media=object(),
        )
        ev = SimpleNamespace(
            sender_id=111,
            is_reply=True,
            get_reply_message=AsyncMock(return_value=rep),
            reply=AsyncMock(side_effect=lambda *a, **k: replies.append(a)),
        )
        with patch.object(bot.client, "download_media", new=AsyncMock(return_value=None)):
            await bot.restore_slash(ev)
        self.assertTrue(replies)
        self.assertIn("could not download", replies[0][0].lower())


class TestAnalyticsAndEmojiPerf(unittest.TestCase):
    def test_digest_fetches_events_once(self):
        now = datetime(2026, 11, 19, 10, 0, tzinfo=config.IST).astimezone(timezone.utc)
        yday_ts = bot._utc_iso(now - timedelta(hours=20))
        calls = 0

        def _fake_fetch():
            nonlocal calls
            calls += 1
            return [(1, 999, "Alice", yday_ts)]

        with patch("buttons._fetch_button_events", side_effect=_fake_fetch):
            digest = bot.build_button_analytics_digest(now=now)
        self.assertIsNotNone(digest)
        self.assertEqual(calls, 1)

    def test_precompiled_placeholder_patterns_match_map(self):
        self.assertEqual(len(emojis._PLACEHOLDER_PATTERNS), len(emojis.PREMIUM_PLACEHOLDERS))
        ents = emojis.premium_entities_for("👑 Hello ✅")
        self.assertEqual(len(ents), 2)


if __name__ == "__main__":
    unittest.main()
