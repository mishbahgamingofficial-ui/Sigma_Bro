"""Tests for Sigma_Bro bot.py — stdlib unittest only.

No network, no Telegram login. Importing bot.py only builds the
Telethon client object; it never connects. Tests run in a temp dir so
the bot_session file and bot_data.db never land in the repo.
"""
import hashlib
import hmac
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from urllib.parse import quote

# Dummy env BEFORE importing bot (it reads env at import time).
os.environ.setdefault("API_ID", "12345")
os.environ.setdefault("API_HASH", "testhash")
os.environ.setdefault("BOT_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("ADMIN_IDS", "111,222")
os.environ.setdefault("DASHBOARD_TOKEN", "test-dashboard-token")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

_TMP = tempfile.mkdtemp(prefix="sigma_bro_test_")
os.chdir(_TMP)

import bot  # noqa: E402


def _signed_init_data(token, user, auth_date=None):
    pairs = {
        "auth_date": str(auth_date if auth_date is not None else int(time.time())),
        "user": json.dumps(user, separators=(",", ":")),
    }
    check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
    secret = hashlib.sha256(token.encode()).digest()
    digest = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return "&".join(
        f"{k}={quote(v, safe='')}"
        for k, v in list(pairs.items()) + [("hash", digest)]
    )


class TestPureHelpers(unittest.TestCase):
    def test_parse_admin_ids(self):
        self.assertEqual(bot.parse_admin_ids("111, 222"), [111, 222])
        self.assertEqual(bot.parse_admin_ids("111, junk, -3"), [111, -3])
        self.assertEqual(bot.parse_admin_ids(""), [])
        self.assertEqual(bot.parse_admin_ids("0"), [0])

    def test_get_uptime_and_format_eta(self):
        self.assertRegex(bot.get_uptime(), r"^\d+[dmh]")
        self.assertEqual(bot.format_eta(0), "Calculating...")
        self.assertEqual(bot.format_eta(-5), "Calculating...")
        self.assertEqual(bot.format_eta(90000), "Calculating...")
        self.assertEqual(bot.format_eta(90), "1m 30s")
        self.assertEqual(bot.format_eta(45), "45s")

    def test_ui_header(self):
        text = bot.ui_header("HELLO", "SUB")
        self.assertIn("HELLO", text)
        self.assertIn("SUB", text)

    def test_make_bar_clamps(self):
        self.assertEqual(bot.make_bar(150), "█" * 10)
        self.assertEqual(bot.make_bar(-10), "░" * 10)

    def test_check_rate_limit(self):
        bot.rate_limit_bucket.clear()
        uid = 999
        for _ in range(7):
            self.assertFalse(bot.check_rate_limit(uid))
        self.assertTrue(bot.check_rate_limit(uid))
        # Admins are exempt.
        self.assertFalse(bot.check_rate_limit(111))
        self.assertFalse(bot.check_rate_limit(111))
        bot.rate_limit_bucket.clear()


class TestForwardSystemRemoved(unittest.TestCase):
    def test_no_forward_system_strings(self):
        with open(os.path.join(REPO_ROOT, "bot.py"), encoding="utf-8") as f:
            src = f.read()
        for dead in [
            "button_forwards",
            "button_msgs",
            "send_button_forward",
            "add_button_config",
            "delete_button_config",
            "hack_button_handler",
            "prediction_button_handler",
            "adm_sbtn",
            "adm_cbtn",
            "set_btn_file",
            "ANIM_THEMES",
            "/setbutton",
            "/addbutton",
            "/clearbutton",
            "Set Button",
            "Clear Button",
        ]:
            self.assertNotIn(dead, src, f"leftover forward-system string: {dead}")

    def test_no_fake_accuracy_claims(self):
        with open(os.path.join(REPO_ROOT, "bot.py"), encoding="utf-8") as f:
            src = f.read()
        for fake in ["99.4%", "99.6%", "99.8%", "SHA-256", "instant winning signals"]:
            self.assertNotIn(fake, src, f"leftover fake claim: {fake}")

    def test_no_forward_attrs(self):
        self.assertFalse(hasattr(bot, "button_forwards"))
        self.assertFalse(hasattr(bot, "send_button_forward"))
        self.assertFalse(hasattr(bot, "hack_button_handler"))
        self.assertFalse(hasattr(bot, "prediction_button_handler"))


class TestDashboardAuth(unittest.IsolatedAsyncioTestCase):
    def _req(self, query=None, headers=None):
        return SimpleNamespace(query=query or {}, headers=headers or {})

    def test_authorized(self):
        self.assertFalse(bot.dashboard_authorized(self._req()))
        self.assertFalse(bot.dashboard_authorized(self._req({"token": "wrong"})))
        self.assertTrue(
            bot.dashboard_authorized(self._req({"token": "test-dashboard-token"}))
        )
        self.assertTrue(
            bot.dashboard_authorized(
                self._req({}, {"X-Dashboard-Token": "test-dashboard-token"})
            )
        )

    async def test_health_is_minimal(self):
        resp = await bot.health_json_handler(None)
        self.assertEqual(resp.status, 200)
        data = json.loads(resp.text)
        self.assertEqual(set(data.keys()), {"status", "uptime"})
        self.assertEqual(data["status"], "ok")

    async def test_dashboard_requires_token(self):
        resp = await bot.web_handler(self._req())
        self.assertEqual(resp.status, 401)
        resp = await bot.web_handler(
            self._req({"token": "test-dashboard-token"})
        )
        self.assertEqual(resp.status, 200)
        self.assertIn("TELEMETRY", resp.text)

    async def test_dashboard_disabled_without_token(self):
        old = bot.DASHBOARD_TOKEN
        bot.DASHBOARD_TOKEN = ""
        try:
            resp = await bot.web_handler(
                self._req({"token": "test-dashboard-token"})
            )
            self.assertEqual(resp.status, 503)
        finally:
            bot.DASHBOARD_TOKEN = old

    async def test_verify_page_serves(self):
        resp = await bot.verify_page_handler(None)
        self.assertEqual(resp.status, 200)
        self.assertIn("/api/submit-uid", resp.text)


class TestInitDataValidation(unittest.TestCase):
    TOKEN = "123456:TESTTOKEN"
    USER = {"id": 999, "first_name": "Test", "username": "tester"}

    def test_valid(self):
        init_data = _signed_init_data(self.TOKEN, self.USER)
        self.assertEqual(bot.validate_init_data(init_data, self.TOKEN), self.USER)

    def test_tampered(self):
        init_data = _signed_init_data(self.TOKEN, self.USER).replace("999", "998")
        self.assertIsNone(bot.validate_init_data(init_data, self.TOKEN))

    def test_wrong_token(self):
        init_data = _signed_init_data(self.TOKEN, self.USER)
        self.assertIsNone(bot.validate_init_data(init_data, "other-token"))

    def test_expired_and_missing(self):
        old = _signed_init_data(
            self.TOKEN, self.USER, auth_date=int(time.time()) - 90000
        )
        self.assertIsNone(bot.validate_init_data(old, self.TOKEN))
        self.assertIsNone(bot.validate_init_data("", self.TOKEN))
        self.assertIsNone(bot.validate_init_data("auth_date=1", self.TOKEN))


class TestDatabase(unittest.TestCase):
    def test_init_db_tables(self):
        bot.init_db()
        with sqlite3.connect(str(bot.DB_PATH)) as conn:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        self.assertIn("uid_submissions", tables)
        self.assertIn("users", tables)
        self.assertNotIn("button_msgs", tables)

    def test_restore_ignores_old_forward_backup(self):
        bot.init_db()
        old_backup = {
            "tracked": {"999": 12345},
            "blocked": [],
            "banned": [],
            "join_dates": {"999": "2026-11-07"},
            "user_meta": {
                "999": {
                    "referred_by": 0,
                    "referrals": 2,
                    "last_seen": "2026-11-07",
                    "vip": 0,
                }
            },
            "messages": {},
            "button_forwards": {"hack": [{"msg_id": 1, "from_chat": 111}]},
            "welcome": True,
            "animations_enabled": True,
            "maintenance_mode": False,
            "anim_style": "royal_gold",
            "user_menu_text": "👇",
            "support_username": "@X",
            "force_channel": "[]",
            "banner_config": {"msg_id": 0, "chat_id": 0},
            "click_stats": {"prediction": 9, "hack": 5, "support": 3},
            "auto_replies": {},
            "db_admins": [],
        }
        bot.restore_from_dict(old_backup)
        self.assertEqual(bot.tracked_users, {999: 12345})
        # Old hack/prediction counters must not come back.
        self.assertNotIn("hack", bot.click_stats)
        self.assertNotIn("prediction", bot.click_stats)
        self.assertEqual(bot.click_stats.get("support"), 3)


if __name__ == "__main__":
    unittest.main()
