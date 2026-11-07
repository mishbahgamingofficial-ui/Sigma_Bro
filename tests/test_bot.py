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


class _FakeEvent:
    """Minimal stand-in for a Telethon event/message with .reply/.respond/.edit."""

    def __init__(self):
        self.calls = []

    async def reply(self, text, **kwargs):
        self.calls.append(("reply", text, kwargs))
        return text

    async def respond(self, text, **kwargs):
        self.calls.append(("respond", text, kwargs))
        return text

    async def edit(self, text, **kwargs):
        self.calls.append(("edit", text, kwargs))
        return text


class _FakeClient:
    def __init__(self):
        self.calls = []

    async def send_message(self, entity, text, **kwargs):
        self.calls.append((entity, text, kwargs))
        return text


class TestPremiumEmojis(unittest.TestCase):
    def test_map_has_real_ids_only(self):
        self.assertTrue(bot.PREMIUM_EMOJI)
        ids = list(bot.PREMIUM_EMOJI.values())
        self.assertEqual(len(ids), len(set(ids)), "duplicate document_id")
        for name, doc_id in bot.PREMIUM_EMOJI.items():
            self.assertIsInstance(doc_id, int)
            self.assertGreater(doc_id, 0, name)
        for name in bot.PREMIUM_PLACEHOLDERS.values():
            self.assertIn(name, bot.PREMIUM_EMOJI)

    def test_premium_emoji_id_fallback(self):
        self.assertEqual(
            bot.premium_emoji_id("crown"), 6052853159204757225
        )
        self.assertIsNone(bot.premium_emoji_id("no_such_emoji"))

    def test_premium_entities_for_offsets_are_utf16(self):
        ents = bot.premium_entities_for("👑 x 💎")
        self.assertEqual(len(ents), 2)
        # 👑 is 2 UTF-16 units; 💎 sits at offset 5.
        self.assertEqual((ents[0].offset, ents[0].length), (0, 2))
        self.assertEqual(ents[0].document_id, 6052853159204757225)
        self.assertEqual((ents[1].offset, ents[1].length), (5, 2))
        self.assertEqual(ents[1].document_id, 6053338597883386982)

    def test_premium_entities_for_variation_selector(self):
        ents = bot.premium_entities_for("ℹ️ help")
        self.assertEqual(len(ents), 1)
        self.assertEqual((ents[0].offset, ents[0].length), (0, 2))

    def test_premium_entities_for_unknown_emoji_is_empty(self):
        # No premium version exists for 🎬 — never invent one.
        self.assertEqual(bot.premium_entities_for("🎬 test"), [])
        self.assertEqual(bot.premium_entities_for("hello"), [])

    def test_render_premium_keeps_markdown(self):
        plain, ents = bot.render_premium("👑 **DIAMOND VIP** and `code`")
        self.assertEqual(plain, "👑 DIAMOND VIP and code")
        kinds = [type(e).__name__ for e in ents]
        self.assertIn("MessageEntityCustomEmoji", kinds)
        self.assertIn("MessageEntityBold", kinds)
        self.assertIn("MessageEntityCode", kinds)
        custom = [e for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"][0]
        self.assertEqual((custom.offset, custom.length), (0, 2))

    def test_render_premium_plain_text(self):
        self.assertEqual(bot.render_premium("hello"), ("hello", []))

    def test_render_premium_italic_left_literal(self):
        # Telethon's markdown parser leaves *italic* literal — same as
        # the bot rendered it before this change.
        plain, _ = bot.render_premium("*italic*")
        self.assertEqual(plain, "*italic*")


class TestPremiumSendHelpers(unittest.IsolatedAsyncioTestCase):
    async def test_reply_premium(self):
        event = _FakeEvent()
        await bot.reply_premium(event, "👑 **Hi**", buttons="B")
        method, text, kwargs = event.calls[0]
        self.assertEqual(method, "reply")
        self.assertEqual(text, "👑 Hi")
        self.assertEqual(kwargs["buttons"], "B")
        customs = [
            e
            for e in kwargs["formatting_entities"]
            if type(e).__name__ == "MessageEntityCustomEmoji"
        ]
        self.assertEqual(len(customs), 1)
        self.assertEqual(customs[0].document_id, 6052853159204757225)

    async def test_edit_premium(self):
        event = _FakeEvent()
        await bot.edit_premium(event, "💎 **VIP**")
        method, text, kwargs = event.calls[0]
        self.assertEqual(method, "edit")
        self.assertEqual(text, "💎 VIP")
        self.assertTrue(kwargs["formatting_entities"])

    async def test_send_premium(self):
        fake = _FakeClient()
        old = bot.client
        bot.client = fake
        try:
            await bot.send_premium(999, "📊 **Stats**")
        finally:
            bot.client = old
        entity, text, kwargs = fake.calls[0]
        self.assertEqual((entity, text), (999, "📊 Stats"))
        self.assertTrue(kwargs["formatting_entities"])


class TestButtonColourSystem(unittest.TestCase):
    PALETTE = {"🟢", "🔴", "🟡", "🔵", "🟣", "⚫", "⚪"}

    def test_palette(self):
        self.assertEqual(
            set(bot.BUTTON_COLOURS),
            {"go", "danger", "vip", "info", "settings", "admin", "neutral"},
        )
        self.assertEqual(set(bot.BUTTON_COLOURS.values()), self.PALETTE)

    def test_admin_keyboard_labels_are_colour_coded(self):
        for row in bot.get_admin_keyboard():
            for btn in row:
                self.assertIn(btn.button.text[0], self.PALETTE, btn.button.text)

    def test_admin_kb_labels_set(self):
        bare = {"panel", "menu", "admin"}
        for label in bot.ADMIN_KB_LABELS:
            self.assertTrue(
                label[0] in self.PALETTE or label in bare, label
            )

    def test_inline_hub_labels_are_colour_coded(self):
        for row in bot.get_admin_inline_hub():
            for btn in row:
                self.assertIn(btn.text[0], self.PALETTE, btn.text)

    def test_inline_hub_icons_are_real_ids(self):
        for row in bot.get_admin_inline_hub():
            for btn in row:
                icon = btn.style.icon if btn.style else None
                if icon is not None:
                    self.assertIn(icon, bot.PREMIUM_EMOJI.values())

    def test_source_button_labels(self):
        import re

        with open(os.path.join(REPO_ROOT, "bot.py"), encoding="utf-8") as f:
            src = f.read()
        found = 0
        for m in re.finditer(
            r'Button\.(?:inline|text|url)\(\s*(?:f)?"([^"]*)"', src
        ):
            label = m.group(1)
            core = re.sub(r"^\{[^}]*\}\s*", "", label)
            self.assertTrue(core, label)
            self.assertIn(core[0], self.PALETTE, label)
            found += 1
        self.assertGreater(found, 50, "expected most buttons scanned")
        for old in [
            '"📊 Stats"',
            '"🎧 Contact Support"',
            '"🏆 Top VIP Leaderboard"',
            '"🗑 Delete Rule"',
            '"🔓 Verify & Unlock VIP Access"',
        ]:
            self.assertNotIn(old, src)

    def test_no_reply_keyboard_icons(self):
        import re

        with open(os.path.join(REPO_ROOT, "bot.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIsNone(re.search(r"Button\.text\([^)]*icon=", src))


class TestWebButtonPalette(unittest.IsolatedAsyncioTestCase):
    def test_verify_page_buttons(self):
        html = bot.VERIFY_PAGE_HTML
        for cls in ("btn-primary", "btn-neutral", "btn-gold", "btn-danger"):
            self.assertIn(cls, html)
        self.assertIn(":hover", html)
        self.assertIn('id="go" class="btn btn-primary"', html)
        self.assertIn('id="clear" class="btn btn-neutral"', html)

    async def test_dashboard_buttons(self):
        resp = await bot.web_handler(
            SimpleNamespace(
                query={"token": "test-dashboard-token"}, headers={}
            )
        )
        self.assertEqual(resp.status, 200)
        for cls in ("btn-primary", "btn-gold", "btn-neutral"):
            self.assertIn(cls, resp.text)
        self.assertIn('href="/verify"', resp.text)
        self.assertIn('href="/health"', resp.text)
        self.assertIn(":hover", resp.text)
