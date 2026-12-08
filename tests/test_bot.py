"""Tests for Sigma_Bro bot.py — stdlib unittest only.

No network, no Telegram login. Importing bot.py only builds the
Telethon client object; it never connects. Tests run in a temp dir so
the bot_session file and bot_data.db never land in the repo.
"""
import asyncio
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
from unittest.mock import AsyncMock, patch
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


# The bot was split from one 8,439-line bot.py into modules (2026-11-07,
# branch modular-split). Source-scanning tests read every module, not
# just bot.py, so the guardrails still cover the whole codebase.
MODULE_FILES = [
    "config.py", "state.py", "core.py", "emojis.py", "db.py", "ui.py",
    "tickets.py", "buttons.py", "dashboard.py", "handlers.py", "admin.py",
    "admin_router.py", "admin_slash.py", "chat.py", "subscription.py",
    "bot.py",
]


def _read_all_sources(exclude=()):
    parts = []
    for name in MODULE_FILES:
        if name in exclude:
            continue
        with open(os.path.join(REPO_ROOT, name), encoding="utf-8") as f:
            parts.append(f.read())
    return "\n".join(parts)


def _signed_init_data(token, user, auth_date=None):
    pairs = {
        "auth_date": str(auth_date if auth_date is not None else int(time.time())),
        "user": json.dumps(user, separators=(",", ":")),
    }
    check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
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
        src = _read_all_sources()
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
        src = _read_all_sources()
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

    async def respond(self, text=None, **kwargs):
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

    def test_new_placeholders_render_premium(self):
        # The 2026-11-07 expansion (all 28 sets): fire, rocket, lock,
        # green/red status lights, gift, sparkles and brain all render
        # as animated custom emojis now.
        ents = bot.premium_entities_for("🔥 🚀 🔒 🟢 🔴 🎁 ✨ 🧠")
        self.assertEqual(len(ents), 8)
        self.assertEqual(
            [e.document_id for e in ents],
            [
                5424972470023104089,  # 🔥 NewsEmoji
                5195033767969839232,  # 🚀 FinanceEmoji
                5296369303661067030,  # 🔒 NewsEmoji
                5416081784641168838,  # 🟢 NewsEmoji
                5411225014148014586,  # 🔴 NewsEmoji
                5235826903490764103,  # 🎁 IslomjonAnimeEmoji
                6334867575217850170,  # ✨ peachgomaemoji
                5226639745106330551,  # 🧠 GameEmoji
            ],
        )

    def test_glowing_star_grin_check_mark_render_premium(self):
        # Live bug 2026-11-07 (screenshots 1:44-1:47 PM): 🌟/😁/✔️ had
        # verified IDs in the 28 resolved sets but were missing from
        # the map, so BUTTON NAME LOCKED showed a normal 🌟 for
        # "Mishri 🌟" and a tap showed a plain ✔️. All three now map
        # to the emoji_H_M pack (same pack as the crown).
        ents = bot.premium_entities_for("🌟 😁 ✔️")
        self.assertEqual(
            [(e.offset, e.length, e.document_id) for e in ents],
            [
                (0, 2, 6053312054985498098),  # 🌟
                (3, 2, 6055522532918828000),  # 😁
                (6, 2, 6055387696715537977),  # ✔️
            ],
        )
        # ✔ without the variation selector matches too (length 1).
        ents = bot.premium_entities_for("✔ ok")
        self.assertEqual(
            [(e.offset, e.length, e.document_id) for e in ents],
            [(0, 1, 6055387696715537977)],
        )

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


class TestButtonStyleSystem(unittest.TestCase):
    """Real coloured buttons (Telethon style=, like VerifyHub) — no dots."""

    DOTS = {"🟢", "🔴", "🟡", "🔵", "🟣", "⚫", "⚪"}

    # The verified premium custom-emoji set. ORIGINAL_34 came from
    # VerifyHub's bot.py (each ID verified with getCustomEmojiStickers
    # 2026-11-06). NEW_38 were resolved 2026-11-07 from all 24
    # user-supplied sets via getStickerSet + getCustomEmojiStickers
    # (see tests/emoji_sets.json). Sigma_Bro must never invent an ID
    # outside these two dicts.
    VERIFIED_PREMIUM_IDS = {
        "crown": 6052853159204757225,
        "chart": 5190806721286657692,
        "diamond": 6053338597883386982,
        "check": 6055128392360010233,
        "target": 5310278924616356636,
        "chart_up": 5197503331215361533,
        "lightning": 6068835900744277567,
        "chat": 5303138782004924588,
        "inbox": 5443127283898405358,
        "globe": 6055235126592282879,
        "point_down": 6055178175325936442,
        "star": 6055620720166182154,
        "write": 5197269100878907942,
        "cross": 5210952531676504517,
        "info": 5334544901428229844,
        "hourglass": 5319190934510904031,
        "search": 5206473031110631274,
        "magnifier": 5319230516929502602,
        "plus": 5319293665833656034,
        "bell": 5458603043203327669,
        "warning": 5314346928660554905,
        "megaphone": 5424818078833715060,
        "page": 5384280979198195486,
        "pin": 5397782960512444700,
        "people": 5453957997418004470,
        "refresh": 5375338737028841420,
        "trophy": 5316979941181496594,
        "gold": 5440539497383087970,
        "silver": 5447203607294265305,
        "left": 5316820778283442341,
        "right": 5314651154079032181,
        "mail": 5316899676832670505,
        "white_circle": 5418106131576789858,
        "new": 5317044902561849319,
    }
    NEW_PREMIUM_IDS = {
        "stopwatch": 5382194935057372936,
        "sparkles": 6334867575217850170,
        "minus": 6069122040055471376,
        "seedling": 5366350371205695465,
        "gift": 5235826903490764103,
        "party": 5461151367559141950,
        "medal": 5229045747130843073,
        "headphone": 5436366434143843798,
        "palette": 5197444326954650210,
        "home": 5416041192905265756,
        "label": 5240228673738527951,
        "eye": 5228822494730797152,
        "point_right": 5463392464314315076,
        "person": 6055124668623365116,
        "ghost": 5239975081689498076,
        "bulb": 5262844652964303985,
        "package": 5463172695132745432,
        "speaker": 5318799366637494428,
        "battery": 5454125707300978880,
        "lock_key": 5350619413533958825,
        "key": 6176966310920983412,
        "lock": 5296369303661067030,
        "unlock": 5465443379917629504,
        "link": 5271604874419647061,
        "numbers": 5211007082056138654,
        "fire": 5424972470023104089,
        "red_circle": 5411225014148014586,
        "frame": 5262517101578443800,
        "trash": 5445267414562389170,
        "rocket": 5195033767969839232,
        "no_entry": 5240241223632954241,
        "stop": 5438372364259702287,
        "tools": 5462921117423384478,
        "green_circle": 5416081784641168838,
        "robot": 5436015659869812817,
        "bronze": 5453902265922376865,
        "brain": 5226639745106330551,
        "broom": 5039751080808809534,
        # Added 2026-11-07 (live screenshot bug): verified IDs from the
        # 28 resolved sets that were never in the map — 🌟/😁/✔️ rendered
        # plain Unicode until now.
        "glowing_star": 6053312054985498098,
        "grin": 6055522532918828000,
        "check_mark": 6055387696715537977,
        # Added 2026-11-07: 6 more user-supplied sets (ZEROX_660,
        # mermaidbluegillet, emj_81438, Decoration_Pack — plus
        # Udif7rr7 and NewsEmoji, already recorded) resolved via
        # getStickerSet + getCustomEmojiStickers, 28 sets,
        # 1625/1625 verified. Every alt char not already in the
        # map gets a premium version here.
        "alarm_clock": 6285240160120477644,  # ⏰ ZEROX_660_by_TgEmodziBot
        "apple": 5219806684066618617,  # 🍎 Decoration_Pack
        "balloon": 6111622644119902458,  # 🎈 emj_81438_by_TgEmojis_bot
        "banana": 5215508435415604732,  # 🍌 Decoration_Pack
        "bat": 6282611957962906439,  # 🦇 ZEROX_660_by_TgEmodziBot
        "bird": 6109491532887235167,  # 🐦 emj_81438_by_TgEmojis_bot
        "biting_lip": 6260073653220675991,  # 🫦 emj_81438_by_TgEmojis_bot
        "black_cat": 5213235710521254448,  # 🐈‍⬛ Decoration_Pack
        "blue_heart": 6282721857586074804,  # 💙 ZEROX_660_by_TgEmodziBot
        "blue_square": 5213195496742460729,  # 🟦 Decoration_Pack
        "blush_smile": 6183512317821457841,  # 😊 emj_81438_by_TgEmojis_bot
        "butterfly": 6282760761399841824,  # 🦋 ZEROX_660_by_TgEmodziBot
        "calendar": 6266947228686892459,  # 🗓 ZEROX_660_by_TgEmodziBot
        "call_me_hand": 6275774417272314506,  # 🤙 ZEROX_660_by_TgEmodziBot
        "chains": 6267115986541877538,  # ⛓ ZEROX_660_by_TgEmodziBot
        "christmas_tree": 6264896892904150065,  # 🎄 ZEROX_660_by_TgEmodziBot
        "cloud": 5224327270289644832,  # ☁ Decoration_Pack
        "clown": 6109353007307037236,  # 🤡 emj_81438_by_TgEmojis_bot
        "cocktail_glass": 6337057364293719177,  # 🍸 emj_81438_by_TgEmojis_bot
        "cold_sweat": 6260478625687018336,  # 😓 emj_81438_by_TgEmojis_bot
        "comet": 6109464955629606843,  # ☄ emj_81438_by_TgEmojis_bot
        "computer": 5213323619911868787,  # 💻 Decoration_Pack
        "cool": 6267234561998984997,  # 🆒 ZEROX_660_by_TgEmodziBot
        "cool_face": 6264546492292273861,  # 😎 ZEROX_660_by_TgEmodziBot
        "cross_mark": 5215572533507529497,  # ❎ Decoration_Pack
        "crying": 6267237615720731788,  # 😭 ZEROX_660_by_TgEmodziBot
        "cupcake": 6109669018115773789,  # 🧁 emj_81438_by_TgEmojis_bot
        "diamond_dot": 5213240855892073022,  # 💠 Decoration_Pack
        "disappointed": 6233136657722251031,  # 😞 emj_81438_by_TgEmojis_bot
        "divide": 5224276344862417035,  # ➗ Decoration_Pack
        "diving_mask": 5213096613710406735,  # 🤿 Decoration_Pack
        "dizzy": 6185739709335998839,  # 💫 emj_81438_by_TgEmojis_bot
        "dizzy_face": 6266950140674708467,  # 😵‍💫 ZEROX_660_by_TgEmodziBot
        "down_arrow": 6233317712068613378,  # ⬇ emj_81438_by_TgEmojis_bot
        "dragon": 6282889047778007721,  # 🐉 ZEROX_660_by_TgEmodziBot
        "droplet": 5215422445875372537,  # 💧 Decoration_Pack
        "duck": 6186020952384475802,  # 🦆 emj_81438_by_TgEmojis_bot
        "envelope": 6264777724741556322,  # ✉ ZEROX_660_by_TgEmodziBot
        "exclamation": 6267256822814480365,  # ❗ ZEROX_660_by_TgEmodziBot
        "eye_in_speech_bubble": 5215189680122766701,  # 👁‍🗨 Decoration_Pack
        "eyes": 6267186570034419608,  # 👀 ZEROX_660_by_TgEmodziBot
        "face_palm": 6109264367771980661,  # 🤦‍♂ emj_81438_by_TgEmojis_bot
        "fallen_leaf": 6186176846812418718,  # 🍂 emj_81438_by_TgEmojis_bot
        "fast_down": 6266818688905648040,  # ⏬ ZEROX_660_by_TgEmodziBot
        "fearful": 6109587113089439675,  # 😨 emj_81438_by_TgEmojis_bot
        "feather": 6109275865399432385,  # 🪶 emj_81438_by_TgEmojis_bot
        "film_frames": 5222297223932419849,  # 🎞 Decoration_Pack
        "fireworks": 6183456844023862509,  # 🎆 emj_81438_by_TgEmojis_bot
        "fleur_de_lis": 6266961380604123114,  # ⚜ ZEROX_660_by_TgEmodziBot
        "folded_hands": 6188221998569624607,  # 🙏 emj_81438_by_TgEmojis_bot
        "foot": 6284857800656951028,  # 🦶 ZEROX_660_by_TgEmodziBot
        "full_moon": 6115935547199329919,  # 🌕 emj_81438_by_TgEmojis_bot
        "goblin": 6282822565979234932,  # 👺 ZEROX_660_by_TgEmodziBot
        "green_apple": 6267235257783686837,  # 🍏 ZEROX_660_by_TgEmodziBot
        "green_square": 5215584860063669771,  # 🟩 Decoration_Pack
        "growing_heart": 5220092801902976501,  # 💗 Decoration_Pack
        "halo": 6282567341842633593,  # 😇 ZEROX_660_by_TgEmodziBot
        "hand_over_mouth": 6109215430914610696,  # 🤭 emj_81438_by_TgEmojis_bot
        "handshake": 6264720734820505831,  # 🤝 ZEROX_660_by_TgEmodziBot
        "heart": 6266992763930158001,  # ❤ ZEROX_660_by_TgEmodziBot
        "heart_decoration": 5215327827745839526,  # 💟 Decoration_Pack
        "heart_exclamation": 5213195758735467306,  # ❣ Decoration_Pack
        "heart_eyes": 6271272333768398421,  # 😍 ZEROX_660_by_TgEmodziBot
        "heart_hands": 5213274008744632782,  # 🫶 Decoration_Pack
        "heart_on_fire": 6267140231632262769,  # ❤️‍🔥 ZEROX_660_by_TgEmodziBot
        "heart_with_arrow": 6266818250818983044,  # 💘 ZEROX_660_by_TgEmodziBot
        "horns_smile": 6260265754222924781,  # 😈 emj_81438_by_TgEmojis_bot
        "horse": 6285301612512549248,  # 🐎 ZEROX_660_by_TgEmodziBot
        "hourglass_empty": 6267229004311303657,  # ⌛ ZEROX_660_by_TgEmodziBot
        "hundred_points": 6233437704864929299,  # 💯 emj_81438_by_TgEmojis_bot
        "imp": 6266786163118314630,  # 👿 ZEROX_660_by_TgEmodziBot
        "infinity": 5215659875962462292,  # ♾ Decoration_Pack
        "input_latin_letters": 4983643225781699472,  # 🔡 mermaidbluegillet
        "joy": 6266775610383668298,  # 😂 ZEROX_660_by_TgEmodziBot
        "keycap_0": 5217809408309861154,  # 0️⃣ Decoration_Pack
        "keycap_1": 6109333310587018875,  # 1️⃣ emj_81438_by_TgEmojis_bot
        "keycap_10": 5217773442253725555,  # 🔟 Decoration_Pack
        "keycap_2": 6111445103056786552,  # 2️⃣ emj_81438_by_TgEmojis_bot
        "keycap_3": 6111929373504312169,  # 3️⃣ emj_81438_by_TgEmojis_bot
        "kiss": 6269374989015717184,  # 😘 ZEROX_660_by_TgEmodziBot
        "kissing_cat": 6183997331298325247,  # 😽 emj_81438_by_TgEmojis_bot
        "kitchen_knife": 6188087407179470181,  # 🔪 emj_81438_by_TgEmojis_bot
        "ladybug": 6185942006590608576,  # 🐞 emj_81438_by_TgEmojis_bot
        "large_circle": 6282702779341346176,  # ⭕ ZEROX_660_by_TgEmodziBot
        "laughing": 6266909437269644629,  # 😆 ZEROX_660_by_TgEmodziBot
        "level_slider": 6264989131621798851,  # 🎚 ZEROX_660_by_TgEmodziBot
        "lion": 6282641460093260838,  # 🦁 ZEROX_660_by_TgEmodziBot
        "lollipop": 6269155881259112078,  # 🍭 ZEROX_660_by_TgEmodziBot
        "loudspeaker": 5217943819311389632,  # 📢 Decoration_Pack
        "mailbox": 5213184454381543699,  # 📬 Decoration_Pack
        "man_dancing": 6282730730988508620,  # 🕺 ZEROX_660_by_TgEmodziBot
        "man_teacher": 6267150926100829360,  # 👨‍🏫 ZEROX_660_by_TgEmodziBot
        "melting_face": 6271309266192176672,  # 🫠 ZEROX_660_by_TgEmodziBot
        "microphone": 6109651730872408665,  # 🎤 emj_81438_by_TgEmojis_bot
        "mirror_ball": 5213068975595854508,  # 🪩 Decoration_Pack
        "moai": 6282545647962821354,  # 🗿 ZEROX_660_by_TgEmodziBot
        "mobile": 5220069871072583573,  # 📱 Decoration_Pack
        "money_bag": 6267068789146260253,  # 💰 ZEROX_660_by_TgEmodziBot
        "money_face": 6186175669991379791,  # 🤑 emj_81438_by_TgEmojis_bot
        "money_with_wings": 6185701917918763252,  # 💸 emj_81438_by_TgEmojis_bot
        "monocle": 5388767467675852523,  # 🧐 Decoration_Pack
        "mouth": 5213227721882082247,  # 👄 Decoration_Pack
        "movie_camera": 6264778055454036969,  # 🎥 ZEROX_660_by_TgEmodziBot
        "muscle": 6282632651115336496,  # 💪 ZEROX_660_by_TgEmodziBot
        "musical_note": 6283003285318145314,  # 🎵 ZEROX_660_by_TgEmodziBot
        "musical_score": 6285196192540267991,  # 🎼 ZEROX_660_by_TgEmodziBot
        "name_badge": 5215414165178425004,  # 📛 Decoration_Pack
        "new_moon_face": 6109305698242271469,  # 🌚 emj_81438_by_TgEmojis_bot
        "ninja": 6233527959307688784,  # 🥷 emj_81438_by_TgEmojis_bot
        "no_good": 6264771385369827162,  # 🙅 ZEROX_660_by_TgEmodziBot
        "no_mouth": 6109210444457581233,  # 😶 emj_81438_by_TgEmojis_bot
        "nut_and_bolt": 5215327492738392838,  # 🔩 Decoration_Pack
        "octopus": 5212999869572062406,  # 🐙 Decoration_Pack
        "ok_hand": 5217623212887644550,  # 👌 Decoration_Pack
        "orange_circle": 5215200271512117515,  # 🟠 Decoration_Pack
        "owl": 6186045884669628967,  # 🦉 emj_81438_by_TgEmojis_bot
        "panda_face": 6233287728901921071,  # 🐼 emj_81438_by_TgEmojis_bot
        "partying_face": 6266905902511559661,  # 🥳 ZEROX_660_by_TgEmodziBot
        "peace": 5213107020416164074,  # ✌ Decoration_Pack
        "peeking_face": 6264592461327241791,  # 🫣 ZEROX_660_by_TgEmodziBot
        "pencil": 5213305971891248967,  # ✏ Decoration_Pack
        "pile_of_poo": 6266770301804091777,  # 💩 ZEROX_660_by_TgEmodziBot
        "ping_pong": 5220226955206467824,  # 🏓 Decoration_Pack
        "play_button": 6266829404849050968,  # ▶ ZEROX_660_by_TgEmodziBot
        "point_at_viewer": 5213223087612371830,  # 🫵 Decoration_Pack
        "point_up": 6111443144551699001,  # 👆 emj_81438_by_TgEmojis_bot
        "polar_bear": 5215330271582232147,  # 🐻‍❄ Decoration_Pack
        "prince": 5215399540814781035,  # 🤴 Decoration_Pack
        "purple_circle": 5220118339778518173,  # 🟣 Decoration_Pack
        "purple_heart": 5215715272450645010,  # 💜 Decoration_Pack
        "question": 6282525354242348869,  # ❓ ZEROX_660_by_TgEmodziBot
        "railway": 5215273986035817710,  # 🚟 Decoration_Pack
        "red_square": 5213240288956390744,  # 🟥 Decoration_Pack
        "repeat_one": 5213203794619277246,  # 🔂 Decoration_Pack
        "return_arrow": 5215369634957501188,  # ↪ Decoration_Pack
        "ringed_planet": 6282744801301370070,  # 🪐 ZEROX_660_by_TgEmodziBot
        "rofl": 6267086316907795595,  # 🤣 ZEROX_660_by_TgEmodziBot
        "rose": 6116430525000324744,  # 🌹 emj_81438_by_TgEmojis_bot
        "round_pushpin": 6161188739969194553,  # 📍 emj_81438_by_TgEmojis_bot
        "salt_shaker": 5215413739976661923,  # 🧂 Decoration_Pack
        "see_no_evil": 5215541072872086569,  # 🙈 Decoration_Pack
        "shield": 5215669479509335000,  # 🛡 Decoration_Pack
        "shinto_shrine": 5215430039377550759,  # ⛩ Decoration_Pack
        "siren": 6267144651153609853,  # 🚨 ZEROX_660_by_TgEmodziBot
        "skull": 6282728866972702273,  # 💀 ZEROX_660_by_TgEmodziBot
        "skull_crossbones": 6109451886044124125,  # ☠ emj_81438_by_TgEmojis_bot
        "sleeping": 5217882379804221460,  # 💤 Decoration_Pack
        "sleepy": 6266898047016375762,  # 😴 ZEROX_660_by_TgEmodziBot
        "slight_smile": 6186170065059058057,  # 🙂 emj_81438_by_TgEmojis_bot
        "smile_eyes": 6266802140396655915,  # 😄 ZEROX_660_by_TgEmodziBot
        "smiley_open": 6264538349034281099,  # 😃 ZEROX_660_by_TgEmodziBot
        "smiling_hearts": 6271319574113687428,  # 🥰 ZEROX_660_by_TgEmodziBot
        "smoking": 6109170716010091984,  # 🚬 emj_81438_by_TgEmojis_bot
        "snowflake": 6267296048750795428,  # ❄ ZEROX_660_by_TgEmodziBot
        "soon": 6266866272848321043,  # 🔜 ZEROX_660_by_TgEmodziBot
        "sos": 5220108512893344933,  # 🆘 Decoration_Pack
        "spider": 6282555152725447369,  # 🕷 ZEROX_660_by_TgEmodziBot
        "spider_web": 6282698011927647202,  # 🕸 ZEROX_660_by_TgEmodziBot
        "star_eyes": 6267091732861555879,  # 🤩 ZEROX_660_by_TgEmodziBot
        "stop_square": 6282581974796211552,  # ⏹ ZEROX_660_by_TgEmodziBot
        "storm_cloud": 5215480204595568043,  # 🌩 Decoration_Pack
        "studio_microphone": 5217716435152805326,  # 🎙 Decoration_Pack
        "sun": 5219879737165356051,  # ☀ Decoration_Pack
        "superhero": 6269279310029265574,  # 🦸 emj_81438_by_TgEmojis_bot
        "t_rex": 6186233896863011865,  # 🦖 emj_81438_by_TgEmojis_bot
        "telephone_receiver": 6282996898701775483,  # 📞 ZEROX_660_by_TgEmodziBot
        "thinking": 5215329773366025981,  # 🤔 Decoration_Pack
        "thought_balloon": 6266764202950530136,  # 💭 ZEROX_660_by_TgEmodziBot
        "thumbs_down": 6267000941547885720,  # 👎 ZEROX_660_by_TgEmodziBot
        "thumbs_up": 6267032805910254913,  # 👍 ZEROX_660_by_TgEmodziBot
        "top": 6267192196441577181,  # 🔝 ZEROX_660_by_TgEmodziBot
        "traffic_light": 6269130601081608904,  # 🚦 ZEROX_660_by_TgEmodziBot
        "truck": 5215493819641895305,  # 🚛 Decoration_Pack
        "two_hearts": 6116373672518227890,  # 💕 emj_81438_by_TgEmojis_bot
        "under_18": 5217465999904743610,  # 🔞 Decoration_Pack
        "video_game": 5213435366370975753,  # 🎮 Decoration_Pack
        "volleyball": 5217911744495624141,  # 🏐 Decoration_Pack
        "wave": 5219773947825889028,  # 👋 Decoration_Pack
        "whale": 6282818902372128272,  # 🐋 ZEROX_660_by_TgEmodziBot
        "white_heart": 5213148582814687024,  # 🤍 Decoration_Pack
        "wine_glass": 6267149259653518704,  # 🍷 ZEROX_660_by_TgEmodziBot
        "woman_technologist": 5215263059639017128,  # 👩‍💻 Decoration_Pack
        "woman_tipping_hand": 5215685645766237545,  # 💁‍♀ Decoration_Pack
        "wow": 6267257488534410282,  # 😮 ZEROX_660_by_TgEmodziBot
        "yellow_heart": 5213459976533581054,  # 💛 Decoration_Pack
        "yummy": 6267062046047605733,  # 😋 ZEROX_660_by_TgEmodziBot
    }

    def test_style_map(self):
        self.assertEqual(
            bot.BUTTON_STYLES,
            {
                "primary": "primary",
                "success": "success",
                "danger": "danger",
                "neutral": None,
            },
        )
        self.assertEqual(bot.button_style("primary"), "primary")
        self.assertEqual(bot.button_style("success"), "success")
        self.assertEqual(bot.button_style("danger"), "danger")
        self.assertIsNone(bot.button_style("neutral"))
        self.assertIsNone(bot.button_style("nope"))

    def test_ibtn_builds_real_telethon_style(self):
        primary = bot.ibtn("Panel", data=b"x", style="primary")
        self.assertTrue(primary.style.bg_primary)
        self.assertIsNone(primary.style.bg_success)
        success = bot.ibtn("Go", data=b"x", style="success")
        self.assertTrue(success.style.bg_success)
        danger = bot.ibtn("Ban", data=b"x", style="danger")
        self.assertTrue(danger.style.bg_danger)
        neutral = bot.ibtn("Back", data=b"x")
        self.assertIsNone(neutral.style.bg_primary)
        self.assertIsNone(neutral.style.bg_success)
        self.assertIsNone(neutral.style.bg_danger)

    def test_ibtn_icon_is_premium_id(self):
        btn = bot.ibtn(
            "Quick DM", data=b"x", style="primary", icon=bot.PREMIUM_EMOJI["mail"]
        )
        self.assertEqual(btn.style.icon, 5316899676832670505)
        self.assertTrue(btn.style.bg_primary)

    def test_ubtn_builds_real_style(self):
        btn = bot.ubtn("Join", "https://t.me/x", style="success")
        self.assertTrue(btn.style.bg_success)

    def test_no_dot_emojis_in_any_button_label(self):
        import re

        src = _read_all_sources()
        found = 0
        for m in re.finditer(
            r'''(?:Button\.(?:inline|text|url)|ibtn|ubtn)\(\s*(?:f)?"([^"]*)"''',
            src,
        ):
            label = m.group(1)
            # Style-picker labels are the exception: the coloured dot
            # IS the colour choice the admin taps (2026-11-07).
            if label in {"🔵 Blue", "🟢 Green", "🔴 Red", "⚪ Grey"}:
                found += 1
                continue
            for dot in self.DOTS:
                self.assertNotIn(dot, label, f"dot emoji in button label: {label!r}")
            found += 1
        self.assertGreater(found, 50, "expected most buttons scanned")
        # No dot-colour helper or palette left anywhere in the source.
        self.assertNotIn("BUTTON_COLOURS", src)
        # Dynamic f-string labels must not smuggle a dot in either.
        for m in re.finditer(r'''ibtn\(\s*f"([^"]*)"''', src):
            for dot in self.DOTS:
                self.assertNotIn(dot, m.group(1), m.group(0))

    def test_no_dot_emojis_in_reply_keyboard_patterns(self):
        import re

        src = _read_all_sources()
        for m in re.finditer(r'''pattern=r"([^"]*)"''', src):
            for dot in self.DOTS:
                self.assertNotIn(dot, m.group(1), m.group(0))

    def test_admin_keyboard_labels_have_unicode_emojis(self):
        # Reply keyboards cannot carry premium custom emojis or
        # colours in Telegram, so the labels carry a Unicode emoji in
        # the text instead — never the coloured dots (removed 2d96936).
        # Home keyboard (2026-11-29 easy-to-use rework): 8 buttons
        # only — the 4 most-used actions + 4 group openers. The other
        # 8 old labels live on the Content / Users / System
        # sub-keyboards (get_admin_group_keyboard) with the SAME
        # texts, so every old tap still routes.
        labels = [
            btn.button.text for row in bot.get_admin_keyboard() for btn in row
        ]
        self.assertEqual(
            labels,
            [
                "📊 Stats", "📣 Broadcast",
                "🔍 Find User", "🎫 Tickets",
                "🎨 Content", "👥 Users",
                "⚙️ System", "💳 Payment",
            ],
        )
        for label in labels:
            self.assertFalse(
                any(dot in label for dot in self.DOTS), label
            )
            # Every label is "<emoji> <words>": first token is a
            # non-ASCII emoji, the rest is the plain label text.
            emoji, _, words = label.partition(" ")
            self.assertTrue(emoji and not emoji.isascii(), label)
            self.assertTrue(words and words[0].isalpha(), label)

    def test_keyboard_labels_dispatch(self):
        # Every reply-keyboard label (admin keyboard) must still
        # dispatch: its lowercased form is in ADMIN_KB_LABELS and
        # some NewMessage pattern in bot.py matches the exact tapped
        # text. Contact Support was removed 2026-11-07, so it is
        # no longer a label at all.
        import re

        src = _read_all_sources()
        patterns = re.findall(r'''pattern=r"([^"]*)"''', src)
        labels = [
            btn.button.text for row in bot.get_admin_keyboard() for btn in row
        ]
        for label in labels:
            self.assertIn(label.lower(), bot.ADMIN_KB_LABELS, label)
            matched = any(
                re.search(p, label) for p in patterns
            )
            self.assertTrue(matched, f"no handler pattern matches {label!r}")

    def test_admin_kb_labels_set(self):
        for label in bot.ADMIN_KB_LABELS:
            self.assertFalse(
                any(dot in label for dot in self.DOTS), label
            )
        self.assertIn("manage admins", bot.ADMIN_KB_LABELS)
        self.assertIn("stats", bot.ADMIN_KB_LABELS)
        # Emoji-prefixed (tapped) forms must be present too, or the
        # admin-chat-state guard would swallow keyboard taps as input.
        self.assertIn("👑 manage admins", bot.ADMIN_KB_LABELS)
        self.assertIn("📊 stats", bot.ADMIN_KB_LABELS)
        # Contact Support was removed 2026-11-07 (no button, no label).
        self.assertNotIn("🎧 contact support", bot.ADMIN_KB_LABELS)
        self.assertNotIn("contact support", bot.ADMIN_KB_LABELS)

    def test_inline_hub_buttons_have_valid_styles_and_real_icons(self):
        for row in bot.get_admin_inline_hub():
            for btn in row:
                self.assertIn(
                    (btn.style.bg_primary, btn.style.bg_success, btn.style.bg_danger),
                    [
                        (True, None, None),   # primary (blue)
                        (None, True, None),   # success (green)
                        (None, None, True),   # danger (red)
                        (None, None, None),   # neutral (grey)
                    ],
                    btn.text,
                )
                icon = btn.style.icon if btn.style else None
                if icon is not None:
                    self.assertIn(icon, bot.PREMIUM_EMOJI.values())
                for dot in self.DOTS:
                    self.assertNotIn(dot, btn.text, btn.text)

    def test_premium_map_is_exactly_the_verified_set(self):
        self.assertEqual(
            bot.PREMIUM_EMOJI,
            {**self.VERIFIED_PREMIUM_IDS, **self.NEW_PREMIUM_IDS},
        )
        # No invented IDs: every document_id must come from one of the
        # 28 sets resolved live via getStickerSet (tests/emoji_sets.json).
        with open(
            os.path.join(REPO_ROOT, "tests", "emoji_sets.json"),
            encoding="utf-8",
        ) as f:
            resolved = json.load(f)
        self.assertEqual(len(resolved["resolved_sets"]), 28)
        self.assertEqual(resolved["unresolved_sets"], {})
        all_ids = {
            cid
            for per_set in resolved["sets"].values()
            for cid in per_set.values()
        }
        for name, doc_id in bot.PREMIUM_EMOJI.items():
            self.assertIn(str(doc_id), all_ids, name)

    def test_all_inline_buttons_carry_premium_icons(self):
        # Runtime check on the payloads we can build without a client:
        # every inline button has a premium icon from the map.
        payloads = [
            bot.get_admin_inline_hub(),
            bot.build_theme_studio_payload()[1],
            [bot.HOME_BACK_ROW],
            bot.CANCEL_BTN,
        ]
        count = 0
        for rows in payloads:
            for row in rows:
                for btn in row:
                    self.assertIsNotNone(btn.style, btn.text)
                    self.assertIn(
                        btn.style.icon, bot.PREMIUM_EMOJI.values(), btn.text
                    )
                    count += 1
        self.assertGreater(count, 15)
        # Source check: every ibtn(/ubtn( call site carries one icon=
        # (excluding the two helper definitions themselves, and the
        # four colour-picker buttons — their coloured-dot label IS the
        # choice, an extra icon would be redundant).
        import re

        src = _read_all_sources()
        calls = 0
        for m in re.finditer(r"(?<!def )[ui]btn\(", src):
            line_no = src[: m.start()].count("\n")
            if "adm_cb_style_" in src.split("\n")[line_no]:
                continue
            calls += 1
        icons = len(re.findall(r"icon=PREMIUM_EMOJI\[", src))
        self.assertEqual(icons, calls, "every inline/URL button needs one icon")

    def test_no_reply_keyboard_icons(self):
        import re

        src = _read_all_sources()
        self.assertIsNone(re.search(r"Button\.text\([^)]*icon=", src))

    def test_home_back_row_styles(self):
        home, dismiss = bot.HOME_BACK_ROW
        self.assertEqual(home.text, "Console Home")
        self.assertIsNone(home.style.bg_primary)
        self.assertEqual(dismiss.text, "Dismiss")
        self.assertIsNone(dismiss.style.bg_danger)


class TestPremiumEverywhere(unittest.TestCase):
    def test_representative_texts_render_premium(self):
        # Admin home + VIP card + dossier texts must render without
        # crashing and must attach custom-emoji entities to placeholders.
        for text in [
            bot.build_admin_home_text(),
            bot.build_vip_lounge_card(999)[0],
            bot.build_theme_studio_payload()[0],
        ]:
            plain, ents = bot.render_premium(text)
            self.assertNotIn("**", plain)
            kinds = [type(e).__name__ for e in ents]
            self.assertIn("MessageEntityCustomEmoji", kinds)

    def test_all_plain_sends_go_through_premium_helpers(self):
        import re

        # Outside the premium-helper module itself (emojis.py, where the
        # helpers live), no raw event/client send may remain (except the
        # one send_user_menu call that already passes formatting_entities=
        # explicitly).
        body = _read_all_sources(exclude=("emojis.py",))
        raw = []
        for m in re.finditer(
            r"await (?:event\.(?:reply|respond|edit)|client\.send_message)\(",
            body,
        ):
            line = body[: m.start()].count("\n")
            line_text = body.split("\n")[line]
            if "formatting_entities=" in line_text:
                continue  # send_user_menu already passes premium entities
            raw.append(m.group(0))
        self.assertEqual(raw, [], f"raw sends left: {raw}")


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


class TestCustomButtons(unittest.TestCase):
    """Admin-created custom MESSAGE buttons (2026-11-07).

    Each test gets a fresh temp DB so create/list/delete run against
    real SQLite, like the bot does at runtime.
    """

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_btn_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        bot.custom_buttons.clear()
        self._saved_tracked = dict(bot.tracked_users)
        self._saved_meta = dict(bot.user_meta)

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.tracked_users.clear()
        bot.tracked_users.update(self._saved_tracked)
        bot.user_meta.clear()
        bot.user_meta.update(self._saved_meta)
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    def test_table_created_by_init_db(self):
        with sqlite3.connect(str(bot.DB_PATH)) as conn:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        self.assertIn("custom_buttons", tables)
        self.assertNotIn("button_msgs", tables)

    def test_create_list_delete_round_trip(self):
        btn_id = bot.create_custom_button("Info", "Hello there", "green", 111)
        self.assertIsInstance(btn_id, int)
        self.assertEqual(
            bot.list_custom_buttons(),
            [
                {
                    "id": btn_id,
                    "name": "Info",
                    "text": "Hello there",
                    "style": "green",
                    "created_by": 111,
                    "created_at": bot.custom_buttons[btn_id]["created_at"],
                    "icon": None,
                    "entities": [],
                    "messages": [
                        {"text": "Hello there", "entities": [], "media": None}
                    ],
                    "name_entities": [],
                    "clicks": 0,
                    "live_from": None,
                    "live_until": None,
                }
            ],
        )
        # Survives a reload from the DB.
        bot.custom_buttons.clear()
        bot.load_from_db()
        self.assertEqual(len(bot.custom_buttons), 1)
        self.assertEqual(bot.custom_buttons[btn_id]["name"], "Info")
        self.assertTrue(bot.delete_custom_button(btn_id))
        self.assertEqual(bot.custom_buttons, {})
        self.assertFalse(bot.delete_custom_button(btn_id))

    def test_name_uniqueness_case_insensitive(self):
        bot.create_custom_button("Info", "one", "blue", 111)
        with self.assertRaises(ValueError):
            bot.create_custom_button("info", "two", "red", 111)
        with self.assertRaises(ValueError):
            bot.create_custom_button("INFO", "three", "grey", 111)

    def test_name_and_text_validation(self):
        with self.assertRaises(ValueError):
            bot.create_custom_button("", "text", "blue", 111)
        with self.assertRaises(ValueError):
            bot.create_custom_button("x" * 31, "text", "blue", 111)
        with self.assertRaises(ValueError):
            bot.create_custom_button("Ok", "", "blue", 111)
        with self.assertRaises(ValueError):
            bot.create_custom_button("Ok", "x" * 4001, "blue", 111)
        with self.assertRaises(ValueError):
            bot.create_custom_button("Ok", "text", "purple", 111)

    def test_parse_createbutton_args(self):
        # Returns (name, [messages...], style): every pipe part after
        # the name is a message, except a trailing colour word.
        self.assertEqual(
            bot.parse_createbutton_args("Info | Hello there"),
            ("Info", ["Hello there"], "blue"),
        )
        self.assertEqual(
            bot.parse_createbutton_args("Info | Hello | red"),
            ("Info", ["Hello"], "red"),
        )
        self.assertEqual(
            bot.parse_createbutton_args("Info | Hello | GREY"),
            ("Info", ["Hello"], "grey"),
        )
        for bad in ["", "OnlyName", "Name |", " | text", "N |  | red"]:
            with self.assertRaises(ValueError, msg=bad):
                bot.parse_createbutton_args(bad)

    def test_two_buttons_keep_own_styles(self):
        first = bot.create_custom_button("Blue One", "b", "blue", 111)
        second = bot.create_custom_button("Red One", "r", "red", 111)
        listed = bot.list_custom_buttons()
        self.assertEqual([b["style"] for b in listed], ["blue", "red"])
        rows = bot.build_custom_button_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][0].text, "Blue One")
        self.assertEqual(rows[1][0].text, "Red One")
        self.assertTrue(rows[0][0].style.bg_primary)
        self.assertTrue(rows[1][0].style.bg_danger)
        self.assertEqual(rows[0][0].type.data, f"usr_btn_{first}".encode())
        self.assertEqual(rows[1][0].type.data, f"usr_btn_{second}".encode())

    def test_rows_are_callback_message_buttons_only(self):
        from telethon.tl.types import InlineButtonTypeCallback

        bot.create_custom_button("Info", "Hello", "green", 111)
        rows = bot.build_custom_button_rows()
        self.assertEqual(len(rows), 1)
        inner = rows[0][0]
        # Callback button only: its type is the callback type — no
        # URL, no web app, nothing else attached.
        self.assertIsInstance(inner.type, InlineButtonTypeCallback)
        self.assertEqual(inner.type.data, f"usr_btn_{bot.list_custom_buttons()[0]['id']}".encode())
        self.assertIsNotNone(inner.style.bg_success)

    def test_button_text_renders_premium_entities(self):
        plain, ents = bot.render_premium("👑 VIP Hello")
        kinds = [type(e).__name__ for e in ents]
        self.assertIn("MessageEntityCustomEmoji", kinds)
        self.assertEqual(plain, "👑 VIP Hello")

    def test_premium_map_unchanged(self):
        # The verified premium emojis: 75 from before, plus the 186
        # from the 6 new user-supplied sets (2026-11-07, 28 sets,
        # 1625/1625 verified). Same size, same content otherwise —
        # nothing else was added, and no ID was changed.
        self.assertEqual(len(bot.PREMIUM_EMOJI), 261)
        self.assertEqual(
            bot.PREMIUM_EMOJI,
            {
                **TestButtonStyleSystem.VERIFIED_PREMIUM_IDS,
                **TestButtonStyleSystem.NEW_PREMIUM_IDS,
            },
        )


class TestCustomButtonTap(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_btn_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        bot.custom_buttons.clear()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    async def test_tap_returns_exact_stored_text(self):
        import re

        btn_id = bot.create_custom_button(
            "👑 VIP Info", "👑 Welcome to the VIP lounge!", "blue", 111
        )
        event = _FakeEvent()
        event.sender_id = 999
        event.pattern_match = re.match(
            rb"^usr_btn_(\d+)$", f"usr_btn_{btn_id}".encode()
        )

        async def _answer(text=None, **kwargs):
            event.calls.append(("answer", text, kwargs))

        event.answer = _answer
        await bot.custom_button_tap(event)
        responds = [c for c in event.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 1)
        self.assertEqual(responds[0][1], "👑 Welcome to the VIP lounge!")
        kinds = [
            type(e).__name__
            for e in responds[0][2].get("formatting_entities", [])
        ]
        self.assertIn("MessageEntityCustomEmoji", kinds)

    async def test_tap_missing_button_answers_error(self):
        import re

        event = _FakeEvent()
        event.sender_id = 999
        event.pattern_match = re.match(rb"^usr_btn_(\d+)$", b"usr_btn_12345")

        async def _answer(text=None, **kwargs):
            event.calls.append(("answer", text, kwargs))

        event.answer = _answer
        await bot.custom_button_tap(event)
        self.assertEqual(
            [c for c in event.calls if c[0] == "respond"], []
        )
        self.assertTrue(
            any(c[0] == "answer" and c[1] for c in event.calls)
        )


class TestContactSupportRemoved(unittest.TestCase):
    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_btn_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        bot.custom_buttons.clear()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    def test_contact_support_is_message_button_not_keyboard(self):
        src = _read_all_sources()
        # Inline message button with the usr_support callback exists.
        self.assertIn('data=b"usr_support"', src)
        self.assertIn('"Contact Support"', src)
        # No reply-keyboard Contact Support button anywhere (Button.text
        # itself still exists for the ADMIN reply keyboard, which is
        # intended — only the Contact Support keyboard button is gone).
        self.assertNotIn('Button.text("Contact Support"', src)
        self.assertNotIn("Button.text('Contact Support'", src)
        self.assertNotIn("contact_admin_handler", src)

    def test_send_user_menu_has_no_reply_keyboard(self):
        src = _read_all_sources()
        start = src.index("async def send_user_menu")
        end = src.index("async def send_welcome_sequence")
        body = src[start:end]
        self.assertNotIn("Button.text", body)
        self.assertIn("build_user_menu_rows", body)

    def test_backup_restore_round_trip_with_buttons(self):
        bot.init_db()
        bot.create_custom_button("Info", "Hello", "green", 111)
        data = {
            "tracked": {},
            "blocked": [],
            "banned": [],
            "join_dates": {},
            "user_meta": {},
            "messages": {},
            "welcome": True,
            "animations_enabled": True,
            "maintenance_mode": False,
            "anim_style": "royal_gold",
            "user_menu_text": "👇",
            "support_username": "@X",
            "force_channel": "[]",
            "banner_config": {"msg_id": 0, "chat_id": 0},
            "click_stats": {},
            "auto_replies": {},
            "db_admins": [],
            "custom_buttons": bot.list_custom_buttons(),
        }
        bot.custom_buttons.clear()
        bot.restore_from_dict(data)
        self.assertEqual(len(bot.custom_buttons), 1)
        btn = bot.list_custom_buttons()[0]
        self.assertEqual((btn["name"], btn["text"], btn["style"]), ("Info", "Hello", "green"))

    def test_old_backup_without_buttons_restores_fine(self):
        bot.init_db()
        bot.create_custom_button("Live One", "keep me", "blue", 111)
        old_backup = {
            "tracked": {},
            "blocked": [],
            "banned": [],
            "join_dates": {},
            "user_meta": {},
            "messages": {},
            "welcome": True,
            "animations_enabled": True,
            "maintenance_mode": False,
            "anim_style": "royal_gold",
            "user_menu_text": "👇",
            "support_username": "@X",
            "force_channel": "[]",
            "banner_config": {"msg_id": 0, "chat_id": 0},
            "click_stats": {},
            "auto_replies": {},
            "db_admins": [],
        }
        bot.restore_from_dict(old_backup)  # must not raise, must not wipe buttons
        self.assertEqual(len(bot.custom_buttons), 1)
        self.assertEqual(bot.list_custom_buttons()[0]["name"], "Live One")


def _fake_admin_event(raw_text, entities):
    """A minimal stand-in for a Telethon NewMessage event carrying the
    entities Telegram attached (e.g. a premium custom emoji)."""
    from telethon.tl.types import Message as _TgMessage  # noqa: F401

    return SimpleNamespace(
        raw_text=raw_text,
        message=SimpleNamespace(message=raw_text, entities=list(entities)),
    )


def _custom_entity(offset, length, doc_id):
    from telethon.tl.types import MessageEntityCustomEmoji

    return MessageEntityCustomEmoji(offset, length, doc_id)


class TestPremiumEmojiPreservation(unittest.TestCase):
    """The 2026-11-07 live bug: an admin's premium emoji was lost at
    creation time — a different (261-map) emoji showed on tap, or no
    premium emoji at all. These tests reproduce both reports."""

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_btn_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        bot.custom_buttons.clear()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    def test_admin_custom_emoji_round_trips_exact_doc_id(self):
        # Admin types a premium 🔥 from THEIR pack (doc 999...), NOT
        # the 261-map fire. Tap must show 999..., not our fire.
        admin_doc = 9999999999999999999
        ev = _fake_admin_event(
            "🔥 Big sale today!", [_custom_entity(0, 2, admin_doc)]
        )
        plain, stored = bot.prepare_button_text(
            "🔥 Big sale today!",
            bot.extract_entities_for_text(ev, "🔥 Big sale today!"),
        )
        self.assertEqual(plain, "🔥 Big sale today!")
        btn_id = bot.create_custom_button(
            "Sale", plain, "green", 111, entities=stored
        )
        btn = bot.custom_buttons[btn_id]
        rendered_text, ents = bot.render_button_message(
            btn["text"], btn["entities"]
        )
        self.assertEqual(rendered_text, "🔥 Big sale today!")
        custom = [e for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"]
        self.assertEqual(len(custom), 1)
        self.assertEqual(custom[0].document_id, admin_doc)
        self.assertEqual((custom[0].offset, custom[0].length), (0, 2))

    def test_unmapped_plain_emoji_stays_itself(self):
        # 🎬 is in no map (and in no resolved set): no custom entity
        # is invented for it, and the text comes back unchanged (it
        # must not turn into another emoji). (😂 used to be the
        # example here, but the 2026-11-07 ZEROX pack added it.)
        plain, stored = bot.prepare_button_text("🎬 funny", [])
        self.assertEqual((plain, stored), ("🎬 funny", []))
        text, ents = bot.render_button_message(plain, stored)
        self.assertEqual(text, "🎬 funny")
        self.assertEqual(
            [e for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"],
            [],
        )

    def test_mapped_unicode_emoji_still_renders_premium(self):
        # Plain Unicode 👑 (in the 261-map) still renders premium on tap.
        plain, stored = bot.prepare_button_text("👑 VIP", [])
        text, ents = bot.render_button_message(plain, stored)
        custom = [e for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"]
        self.assertEqual(len(custom), 1)
        self.assertEqual(custom[0].document_id, bot.PREMIUM_EMOJI["crown"])

    def test_original_custom_emoji_wins_over_72_map(self):
        # Same character 👑, admin's own pack doc 777: tap shows 777,
        # never the 261-map crown.
        ev = _fake_admin_event("👑 Hi", [_custom_entity(0, 2, 777)])
        plain, stored = bot.prepare_button_text(
            "👑 Hi", bot.extract_entities_for_text(ev, "👑 Hi")
        )
        _, ents = bot.render_button_message(plain, stored)
        custom = [e for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"]
        self.assertEqual([e.document_id for e in custom], [777])

    def test_markdown_remap_bold_emoji(self):
        ev = _fake_admin_event("**👑 Bold**", [_custom_entity(2, 2, 555)])
        plain, stored = bot.prepare_button_text(
            "**👑 Bold**", bot.extract_entities_for_text(ev, "**👑 Bold**")
        )
        self.assertEqual(plain, "👑 Bold")
        by_type = {}
        for d in stored:
            by_type.setdefault(d["type"], []).append(d)
        self.assertEqual(
            [(d["offset"], d["length"], d["document_id"]) for d in by_type["MessageEntityCustomEmoji"]],
            [(0, 2, 555)],
        )
        self.assertEqual(
            [(d["offset"], d["length"]) for d in by_type["MessageEntityBold"]],
            [(0, 7)],
        )

    def test_markdown_remap_code_emoji(self):
        ev = _fake_admin_event("`code 👑`", [_custom_entity(6, 2, 444)])
        plain, stored = bot.prepare_button_text(
            "`code 👑`", bot.extract_entities_for_text(ev, "`code 👑`")
        )
        self.assertEqual(plain, "code 👑")
        custom = [d for d in stored if d["type"] == "MessageEntityCustomEmoji"]
        self.assertEqual(
            [(d["offset"], d["length"], d["document_id"]) for d in custom],
            [(5, 2, 444)],
        )

    def test_extract_rebases_stripped_text(self):
        ev = _fake_admin_event("  🔥 hi  ", [_custom_entity(2, 2, 333)])
        ents = bot.extract_entities_for_text(ev, "🔥 hi")
        self.assertEqual(
            [(d["offset"], d["length"], d["document_id"]) for d in ents],
            [(0, 2, 333)],
        )

    def test_name_icon_from_admin_emoji(self):
        ev = _fake_admin_event(
            "🔥 Offer", [_custom_entity(0, 2, 123456789)]
        )
        icon = bot.button_icon_from_entities(
            bot.extract_entities_for_text(ev, "🔥 Offer")
        )
        self.assertEqual(icon, 123456789)
        self.assertIsNone(bot.button_icon_from_entities([]))
        self.assertIsNone(bot.button_icon_from_entities(None))

    def test_button_rows_icon_is_admins_emoji(self):
        bot.create_custom_button(
            "🔥 Offer", "Sale", "blue", 111, icon=123456789
        )
        bot.create_custom_button("Plain", "Hi", "green", 111)
        rows = bot.build_custom_button_rows()
        self.assertEqual(rows[0][0].style.icon, 123456789)
        # No premium emoji in the name -> the label icon, as before.
        self.assertEqual(rows[1][0].style.icon, bot.PREMIUM_EMOJI["label"])

    def test_entities_survive_db_reload(self):
        ev = _fake_admin_event("🔥 Sale", [_custom_entity(0, 2, 999)])
        plain, stored = bot.prepare_button_text(
            "🔥 Sale", bot.extract_entities_for_text(ev, "🔥 Sale")
        )
        btn_id = bot.create_custom_button(
            "Sale", plain, "red", 111, entities=stored, icon=999
        )
        bot.custom_buttons.clear()
        bot.load_from_db()
        btn = bot.custom_buttons[btn_id]
        self.assertEqual(btn["icon"], 999)
        self.assertEqual(btn["entities"], stored)
        _, ents = bot.render_button_message(btn["text"], btn["entities"])
        custom = [e for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"]
        self.assertEqual([e.document_id for e in custom], [999])

    def test_entities_survive_backup_restore(self):
        ev = _fake_admin_event("🔥 Sale", [_custom_entity(0, 2, 999)])
        plain, stored = bot.prepare_button_text(
            "🔥 Sale", bot.extract_entities_for_text(ev, "🔥 Sale")
        )
        bot.create_custom_button("Sale", plain, "red", 111, entities=stored, icon=999)
        data = {
            "tracked": {},
            "blocked": [],
            "banned": [],
            "join_dates": {},
            "user_meta": {},
            "messages": {},
            "welcome": True,
            "animations_enabled": True,
            "maintenance_mode": False,
            "anim_style": "royal_gold",
            "user_menu_text": "👇",
            "support_username": "@X",
            "force_channel": "[]",
            "banner_config": {"msg_id": 0, "chat_id": 0},
            "click_stats": {},
            "auto_replies": {},
            "db_admins": [],
            "custom_buttons": bot.list_custom_buttons(),
        }
        bot.custom_buttons.clear()
        bot.restore_from_dict(data)
        btn = bot.list_custom_buttons()[0]
        self.assertEqual(btn["icon"], 999)
        self.assertEqual(btn["entities"], stored)

    def test_preview_equals_tap_rendering(self):
        ev = _fake_admin_event("🔥 Sale!", [_custom_entity(0, 2, 999)])
        plain, stored = bot.prepare_button_text(
            "🔥 Sale!", bot.extract_entities_for_text(ev, "🔥 Sale!")
        )
        preview_text, preview_ents = bot.preview_custom_button(
            "Sale", "red", plain, stored
        )
        tap_text, tap_ents = bot.render_button_message(plain, stored)
        self.assertTrue(preview_text.endswith(tap_text))
        shift = bot._utf16_len(preview_text) - bot._utf16_len(tap_text)
        tap_custom = [
            (e.offset + shift, e.length, e.document_id)
            for e in tap_ents
            if type(e).__name__ == "MessageEntityCustomEmoji"
        ]
        preview_custom = [
            (e.offset, e.length, e.document_id)
            for e in preview_ents
            if type(e).__name__ == "MessageEntityCustomEmoji"
            and e.offset >= shift
        ]
        self.assertEqual(preview_custom, tap_custom)

    def test_pipe_part_starts(self):
        arg = "🔥 Offer | 🔥 Big sale | red"
        starts = bot.pipe_part_starts(arg)
        self.assertEqual(arg[starts[0] : starts[0] + 7], "🔥 Offer")
        self.assertEqual(arg[starts[1] : starts[1] + 10], "🔥 Big sale")

    # --- 2026-11-07 live screenshots, 1:44-1:47 PM (after a143e4f) ---
    def test_locked_message_renders_admins_glowing_star(self):
        # Screenshot 1: admin names a button "Mishri 🌟" (premium star
        # from the admin's pack); BUTTON NAME LOCKED showed a NORMAL
        # 🌟. Two causes, both fixed here: 🌟 was missing from the
        # premium map, and the echo never re-applied the admin's
        # original entity (map-only rendering).
        star_doc = 6053312054985498098  # emoji_H_M 🌟 (verified)
        name = "Mishri 🌟"
        ev = _fake_admin_event(name, [_custom_entity(7, 2, star_doc)])
        name_ents = bot.extract_entities_for_text(ev, name)
        msg = (
            f"{bot.ui_header('BUTTON NAME LOCKED', f'NAME: {name}')}\n\n"
            "👉 **Step 2/3: Ab wo MESSAGE TEXT bhejo jo user ko button tap karne par dikhega:**"
        )
        plain, ents = bot.render_premium_with_name(msg, name, name_ents)
        self.assertIn(name, plain)
        star_off = (
            bot._utf16_len(plain[: plain.find(name)])
            + bot._utf16_len(name)
            - 2
        )
        custom = [
            (e.offset, e.length, e.document_id)
            for e in ents
            if type(e).__name__ == "MessageEntityCustomEmoji"
        ]
        self.assertIn((star_off, 2, star_doc), custom)
        # The map alone now covers a plain 🌟 too.
        _, map_ents = bot.render_premium(msg)
        self.assertIn(
            star_doc,
            [
                e.document_id
                for e in map_ents
                if type(e).__name__ == "MessageEntityCustomEmoji"
            ],
        )

    def test_locked_message_uses_admins_own_crown_pack(self):
        # Screenshot 2: admin names a button "Hello 👑" with a premium
        # crown from THEIR pack; LOCKED showed the map's crown (in a
        # still frame, indistinguishable from plain), not the admin's.
        # The echo must carry the admin's document ID, not the map's.
        admin_crown = 7777777777777777777
        name = "Hello 👑"
        ev = _fake_admin_event(name, [_custom_entity(6, 2, admin_crown)])
        name_ents = bot.extract_entities_for_text(ev, name)
        msg = (
            f"{bot.ui_header('BUTTON NAME LOCKED', f'NAME: {name}')}\n\n"
            "👉 **Step 2/3: ...**"
        )
        plain, ents = bot.render_premium_with_name(msg, name, name_ents)
        crown_off = (
            bot._utf16_len(plain[: plain.find(name)])
            + bot._utf16_len(name)
            - 2
        )
        custom = [
            (e.offset, e.length, e.document_id)
            for e in ents
            if type(e).__name__ == "MessageEntityCustomEmoji"
        ]
        self.assertIn((crown_off, 2, admin_crown), custom)
        self.assertNotIn(
            (crown_off, 2, bot.PREMIUM_EMOJI["crown"]), custom
        )

    def test_render_premium_with_name_keeps_bold(self):
        # The "Button ban gaya!" echo bolds the name; the admin's
        # custom emoji must land inside the bold span without
        # dropping the bold entity.
        admin_crown = 7777777777777777777
        name = "Hello 👑"
        name_ents = [_custom_entity(6, 2, admin_crown)]
        plain, ents = bot.render_premium_with_name(
            f"✅ **Button ban gaya!** `#1` **{name}** (green)",
            name,
            [bot.entity_to_dict(e) for e in name_ents],
        )
        self.assertEqual(plain, "✅ Button ban gaya! #1 Hello 👑 (green)")
        by_type = {}
        for e in ents:
            by_type.setdefault(type(e).__name__, []).append(e)
        bold = [(e.offset, e.length) for e in by_type["MessageEntityBold"]]
        self.assertIn((22, 8), bold)
        custom = [
            (e.offset, e.length, e.document_id)
            for e in by_type["MessageEntityCustomEmoji"]
        ]
        self.assertIn((28, 2, admin_crown), custom)
        self.assertNotIn((28, 2, bot.PREMIUM_EMOJI["crown"]), custom)

    def test_render_premium_with_name_falls_back(self):
        # Name not in the text, or no entities: plain render_premium.
        msg = "👑 Hello"
        self.assertEqual(
            bot.render_premium_with_name(msg, "Nope", [_custom_entity(0, 2, 123)]),
            bot.render_premium(msg),
        )
        self.assertEqual(
            bot.render_premium_with_name(msg, "Hello", None),
            bot.render_premium(msg),
        )

    def test_black_check_tap_shows_no_literal_plus(self):
        # Screenshots 2-3, 2026-11-07 1:47 PM: admin sends "So hello
        # 😁" + a black-check custom emoji; Telegram delivers it with
        # a '+' in front of the check ("So hello 😁+✔️", badge entity
        # only on "✔️"). The admin's own client renders the badge
        # over the '+', so they never see it — but the tap re-sent the
        # stored text as-is and exposed a literal "+✔️". Creation
        # must cover the '+' with the badge entity, so the tap shows
        # what the admin saw. Full chain: creation -> storage -> tap.
        grin_doc = 6055522532918828000   # emoji_H_M 😁
        badge_doc = 6055387696715537977  # emoji_H_M ✔️ (black-check)
        raw = "So hello 😁+✔️"
        ev = _fake_admin_event(
            raw,
            [_custom_entity(9, 2, grin_doc), _custom_entity(12, 2, badge_doc)],
        )
        plain, stored = bot.prepare_button_text(
            raw, bot.extract_entities_for_text(ev, raw)
        )
        self.assertEqual(plain, raw)
        # Stored: the badge entity now covers "+✔️" (offset 11, len 3).
        stored_custom = [
            (d["offset"], d["length"], d["document_id"])
            for d in stored
            if d["type"] == "MessageEntityCustomEmoji"
        ]
        self.assertEqual(
            stored_custom, [(9, 2, grin_doc), (11, 3, badge_doc)]
        )
        btn_id = bot.create_custom_button(
            "Hello 👑", plain, "green", 111, entities=stored
        )
        btn = bot.custom_buttons[btn_id]
        tap_text, tap_ents = bot.render_button_message(
            btn["text"], btn["entities"]
        )
        self.assertEqual(tap_text, raw)
        # No '+' in the tap text is left uncovered by a custom emoji.
        covered = set()
        for e in tap_ents:
            if type(e).__name__ == "MessageEntityCustomEmoji":
                covered.update(range(e.offset, e.offset + e.length))
        for i, ch in enumerate(tap_text):
            if ch == "+":
                self.assertIn(bot._utf16_len(tap_text[:i]), covered)
        tap_custom = [
            (e.offset, e.length, e.document_id)
            for e in tap_ents
            if type(e).__name__ == "MessageEntityCustomEmoji"
        ]
        self.assertEqual(tap_custom, [(9, 2, grin_doc), (11, 3, badge_doc)])

    def test_legacy_button_taps_clean(self):
        # A button created BEFORE this fix stored the badge entity
        # only on "✔️" (offset 12, length 2) with the literal '+' in
        # the text. The tap must still hide the '+' — no re-creation
        # needed for old buttons.
        grin_doc = 6055522532918828000
        badge_doc = 6055387696715537977
        legacy_entities = [
            {"type": "MessageEntityCustomEmoji", "offset": 9, "length": 2, "document_id": grin_doc},
            {"type": "MessageEntityCustomEmoji", "offset": 12, "length": 2, "document_id": badge_doc},
        ]
        btn_id = bot.create_custom_button(
            "Hello 👑", "So hello 😁+✔️", "green", 111, entities=legacy_entities
        )
        btn = bot.custom_buttons[btn_id]
        tap_text, tap_ents = bot.render_button_message(
            btn["text"], btn["entities"]
        )
        self.assertEqual(tap_text, "So hello 😁+✔️")
        tap_custom = [
            (e.offset, e.length, e.document_id)
            for e in tap_ents
            if type(e).__name__ == "MessageEntityCustomEmoji"
        ]
        self.assertEqual(tap_custom, [(9, 2, grin_doc), (11, 3, badge_doc)])

    def test_plus_not_before_emoji_is_untouched(self):
        # The '+' rule only fires immediately before a custom emoji.
        # A '+' elsewhere (or with no entity at all) survives exactly
        # as the admin typed it.
        badge = {
            "type": "MessageEntityCustomEmoji",
            "offset": 6,
            "length": 2,
            "document_id": 6055387696715537977,
        }
        plain, stored = bot.prepare_button_text("a + b ✔️", [badge])
        self.assertEqual(plain, "a + b ✔️")
        self.assertEqual(
            [(d["offset"], d["length"]) for d in stored],
            [(6, 2)],
        )
        self.assertEqual(bot.prepare_button_text("2+2=4", []), ("2+2=4", []))


class TestExactUserFlow(unittest.IsolatedAsyncioTestCase):
    """The user's exact flow: admin sends a message containing a
    premium custom emoji -> button created -> button label/icon AND
    tap message both carry the SAME document_id the admin sent."""

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_btn_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        bot.custom_buttons.clear()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    async def test_full_flow_name_and_text_keep_admin_emoji(self):
        import re

        name_doc = 1111111111111111111
        text_doc = 2222222222222222222
        # Step 1 — name with the admin's premium 🔥.
        name_ev = _fake_admin_event("🔥 Offer", [_custom_entity(0, 2, name_doc)])
        name = "🔥 Offer"
        icon = bot.button_icon_from_entities(
            bot.extract_entities_for_text(name_ev, name)
        )
        # Step 2 — message text with the admin's premium 🎉 (char 🎉
        # is in the 261-map too, so a wrong implementation would swap
        # it for the map's party id).
        text_ev = _fake_admin_event(
            "🎉 Big sale today!", [_custom_entity(0, 2, text_doc)]
        )
        plain, stored = bot.prepare_button_text(
            "🎉 Big sale today!",
            bot.extract_entities_for_text(text_ev, "🎉 Big sale today!"),
        )
        btn_id = bot.create_custom_button(
            name, plain, "green", 111, entities=stored, icon=icon
        )
        # The button itself carries the admin's emoji as its icon, and
        # the label is the name without its emoji (the icon already
        # shows it; the emoji char in the label would render plain).
        rows = bot.build_custom_button_rows()
        self.assertEqual(rows[0][0].style.icon, name_doc)
        self.assertEqual(rows[0][0].text, "Offer")
        # Tapping it shows the admin's emoji, not the map's party id.
        event = _FakeEvent()
        event.sender_id = 999
        event.pattern_match = re.match(
            rb"^usr_btn_(\d+)$", f"usr_btn_{btn_id}".encode()
        )

        async def _answer(text=None, **kwargs):
            event.calls.append(("answer", text, kwargs))

        event.answer = _answer
        await bot.custom_button_tap(event)
        responds = [c for c in event.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 1)
        self.assertEqual(responds[0][1], "🎉 Big sale today!")
        custom = [
            e
            for e in responds[0][2].get("formatting_entities", [])
            if type(e).__name__ == "MessageEntityCustomEmoji"
        ]
        self.assertEqual([e.document_id for e in custom], [text_doc])

    async def test_createbutton_slash_preserves_emoji(self):
        import re

        text_doc = 3333333333333333333
        raw = "/createbutton 🔥 Offer | 🔥 Big sale | red"
        arg = raw[len("/createbutton ") :]
        event = _FakeEvent()
        event.sender_id = 111
        event.raw_text = raw
        # Entity offsets are UTF-16 units (Telegram native) — compute
        # them, never hand-count: the name 🔥 itself is 2 units wide.
        first = raw.index("🔥")
        second = raw.index("🔥", first + 1)
        event.message = SimpleNamespace(
            message=raw,
            entities=[
                _custom_entity(bot._utf16_len(raw[:first]), 2, 4444444444444444444),
                _custom_entity(bot._utf16_len(raw[:second]), 2, text_doc),
            ],
        )
        event.pattern_match = re.match(
            r"^/createbutton(?:\s+(.+))?$", raw
        )
        await bot.create_button_slash(event)
        self.assertEqual(len(bot.custom_buttons), 1)
        btn = bot.list_custom_buttons()[0]
        self.assertEqual(btn["icon"], 4444444444444444444)
        self.assertEqual(btn["text"], "🔥 Big sale")
        _, ents = bot.render_button_message(btn["text"], btn["entities"])
        custom = [e for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"]
        self.assertEqual([e.document_id for e in custom], [text_doc])
        # And the reply confirms creation (no ValueError swallowed).
        self.assertTrue(
            any(c[0] == "reply" and "ban gaya" in (c[1] or "") for c in event.calls)
        )


class TestMultiMessageButtons(unittest.TestCase):
    """Multiple messages per custom button (2026-11-07, user request).

    One button, N messages — tapping sends all of them in order.
    Written before the implementation (reproduce-first): these fail
    on the single-message code.
    """

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_btn_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        bot.custom_buttons.clear()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    def test_callback_router_keeps_its_decorator(self):
        # The @client.on CallbackQuery decorator must sit directly
        # above admin_callback_router — helpers inserted between the
        # decorator and the router silently un-register the router.
        src = _read_all_sources()
        idx = src.index("async def admin_callback_router(event):")
        before = src[:idx].rstrip()
        self.assertTrue(
            before.endswith(
                '@core.client.on(events.CallbackQuery(pattern=b"^adm_"))'
            )
        )

    def test_multi_message_storage_and_order(self):
        btn_id = bot.create_custom_button(
            "Multi",
            "first",
            "blue",
            111,
            messages=[("first", []), ("second", []), ("third", [])],
        )
        btn = bot.custom_buttons[btn_id]
        self.assertEqual(
            [m["text"] for m in bot.get_button_messages(btn)],
            ["first", "second", "third"],
        )
        # Survives a reload from the DB, order intact.
        bot.custom_buttons.clear()
        bot.load_from_db()
        btn = bot.custom_buttons[btn_id]
        self.assertEqual(
            [m["text"] for m in bot.get_button_messages(btn)],
            ["first", "second", "third"],
        )
        with sqlite3.connect(str(bot.DB_PATH)) as conn:
            rows = conn.execute(
                "SELECT position, text FROM custom_button_messages "
                "WHERE button_id=? ORDER BY position",
                (btn_id,),
            ).fetchall()
        self.assertEqual(rows, [(0, "first"), (1, "second"), (2, "third")])

    def test_single_message_button_still_one_message(self):
        btn_id = bot.create_custom_button("Solo", "only", "green", 111)
        self.assertEqual(
            [m["text"] for m in bot.get_button_messages(bot.custom_buttons[btn_id])],
            ["only"],
        )
        # And the messages table holds exactly that one row.
        with sqlite3.connect(str(bot.DB_PATH)) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM custom_button_messages WHERE button_id=?",
                (btn_id,),
            ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_parse_createbutton_args_multi_message(self):
        self.assertEqual(
            bot.parse_createbutton_args("N | one | two | three | red"),
            ("N", ["one", "two", "three"], "red"),
        )
        self.assertEqual(
            bot.parse_createbutton_args("N | one | two"),
            ("N", ["one", "two"], "blue"),
        )
        self.assertEqual(
            bot.parse_createbutton_args("N | blue | green"),
            ("N", ["blue"], "green"),
        )
        # A trailing word that is NOT a colour is a message, not an error.
        self.assertEqual(
            bot.parse_createbutton_args("N | t | pink"),
            ("N", ["t", "pink"], "blue"),
        )
        for bad in ["N | one | ", "N | one | two | ", "x" * 31 + " | one"]:
            with self.assertRaises(ValueError, msg=bad):
                bot.parse_createbutton_args(bad)

    def test_preview_shows_all_messages_numbered_in_order(self):
        text, _ = bot.preview_custom_button_multi(
            "Multi",
            "blue",
            [("first", []), ("second", []), ("third", [])],
        )
        self.assertLess(text.index("first"), text.index("second"))
        self.assertLess(text.index("second"), text.index("third"))
        self.assertIn("3", text)
        self.assertIn("Message 1", text)
        self.assertIn("Message 2", text)
        self.assertIn("Message 3", text)

    def test_preview_single_message_matches_old_preview(self):
        # One message: preview is exactly the old single-message preview.
        ev = _fake_admin_event("🔥 Sale!", [_custom_entity(0, 2, 999)])
        plain, stored = bot.prepare_button_text(
            "🔥 Sale!", bot.extract_entities_for_text(ev, "🔥 Sale!")
        )
        multi_text, multi_ents = bot.preview_custom_button_multi(
            "Sale", "red", [(plain, stored)]
        )
        single_text, single_ents = bot.preview_custom_button(
            "Sale", "red", plain, stored
        )
        self.assertEqual(multi_text, single_text)
        self.assertEqual(
            [(e.offset, e.length) for e in multi_ents],
            [(e.offset, e.length) for e in single_ents],
        )

    def test_migration_creates_messages_table_on_old_db(self):
        # An old-schema DB: custom_buttons as before multi-messages,
        # NO custom_button_messages table at all. init_db must create
        # the table and the old button must load with its single text
        # as its only message (backward compatible).
        old_dir = tempfile.mkdtemp(prefix="sigma_bro_old_")
        old_db = os.path.join(old_dir, "bot_data.db")
        with sqlite3.connect(old_db) as conn:
            conn.execute(
                "CREATE TABLE custom_buttons ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "name TEXT UNIQUE NOT NULL, text TEXT NOT NULL, "
                "style TEXT NOT NULL DEFAULT 'blue', "
                "created_by INTEGER NOT NULL DEFAULT 0, "
                "created_at TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT INTO custom_buttons (name, text, style, created_by, created_at) "
                "VALUES ('Old', 'legacy text', 'red', 111, '2026-11-07 10:00')"
            )
        bot.DB_PATH = type(bot.DB_PATH)(old_db)
        bot.custom_buttons.clear()
        bot.init_db()
        with sqlite3.connect(old_db) as conn:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        self.assertIn("custom_button_messages", tables)
        bot.load_from_db()
        self.assertEqual(len(bot.custom_buttons), 1)
        btn = bot.list_custom_buttons()[0]
        self.assertEqual(btn["name"], "Old")
        self.assertEqual(
            [m["text"] for m in bot.get_button_messages(btn)], ["legacy text"]
        )

    def test_delete_removes_messages_too(self):
        btn_id = bot.create_custom_button(
            "Multi",
            "first",
            "blue",
            111,
            messages=[("first", []), ("second", [])],
        )
        self.assertTrue(bot.delete_custom_button(btn_id))
        with sqlite3.connect(str(bot.DB_PATH)) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM custom_button_messages"
            ).fetchone()[0]
        self.assertEqual(count, 0)
        self.assertEqual(bot.custom_buttons, {})

    def test_backup_restore_round_trip_with_two_messages(self):
        ev = _fake_admin_event("🔥 Second", [_custom_entity(0, 2, 999)])
        _, stored = bot.prepare_button_text(
            "🔥 Second", bot.extract_entities_for_text(ev, "🔥 Second")
        )
        bot.create_custom_button(
            "Multi",
            "First",
            "green",
            111,
            messages=[("First", []), ("🔥 Second", stored)],
        )
        data = {
            "tracked": {},
            "blocked": [],
            "banned": [],
            "join_dates": {},
            "user_meta": {},
            "messages": {},
            "welcome": True,
            "animations_enabled": True,
            "maintenance_mode": False,
            "anim_style": "royal_gold",
            "user_menu_text": "👇",
            "support_username": "@X",
            "force_channel": "[]",
            "banner_config": {"msg_id": 0, "chat_id": 0},
            "click_stats": {},
            "auto_replies": {},
            "db_admins": [],
            "custom_buttons": bot.list_custom_buttons(),
        }
        bot.custom_buttons.clear()
        bot.restore_from_dict(data)
        self.assertEqual(len(bot.custom_buttons), 1)
        btn = bot.list_custom_buttons()[0]
        msgs = bot.get_button_messages(btn)
        self.assertEqual([m["text"] for m in msgs], ["First", "🔥 Second"])
        self.assertEqual(msgs[1]["entities"], stored)
        # And the restored button still taps both messages (DB reload).
        bot.custom_buttons.clear()
        bot.load_from_db()
        btn = bot.list_custom_buttons()[0]
        self.assertEqual(
            [m["text"] for m in bot.get_button_messages(btn)],
            ["First", "🔥 Second"],
        )

    def test_old_backup_without_messages_restores_as_single(self):
        # Backup from before multi-messages: button dict has no
        # "messages" key — restore must treat its text as the one message.
        bot.create_custom_button("Old", "only text", "blue", 111)
        btn = bot.list_custom_buttons()[0]
        btn.pop("messages", None)
        data = {
            "tracked": {},
            "blocked": [],
            "banned": [],
            "join_dates": {},
            "user_meta": {},
            "messages": {},
            "welcome": True,
            "animations_enabled": True,
            "maintenance_mode": False,
            "anim_style": "royal_gold",
            "user_menu_text": "👇",
            "support_username": "@X",
            "force_channel": "[]",
            "banner_config": {"msg_id": 0, "chat_id": 0},
            "click_stats": {},
            "auto_replies": {},
            "db_admins": [],
            "custom_buttons": [btn],
        }
        bot.custom_buttons.clear()
        bot.restore_from_dict(data)
        restored = bot.list_custom_buttons()[0]
        self.assertEqual(
            [m["text"] for m in bot.get_button_messages(restored)], ["only text"]
        )


class TestMultiMessageTap(unittest.IsolatedAsyncioTestCase):
    """Tapping a multi-message button sends every message in order."""

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_btn_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        bot.custom_buttons.clear()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    def _tap_event(self, btn_id):
        import re

        event = _FakeEvent()
        event.sender_id = 999
        event.pattern_match = re.match(
            rb"^usr_btn_(\d+)$", f"usr_btn_{btn_id}".encode()
        )

        async def _answer(text=None, **kwargs):
            event.calls.append(("answer", text, kwargs))

        event.answer = _answer
        return event

    async def test_tap_sends_all_messages_in_order(self):
        btn_id = bot.create_custom_button(
            "Multi",
            "first",
            "blue",
            111,
            messages=[("first", []), ("second", []), ("third", [])],
        )
        event = self._tap_event(btn_id)
        await bot.custom_button_tap(event)
        responds = [c for c in event.calls if c[0] == "respond"]
        self.assertEqual(
            [r[1] for r in responds], ["first", "second", "third"]
        )

    async def test_tap_continues_after_a_failed_message(self):
        btn_id = bot.create_custom_button(
            "Multi",
            "first",
            "blue",
            111,
            messages=[("first", []), ("second", []), ("third", [])],
        )
        event = self._tap_event(btn_id)

        async def _flaky_respond(text, **kwargs):
            if text == "second":
                raise RuntimeError("send failed")
            event.calls.append(("respond", text, kwargs))
            return text

        event.respond = _flaky_respond
        await bot.custom_button_tap(event)
        responds = [c for c in event.calls if c[0] == "respond"]
        self.assertEqual([r[1] for r in responds], ["first", "third"])

    async def test_single_message_tap_sends_exactly_once(self):
        btn_id = bot.create_custom_button("Solo", "only", "green", 111)
        event = self._tap_event(btn_id)
        await bot.custom_button_tap(event)
        responds = [c for c in event.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 1)
        self.assertEqual(responds[0][1], "only")

    async def test_createbutton_slash_multi_message(self):
        raw = "/createbutton Multi | one | two | three | red"
        event = _FakeEvent()
        event.sender_id = 111
        event.raw_text = raw
        event.message = SimpleNamespace(message=raw, entities=[])
        import re

        event.pattern_match = re.match(r"^/createbutton(?:\s+(.+))?$", raw)
        await bot.create_button_slash(event)
        self.assertEqual(len(bot.custom_buttons), 1)
        btn = bot.list_custom_buttons()[0]
        self.assertEqual(btn["style"], "red")
        self.assertEqual(
            [m["text"] for m in bot.get_button_messages(btn)],
            ["one", "two", "three"],
        )
        # Tap sends all three, in order.
        tap = self._tap_event(btn["id"])
        await bot.custom_button_tap(tap)
        responds = [c for c in tap.calls if c[0] == "respond"]
        self.assertEqual([r[1] for r in responds], ["one", "two", "three"])


class TestTrailingCustomEmoji(unittest.TestCase):
    """2026-11-07 2:20 PM screenshots (AFTER the 917ae04 fix was live):
    admin creates "Bak 👻" (ghost at the END of the name) and message
    "Nuvvu 👻" (ghost at the END) — the Manage list showed "Bak 🌸"
    and "_Nuvvu🫶_" (the custom emoji's plain alt characters), i.e.
    the list never re-applied the admin's original entities.

    Proven by a full-flow run with real Telethon entities: creation,
    storage, BUTTON NAME LOCKED echo, "Button ban gaya!" echo and the
    TAP all carry the admin's document ID already — only the Manage
    list (and delete confirm / /listbuttons, same pattern) dropped
    it, because they rendered through the map only. These tests lock
    in the whole path: the list/delete-confirm ones FAIL on the old
    code, the echo/tap ones are guards that must keep passing."""

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_btn_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        bot.custom_buttons.clear()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    def test_trailing_emoji_in_name_and_text_round_trips(self):
        # Ghost at the END of both name and message, admin's own pack.
        ghost = 5555555555555555555
        ev = _fake_admin_event("Bak 👻", [_custom_entity(4, 2, ghost)])
        name_ents = bot.extract_entities_for_text(ev, "Bak 👻")
        plain, stored = bot.prepare_button_text(
            "Nuvvu 👻",
            bot.extract_entities_for_text(
                _fake_admin_event("Nuvvu 👻", [_custom_entity(6, 2, ghost)]),
                "Nuvvu 👻",
            ),
        )
        btn_id = bot.create_custom_button(
            "Bak 👻",
            plain,
            "grey",
            111,
            entities=stored,
            icon=ghost,
            name_entities=name_ents,
        )
        btn = bot.custom_buttons[btn_id]
        self.assertEqual(btn["name_entities"], name_ents)
        text, ents = bot.render_button_message(btn["text"], btn["entities"])
        custom = [e for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"]
        self.assertEqual([(e.offset, e.length, e.document_id) for e in custom], [(6, 2, ghost)])

    def test_trailing_emoji_alt_char_round_trips(self):
        # Same ghost, but its alt characters are 🌸 (name) and 🫶
        # (message) — as the screenshots' list proved. The tap must
        # still show the ghost, never the plain alt characters.
        ghost = 5555555555555555555
        plain, stored = bot.prepare_button_text(
            "Nuvvu 🫶",
            [{"type": "MessageEntityCustomEmoji", "offset": 6, "length": 2, "document_id": ghost}],
        )
        btn_id = bot.create_custom_button(
            "Bak 🌸",
            plain,
            "grey",
            111,
            entities=stored,
            icon=ghost,
            name_entities=[{"type": "MessageEntityCustomEmoji", "offset": 4, "length": 2, "document_id": ghost}],
        )
        btn = bot.custom_buttons[btn_id]
        text, ents = bot.render_button_message(btn["text"], btn["entities"])
        custom = [e for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"]
        self.assertEqual([(e.offset, e.length, e.document_id) for e in custom], [(6, 2, ghost)])
        self.assertEqual(text, "Nuvvu 🫶")

    def test_locked_echo_shows_trailing_premium_emoji(self):
        ghost = 5555555555555555555
        name = "Bak 👻"
        name_ents = [{"type": "MessageEntityCustomEmoji", "offset": 4, "length": 2, "document_id": ghost}]
        msg = (
            f"{bot.ui_header('BUTTON NAME LOCKED', f'NAME: {name}')}\n\n"
            "👉 **Step 2/4: Ab wo MESSAGE TEXT bhejo:**"
        )
        plain, ents = bot.render_premium_with_name(msg, name, name_ents)
        custom = [(e.offset, e.length, e.document_id) for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"]
        emoji_offset = bot._utf16_len(plain[:plain.index("👻")])
        self.assertIn((emoji_offset, 2, ghost), custom)

    def test_manage_list_shows_admins_premium_emoji(self):
        # THE failing case: the Manage list must show the admin's
        # ghost on the name AND on the message preview — not the
        # plain alt characters 🌸/🫶.
        ghost = 5555555555555555555
        bot.create_custom_button(
            "Bak 🌸",
            "Nuvvu 🫶",
            "grey",
            111,
            entities=[{"type": "MessageEntityCustomEmoji", "offset": 6, "length": 2, "document_id": ghost}],
            icon=ghost,
            name_entities=[{"type": "MessageEntityCustomEmoji", "offset": 4, "length": 2, "document_id": ghost}],
        )
        plain, ents, _btns = bot.build_custom_buttons_payload()
        self.assertIn("Bak 🌸", plain)
        self.assertIn("Nuvvu 🫶", plain)
        custom = [(e.offset, e.length, e.document_id) for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"]
        # Ghost on the name (inside "Bak 🌸") and on the preview.
        name_off = bot._utf16_len(plain[: plain.find("Bak 🌸")]) + 4
        self.assertIn((name_off, 2, ghost), custom)
        preview_off = bot._utf16_len(plain[: plain.find("Nuvvu 🫶")]) + 6
        self.assertIn((preview_off, 2, ghost), custom)
        # And NOT the map's ghost (a different pack) on either spot.
        self.assertNotIn((name_off, 2, bot.PREMIUM_EMOJI["ghost"]), custom)

    def test_manage_list_legacy_button_uses_icon(self):
        # Button created BEFORE name_entities were stored: only `icon`
        # survives. The list must still show the icon's emoji on the
        # name (attached to its trailing emoji char), not plain text.
        ghost = 5555555555555555555
        btn_id = bot.create_custom_button("Bak 🌸", "Hi", "grey", 111, icon=ghost)
        # Simulate the pre-fix row: wipe the stored name entities.
        bot.custom_buttons[btn_id]["name_entities"] = []
        plain, ents, _ = bot.build_custom_buttons_payload()
        custom = [(e.offset, e.length, e.document_id) for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"]
        name_off = bot._utf16_len(plain[: plain.find("Bak 🌸")]) + 4
        self.assertIn((name_off, 2, ghost), custom)

    def test_delete_confirm_shows_premium_emoji(self):
        ghost = 5555555555555555555
        btn_id = bot.create_custom_button(
            "Bak 🌸",
            "Nuvvu 🫶",
            "grey",
            111,
            entities=[{"type": "MessageEntityCustomEmoji", "offset": 6, "length": 2, "document_id": ghost}],
            icon=ghost,
            name_entities=[{"type": "MessageEntityCustomEmoji", "offset": 4, "length": 2, "document_id": ghost}],
        )
        btn = bot.custom_buttons[btn_id]
        plain, ents = bot.render_text_with_button_entities(
            f"{bot.ui_header('DELETE BUTTON?', 'CONFIRM')}\n\n"
            f"🔘 **Button:** `{btn['name']}`\n"
            f"💬 _{btn['text'][:120]}_",
            btn,
            preview=btn["text"][:120],
        )
        custom = [(e.offset, e.length, e.document_id) for e in ents if type(e).__name__ == "MessageEntityCustomEmoji"]
        name_off = bot._utf16_len(plain[: plain.find("Bak 🌸")]) + 4
        preview_off = bot._utf16_len(plain[: plain.find("Nuvvu 🫶")]) + 6
        self.assertIn((name_off, 2, ghost), custom)
        self.assertIn((preview_off, 2, ghost), custom)

    def test_name_entities_survive_backup_restore_and_migration(self):
        ghost = 5555555555555555555
        bot.create_custom_button(
            "Bak 🌸",
            "Nuvvu 🫶",
            "grey",
            111,
            entities=[{"type": "MessageEntityCustomEmoji", "offset": 6, "length": 2, "document_id": ghost}],
            icon=ghost,
            name_entities=[{"type": "MessageEntityCustomEmoji", "offset": 4, "length": 2, "document_id": ghost}],
        )
        data = {
            "tracked": {},
            "blocked": [],
            "banned": [],
            "join_dates": {},
            "user_meta": {},
            "messages": {},
            "welcome": True,
            "animations_enabled": True,
            "maintenance_mode": False,
            "anim_style": "royal_gold",
            "user_menu_text": "👇",
            "support_username": "@X",
            "force_channel": "[]",
            "banner_config": {"msg_id": 0, "chat_id": 0},
            "click_stats": {},
            "auto_replies": {},
            "db_admins": [],
            "custom_buttons": bot.list_custom_buttons(),
        }
        bot.custom_buttons.clear()
        bot.restore_from_dict(data)
        btn = bot.list_custom_buttons()[0]
        self.assertEqual(
            btn["name_entities"],
            [{"type": "MessageEntityCustomEmoji", "offset": 4, "length": 2, "document_id": ghost}],
        )
        # Migration: an old-schema DB without the column gets it.
        old_dir = tempfile.mkdtemp(prefix="sigma_bro_old2_")
        old_db = os.path.join(old_dir, "bot_data.db")
        with sqlite3.connect(old_db) as conn:
            conn.execute(
                "CREATE TABLE custom_buttons ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "name TEXT UNIQUE NOT NULL, text TEXT NOT NULL, "
                "style TEXT NOT NULL DEFAULT 'blue', "
                "created_by INTEGER NOT NULL DEFAULT 0, "
                "created_at TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT INTO custom_buttons (name, text, style, created_by, created_at) "
                "VALUES ('Old', 'legacy', 'red', 111, '2026-11-07 10:00')"
            )
        bot.DB_PATH = type(bot.DB_PATH)(old_db)
        bot.custom_buttons.clear()
        bot.init_db()
        with sqlite3.connect(old_db) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(custom_buttons)")}
        self.assertIn("name_entities_json", cols)
        bot.load_from_db()
        self.assertEqual(bot.list_custom_buttons()[0]["name_entities"], [])


class TestCustomButtonLabel(unittest.TestCase):
    """User-menu label: premium icon + plain text, no trailing plain emoji.

    The button's premium emoji renders as its icon; any emoji character
    left in the name would show as a NORMAL emoji after the text
    (premium first, text, plain emoji last). The label strips it.
    """

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_label_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.custom_buttons.clear()
        bot.init_db()

    def tearDown(self):
        bot.DB_PATH = self._old_db_path
        bot.custom_buttons.clear()

    def test_trailing_custom_emoji_stripped_via_entities(self):
        ents = [{"type": "MessageEntityCustomEmoji", "offset": 4, "length": 2,
                 "document_id": 6334598469746952256}]
        self.assertEqual(bot.custom_button_label("Bak 🌸", ents), "Bak")

    def test_leading_and_trailing_custom_emoji_stripped(self):
        ents = [
            {"type": "MessageEntityCustomEmoji", "offset": 0, "length": 2,
             "document_id": 6052853159204757225},
            {"type": "MessageEntityCustomEmoji", "offset": 9, "length": 2,
             "document_id": 6052853159204757225},
        ]
        self.assertEqual(bot.custom_button_label("👑 Hello 👑", ents), "Hello")

    def test_mapped_emoji_stripped_without_entities(self):
        self.assertEqual(bot.custom_button_label("Mishri 🌟", None), "Mishri")

    def test_unmapped_emoji_symbol_stripped_without_entities(self):
        self.assertEqual(bot.custom_button_label("Nuvvu 🫶", None), "Nuvvu")

    def test_plain_name_unchanged(self):
        self.assertEqual(bot.custom_button_label("Hello", []), "Hello")

    def test_emoji_only_name_kept(self):
        self.assertEqual(bot.custom_button_label("👑", None), "👑")

    def test_rows_use_label_not_raw_name(self):
        bot.custom_buttons.clear()
        ghost = 6334598469746952256
        bot.create_custom_button(
            "Bak 🌸", "Nuvvu", "grey", 111,
            icon=ghost,
            name_entities=[{"type": "MessageEntityCustomEmoji", "offset": 4,
                            "length": 2, "document_id": ghost}],
        )
        rows = bot.build_custom_button_rows()
        self.assertEqual(rows[0][0].text, "Bak")
        self.assertEqual(rows[0][0].style.icon, ghost)
        # Stored name is untouched: Manage list still shows the full name.
        self.assertEqual(bot.list_custom_buttons()[0]["name"], "Bak 🌸")


class TestBackupRecovery(unittest.TestCase):
    """Full recovery: an update (Render redeploy wipes bot_data.db)
    must not lose users, buttons or UID submissions. The backup file
    is the only copy, so build_backup_data must contain everything
    and restore_from_dict must bring it all back."""

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_backup_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.custom_buttons.clear()
        bot.tracked_users.clear()
        bot.blocked_users.clear()
        bot.banned_users.clear()
        bot.user_join_dates.clear()
        bot.user_meta.clear()
        bot.saved_messages.clear()
        bot.init_db()

    def tearDown(self):
        bot.DB_PATH = self._old_db_path
        bot.custom_buttons.clear()
        bot.tracked_users.clear()

    def _seed_uid_submissions(self):
        with sqlite3.connect(self._tmp_db) as conn:
            conn.execute(
                "INSERT INTO uid_submissions (telegram_id, uid, status, created_at) "
                "VALUES (111, 'MEMBERAAA', 'pending', '2026-11-07 10:00')"
            )
            conn.execute(
                "INSERT INTO uid_submissions (telegram_id, uid, status, created_at) "
                "VALUES (222, 'MEMBERBBB', 'verified', '2026-11-07 11:00')"
            )

    def test_backup_includes_uid_submissions_and_buttons(self):
        self._seed_uid_submissions()
        bot.tracked_users[111] = 12345
        bot.user_join_dates[111] = "2026-11-07"
        bot.user_meta[111] = {"referred_by": 0, "referrals": 0,
                              "last_seen": "2026-11-07", "vip": 0}
        bot.create_custom_button("Bak", "Nuvvu", "grey", 111)
        data = bot.build_backup_data()
        self.assertEqual(len(data["uid_submissions"]), 2)
        self.assertEqual(data["uid_submissions"][0]["uid"], "MEMBERAAA")
        self.assertEqual(data["uid_submissions"][1]["status"], "verified")
        self.assertEqual(len(data["custom_buttons"]), 1)
        self.assertEqual(len(data["tracked"]), 1)

    def test_restore_round_trips_uid_submissions(self):
        self._seed_uid_submissions()
        bot.tracked_users[111] = 12345
        bot.user_join_dates[111] = "2026-11-07"
        bot.user_meta[111] = {"referred_by": 0, "referrals": 0,
                              "last_seen": "2026-11-07", "vip": 0}
        data = bot.build_backup_data()
        # Real backups go through a JSON file, so round-trip the data
        # the same way (also stops the wipe below from emptying the
        # backup dict itself, which shares the live tracked dict).
        data = json.loads(json.dumps(data))
        # Wipe everything, like a Render redeploy wiping bot_data.db.
        bot.tracked_users.clear()
        with sqlite3.connect(self._tmp_db) as conn:
            conn.execute("DELETE FROM uid_submissions")
            conn.execute("DELETE FROM users")
        bot.restore_from_dict(data)
        with sqlite3.connect(self._tmp_db) as conn:
            subs = conn.execute(
                "SELECT telegram_id, uid, status FROM uid_submissions ORDER BY id"
            ).fetchall()
            users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        self.assertEqual(subs, [(111, "MEMBERAAA", "pending"),
                                (222, "MEMBERBBB", "verified")])
        self.assertEqual(users, 1)
        self.assertEqual(len(bot.tracked_users), 1)

    def test_restore_persists_settings_across_restart(self):
        data = bot.build_backup_data()
        data["user_menu_text"] = "👇 Custom menu"
        data["support_username"] = "@TestSupport"
        bot.restore_from_dict(data)
        # Simulate a restart: reload from the DB only.
        bot.user_menu_text = "default"
        bot.support_username = "@default"
        bot.load_from_db()
        self.assertEqual(bot.user_menu_text, "👇 Custom menu")
        self.assertEqual(bot.support_username, "@TestSupport")

    def test_old_hindi_menu_prompt_migrates_to_english(self):
        # 2026-12-06 owner order: a stored Hindi menu prompt is
        # replaced with "Select An Option Below 👇" on load, and the
        # replacement is persisted; any other stored text is left alone.
        data = bot.build_backup_data()
        data["user_menu_text"] = (
            "🏠 Sigma Bro\nMember menu\n\n"
            "Neeche se option chuno.\n"
            "Apna tier aur invites /vip mein dekho."
        )
        bot.restore_from_dict(data)
        bot.user_menu_text = "default"
        bot.load_from_db()
        self.assertEqual(bot.user_menu_text, "Select An Option Below 👇")
        self.assertEqual(
            bot.get_setting("user_menu_text"), "Select An Option Below 👇"
        )
        # A later admin-panel text is never overwritten by the migration.
        bot.set_setting("user_menu_text", "👇 Custom menu")
        bot.user_menu_text = "default"
        bot.load_from_db()
        self.assertEqual(bot.user_menu_text, "👇 Custom menu")

    def test_old_backup_without_uid_submissions_keeps_live_ones(self):
        self._seed_uid_submissions()
        data = bot.build_backup_data()
        del data["uid_submissions"]
        bot.restore_from_dict(data)
        with sqlite3.connect(self._tmp_db) as conn:
            n = conn.execute("SELECT COUNT(*) FROM uid_submissions").fetchone()[0]
        self.assertEqual(n, 2)


class TestContactSupportMessageButton(unittest.IsolatedAsyncioTestCase):
    """Contact Support as an inline MESSAGE button in the user menu
    (2026-11-07): tapping it opens a support session; the user types
    their request and the seamless relay forwards it to the admins."""

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_support_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        bot.custom_buttons.clear()
        bot.user_chat_state.clear()
        # HIDE_SUPPORT_BUTTON is read at menu-build time; keep it out
        # of every test here except the ones that set it explicitly.
        self._old_hide_support = os.environ.pop("HIDE_SUPPORT_BUTTON", None)

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.user_chat_state.clear()
        bot.DB_PATH = self._old_db_path
        if self._old_hide_support is None:
            os.environ.pop("HIDE_SUPPORT_BUTTON", None)
        else:
            os.environ["HIDE_SUPPORT_BUTTON"] = self._old_hide_support
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    def test_menu_rows_end_with_contact_support(self):
        bot.create_custom_button("Bak", "Nuvvu", "grey", 111)
        rows = bot.build_user_menu_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][0].text, "Bak")
        support = rows[-1][0]
        self.assertEqual(support.text, "Contact Support")
        self.assertEqual(support.style.icon, bot.PREMIUM_EMOJI["headphone"])

    def test_default_footer_opens_support_and_profile(self):
        rows = bot.build_user_menu_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual([btn.type.data for btn in rows[0]], [b"usr_support", b"usr_profile"])

    def test_menu_rows_hide_support_when_env_set(self):
        # HIDE_SUPPORT_BUTTON=1 hides Contact Support but the
        # admin-created custom buttons (e.g. Contact Expert) stay.
        bot.create_custom_button("Bak", "Nuvvu", "grey", 111)
        os.environ["HIDE_SUPPORT_BUTTON"] = "1"
        try:
            rows = bot.build_user_menu_rows()
        finally:
            del os.environ["HIDE_SUPPORT_BUTTON"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0].text, "Bak")
        texts = [b.text for row in rows for b in row]
        self.assertNotIn("Contact Support", texts)

    def test_menu_rows_hide_support_strips_whitespace(self):
        os.environ["HIDE_SUPPORT_BUTTON"] = " 1 "
        try:
            rows = bot.build_user_menu_rows()
        finally:
            del os.environ["HIDE_SUPPORT_BUTTON"]
        self.assertEqual(rows, [])

    def test_menu_rows_support_shown_when_env_empty(self):
        os.environ["HIDE_SUPPORT_BUTTON"] = ""
        try:
            rows = bot.build_user_menu_rows()
        finally:
            del os.environ["HIDE_SUPPORT_BUTTON"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0].text, "Contact Support")

    async def test_pages_keep_live_actions_in_order_and_leave_custom_caption_alone(self):
        import re
        import handlers

        ids = [bot.create_custom_button(f"Option {n}", "Info", "blue", 111) for n in range(14)]
        bot.set_button_window(ids[1], None, "2000-01-01T00:00:00Z")
        expected = [f"usr_btn_{bid}".encode() for bid in ids if bid != ids[1]]

        def callbacks(rows):
            return [button.type.data for row in rows for button in row]

        first = callbacks(bot.build_user_menu_rows())
        self.assertEqual(first, expected[:6] + [b"usr_page_1", b"usr_support", b"usr_profile"])
        event = _FakeCallbackEvent(b"usr_page_1", sender_id=111)
        event.pattern_match = re.fullmatch(rb"usr_page_(\d+)", event.data)
        event.edit = AsyncMock()
        with patch.object(handlers.state, "user_menu_text", "My own caption"):
            await handlers.user_menu_page_cb(event)
        args, kwargs = event.edit.await_args
        self.assertFalse(args)  # A markup-only edit keeps banner media and caption.
        self.assertEqual(callbacks(kwargs["buttons"]),
                         expected[6:12] + [b"usr_page_0", b"usr_page_2", b"usr_support", b"usr_profile"])
        last = callbacks(bot.build_user_menu_rows(2))
        self.assertEqual(last, expected[12:] + [b"usr_page_1", b"usr_support", b"usr_profile"])
        self.assertEqual(callbacks(bot.build_user_menu_rows(99)), last)

    async def test_menu_caption_and_banner_fallback(self):
        import handlers

        client = AsyncMock()
        client.get_messages.return_value = SimpleNamespace(media="banner")
        with (patch.object(handlers.core, "client", client),
              patch.object(handlers.state, "banner_config", {"chat_id": 3, "msg_id": 4}),
              patch.object(handlers.state, "user_menu_text", "👇")):
            await bot.send_user_menu(999)
            caption = client.send_file.await_args.kwargs["caption"]
            self.assertEqual(caption, "Select An Option Below 👇")
            client.get_messages.return_value = None
            await bot.send_user_menu(999)
            self.assertEqual(client.send_message.await_args.args, (999, caption))
            with patch.object(handlers.state, "user_menu_text", "**My menu**"):
                await bot.send_user_menu(999)
                self.assertEqual(client.send_message.await_args.args, (999, "**My menu**"))
            with patch.dict(os.environ, HIDE_SUPPORT_BUTTON="1"):
                await bot.send_user_menu(999)
                self.assertIn("koi menu option", client.send_message.await_args.args[1])
                self.assertIsNone(client.send_message.await_args.kwargs["buttons"])

    async def test_profile_shortcut_opens_card_and_respects_membership(self):
        import handlers

        event = _FakeCallbackEvent(b"usr_profile", sender_id=999)
        with (patch.object(handlers.subscription, "is_suspended_for", return_value=False),
              patch.object(handlers, "is_user_joined", new_callable=AsyncMock) as joined,
              patch.object(handlers, "increment_click_async", new_callable=AsyncMock)):
            joined.return_value = False
            await handlers.user_profile_button(event)
            self.assertFalse(any(call[0] == "reply" for call in event.calls))
            joined.return_value = True
            await handlers.user_profile_button(event)
            self.assertTrue(any(call[0] == "reply" and "Membership card" in call[1]
                                for call in event.calls))

    async def test_membership_recheck_updates_remaining_join_buttons(self):
        import handlers

        event = _FakeCallbackEvent(b"usr_verify", sender_id=999)
        event.is_private = True
        with (patch.object(handlers.state, "force_channels", ["first", "second"]),
              patch.object(handlers, "get_unjoined_channels", new_callable=AsyncMock,
                           return_value=["second"])):
            await handlers.user_verify_force_join(event)
        edits = [call for call in event.calls if call[0] == "edit"]
        self.assertEqual(len(edits), 1)
        self.assertIn("1 of 2 joined", edits[0][1])
        buttons = [btn.text for row in edits[0][2]["buttons"] for btn in row]
        self.assertEqual(buttons, ["Join @second", "Check membership"])

    async def test_support_tap_opens_session_and_replies(self):
        event = _FakeEvent()
        event.sender_id = 999

        async def _answer(text=None, **kwargs):
            event.calls.append(("answer", text, kwargs))

        event.answer = _answer
        await bot.user_support_cb(event)
        self.assertTrue(bot.user_chat_state.get(999))
        responds = [c for c in event.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 1)
        self.assertIn("Ticket #", responds[0][1])
        self.assertIn("khul gaya", responds[0][1])

    async def test_support_tap_banned_user_blocked(self):
        bot.banned_users.add(999)
        try:
            event = _FakeEvent()
            event.sender_id = 999

            async def _answer(text=None, **kwargs):
                event.calls.append(("answer", text, kwargs))

            event.answer = _answer
            await bot.user_support_cb(event)
            self.assertFalse(bot.user_chat_state.get(999))
            self.assertTrue(any(c[0] == "answer" and c[1] for c in event.calls))
            self.assertEqual([c for c in event.calls if c[0] == "respond"], [])
        finally:
            bot.banned_users.discard(999)


class TestHelpRemoved(unittest.TestCase):
    """ /help is gone (2026-11-07): no command, no mention in /start."""

    def test_no_help_handler_or_mention_in_bot(self):
        self.assertFalse(hasattr(bot, "help_cmd"))
        src = _read_all_sources()
        self.assertNotIn("/help", src)
        self.assertNotIn("help_cmd", src)


class TestSupportTickets(unittest.TestCase):
    """Support ticket system (2026-11-07): one open ticket per user,
    messages stored, close/reopen, backup/restore."""

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_tickets_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.custom_buttons.clear()
        bot.tracked_users.clear()
        bot.user_chat_state.clear()
        bot.init_db()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.tracked_users.clear()
        bot.user_chat_state.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    def test_reopen_preserves_newer_open_ticket(self):
        first, _ = bot.create_ticket(999)
        bot.close_ticket(first["id"])
        current, _ = bot.create_ticket(999)
        self.assertEqual(bot.reopen_ticket(first["id"])["id"], current["id"])
        self.assertEqual(bot.get_ticket(first["id"])["status"], "closed")

    def test_create_and_reuse_one_open_ticket(self):
        first, created = bot.create_ticket(999)
        self.assertTrue(created)
        self.assertEqual(first["status"], "open")
        second, created_again = bot.create_ticket(999)
        self.assertFalse(created_again)
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(len(bot.list_tickets("open")), 1)

    def test_close_then_new_ticket(self):
        first, _ = bot.create_ticket(999)
        closed = bot.close_ticket(first["id"])
        self.assertEqual(closed["status"], "closed")
        self.assertTrue(closed["closed_at"])
        self.assertIsNone(bot.get_open_ticket(999))
        second, created = bot.create_ticket(999)
        self.assertTrue(created)
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(second["status"], "open")

    def test_messages_stored_in_order(self):
        ticket, _ = bot.create_ticket(999)
        bot.add_ticket_message(ticket["id"], "user", "pehla message")
        bot.add_ticket_message(ticket["id"], "admin", "admin jawab")
        bot.add_ticket_message(ticket["id"], "user", "dusra message")
        msgs = bot.get_ticket_messages(ticket["id"])
        self.assertEqual(
            [(m["sender"], m["text"]) for m in msgs],
            [("user", "pehla message"), ("admin", "admin jawab"),
             ("user", "dusra message")],
        )

    def test_reopen(self):
        ticket, _ = bot.create_ticket(999)
        bot.close_ticket(ticket["id"])
        reopened = bot.reopen_ticket(ticket["id"])
        self.assertEqual(reopened["status"], "open")
        self.assertEqual(reopened["closed_at"], "")
        self.assertEqual(bot.get_open_ticket(999)["id"], ticket["id"])

    def test_close_unknown_ticket_returns_none(self):
        self.assertIsNone(bot.close_ticket(12345))
        self.assertIsNone(bot.reopen_ticket(12345))
        self.assertIsNone(bot.get_ticket(12345))

    def test_list_open_first_then_closed(self):
        a, _ = bot.create_ticket(111)
        b, _ = bot.create_ticket(222)
        bot.close_ticket(a["id"])
        listed = bot.list_tickets()
        self.assertEqual([t["id"] for t in listed], [b["id"], a["id"]])
        self.assertEqual([t["id"] for t in bot.list_tickets("closed")], [a["id"]])

    def test_intercept_caption_carries_ticket_number(self):
        ticket, _ = bot.create_ticket(999)
        caption = bot.build_intercept_caption(
            "Mishbah", 999, "none", False, "help chahiye", ticket
        )
        self.assertIn(f"Ticket #{ticket['id']}", caption)
        self.assertIn("OPEN", caption)
        self.assertIn("🆔 `999`", caption)
        self.assertIn("help chahiye", caption)

    def test_tickets_payload_lists_and_detail(self):
        ticket, _ = bot.create_ticket(999)
        bot.add_ticket_message(ticket["id"], "user", "hello admin")
        text, btns = bot.build_tickets_payload()
        self.assertIn(f"#{ticket['id']}", text)
        self.assertIn("999", text)
        self.assertTrue(any(
            b.type.data == f"adm_ticket_{ticket['id']}".encode()
            for row in btns for b in row
        ))
        detail_text, detail_btns = bot.build_ticket_detail_payload(ticket["id"])
        self.assertIn("TICKET #1", detail_text)
        self.assertIn("`#1`", detail_text)
        self.assertIn("hello admin", detail_text)
        self.assertTrue(any(
            b.type.data == f"adm_close_ticket_{ticket['id']}".encode()
            for row in detail_btns for b in row
        ))
        self.assertTrue(any(
            b.type.data == b"adm_quickdm_999"
            for row in detail_btns for b in row
        ))

    def test_detail_of_closed_ticket_offers_reopen(self):
        ticket, _ = bot.create_ticket(999)
        bot.close_ticket(ticket["id"])
        detail_text, detail_btns = bot.build_ticket_detail_payload(ticket["id"])
        self.assertIn("CLOSED", detail_text)
        self.assertTrue(any(
            b.type.data == f"adm_reopen_ticket_{ticket['id']}".encode()
            for row in detail_btns for b in row
        ))
        self.assertFalse(any(
            b.type.data == f"adm_close_ticket_{ticket['id']}".encode()
            for row in detail_btns for b in row
        ))

    def test_tickets_payload_stays_within_telegram_limits(self):
        # LIVE BUG (2026-11-08): the unbounded list broke the Tickets
        # section once tickets passed ~75 — 196 tickets built 9,400
        # chars / 198 buttons, over Telegram's 4,096 chars / 100
        # buttons, so the edit threw and the tap did nothing.
        # Tickets are now 600+ live, so both filters are checked.
        for n in (200, 600):
            for uid in range(2000, 2000 + n):
                bot.create_ticket(uid)
            last_page = n // 20 - 1
            for status_filter in ("open", "all"):
                for page in (0, last_page):
                    text, btns = bot.build_tickets_payload(
                        page=page, status_filter=status_filter
                    )
                    self.assertLessEqual(len(text), 4096)
                    self.assertLessEqual(sum(len(r) for r in btns), 100)
            with sqlite3.connect(self._tmp_db) as conn:
                conn.execute("DELETE FROM support_ticket_messages")
                conn.execute("DELETE FROM support_tickets")

    def test_tickets_payload_pagination_slices(self):
        # 45 tickets, all open, newest first: page 0 = #45..#26,
        # page 1 = #25..#6, page 2 = #5..#1.
        for uid in range(3000, 3000 + 45):
            bot.create_ticket(uid)

        def datas(btns):
            return [b.type.data for row in btns for b in row]

        text0, btns0 = bot.build_tickets_payload(page=0)
        self.assertIn("Page — `1 / 3`", text0)
        self.assertIn("`#45`", text0)
        self.assertIn("`#26`", text0)
        self.assertNotIn("`#25`", text0)
        self.assertNotIn(b"adm_tickets_page_open_0", datas(btns0))
        self.assertIn(b"adm_tickets_page_open_1", datas(btns0))

        text1, btns1 = bot.build_tickets_payload(page=1)
        self.assertIn("Page — `2 / 3`", text1)
        self.assertIn("`#25`", text1)
        self.assertIn("`#6`", text1)
        self.assertNotIn("`#26`", text1)
        self.assertNotIn("`#5`", text1)
        self.assertIn(b"adm_tickets_page_open_0", datas(btns1))
        self.assertIn(b"adm_tickets_page_open_2", datas(btns1))

        text2, btns2 = bot.build_tickets_payload(page=2)
        self.assertIn("Page — `3 / 3`", text2)
        self.assertIn("`#5`", text2)
        self.assertIn("`#1`", text2)
        self.assertNotIn("`#6`", text2)
        self.assertIn(b"adm_tickets_page_open_1", datas(btns2))
        self.assertNotIn(b"adm_tickets_page_open_3", datas(btns2))

    def test_tickets_payload_page_clamps(self):
        for uid in range(4000, 4000 + 25):
            bot.create_ticket(uid)
        # Negative page -> first page; huge page -> last page.
        text_low, _ = bot.build_tickets_payload(page=-5)
        self.assertIn("Page — `1 / 2`", text_low)
        self.assertIn("`#25`", text_low)
        text_high, _ = bot.build_tickets_payload(page=999)
        self.assertIn("Page — `2 / 2`", text_high)
        self.assertIn("`#1`", text_high)
        self.assertNotIn("`#25`", text_high)
        # Defaults stay backward-compatible: no args = page 0.
        text_def, _ = bot.build_tickets_payload()
        self.assertIn("Page — `1 / 2`", text_def)

    def test_tickets_payload_defaults_to_open_only(self):
        # The list defaults to OPEN (what needs action); closed
        # tickets hide behind the "All tickets" toggle.
        a, _ = bot.create_ticket(5001)
        b, _ = bot.create_ticket(5002)
        c, _ = bot.create_ticket(5003)
        bot.close_ticket(c["id"])
        text, btns = bot.build_tickets_payload()
        datas = [x.type.data for row in btns for x in row]
        self.assertIn("**Open** — `2` · **Total** — `3`", text)
        self.assertIn(f"`#{a['id']}`", text)
        self.assertIn(f"`#{b['id']}`", text)
        self.assertNotIn(f"`#{c['id']}`", text)
        self.assertIn(b"adm_tickets_filter_all", datas)
        self.assertNotIn(b"adm_tickets_filter_open", datas)
        text_all, btns_all = bot.build_tickets_payload(status_filter="all")
        self.assertIn(f"`#{c['id']}`", text_all)
        datas_all = [x.type.data for row in btns_all for x in row]
        self.assertIn(b"adm_tickets_filter_open", datas_all)
        self.assertNotIn(b"adm_tickets_filter_all", datas_all)

    def test_tickets_payload_open_filter_paginates(self):
        # 25 open + 5 closed: the open filter has 2 pages of open
        # tickets only; the all filter has 2 pages of everything.
        closed_ids = []
        for uid in range(6000, 6000 + 5):
            t, _ = bot.create_ticket(uid)
            bot.close_ticket(t["id"])
            closed_ids.append(t["id"])
        for uid in range(6100, 6100 + 25):
            bot.create_ticket(uid)
        text0, _ = bot.build_tickets_payload(page=0)
        self.assertIn("Page — `1 / 2`", text0)
        for cid in closed_ids:
            self.assertNotIn(f"`#{cid}`", text0)
        text1, _ = bot.build_tickets_payload(page=1)
        self.assertIn("Page — `2 / 2`", text1)
        for cid in closed_ids:
            self.assertNotIn(f"`#{cid}`", text1)
        text_all1, _ = bot.build_tickets_payload(page=1, status_filter="all")
        self.assertIn("Page — `2 / 2`", text_all1)
        self.assertTrue(any(f"`#{cid}`" in text_all1 for cid in closed_ids))

    def test_close_stale_tickets_closes_only_stale_open(self):
        from datetime import datetime, timedelta

        old = (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d %H:%M")
        stale, _ = bot.create_ticket(7001)
        recent, _ = bot.create_ticket(7002)
        closed, _ = bot.create_ticket(7003)
        bot.close_ticket(closed["id"])
        with sqlite3.connect(self._tmp_db) as conn:
            conn.execute(
                "UPDATE support_tickets SET last_message_at=? WHERE id=?",
                (old, stale["id"]),
            )
            conn.execute(
                "UPDATE support_tickets SET last_message_at=? WHERE id=?",
                (old, closed["id"]),
            )
        bot.user_chat_state[7001] = True
        closed_n = bot.close_stale_tickets(days=3)
        self.assertEqual(closed_n, 1)
        self.assertEqual(bot.get_ticket(stale["id"])["status"], "closed")
        self.assertTrue(bot.get_ticket(stale["id"])["closed_at"])
        self.assertEqual(bot.get_ticket(recent["id"])["status"], "open")
        self.assertEqual(bot.get_ticket(closed["id"])["status"], "closed")
        # Mirrors a manual close: the next DM opens a NEW ticket.
        self.assertNotIn(7001, bot.user_chat_state)

    def test_close_stale_tickets_sends_no_notification(self):
        from datetime import datetime, timedelta

        old = (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d %H:%M")
        stale, _ = bot.create_ticket(7001)
        with sqlite3.connect(self._tmp_db) as conn:
            conn.execute(
                "UPDATE support_tickets SET last_message_at=? WHERE id=?",
                (old, stale["id"]),
            )
        sent = []

        async def _fake_send(entity, text=None, **kwargs):
            sent.append((entity, text))

        old_send = bot.send_premium
        bot.send_premium = _fake_send
        try:
            self.assertEqual(bot.close_stale_tickets(days=3), 1)
        finally:
            bot.send_premium = old_send
        self.assertEqual(sent, [])

    def test_close_stale_tickets_returns_zero_when_nothing_stale(self):
        self.assertEqual(bot.close_stale_tickets(days=3), 0)
        ticket, _ = bot.create_ticket(7001)
        self.assertEqual(bot.close_stale_tickets(days=3), 0)
        self.assertEqual(bot.get_ticket(ticket["id"])["status"], "open")

    def test_close_greeting_tickets_closes_only_greeting_only_open(self):
        # Greeting-only open ticket: closed.
        greet, _ = bot.create_ticket(7101)
        bot.add_ticket_message(greet["id"], "user", "hy bro")
        bot.add_ticket_message(greet["id"], "user", "hello sir")
        # Real-question ticket: stays open.
        real, _ = bot.create_ticket(7102)
        bot.add_ticket_message(real["id"], "user", "mujhe hack chahiye")
        # Mixed greeting + question: stays open.
        mixed, _ = bot.create_ticket(7103)
        bot.add_ticket_message(mixed["id"], "user", "hello sir")
        bot.add_ticket_message(mixed["id"], "user", "mere paise kahan gaye")
        # No messages at all: left alone.
        empty, _ = bot.create_ticket(7104)
        # Already-closed greeting ticket: not counted again.
        done, _ = bot.create_ticket(7105)
        bot.add_ticket_message(done["id"], "user", "hi bhai")
        bot.close_ticket(done["id"])
        bot.user_chat_state[7101] = True
        closed_n = bot.close_greeting_tickets()
        self.assertEqual(closed_n, 1)
        self.assertEqual(bot.get_ticket(greet["id"])["status"], "closed")
        self.assertTrue(bot.get_ticket(greet["id"])["closed_at"])
        self.assertEqual(bot.get_ticket(real["id"])["status"], "open")
        self.assertEqual(bot.get_ticket(mixed["id"])["status"], "open")
        self.assertEqual(bot.get_ticket(empty["id"])["status"], "open")
        self.assertEqual(bot.get_ticket(done["id"])["status"], "closed")
        # Mirrors a manual close: the next DM opens a NEW ticket.
        self.assertNotIn(7101, bot.user_chat_state)

    def test_close_greeting_tickets_sends_no_notification(self):
        greet, _ = bot.create_ticket(7101)
        bot.add_ticket_message(greet["id"], "user", "hello sir")
        sent = []

        async def _fake_send(entity, text=None, **kwargs):
            sent.append((entity, text))

        old_send = bot.send_premium
        bot.send_premium = _fake_send
        try:
            self.assertEqual(bot.close_greeting_tickets(), 1)
        finally:
            bot.send_premium = old_send
        self.assertEqual(sent, [])

    def test_close_greeting_tickets_returns_zero_when_nothing_to_close(self):
        self.assertEqual(bot.close_greeting_tickets(), 0)
        real, _ = bot.create_ticket(7101)
        bot.add_ticket_message(real["id"], "user", "mujhe hack chahiye")
        self.assertEqual(bot.close_greeting_tickets(), 0)
        self.assertEqual(bot.get_ticket(real["id"])["status"], "open")

    def test_backup_restore_round_trips_tickets(self):
        ticket, _ = bot.create_ticket(999)
        bot.add_ticket_message(ticket["id"], "user", "pehla")
        bot.add_ticket_message(ticket["id"], "admin", "jawab")
        bot.tracked_users[999] = 12345
        bot.user_join_dates[999] = "2026-11-07"
        bot.user_meta[999] = {"referred_by": 0, "referrals": 0,
                              "last_seen": "2026-11-07", "vip": 0}
        data = json.loads(json.dumps(bot.build_backup_data()))
        self.assertEqual(len(data["support_tickets"]), 1)
        self.assertEqual(data["support_tickets"][0]["messages"][0]["text"], "pehla")
        # Wipe everything, like a Render redeploy wiping bot_data.db.
        bot.tracked_users.clear()
        with sqlite3.connect(self._tmp_db) as conn:
            conn.execute("DELETE FROM support_ticket_messages")
            conn.execute("DELETE FROM support_tickets")
            conn.execute("DELETE FROM users")
        bot.restore_from_dict(data)
        restored = bot.list_tickets()
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0]["id"], ticket["id"])
        self.assertEqual(restored[0]["status"], "open")
        msgs = bot.get_ticket_messages(ticket["id"])
        self.assertEqual(
            [(m["sender"], m["text"]) for m in msgs],
            [("user", "pehla"), ("admin", "jawab")],
        )

    def test_old_backup_without_tickets_keeps_live_ones(self):
        ticket, _ = bot.create_ticket(999)
        data = json.loads(json.dumps(bot.build_backup_data()))
        del data["support_tickets"]
        bot.restore_from_dict(data)
        self.assertEqual(len(bot.list_tickets()), 1)
        self.assertEqual(bot.list_tickets()[0]["id"], ticket["id"])


class TestIsGreeting(unittest.TestCase):
    """is_greeting() matches ONLY a bare greeting — anything else in
    the message means a real request that must open a ticket."""

    def test_bare_greetings_match(self):
        for text in (
            "hy", "hello", "hellow", "hii", "hey", "namaste",
            "HELLO", "Hello!", "hiii 👋", "👋 hello", "helloooo",
            "heyy", "good morning", "Good Morning!", "assalamualaikum",
            "salam", "helo", "hallo", "  hello  ", "GOOD EVENING",
            "sat sri akal", "ram ram", "salaam",
            # 2026-11-08: greeting + ONE address word also counts —
            # almost nobody writes a bare "hello" in this audience.
            "hy bro", "hello sir", "hi bhai", "good morning sir",
            "namaste bhai", "hello dost", "hey yaar", "hii boss",
            "hello ji", "hiii bro", "hello bhaiya", "hi didi",
            "hello madam", "Hello, sir", "good evening sir",
        ):
            self.assertTrue(bot.is_greeting(text), text)

    def test_anything_else_does_not_match(self):
        for text in (
            "", "hello mujhe hack chahiye", "hi bro help karo",
            "mere paise", "hi, mujhe number hack chahiye",
            "good morning sir mujhe help chahiye", "ok", "123",
            "👋", "hellohello",
            "hey admin", "hi mujhe vip chahiye",
            # Address word + a real request is still a request,
            # even with the address word at the end or middle.
            "hello sir mujhe hack chahiye", "hi bhai help karo",
            "hello bro mere paise",
            "good morning sir help chahiye",
            "hello bro hello", "sir hello", "bro",
        ):
            self.assertFalse(bot.is_greeting(text), text)


class TestGreetingAutoReply(unittest.IsolatedAsyncioTestCase):
    """A bare "hy"/"hello" DM must NOT open a ticket (2026-11-08):
    600+ tickets were mostly greetings. It gets one short auto-reply
    instead; a real message still opens a ticket, and a greeting
    inside an open ticket still goes to the admins."""

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_greet_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.custom_buttons.clear()
        bot.tracked_users.clear()
        bot.user_chat_state.clear()
        bot.auto_replies.clear()
        bot.rate_limit_bucket.clear()
        bot.init_db()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.tracked_users.clear()
        bot.user_chat_state.clear()
        bot.auto_replies.clear()
        bot.rate_limit_bucket.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    async def _drive(self, sender_id, raw_text):
        event = _FakeEvent()
        event.sender_id = sender_id
        event.raw_text = raw_text
        event.media = None
        event.is_reply = False

        async def _get_sender():
            return SimpleNamespace(first_name="Test")

        event.get_sender = _get_sender
        sent = []

        async def _fake_send(entity, text=None, **kwargs):
            sent.append((entity, text))

        class _FakeMsg:
            async def delete(self):
                return None

        async def _fake_reply(event_, text=None, **kwargs):
            return _FakeMsg()

        async def _fake_edit(target, text=None, **kwargs):
            return None

        old = (bot.send_premium, bot.reply_premium, bot.edit_premium)
        bot.send_premium = _fake_send
        bot.reply_premium = _fake_reply
        bot.edit_premium = _fake_edit
        try:
            await bot.seamless_chat_handler(event)
        finally:
            bot.send_premium, bot.reply_premium, bot.edit_premium = old
        return sent

    async def test_greeting_variants_get_auto_reply_no_ticket(self):
        variants = (
            "hy", "hello", "hellow", "hii", "hey", "namaste",
            "HELLO", "Hello!", "hiii 👋", "👋 hello", "helloooo",
            "heyy", "good morning", "Good Morning!", "assalamualaikum",
            "salam", "helo", "hallo",
        )
        for i, text in enumerate(variants):
            uid = 8000 + i
            sent = await self._drive(uid, text)
            self.assertIsNone(bot.get_open_ticket(uid), text)
            to_user = [t for e, t in sent if e == uid]
            self.assertEqual(len(to_user), 1, text)
            self.assertIn("/start", to_user[0], text)
            self.assertFalse(
                any(e in (111, 222) for e, _ in sent), text
            )

    async def test_greeting_plus_question_opens_ticket(self):
        sent = await self._drive(8100, "hello mujhe hack chahiye")
        ticket = bot.get_open_ticket(8100)
        self.assertIsNotNone(ticket)
        self.assertEqual(
            [e for e, _ in sent if e == 8100], [],
        )
        self.assertTrue(any(e in (111, 222) for e, _ in sent))

    async def test_non_greeting_opens_ticket(self):
        sent = await self._drive(8101, "mere paise wapas chahiye")
        self.assertIsNotNone(bot.get_open_ticket(8101))
        self.assertEqual([e for e, _ in sent if e == 8101], [])

    async def test_greeting_with_open_ticket_goes_to_ticket(self):
        ticket, _ = bot.create_ticket(8102)
        sent = await self._drive(8102, "hello")
        self.assertEqual([e for e, _ in sent if e == 8102], [])
        self.assertEqual(bot.get_ticket(ticket["id"])["status"], "open")
        msgs = bot.get_ticket_messages(ticket["id"])
        self.assertEqual([m["text"] for m in msgs], ["hello"])


class TestSupportTicketsHandlers(unittest.IsolatedAsyncioTestCase):
    """Ticket flows through the real handlers (fake events, no network)."""

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_tickets_h_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.custom_buttons.clear()
        bot.tracked_users.clear()
        bot.user_chat_state.clear()
        bot.init_db()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.tracked_users.clear()
        bot.user_chat_state.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    @staticmethod
    def _answering(event):
        async def _answer(text=None, **kwargs):
            event.calls.append(("answer", text, kwargs))

        event.answer = _answer

    async def test_support_button_creates_then_reuses_ticket(self):
        event = _FakeEvent()
        event.sender_id = 999
        self._answering(event)
        await bot.user_support_cb(event)
        first = bot.get_open_ticket(999)
        self.assertIsNotNone(first)
        responds = [c for c in event.calls if c[0] == "respond"]
        self.assertIn(f"Ticket #{first['id']}", responds[0][1])
        self.assertIn("khul gaya", responds[0][1])

        event2 = _FakeEvent()
        event2.sender_id = 999
        self._answering(event2)
        await bot.user_support_cb(event2)
        self.assertEqual(bot.get_open_ticket(999)["id"], first["id"])
        responds2 = [c for c in event2.calls if c[0] == "respond"]
        self.assertIn("pehle se khula hai", responds2[0][1])

    async def test_end_support_closes_open_ticket(self):
        ticket, _ = bot.create_ticket(999)
        bot.user_chat_state[999] = True
        event = _FakeEvent()
        event.sender_id = 999
        self._answering(event)
        await bot.user_end_support_cb(event)
        self.assertEqual(bot.get_ticket(ticket["id"])["status"], "closed")
        self.assertFalse(bot.user_chat_state.get(999))
        edits = [c for c in event.calls if c[0] == "edit"]
        self.assertIn(f"Ticket #{ticket['id']}", edits[0][1])

    async def test_admin_close_via_router_notifies_user(self):
        ticket, _ = bot.create_ticket(999)
        bot.user_chat_state[999] = True
        event = _FakeEvent()
        event.sender_id = 111  # admin (tests run with ADMIN_IDS=111,222)
        event.data = f"adm_close_ticket_{ticket['id']}".encode()
        self._answering(event)
        sent = []

        async def _fake_send(entity, text, **kwargs):
            sent.append((entity, text))

        old_send = bot.send_premium
        bot.send_premium = _fake_send
        try:
            await bot.admin_callback_router(event)
        finally:
            bot.send_premium = old_send
        self.assertEqual(bot.get_ticket(ticket["id"])["status"], "closed")
        self.assertFalse(bot.user_chat_state.get(999))
        self.assertTrue(any(
            entity == 999 and f"Ticket #{ticket['id']}" in text
            for entity, text in sent
        ))
        edits = [c for c in event.calls if c[0] == "edit"]
        self.assertIn("CLOSED", edits[0][1])

    async def test_admin_reopen_via_router_notifies_user(self):
        ticket, _ = bot.create_ticket(999)
        bot.close_ticket(ticket["id"])
        event = _FakeEvent()
        event.sender_id = 111
        event.data = f"adm_reopen_ticket_{ticket['id']}".encode()
        self._answering(event)
        sent = []

        async def _fake_send(entity, text, **kwargs):
            sent.append((entity, text))

        old_send = bot.send_premium
        bot.send_premium = _fake_send
        try:
            await bot.admin_callback_router(event)
        finally:
            bot.send_premium = old_send
        self.assertEqual(bot.get_ticket(ticket["id"])["status"], "open")
        self.assertTrue(bot.user_chat_state.get(999))
        self.assertTrue(any(
            entity == 999 and "phir se khul gaya" in text
            for entity, text in sent
        ))

    async def test_tickets_slash_lists_open_tickets(self):
        ticket, _ = bot.create_ticket(999)
        event = _FakeEvent()
        event.sender_id = 111
        await bot.tickets_slash(event)
        replies = [c for c in event.calls if c[0] == "reply"]
        self.assertEqual(len(replies), 1)
        self.assertIn(f"#{ticket['id']}", replies[0][1])
        self.assertTrue(any(
            b.type.data == f"adm_ticket_{ticket['id']}".encode()
            for row in replies[0][2]["buttons"] for b in row
        ))

    async def test_tickets_list_paginates_via_router(self):
        for uid in range(9000, 9000 + 25):
            bot.create_ticket(uid)

        async def _route(data: bytes):
            event = _FakeEvent()
            event.sender_id = 111
            event.data = data
            self._answering(event)
            await bot.admin_callback_router(event)
            edits = [c for c in event.calls if c[0] == "edit"]
            self.assertEqual(len(edits), 1)
            return edits[0][1]

        text0 = await _route(b"adm_open_tickets")
        # edit_premium renders markdown to plain text + entities,
        # so the edited text has no ** or ` markers.
        self.assertIn("Page — 1 / 2", text0)
        text1 = await _route(b"adm_tickets_page_open_1")
        self.assertIn("Page — 2 / 2", text1)
        text_all = await _route(b"adm_tickets_filter_all")
        self.assertIn("Total — 25", text_all)
        # Out-of-range page clamps instead of erroring.
        text_clamped = await _route(b"adm_tickets_page_open_99")
        self.assertIn("Page — 2 / 2", text_clamped)

    async def test_tickets_cleanup_via_router(self):
        from datetime import datetime, timedelta

        greet, _ = bot.create_ticket(9201)
        bot.add_ticket_message(greet["id"], "user", "hy bro")
        real, _ = bot.create_ticket(9202)
        bot.add_ticket_message(real["id"], "user", "mujhe hack chahiye")
        stale, _ = bot.create_ticket(9203)
        bot.add_ticket_message(stale["id"], "user", "mere paise kahan gaye")
        old = (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d %H:%M")
        with sqlite3.connect(self._tmp_db) as conn:
            conn.execute(
                "UPDATE support_tickets SET last_message_at=? WHERE id=?",
                (old, stale["id"]),
            )
        event = _FakeEvent()
        event.sender_id = 111
        event.data = b"adm_tickets_cleanup"
        self._answering(event)
        await bot.admin_callback_router(event)
        answers = [c for c in event.calls if c[0] == "answer"]
        self.assertEqual(len(answers), 1)
        self.assertIn("1 purane + 1 greeting", answers[0][1])
        edits = [c for c in event.calls if c[0] == "edit"]
        self.assertEqual(len(edits), 1)
        # edit_premium renders markdown to plain text + entities.
        self.assertNotIn(f"#{greet['id']} —", edits[0][1])
        self.assertNotIn(f"#{stale['id']} —", edits[0][1])
        self.assertIn(f"#{real['id']} —", edits[0][1])
        self.assertEqual(bot.get_ticket(greet["id"])["status"], "closed")
        self.assertEqual(bot.get_ticket(stale["id"])["status"], "closed")
        self.assertEqual(bot.get_ticket(real["id"])["status"], "open")


class TestAdminDesignSystem(unittest.TestCase):
    """Full admin panel UI upgrade (2026-11-07): one slim design
    system — admin_header / admin_section / admin_empty — applied to
    every admin screen. UI-only: every callback, command and flow is
    unchanged, and no old ASCII box survives in an admin payload."""

    OLD_BOX_CHARS = ("╭", "╮", "╰", "╯", "┏", "┓", "┗", "┛", "┃", "┆", "✦", "━━━")

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_adminui_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.custom_buttons.clear()
        bot.tracked_users.clear()
        bot.user_chat_state.clear()
        bot.init_db()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.tracked_users.clear()
        bot.user_chat_state.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    def assertNoOldBoxes(self, text, where=""):
        for ch in self.OLD_BOX_CHARS:
            self.assertNotIn(ch, text, f"{where}: old box char {ch!r}")

    # --- The design-system helpers themselves ---

    def test_admin_header_is_slim(self):
        head = bot.admin_header("👑 ROYAL VIP ADMIN CONSOLE", "ZERO-SLASH v4.0")
        self.assertIn("ROYAL VIP ADMIN CONSOLE", head)
        self.assertIn("ZERO-SLASH v4.0", head)
        self.assertIn(bot.ADMIN_RULE, head)
        self.assertNoOldBoxes(head, "admin_header")

    def test_admin_header_without_subtitle(self):
        head = bot.admin_header("TICKETS")
        self.assertIn("TICKETS", head)
        self.assertIn(bot.ADMIN_RULE, head)

    def test_admin_section_renders_bullet_rows(self):
        sec = bot.admin_section("👥 AUDIENCE", ["Peers — `4`", "VIPs — `1`"])
        self.assertIn("**👥 AUDIENCE**", sec)
        self.assertIn("• Peers — `4`", sec)
        self.assertIn("• VIPs — `1`", sec)

    def test_admin_empty(self):
        self.assertEqual(bot.admin_empty("Abhi koi ticket nahi hai."),
                         "📭 *Abhi koi ticket nahi hai.*")

    # --- Hub: grouped, callbacks unchanged ---

    def test_hub_grouping_and_unchanged_callbacks(self):
        # Home hub (2026-11-29 easy-to-use rework): 8 buttons — the
        # 4 most-used actions direct + 4 group openers. The callbacks
        # that left this hub now live on the group pages, so every
        # old callback is still reachable (asserted below across
        # hub + group pages, not just the hub).
        hub = bot.get_admin_inline_hub()
        datas = [b.type.data for row in hub for b in row]
        self.assertEqual(
            sorted(datas),
            sorted([
                b"adm_refresh_stats", b"adm_open_bc",
                b"adm_open_find", b"adm_open_tickets",
                b"adm_open_content", b"adm_open_users",
                b"adm_open_system", b"adm_open_pay",
            ]),
        )
        labels = [[b.text for b in row] for row in hub]
        # Row order: direct actions first, then group openers.
        self.assertEqual(labels[0], ["Live Analytics", "Broadcast Hub"])
        self.assertEqual(labels[1], ["Find User", "Tickets"])
        self.assertEqual(labels[2], ["Content", "Users"])
        self.assertEqual(labels[3], ["System", "Payment"])

    def test_group_pages_keep_every_old_callback(self):
        # Every callback the old 12-button hub carried must still be
        # reachable from hub + group pages — layout moved, callbacks
        # did not.
        all_datas = set()
        for rows in (
            bot.get_admin_inline_hub(),
            bot.build_content_group_payload()[1],
            bot.build_users_group_payload()[1],
            bot.build_system_group_payload()[1],
            bot.build_payment_admin_payload()[1],
        ):
            for row in rows:
                for b in row:
                    all_datas.add(b.type.data)
        for old in (
            b"adm_refresh_stats", b"adm_open_bc",
            b"adm_open_btn_analytics",
            b"adm_open_theme", b"adm_open_mb",
            b"adm_open_cb", b"adm_cb_create",
            b"adm_open_tickets", b"adm_open_ar",
            b"adm_open_fj", b"adm_mb_preview",
            b"adm_toggle_maint_inline",
        ):
            self.assertIn(old, all_datas, old)

    def test_home_text_has_live_card_and_section_map(self):
        text = bot.build_admin_home_text()
        self.assertIn("Sigma Bro · Admin", text)
        self.assertIn(f"`{len(bot.tracked_users):,}`", text)
        for label in ("Members", "Diamond VIP", "Uptime", "Content", "Users", "System", "Payment"):
            self.assertIn(label, text)
        self.assertNoOldBoxes(text, "admin home")

    # --- Payload screens: sections, no old boxes ---

    def test_stats_payload_sections(self):
        text, btns = bot.build_stats_payload()
        self.assertIn("EXECUTIVE ANALYTICS", text)
        self.assertIn("**👥 AUDIENCE & HEALTH**", text)
        self.assertIn("**🎯 MODULE ENGAGEMENT", text)
        self.assertIn("**⚙️ ENGINE CONFIG**", text)
        self.assertIn("▰", text)  # gold health bar kept
        self.assertTrue(any(
            b.type.data == b"adm_refresh_stats" for row in btns for b in row
        ))
        self.assertNoOldBoxes(text, "stats")

    def test_other_payloads_are_slim(self):
        payloads = {
            "theme": bot.build_theme_studio_payload()[0],
            "broadcast": bot.build_broadcast_hub_payload()[0],
            "menu_banner": bot.build_menu_banner_payload()[0],
            "force_join": bot.build_force_join_payload()[0],
            "auto_replies": bot.build_auto_replies_payload()[0],
        }
        for name, text in payloads.items():
            self.assertNoOldBoxes(text, name)
        self.assertIn("Active Motion Theme", payloads["theme"])
        self.assertIn("TARGET TELEMETRY", payloads["broadcast"])
        self.assertIn("CURRENT BRANDING", payloads["menu_banner"])
        self.assertIn("Active Channels", payloads["force_join"])
        self.assertIn("Active Trigger Rules", payloads["auto_replies"])

    # --- Tickets: new format, same callbacks ---

    def test_tickets_payload_new_format(self):
        ticket, _ = bot.create_ticket(999)
        text, btns = bot.build_tickets_payload()
        self.assertIn("SUPPORT TICKETS", text)
        self.assertIn("**Open** — `1`", text)
        self.assertIn(f"• `#{ticket['id']}` — `999`", text)
        self.assertTrue(any(
            b.type.data == f"adm_ticket_{ticket['id']}".encode()
            for row in btns for b in row
        ))
        self.assertNoOldBoxes(text, "tickets list")

    def test_tickets_payload_empty_state(self):
        text, btns = bot.build_tickets_payload()
        self.assertIn("Abhi koi ticket nahi hai.", text)
        # Empty list still offers the cleanup button + filter toggle.
        self.assertEqual(len(btns), 3)
        self.assertEqual(btns[2], bot.HOME_BACK_ROW)
        self.assertEqual(
            [b.type.data for b in btns[0]], [b"adm_tickets_cleanup"]
        )
        self.assertEqual(
            [b.type.data for b in btns[1]], [b"adm_tickets_filter_all"]
        )

    def test_ticket_detail_new_format(self):
        ticket, _ = bot.create_ticket(999)
        bot.add_ticket_message(ticket["id"], "user", "hello admin")
        text, btns = bot.build_ticket_detail_payload(ticket["id"])
        self.assertIn("TICKET #1", text)
        self.assertIn("`#1`", text)
        self.assertIn("hello admin", text)
        self.assertTrue(any(
            b.type.data == f"adm_close_ticket_{ticket['id']}".encode()
            for row in btns for b in row
        ))
        self.assertNoOldBoxes(text, "ticket detail")

    # --- Intercept card: slim, still routable ---

    def test_intercept_caption_slim_and_routable(self):
        ticket, _ = bot.create_ticket(999)
        caption = bot.build_intercept_caption(
            "Mishbah", 999, "diamond", False, "help chahiye", ticket
        )
        self.assertIn(f"Ticket #{ticket['id']}", caption)
        self.assertIn("🆔 `999`", caption)
        self.assertIn("DIAMOND VIP", caption)
        self.assertIn("help chahiye", caption)
        self.assertNoOldBoxes(caption, "intercept")

    # --- Custom buttons list + preview: slim, entities intact ---

    def test_custom_buttons_payload_slim_and_empty_state(self):
        plain, _ents, btns = bot.build_custom_buttons_payload()
        self.assertIn("CUSTOM MESSAGE BUTTONS", plain)
        self.assertIn("Abhi koi custom button nahi hai.", plain)
        self.assertTrue(any(
            b.type.data == b"adm_cb_create" for row in btns for b in row
        ))
        self.assertNoOldBoxes(plain, "custom buttons list")

    def test_preview_header_slim(self):
        text, _ = bot.preview_custom_button_multi(
            "Sale", "red", [("first", []), ("second", [])]
        )
        self.assertIn("PREVIEW MESSAGE BUTTON", text)
        self.assertIn("Message 1", text)
        self.assertIn("Message 2", text)
        self.assertNoOldBoxes(text, "button preview")

    # --- Sweep: no admin payload uses the old boxes anymore ---

    def test_no_admin_payload_uses_old_boxes(self):
        ticket, _ = bot.create_ticket(999)
        bid = bot.create_custom_button("B", "Hello", "blue", 111)
        texts = [
            bot.build_admin_home_text(),
            bot.build_stats_payload()[0],
            bot.build_theme_studio_payload()[0],
            bot.build_broadcast_hub_payload()[0],
            bot.build_menu_banner_payload()[0],
            bot.build_force_join_payload()[0],
            bot.build_auto_replies_payload()[0],
            bot.build_tickets_payload()[0],
            bot.build_ticket_detail_payload(ticket["id"])[0],
            bot.build_intercept_caption("A", 999, False, False, "hi", ticket),
            bot.build_custom_buttons_payload()[0],
            bot.preview_custom_button_multi("N", "blue", [("x", [])])[0],
            bot.build_button_analytics_payload()[0],
            bot.build_button_click_detail_payload(bid)[0],
        ]
        for text in texts:
            self.assertNoOldBoxes(text, "admin payload sweep")


class TestAdminEasyToUse(unittest.TestCase):
    """Admin panel simplification (2026-11-29): 16 top-level buttons
    grouped into 8 on home + Content / Users / System sub-keyboards.
    No function lost: every old label still routes, every old
    callback still lives on hub + group pages, Back returns home."""

    OLD_LABELS = [
        "📊 Stats", "📈 Status",
        "📣 Broadcast", "✉️ Send Message",
        "🎬 Set Sequence", "🖼️ Menu & Banner",
        "🔗 Force Join", "💬 Auto-Replies",
        "👑 Manage Admins", "🔍 Find User",
        "🎨 Anim Theme", "🛠️ Maintenance",
        "💾 Backup", "🔄 Restore",
        "👋 Toggle Welcome", "🧹 Cleanup",
    ]

    def _all_keyboards(self):
        return {
            "home": bot.get_admin_keyboard(),
            "content": bot.get_admin_group_keyboard("content"),
            "users": bot.get_admin_group_keyboard("users"),
            "system": bot.get_admin_group_keyboard("system"),
        }

    def _labels(self, rows):
        return [btn.button.text for row in rows for btn in row]

    def test_home_keyboard_is_eight_buttons(self):
        labels = self._labels(bot.get_admin_keyboard())
        self.assertEqual(len(labels), 8)
        self.assertEqual(
            labels,
            [
                "📊 Stats", "📣 Broadcast",
                "🔍 Find User", "🎫 Tickets",
                "🎨 Content", "👥 Users",
                "⚙️ System", "💳 Payment",
            ],
        )

    def test_every_old_label_still_on_some_keyboard(self):
        seen = set()
        for rows in self._all_keyboards().values():
            seen.update(self._labels(rows))
        for label in self.OLD_LABELS:
            self.assertIn(label, seen, label)

    def test_every_group_keyboard_ends_with_back(self):
        for name in ("content", "users", "system"):
            rows = bot.get_admin_group_keyboard(name)
            self.assertEqual(
                [btn.button.text for btn in rows[-1]], ["⬅ Back"], name
            )

    def test_unknown_group_falls_back_to_home(self):
        self.assertEqual(
            self._labels(bot.get_admin_group_keyboard("nope")),
            self._labels(bot.get_admin_keyboard()),
        )

    def test_all_keyboard_labels_dispatch(self):
        # Same rule as test_keyboard_labels_dispatch, extended to
        # the group keyboards: every label is in ADMIN_KB_LABELS
        # and some NewMessage pattern matches the exact tapped text.
        import re

        src = _read_all_sources()
        patterns = re.findall(r'''pattern=r"([^"]*)"''', src)
        for name, rows in self._all_keyboards().items():
            for label in self._labels(rows):
                self.assertIn(label.lower(), bot.ADMIN_KB_LABELS, label)
                matched = any(re.search(p, label) for p in patterns)
                self.assertTrue(matched, f"{name}: no handler matches {label!r}")

    def test_most_used_actions_one_tap_from_home(self):
        # Stats, Broadcast, Find User and Tickets stay on home.
        labels = self._labels(bot.get_admin_keyboard())
        for label in ("📊 Stats", "📣 Broadcast", "🔍 Find User", "🎫 Tickets"):
            self.assertIn(label, labels, label)


class TestUserMenuButtonReturnsHome(unittest.IsolatedAsyncioTestCase):
    """🏠 Menu (usr_menu) from support chat: closes the open ticket
    and shows the main user menu. The user menu itself is untouched
    (see TestContactSupportMessageButton)."""

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_menu_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        bot.custom_buttons.clear()
        bot.user_chat_state.clear()
        bot.admin_chat_state.clear()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.user_chat_state.clear()
        bot.admin_chat_state.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    async def test_menu_button_closes_ticket_and_shows_menu(self):
        ticket, _ = bot.create_ticket(999)
        bot.user_chat_state[999] = True
        shown = []

        async def _fake_menu(peer):
            shown.append(peer)

        old_menu = bot.send_user_menu
        bot.send_user_menu = _fake_menu
        try:
            ev = _FakeCallbackEvent(b"usr_menu", sender_id=999)
            await bot.user_menu_cb(ev)
        finally:
            bot.send_user_menu = old_menu
        self.assertEqual(bot.get_ticket(ticket["id"])["status"], "closed")
        self.assertFalse(bot.user_chat_state.get(999))
        self.assertEqual(shown, [999])

    async def test_menu_button_without_ticket_still_shows_menu(self):
        shown = []

        async def _fake_menu(peer):
            shown.append(peer)

        old_menu = bot.send_user_menu
        bot.send_user_menu = _fake_menu
        try:
            ev = _FakeCallbackEvent(b"usr_menu", sender_id=998)
            await bot.user_menu_cb(ev)
        finally:
            bot.send_user_menu = old_menu
        self.assertIsNone(bot.get_open_ticket(998))
        self.assertEqual(shown, [998])


def _fake_video_event(caption=""):
    """A minimal stand-in for a Telethon NewMessage event carrying a
    video (MessageMediaDocument with a video/mp4 Document)."""
    from types import SimpleNamespace

    doc = SimpleNamespace(
        id=123456789,
        access_hash=987654321,
        file_reference=b"ref-bytes-123",
        mime_type="video/mp4",
    )
    ev = _FakeEvent()
    ev.sender_id = 111
    ev.raw_text = caption
    ev.message = SimpleNamespace(message=caption, entities=[])
    ev.media = SimpleNamespace(document=doc)
    ev.video = doc
    ev.photo = None
    return ev


def _fake_photo_event(caption=""):
    """Same, but a photo (MessageMediaPhoto)."""
    from types import SimpleNamespace

    photo = SimpleNamespace(
        id=555666777, access_hash=111222333, file_reference=b"photo-ref"
    )
    ev = _FakeEvent()
    ev.sender_id = 111
    ev.raw_text = caption
    ev.message = SimpleNamespace(message=caption, entities=[])
    ev.media = SimpleNamespace(photo=photo)
    ev.video = None
    ev.photo = photo
    return ev


VIDEO_MEDIA = {
    "kind": "video",
    "id": 123456789,
    "access_hash": 987654321,
    "file_reference": "cmVmLWJ5dGVzLTEyMw==",  # base64 of b"ref-bytes-123"
    "mime_type": "video/mp4",
}


class TestCustomButtonVideo(unittest.IsolatedAsyncioTestCase):
    """2026-11-07 live bug: an admin could not even ADD a video to a
    custom button. A video-only message has no raw_text, so the
    MESSAGE TEXT step rejected it ("Message text khaali nahi ho
    sakta") and the flow stalled; a video WITH a caption stored only
    the caption and silently dropped the video; on tap only text was
    ever sent. The fix stores the video's Telegram media reference
    (document id + access hash + file reference) with the message and
    re-sends it on tap."""

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_btn_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        bot.custom_buttons.clear()
        bot.admin_chat_state.clear()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.admin_chat_state.clear()
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    async def _drive_admin_handler(self, ev):
        """Drive handle_admin_chat_state directly: it raises
        StopPropagation after handling (normal Telethon flow)."""
        from telethon import events as _tg_events

        try:
            await bot.handle_admin_chat_state(ev)
        except _tg_events.StopPropagation:
            pass

    # --- Media reference capture ---

    def test_extract_media_reference_from_video_event(self):
        ref = bot.extract_media_reference(_fake_video_event())
        self.assertEqual(ref["kind"], "video")
        self.assertEqual(ref["id"], 123456789)
        self.assertEqual(ref["access_hash"], 987654321)
        self.assertEqual(ref["mime_type"], "video/mp4")
        import base64

        self.assertEqual(
            base64.b64decode(ref["file_reference"]), b"ref-bytes-123"
        )

    def test_extract_media_reference_from_photo_event(self):
        ref = bot.extract_media_reference(_fake_photo_event())
        self.assertEqual(ref["kind"], "photo")
        self.assertEqual(ref["id"], 555666777)

    def test_extract_media_reference_none_for_text_only(self):
        ev = _fake_admin_event("hello", [])
        ref = bot.extract_media_reference(ev)
        self.assertIsNone(ref)

    def test_media_to_input_file_round_trips(self):
        from telethon.tl.types import InputDocument, InputPhoto

        f = bot.media_to_input_file(VIDEO_MEDIA)
        self.assertIsInstance(f, InputDocument)
        self.assertEqual((f.id, f.access_hash), (123456789, 987654321))
        self.assertEqual(bytes(f.file_reference), b"ref-bytes-123")
        photo_media = {
            "kind": "photo",
            "id": 555666777,
            "access_hash": 111222333,
            "file_reference": "cGhvdG8tcmVm",
        }
        pf = bot.media_to_input_file(photo_media)
        self.assertIsInstance(pf, InputPhoto)
        self.assertIsNone(bot.media_to_input_file(None))
        self.assertIsNone(bot.media_to_input_file({"kind": "video"}))

    # --- Creation step accepts a video (the user's actual complaint) ---

    async def test_creation_step_accepts_video_only_message(self):
        bot.admin_chat_state[111] = {"step": "cb_step_text", "name": "Vid"}
        ev = _fake_video_event()
        await self._drive_admin_handler(ev)
        state = bot.admin_chat_state.get(111)
        self.assertIsNotNone(state)
        self.assertEqual(state.get("step"), "cb_step_more")
        self.assertEqual(len(state.get("messages") or []), 1)
        self.assertEqual(state["messages"][0].get("media", {}).get("kind"), "video")
        # No "khaali" rejection was sent.
        self.assertFalse(
            any("khaali" in str(c[1]) for c in ev.calls if c[0] == "reply")
        )

    async def test_creation_step_accepts_video_with_caption(self):
        bot.admin_chat_state[111] = {"step": "cb_step_text", "name": "Vid"}
        ev = _fake_video_event("Dekho ye video!")
        await self._drive_admin_handler(ev)
        state = bot.admin_chat_state.get(111)
        self.assertEqual(state.get("step"), "cb_step_more")
        self.assertEqual(state["messages"][0]["text"], "Dekho ye video!")
        self.assertEqual(state["messages"][0].get("media", {}).get("kind"), "video")

    async def test_creation_step_still_rejects_empty_text_without_media(self):
        bot.admin_chat_state[111] = {"step": "cb_step_text", "name": "Vid"}
        ev = _FakeEvent()
        ev.sender_id = 111
        ev.raw_text = ""
        ev.message = SimpleNamespace(message="", entities=[])
        ev.media = None
        ev.video = None
        ev.photo = None
        await self._drive_admin_handler(ev)
        self.assertEqual(bot.admin_chat_state[111].get("step"), "cb_step_text")

    # --- Storage ---

    def test_video_only_message_creates_button(self):
        btn_id = bot.create_custom_button(
            "Vid", "", "blue", 111,
            messages=[{"text": "", "entities": [], "media": VIDEO_MEDIA}],
        )
        msgs = bot.get_button_messages(bot.custom_buttons[btn_id])
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0].get("media"), VIDEO_MEDIA)

    def test_video_with_caption_stores_both(self):
        btn_id = bot.create_custom_button(
            "Vid", "Dekho!", "blue", 111,
            messages=[{"text": "Dekho!", "entities": [], "media": VIDEO_MEDIA}],
        )
        msgs = bot.get_button_messages(bot.custom_buttons[btn_id])
        self.assertEqual(msgs[0]["text"], "Dekho!")
        self.assertEqual(msgs[0].get("media"), VIDEO_MEDIA)

    def test_media_round_trips_through_db(self):
        btn_id = bot.create_custom_button(
            "Vid", "", "blue", 111,
            messages=[{"text": "", "entities": [], "media": VIDEO_MEDIA}],
        )
        bot.custom_buttons.clear()
        bot.load_from_db()
        msgs = bot.get_button_messages(bot.custom_buttons[btn_id])
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0].get("media"), VIDEO_MEDIA)

    def test_mixed_text_and_video_messages_keep_order(self):
        btn_id = bot.create_custom_button(
            "Mix", "Pehla text", "green", 111,
            messages=[
                {"text": "Pehla text", "entities": []},
                {"text": "", "entities": [], "media": VIDEO_MEDIA},
                {"text": "Aakhri text", "entities": []},
            ],
        )
        msgs = bot.get_button_messages(bot.custom_buttons[btn_id])
        self.assertEqual(len(msgs), 3)
        self.assertIsNone(msgs[0].get("media"))
        self.assertEqual(msgs[1].get("media"), VIDEO_MEDIA)
        self.assertIsNone(msgs[2].get("media"))

    # --- Tap sends the video ---

    async def test_tap_sends_video_file(self):
        import re

        btn_id = bot.create_custom_button(
            "Vid", "", "blue", 111,
            messages=[{"text": "", "entities": [], "media": VIDEO_MEDIA}],
        )
        event = _FakeEvent()
        event.sender_id = 999
        event.pattern_match = re.match(
            rb"^usr_btn_(\d+)$", f"usr_btn_{btn_id}".encode()
        )
        event.calls = []

        async def _answer(text=None, **kwargs):
            event.calls.append(("answer", text, kwargs))

        event.answer = _answer
        await bot.custom_button_tap(event)
        responds = [c for c in event.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 1)
        from telethon.tl.types import InputDocument

        sent_file = responds[0][2].get("file")
        self.assertIsInstance(sent_file, InputDocument)
        self.assertEqual(sent_file.id, 123456789)

    async def test_tap_sends_video_with_caption(self):
        import re

        btn_id = bot.create_custom_button(
            "Vid", "Dekho!", "blue", 111,
            messages=[{"text": "Dekho!", "entities": [], "media": VIDEO_MEDIA}],
        )
        event = _FakeEvent()
        event.sender_id = 999
        event.pattern_match = re.match(
            rb"^usr_btn_(\d+)$", f"usr_btn_{btn_id}".encode()
        )
        event.calls = []

        async def _answer(text=None, **kwargs):
            event.calls.append(("answer", text, kwargs))

        event.answer = _answer
        await bot.custom_button_tap(event)
        responds = [c for c in event.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 1)
        self.assertEqual(responds[0][1], "Dekho!")
        self.assertIn("file", responds[0][2])

    async def test_tap_text_only_button_sends_no_file(self):
        import re

        btn_id = bot.create_custom_button(
            "Txt", "Sirf text", "blue", 111
        )
        event = _FakeEvent()
        event.sender_id = 999
        event.pattern_match = re.match(
            rb"^usr_btn_(\d+)$", f"usr_btn_{btn_id}".encode()
        )
        event.calls = []

        async def _answer(text=None, **kwargs):
            event.calls.append(("answer", text, kwargs))

        event.answer = _answer
        await bot.custom_button_tap(event)
        responds = [c for c in event.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 1)
        self.assertEqual(responds[0][1], "Sirf text")
        self.assertNotIn("file", responds[0][2])

    # --- Preview + backup ---

    def test_preview_shows_video_marker(self):
        text, _ = bot.preview_custom_button_multi(
            "Vid", "blue", [("", [], VIDEO_MEDIA)]
        )
        self.assertIn("🎬 Video", text)

    def test_backup_restore_round_trips_media(self):
        bot.create_custom_button(
            "Vid", "", "blue", 111,
            messages=[{"text": "Dekho!", "entities": [], "media": VIDEO_MEDIA}],
        )
        data = bot.build_backup_data()
        bot.custom_buttons.clear()
        bot.restore_from_dict(data)
        self.assertEqual(len(bot.custom_buttons), 1)
        msgs = bot.get_button_messages(
            next(iter(bot.custom_buttons.values()))
        )
        self.assertEqual(msgs[0].get("media"), VIDEO_MEDIA)

    def test_old_backup_without_media_restores_fine(self):
        bot.create_custom_button("Txt", "Hello", "green", 111)
        data = bot.build_backup_data()
        # Strip media keys, like a backup from before this feature.
        for b in data["custom_buttons"]:
            for m in b.get("messages", []):
                m.pop("media", None)
        bot.custom_buttons.clear()
        bot.restore_from_dict(data)
        self.assertEqual(len(bot.custom_buttons), 1)
        msgs = bot.get_button_messages(
            next(iter(bot.custom_buttons.values()))
        )
        self.assertEqual(msgs[0]["text"], "Hello")
        self.assertIsNone(msgs[0].get("media"))

    def test_old_schema_db_gains_media_column_and_keeps_buttons(self):
        # A DB file from before the video fix has no media_json column
        # on custom_button_messages. init_db must add it, and the old
        # text button must still load (media None).
        import sqlite3

        old_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_btn_"), "bot_data.db"
        )
        with sqlite3.connect(old_db) as conn:
            conn.execute(
                "CREATE TABLE custom_buttons (id INTEGER PRIMARY KEY "
                "AUTOINCREMENT, name TEXT UNIQUE NOT NULL, text TEXT NOT "
                "NULL, style TEXT NOT NULL DEFAULT 'blue', created_by "
                "INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, "
                "icon INTEGER, entities_json TEXT NOT NULL DEFAULT '[]', "
                "name_entities_json TEXT NOT NULL DEFAULT '[]')"
            )
            conn.execute(
                "CREATE TABLE custom_button_messages (id INTEGER PRIMARY "
                "KEY AUTOINCREMENT, button_id INTEGER NOT NULL, position "
                "INTEGER NOT NULL, text TEXT NOT NULL, entities_json TEXT "
                "NOT NULL DEFAULT '[]', UNIQUE(button_id, position))"
            )
            conn.execute(
                "INSERT INTO custom_buttons (name, text, style, "
                "created_by, created_at) VALUES ('Old', 'Hello', 'blue', "
                "111, '2026-11-07 10:00')"
            )
            conn.execute(
                "INSERT INTO custom_button_messages (button_id, position, "
                "text, entities_json) VALUES (1, 0, 'Hello', '[]')"
            )
        bot.DB_PATH = type(bot.DB_PATH)(old_db)
        bot.init_db()
        with sqlite3.connect(old_db) as conn:
            cols = {
                row[1]
                for row in conn.execute(
                    "PRAGMA table_info(custom_button_messages)"
                )
            }
        self.assertIn("media_json", cols)
        bot.custom_buttons.clear()
        bot.load_from_db()
        self.assertEqual(len(bot.custom_buttons), 1)
        msgs = bot.get_button_messages(
            next(iter(bot.custom_buttons.values()))
        )
        self.assertEqual(msgs[0]["text"], "Hello")
        self.assertIsNone(msgs[0].get("media"))
        try:
            os.remove(old_db)
        except OSError:
            pass

# ---------------------------------------------------------------------------
# Full media in custom buttons + buttons advance + VIP tiers + targeted
# broadcast (2026-11-07, user: "Media full — audio, sticker, GIF bhi"
# and "Sab advance kar, ek hi chiz nahe"). Reproduce-first: these tests
# were written BEFORE the implementation, against the 5ccfc75 code.
# ---------------------------------------------------------------------------

_MEDIA_IDS = {
    "video": (123456789, 987654321, b"ref-bytes-123", "video/mp4"),
    "photo": (555666777, 111222333, b"photo-ref", "image/jpeg"),
    "document": (777888999, 123123123, b"doc-ref", "application/pdf"),
    "audio": (888999000, 234234234, b"audio-ref", "audio/mpeg"),
    "voice": (999000111, 345345345, b"voice-ref", "audio/ogg"),
    "sticker": (111000222, 456456456, b"sticker-ref", "image/webp"),
    "gif": (222000333, 567567567, b"gif-ref", "video/mp4"),
}


def _media_dict(kind):
    import base64

    did, ahash, ref, mime = _MEDIA_IDS[kind]
    return {
        "kind": kind,
        "id": did,
        "access_hash": ahash,
        "file_reference": base64.b64encode(ref).decode(),
        "mime_type": mime,
    }


def _fake_media_event(kind, caption=""):
    """A minimal stand-in for a Telethon NewMessage event carrying a
    document-kind media: document / audio / voice / sticker / gif."""
    from types import SimpleNamespace

    did, ahash, ref, mime = _MEDIA_IDS[kind]
    doc = SimpleNamespace(
        id=did, access_hash=ahash, file_reference=ref, mime_type=mime
    )
    ev = _FakeEvent()
    ev.sender_id = 111
    ev.raw_text = caption
    ev.message = SimpleNamespace(message=caption, entities=[])
    ev.media = SimpleNamespace(document=doc)
    ev.video = None
    ev.photo = None
    ev.document = doc
    ev.audio = doc if kind == "audio" else None
    ev.voice = doc if kind == "voice" else None
    ev.sticker = doc if kind == "sticker" else None
    ev.gif = doc if kind == "gif" else None
    return ev


def _fake_text_event(text, sender_id=111):
    """A _FakeEvent carrying plain text (admin input step)."""
    from types import SimpleNamespace

    ev = _FakeEvent()
    ev.sender_id = sender_id
    ev.raw_text = text
    ev.message = SimpleNamespace(message=text, entities=[])
    ev.media = None
    ev.video = None
    ev.photo = None
    ev.audio = None
    ev.voice = None
    ev.sticker = None
    ev.gif = None
    ev.document = None
    return ev


class _FakeCallbackEvent(_FakeEvent):
    def __init__(self, data: bytes, sender_id=111):
        super().__init__()
        self.data = data
        self.sender_id = sender_id

    async def answer(self, text=None, **kwargs):
        self.calls.append(("answer", text, kwargs))

    async def delete(self):
        self.calls.append(("delete",))


class _FakeMsg:
    def __init__(self):
        self.calls = []
        self.id = 4242

    async def edit(self, text, **kwargs):
        self.calls.append(("edit", text, kwargs))

    async def delete(self):
        self.calls.append(("delete",))


class _FakeBroadcastEvent(_FakeEvent):
    def __init__(self):
        super().__init__()
        self.sender_id = 111
        self.raw_text = "Hello sabko!"
        self.text = "Hello sabko!"
        self.fwd_from = None
        self.media = None
        self.msg = _FakeMsg()

    async def reply(self, text, **kwargs):
        self.calls.append(("reply", text, kwargs))
        return self.msg

    async def respond(self, text=None, **kwargs):
        self.calls.append(("respond", text, kwargs))
        return self.msg


class _FakeBcClient:
    def __init__(self):
        self.sent = []

    async def get_input_entity(self, uid):
        return uid

    async def send_message(self, entity, text, **kwargs):
        self.sent.append((entity, text, kwargs))
        return SimpleNamespace(id=777)


class _TempDbTestCase(unittest.IsolatedAsyncioTestCase):
    """Temp-DB base: mirrors TestCustomButtonVideo's setUp, plus the
    tracked-user globals the tier/broadcast tests need."""

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_adv_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        bot.custom_buttons.clear()
        bot.admin_chat_state.clear()
        self._old_tracked = dict(bot.tracked_users)
        self._old_meta = {k: dict(v) for k, v in bot.user_meta.items()}
        self._old_joins = dict(bot.user_join_dates)
        self._old_blocked = set(bot.blocked_users)
        self._old_banned = set(bot.banned_users)
        bot.tracked_users.clear()
        bot.user_meta.clear()
        bot.user_join_dates.clear()
        bot.blocked_users.clear()
        bot.banned_users.clear()

    def tearDown(self):
        bot.custom_buttons.clear()
        bot.admin_chat_state.clear()
        bot.tracked_users.clear()
        bot.tracked_users.update(self._old_tracked)
        bot.user_meta.clear()
        bot.user_meta.update(self._old_meta)
        bot.user_join_dates.clear()
        bot.user_join_dates.update(self._old_joins)
        bot.blocked_users.clear()
        bot.blocked_users.update(self._old_blocked)
        bot.banned_users.clear()
        bot.banned_users.update(self._old_banned)
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    async def _drive_admin_handler(self, ev):
        from telethon import events as _tg_events

        try:
            await bot.handle_admin_chat_state(ev)
        except _tg_events.StopPropagation:
            pass

    async def _drive_router(self, data: bytes, sender_id=111):
        ev = _FakeCallbackEvent(data, sender_id=sender_id)
        try:
            await bot.admin_callback_router(ev)
        except Exception:
            # Router bugs surface as assertion failures below, not here.
            raise
        return ev

    async def _tap(self, btn_id, sender_id=999):
        import re

        event = _FakeEvent()
        event.sender_id = sender_id
        event.pattern_match = re.match(
            rb"^usr_btn_(\d+)$", f"usr_btn_{btn_id}".encode()
        )
        event.calls = []

        async def _answer(text=None, **kwargs):
            event.calls.append(("answer", text, kwargs))

        event.answer = _answer
        await bot.custom_button_tap(event)
        return event

class TestAdminEasyToUseRouter(_TempDbTestCase):
    """Group-page callbacks route to the same payloads the old
    keyboard buttons produced."""

    def _edit_text(self, ev):
        edits = [c for c in ev.calls if c[0] == "edit"]
        self.assertTrue(edits, ev.calls)
        return edits[-1][1]

    async def test_sensitive_actions_require_root_admin(self):
        with patch("state.ADMIN_IDS", [111, 555]), patch("config.ROOT_ADMINS", [111]):
            for action in (b"adm_sec_addadmin", b"adm_secdelid_111", b"adm_res_confirm_old"):
                event = await self._drive_router(action, sender_id=555)
                self.assertEqual(event.calls[-1][1], "Root admin access required.")
            self.assertNotIn(555, bot.admin_chat_state)

    async def test_empty_send_reports_missing_message(self):
        import admin_slash

        event = SimpleNamespace(sender_id=111, is_reply=False,
                                pattern_match=SimpleNamespace(group=lambda n: "999" if n == 1 else None))
        with patch.object(admin_slash, "send_premium", new_callable=AsyncMock) as send:
            with patch.object(admin_slash, "reply_premium", new_callable=AsyncMock) as reply:
                await admin_slash.send_dm_manual(event)
        send.assert_not_awaited()
        self.assertIn("Message text", reply.await_args.args[1])

    async def test_open_content_users_system_pages(self):
        for data, marker in (
            (b"adm_open_content", "CONTENT"),
            (b"adm_open_users", "USERS"),
            (b"adm_open_system", "SYSTEM"),
        ):
            ev = await self._drive_router(data)
            self.assertIn(marker, self._edit_text(ev), data)

    async def test_open_pay_page_and_mark_paid(self):
        import state
        import subscription

        old_sub = state.subscription
        state.subscription = dict(
            subscription.DEFAULT_SUBSCRIPTION,
            due_date="2099-01-01",
            payer_id=9123256058,
        )
        owner = subscription.OWNER_ID
        owner_added = owner not in state.ADMIN_IDS
        if owner_added:
            state.ADMIN_IDS.append(owner)
        try:
            ev = await self._drive_router(b"adm_open_pay", sender_id=owner)
            text = self._edit_text(ev)
            self.assertIn("SUBSCRIPTION", text)
            self.assertIn("9123256058", text)
            self.assertIn("7056291013", text)
            self.assertIn("2099-01-01", text)
            datas = [
                b.type.data
                for row in bot.build_payment_admin_payload(viewer_id=owner)[1]
                for b in row
            ]
            self.assertIn(b"adm_pay_1", datas)
            ev = await self._drive_router(b"adm_pay_1", sender_id=owner)
            answers = [c for c in ev.calls if c[0] == "answer"]
            self.assertTrue(any("1 month paid" in (a[1] or "") for a in answers))
            self.assertEqual(state.subscription["due_date"], "2099-01-31")
            self.assertEqual(state.subscription["months_paid"], 1)
            self.assertIn("SUBSCRIPTION", self._edit_text(ev))
        finally:
            state.subscription = old_sub
            if owner_added and owner in state.ADMIN_IDS:
                state.ADMIN_IDS.remove(owner)

    async def test_open_pay_page_non_owner_gets_payment_flow(self):
        """29 Nov 15:50 IST fix: a non-owner admin tapping Payment
        must see the payer payment flow (month-choice + QR), never
        the mark-paid confirmation page."""
        import state
        import subscription

        old_sub = state.subscription
        state.subscription = dict(
            subscription.DEFAULT_SUBSCRIPTION,
            due_date="2026-12-29",
            payer_id=9123256058,
        )
        try:
            ev = await self._drive_router(b"adm_open_pay", sender_id=111)
            text = self._edit_text(ev)
            self.assertIn("₹300", text)
            self.assertNotIn("SUBSCRIPTION", text)
            edits = [c for c in ev.calls if c[0] == "edit"]
            btns = edits[-1][2].get("buttons") or []
            datas = [b.type.data for row in btns for b in row]
            self.assertIn(b"sub_pay_1", datas)
            self.assertIn(b"sub_pay_custom", datas)
            self.assertNotIn(b"adm_pay_1", datas)
            self.assertNotIn(b"adm_pay_2", datas)
            self.assertNotIn(b"adm_pay_3", datas)
        finally:
            state.subscription = old_sub

    async def test_mark_paid_button_rejected_for_non_owner(self):
        """A non-owner tapping a stale adm_pay_* button changes
        NOTHING and gets the owner-only alert."""
        import state
        import subscription

        old_sub = state.subscription
        state.subscription = dict(
            subscription.DEFAULT_SUBSCRIPTION,
            due_date="2026-12-29",
            payer_id=9123256058,
            months_paid=0,
        )
        try:
            ev = await self._drive_router(b"adm_pay_3", sender_id=111)
            answers = [c for c in ev.calls if c[0] == "answer"]
            self.assertTrue(
                any("sirf owner" in (a[1] or "") for a in answers)
            )
            self.assertEqual(state.subscription["due_date"], "2026-12-29")
            self.assertEqual(state.subscription["months_paid"], 0)
            # The stale confirmation page is replaced by the payer flow.
            text = self._edit_text(ev)
            self.assertIn("₹300", text)
            self.assertNotIn("SUBSCRIPTION", text)
        finally:
            state.subscription = old_sub

    async def test_open_find_sets_inspect_state(self):
        ev = await self._drive_router(b"adm_open_find")
        self.assertIn("VIP USER INSPECTOR", self._edit_text(ev))
        self.assertEqual(
            bot.admin_chat_state[111].get("step"), "inspect_user_id"
        )
        bot.admin_chat_state.clear()

    async def test_open_status_shows_diagnostics(self):
        ev = await self._drive_router(b"adm_open_status")
        self.assertIn("SYSTEM DIAGNOSTICS", self._edit_text(ev))

    async def test_open_cleanup_purges_blocked(self):
        bot.tracked_users[9001] = 123
        bot.user_meta[9001] = {}
        bot.user_join_dates[9001] = "2026-11-29"
        bot.blocked_users.add(9001)
        ev = await self._drive_router(b"adm_open_cleanup")
        self.assertIn("Remove blocked users?", self._edit_text(ev))
        self.assertIn(9001, bot.blocked_users)
        ev = await self._drive_router(b"adm_confirm_cleanup")
        self.assertIn("Removed 1 blocked user records", self._edit_text(ev))
        self.assertNotIn(9001, bot.blocked_users)
        self.assertNotIn(9001, bot.tracked_users)

    def test_invalid_restore_leaves_users_in_db_and_memory(self):
        bot.save_user(101, 777)
        bot.tracked_users[101] = 777
        for payload in ({}, {"tracked": {"202": 888}, "blocked": ["bad"]},
                        {"tracked": {"202": 888}, "messages": {"1": None}}):
            with self.assertRaises((ValueError, AttributeError)):
                bot.restore_from_dict(payload)
            self.assertEqual(bot.tracked_users, {101: 777})
            with bot.get_connection() as conn:
                self.assertEqual(conn.execute("SELECT user_id FROM users").fetchall(), [(101,)])

    async def test_broadcast_preview_requires_one_matching_confirmation(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import admin_router

        bot.tracked_users[101] = 777
        event = SimpleNamespace(sender_id=111, raw_text="Hello", media=None, reply=AsyncMock())
        with patch.object(admin_router, "execute_broadcast", new_callable=AsyncMock) as send:
            await admin_router.preview_broadcast(event, False)
            send.assert_not_awaited()
            confirm = bot.admin_chat_state[111]["confirm"].encode()
            await self._drive_router(b"adm_bc_confirm_stale")
            send.assert_not_awaited()
            await self._drive_router(confirm)
            await self._drive_router(confirm)
            send.assert_awaited_once()

    async def test_scheduled_broadcast_uses_persisted_job_and_claims_once(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import admin_router
        import json

        source = SimpleNamespace(chat_id=111, id=42, edit_date=None)
        draft = {"event": source, "delay_minutes": 1, "audience": "all", "should_pin": False}
        job_id = admin_router._queue_broadcast(111, draft)
        self.assertIsNotNone(job_id)
        self.assertIsNone(admin_router._queue_broadcast(111, draft))
        self.assertIsNone(admin_router.cancel_broadcast(111, "stale"))
        self.assertEqual(admin_router.cancel_broadcast(111, job_id), "Scheduled broadcast cancelled.")
        job_id = admin_router._queue_broadcast(111, draft)
        job = json.loads(bot.get_setting(admin_router._SCHEDULE_KEY))
        job["due"] = 0
        bot.set_setting(admin_router._SCHEDULE_KEY, json.dumps(job))
        with patch.object(admin_router.core.client, "get_messages", new=AsyncMock(return_value=source)):
            with patch.object(admin_router, "execute_broadcast", new_callable=AsyncMock) as send:
                await admin_router.run_due_broadcast()
                await admin_router.run_due_broadcast()
                send.assert_awaited_once_with(
                    source, False, audience="all", admin_id=111, run_id=job_id
                )

    async def test_open_welcome_toggles(self):
        import state

        old = state.welcome_enabled
        try:
            ev = await self._drive_router(b"adm_open_welcome")
            self.assertEqual(state.welcome_enabled, not old)
            self.assertIn("SYSTEM", self._edit_text(ev))
        finally:
            state.welcome_enabled = old

    async def test_open_backup_sends_file(self):
        import core
        import os
        import tempfile

        tmp = tempfile.mkdtemp(prefix="sigma_bro_backup_test_")
        old_cwd = os.getcwd()
        sent = []

        class _FakeClient:
            async def send_file(self, peer, *a, **kw):
                sent.append((peer, kw.get("caption", "")))
                return type("M", (), {"id": 9})()

        old_client = core.client
        core.client = _FakeClient()
        os.chdir(tmp)
        try:
            ev = await self._drive_router(b"adm_open_backup")
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0][0], 111)
            self.assertIn("MASTER BACKUP", sent[0][1])
            self.assertFalse(os.path.exists(os.path.join(tmp, "backup.json")))
        finally:
            core.client = old_client
            os.chdir(old_cwd)


class TestCustomButtonFullMedia(_TempDbTestCase):
    """2026-11-07 live bug (follow-up to the video fix): a generic FILE
    uploaded as a button message never arrived — only its caption text
    did. extract_media_reference only knew video/photo, and its .media
    fallback only accepted video-mime documents. Same for audio,
    voice, sticker and GIF: extend capture + replay to every kind."""

    def test_extract_media_reference_per_kind(self):
        for kind in ("document", "audio", "voice", "sticker", "gif"):
            with self.subTest(kind=kind):
                ref = bot.extract_media_reference(_fake_media_event(kind))
                self.assertEqual(ref["kind"], kind)
                did, ahash, _ref, mime = _MEDIA_IDS[kind]
                self.assertEqual(ref["id"], did)
                self.assertEqual(ref["access_hash"], ahash)
                self.assertEqual(ref["mime_type"], mime)

    def test_extract_media_reference_document_from_plain_document(self):
        # A file with NO event attribute set (only .media) still
        # captures as kind "document".
        from types import SimpleNamespace

        doc = SimpleNamespace(
            id=777888999,
            access_hash=123123123,
            file_reference=b"doc-ref",
            mime_type="application/pdf",
        )
        ev = _FakeEvent()
        ev.sender_id = 111
        ev.raw_text = ""
        ev.message = SimpleNamespace(message="", entities=[])
        ev.media = SimpleNamespace(document=doc)
        ev.video = None
        ev.photo = None
        ev.document = None
        ev.audio = None
        ev.voice = None
        ev.sticker = None
        ev.gif = None
        ref = bot.extract_media_reference(ev)
        self.assertEqual(ref["kind"], "document")

    def test_extract_media_reference_video_mime_document_stays_video(self):
        # A video sent as a plain document (video mime, no video
        # attribute) stays kind "video" — never reclassified.
        from types import SimpleNamespace

        doc = SimpleNamespace(
            id=123456789,
            access_hash=987654321,
            file_reference=b"ref-bytes-123",
            mime_type="video/mp4",
        )
        ev = _FakeEvent()
        ev.sender_id = 111
        ev.raw_text = ""
        ev.message = SimpleNamespace(message="", entities=[])
        ev.media = SimpleNamespace(document=doc)
        ev.video = None
        ev.photo = None
        ev.document = doc
        ev.audio = None
        ev.voice = None
        ev.sticker = None
        ev.gif = None
        ref = bot.extract_media_reference(ev)
        self.assertEqual(ref["kind"], "video")

    def test_extract_voice_from_attributes_only(self):
        # A voice note visible ONLY via .media + real Telethon
        # attributes (no event.voice set) classifies as voice.
        from types import SimpleNamespace

        from telethon.tl.types import DocumentAttributeAudio

        doc = SimpleNamespace(
            id=999000111,
            access_hash=345345345,
            file_reference=b"voice-ref",
            mime_type="audio/ogg",
            attributes=[DocumentAttributeAudio(duration=5, voice=True)],
        )
        ev = _FakeEvent()
        ev.sender_id = 111
        ev.raw_text = ""
        ev.message = SimpleNamespace(message="", entities=[])
        ev.media = SimpleNamespace(document=doc)
        ev.video = None
        ev.photo = None
        ev.document = None
        ev.audio = None
        ev.voice = None
        ev.sticker = None
        ev.gif = None
        ref = bot.extract_media_reference(ev)
        self.assertEqual(ref["kind"], "voice")

    def test_media_to_input_file_per_kind(self):
        from telethon.tl.types import InputDocument

        for kind in ("document", "audio", "voice", "sticker", "gif"):
            with self.subTest(kind=kind):
                f = bot.media_to_input_file(_media_dict(kind))
                self.assertIsInstance(f, InputDocument)
                self.assertEqual(f.id, _MEDIA_IDS[kind][0])

    def test_media_tag_per_kind(self):
        expected = {
            "video": "🎬 Video",
            "photo": "🖼 Photo",
            "document": "📁 File",
            "audio": "🎵 Audio",
            "voice": "🎙 Voice",
            "sticker": "✨ Sticker",
            "gif": "🎞 GIF",
        }
        for kind, tag in expected.items():
            with self.subTest(kind=kind):
                self.assertEqual(bot._media_tag(_media_dict(kind)), tag)

    async def test_creation_step_accepts_each_media_only(self):
        for kind in ("document", "audio", "voice", "sticker", "gif"):
            with self.subTest(kind=kind):
                bot.admin_chat_state[111] = {"step": "cb_step_text", "name": "M"}
                ev = _fake_media_event(kind)
                await self._drive_admin_handler(ev)
                state = bot.admin_chat_state.get(111)
                self.assertEqual(state.get("step"), "cb_step_more")
                self.assertEqual(
                    state["messages"][0].get("media", {}).get("kind"), kind
                )
                self.assertFalse(
                    any("khaali" in str(c[1]) for c in ev.calls if c[0] == "reply")
                )
                bot.admin_chat_state.pop(111, None)

    async def test_creation_step_accepts_document_with_caption(self):
        bot.admin_chat_state[111] = {"step": "cb_step_text", "name": "F"}
        ev = _fake_media_event("document", "Ye lo file!")
        await self._drive_admin_handler(ev)
        state = bot.admin_chat_state.get(111)
        self.assertEqual(state.get("step"), "cb_step_more")
        self.assertEqual(state["messages"][0]["text"], "Ye lo file!")
        self.assertEqual(state["messages"][0]["media"]["kind"], "document")

    async def test_creation_step_text_more_accepts_gif(self):
        bot.admin_chat_state[111] = {
            "step": "cb_step_text_more",
            "name": "G",
            "messages": [{"text": "Pehla", "entities": [], "media": None}],
        }
        ev = _fake_media_event("gif")
        await self._drive_admin_handler(ev)
        state = bot.admin_chat_state.get(111)
        self.assertEqual(len(state["messages"]), 2)
        self.assertEqual(state["messages"][1]["media"]["kind"], "gif")

    async def test_tap_sends_document_with_caption(self):
        btn_id = bot.create_custom_button(
            "F", "Ye lo file!", "blue", 111,
            messages=[{"text": "Ye lo file!", "entities": [], "media": _media_dict("document")}],
        )
        ev = await self._tap(btn_id)
        responds = [c for c in ev.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 1)
        self.assertEqual(responds[0][1], "Ye lo file!")
        from telethon.tl.types import InputDocument

        sent_file = responds[0][2].get("file")
        self.assertIsInstance(sent_file, InputDocument)
        self.assertEqual(sent_file.id, 777888999)

    async def test_tap_sends_document_only(self):
        btn_id = bot.create_custom_button(
            "F", "", "blue", 111,
            messages=[{"text": "", "entities": [], "media": _media_dict("document")}],
        )
        ev = await self._tap(btn_id)
        responds = [c for c in ev.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 1)
        self.assertIsNone(responds[0][1])
        self.assertIn("file", responds[0][2])

    async def test_tap_sends_audio_with_caption_in_one_send(self):
        btn_id = bot.create_custom_button(
            "A", "Sun lo!", "blue", 111,
            messages=[{"text": "Sun lo!", "entities": [], "media": _media_dict("audio")}],
        )
        ev = await self._tap(btn_id)
        responds = [c for c in ev.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 1)
        self.assertEqual(responds[0][1], "Sun lo!")
        self.assertIn("file", responds[0][2])

    async def test_tap_sends_gif_with_caption_in_one_send(self):
        btn_id = bot.create_custom_button(
            "G", "Dekho!", "blue", 111,
            messages=[{"text": "Dekho!", "entities": [], "media": _media_dict("gif")}],
        )
        ev = await self._tap(btn_id)
        responds = [c for c in ev.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 1)
        self.assertEqual(responds[0][1], "Dekho!")
        self.assertIn("file", responds[0][2])

    async def test_tap_sends_voice_then_caption_separately(self):
        # Voice notes do NOT support captions: media first, caption as
        # its own following text message — neither is dropped.
        btn_id = bot.create_custom_button(
            "V", "Sun lo!", "blue", 111,
            messages=[{"text": "Sun lo!", "entities": [], "media": _media_dict("voice")}],
        )
        ev = await self._tap(btn_id)
        responds = [c for c in ev.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 2)
        self.assertIsNone(responds[0][1])
        self.assertIn("file", responds[0][2])
        self.assertEqual(responds[1][1], "Sun lo!")
        self.assertNotIn("file", responds[1][2])

    async def test_tap_sends_sticker_then_caption_separately(self):
        btn_id = bot.create_custom_button(
            "S", "Ye lo!", "blue", 111,
            messages=[{"text": "Ye lo!", "entities": [], "media": _media_dict("sticker")}],
        )
        ev = await self._tap(btn_id)
        responds = [c for c in ev.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 2)
        self.assertIsNone(responds[0][1])
        self.assertIn("file", responds[0][2])
        self.assertEqual(responds[1][1], "Ye lo!")
        self.assertNotIn("file", responds[1][2])

    async def test_tap_voice_only_no_caption_is_one_send(self):
        btn_id = bot.create_custom_button(
            "V", "", "blue", 111,
            messages=[{"text": "", "entities": [], "media": _media_dict("voice")}],
        )
        ev = await self._tap(btn_id)
        responds = [c for c in ev.calls if c[0] == "respond"]
        self.assertEqual(len(responds), 1)
        self.assertIn("file", responds[0][2])

    async def test_mixed_media_messages_keep_order(self):
        btn_id = bot.create_custom_button(
            "Mix", "Pehla", "green", 111,
            messages=[
                {"text": "Pehla", "entities": []},
                {"text": "File wala", "entities": [], "media": _media_dict("document")},
                {"text": "Voice wala", "entities": [], "media": _media_dict("voice")},
                {"text": "Aakhri", "entities": []},
            ],
        )
        ev = await self._tap(btn_id)
        responds = [c for c in ev.calls if c[0] == "respond"]
        # text, doc+caption, voice, voice-caption, text = 5 sends.
        self.assertEqual(len(responds), 5)
        self.assertEqual(responds[0][1], "Pehla")
        self.assertNotIn("file", responds[0][2])
        self.assertEqual(responds[1][1], "File wala")
        self.assertIn("file", responds[1][2])
        self.assertIsNone(responds[2][1])
        self.assertIn("file", responds[2][2])
        self.assertEqual(responds[3][1], "Voice wala")
        self.assertEqual(responds[4][1], "Aakhri")

    def test_preview_tags_per_kind(self):
        tags = {
            "document": "📁 File",
            "audio": "🎵 Audio",
            "voice": "🎙 Voice",
            "sticker": "✨ Sticker",
            "gif": "🎞 GIF",
        }
        for kind, tag in tags.items():
            with self.subTest(kind=kind):
                text, _ = bot.preview_custom_button_multi(
                    "B", "blue", [("", [], _media_dict(kind))]
                )
                self.assertIn(tag, text)

    def test_backup_restore_round_trips_all_kinds(self):
        msgs = [
            {"text": "", "entities": [], "media": _media_dict(k)}
            for k in ("video", "photo", "document", "audio", "voice", "sticker", "gif")
        ]
        bot.create_custom_button("All", "", "blue", 111, messages=msgs)
        data = bot.build_backup_data()
        bot.custom_buttons.clear()
        bot.restore_from_dict(data)
        self.assertEqual(len(bot.custom_buttons), 1)
        restored = bot.get_button_messages(next(iter(bot.custom_buttons.values())))
        self.assertEqual(
            [m["media"]["kind"] for m in restored],
            ["video", "photo", "document", "audio", "voice", "sticker", "gif"],
        )

class TestButtonClicksAndSchedule(_TempDbTestCase):
    """Buttons advance (2026-11-07): click counts persisted per button,
    and an active window (live-from / live-until, admin types IST).
    Buttons outside their window hide from the user menu; tapping one
    via an old message says so in Hinglish. No window = always live."""

    def _make_button(self, name="B", **kw):
        return bot.create_custom_button(name, "Hello", "blue", 111, **kw)

    def test_click_count_starts_at_zero(self):
        bid = self._make_button()
        self.assertEqual(bot.custom_buttons[bid].get("clicks"), 0)

    async def test_tap_increments_clicks_and_survives_reload(self):
        bid = self._make_button()
        await self._tap(bid)
        await self._tap(bid)
        self.assertEqual(bot.custom_buttons[bid]["clicks"], 2)
        bot.custom_buttons.clear()
        bot.load_from_db()
        self.assertEqual(bot.custom_buttons[bid]["clicks"], 2)

    def test_button_is_live_no_window(self):
        self.assertTrue(bot.button_is_live({"clicks": 0}))
        self.assertTrue(bot.button_is_live({}))

    def test_button_is_live_inside_outside_window(self):
        from datetime import datetime, timezone

        btn = {
            "live_from": "2026-11-07T00:00:00Z",
            "live_until": "2026-11-09T00:00:00Z",
        }
        self.assertTrue(
            bot.button_is_live(btn, datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc))
        )
        self.assertFalse(
            bot.button_is_live(btn, datetime(2026, 11, 6, 12, 0, tzinfo=timezone.utc))
        )
        self.assertFalse(
            bot.button_is_live(btn, datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc))
        )

    def test_button_window_status(self):
        from datetime import datetime, timezone

        now = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(
            bot.button_window_status({}, now), ("live", None)
        )
        self.assertEqual(
            bot.button_window_status(
                {"live_from": "2026-11-09T00:00:00Z"}, now
            ),
            ("future", "2026-11-09T00:00:00Z"),
        )
        self.assertEqual(
            bot.button_window_status(
                {"live_until": "2026-11-07T00:00:00Z"}, now
            ),
            ("expired", "2026-11-07T00:00:00Z"),
        )

    def test_parse_button_window_full(self):
        frm, until = bot.parse_button_window("2026-11-08 18:00 | 2026-11-10 18:00")
        self.assertEqual(frm, "2026-11-08T12:30:00Z")
        self.assertEqual(until, "2026-11-10T12:30:00Z")

    def test_parse_button_window_date_only(self):
        # Date-only: from = 00:00 IST, until = 23:59 IST.
        frm, until = bot.parse_button_window("2026-11-08 | 2026-11-10")
        self.assertEqual(frm, "2026-11-07T18:30:00Z")
        self.assertEqual(until, "2026-11-10T18:29:00Z")

    def test_parse_button_window_one_side(self):
        frm, until = bot.parse_button_window("2026-11-08 18:00 |")
        self.assertEqual(frm, "2026-11-08T12:30:00Z")
        self.assertIsNone(until)
        frm, until = bot.parse_button_window("| 2026-11-10 18:00")
        self.assertIsNone(frm)
        self.assertEqual(until, "2026-11-10T12:30:00Z")

    def test_parse_button_window_invalid(self):
        for bad in (
            "kal se",
            "2026-11-08 18:00",
            "2026-13-01 10:00 | 2026-11-10 10:00",
            "2026-11-10 18:00 | 2026-11-08 18:00",
            "18:00 | 20:00",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    bot.parse_button_window(bad)

    def test_format_window_ist(self):
        self.assertEqual(
            bot.format_window_ist("2026-11-08T12:30:00Z"),
            "08 Nov 2026, 18:00 IST",
        )
        self.assertEqual(bot.format_window_ist(None), "—")
        self.assertEqual(bot.format_window_ist("junk"), "—")

    async def test_schedule_flow_sets_window(self):
        bid = self._make_button()
        bot.admin_chat_state[111] = {"step": "cb_step_schedule", "btn_id": bid}
        ev = _fake_text_event("2026-11-08 18:00 | 2026-11-10 18:00")
        await self._drive_admin_handler(ev)
        self.assertEqual(
            bot.custom_buttons[bid]["live_from"], "2026-11-08T12:30:00Z"
        )
        self.assertEqual(
            bot.custom_buttons[bid]["live_until"], "2026-11-10T12:30:00Z"
        )
        bot.custom_buttons.clear()
        bot.load_from_db()
        self.assertEqual(
            bot.custom_buttons[bid]["live_from"], "2026-11-08T12:30:00Z"
        )

    async def test_schedule_flow_rejects_bad_input_and_keeps_step(self):
        bid = self._make_button()
        bot.admin_chat_state[111] = {"step": "cb_step_schedule", "btn_id": bid}
        ev = _fake_text_event("kal se")
        await self._drive_admin_handler(ev)
        self.assertEqual(
            bot.admin_chat_state[111].get("step"), "cb_step_schedule"
        )
        self.assertIsNone(bot.custom_buttons[bid].get("live_from"))

    async def test_schedule_clear_removes_window(self):
        bid = self._make_button()
        bot.set_button_window(bid, "2026-11-08T12:30:00Z", "2026-11-10T12:30:00Z")
        bot.admin_chat_state[111] = {"step": "cb_step_schedule", "btn_id": bid}
        ev = _fake_text_event("clear")
        await self._drive_admin_handler(ev)
        self.assertIsNone(bot.custom_buttons[bid].get("live_from"))
        self.assertIsNone(bot.custom_buttons[bid].get("live_until"))

    def test_menu_hides_expired_and_future_buttons(self):
        from datetime import datetime, timezone, timedelta

        now = datetime.now(timezone.utc)
        past = (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        future = (now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        live_id = self._make_button("Live")
        exp_id = self._make_button(
            "Old", live_from="2026-01-01T00:00:00Z", live_until=past
        )
        fut_id = self._make_button("Soon", live_from=future)
        rows = bot.build_custom_button_rows()
        datas = [r[0].type.data for r in rows]
        self.assertIn(f"usr_btn_{live_id}".encode(), datas)
        self.assertNotIn(f"usr_btn_{exp_id}".encode(), datas)
        self.assertNotIn(f"usr_btn_{fut_id}".encode(), datas)

    async def test_tap_expired_replies_alert_and_does_not_count(self):
        from datetime import datetime, timezone, timedelta

        past = (datetime.now(timezone.utc) - timedelta(days=1)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        bid = self._make_button(
            "Old", live_from="2026-01-01T00:00:00Z", live_until=past
        )
        ev = await self._tap(bid)
        answers = [c for c in ev.calls if c[0] == "answer"]
        self.assertTrue(answers)
        self.assertIn("expire", str(answers[0][1]).lower())
        self.assertTrue(answers[0][2].get("alert"))
        self.assertFalse([c for c in ev.calls if c[0] == "respond"])
        self.assertEqual(bot.custom_buttons[bid]["clicks"], 0)

    async def test_tap_not_yet_live_replies_alert(self):
        from datetime import datetime, timezone, timedelta

        future = (datetime.now(timezone.utc) + timedelta(days=2)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        bid = self._make_button("Soon", live_from=future)
        ev = await self._tap(bid)
        answers = [c for c in ev.calls if c[0] == "answer"]
        self.assertTrue(answers)
        self.assertIn("live nahi hua", str(answers[0][1]).lower())
        self.assertTrue(answers[0][2].get("alert"))
        self.assertFalse([c for c in ev.calls if c[0] == "respond"])

    def test_manage_list_shows_clicks_and_window(self):
        bid = self._make_button()
        bot.increment_button_clicks(bid)
        bot.set_button_window(bid, "2026-11-08T12:30:00Z", "2026-11-10T12:30:00Z")
        plain, _, _ = bot.build_custom_buttons_payload()
        self.assertIn("👆 1 tap", plain)
        self.assertIn("08 Nov 2026", plain)

    def test_detail_payload_shows_clicks_window_and_actions(self):
        bid = self._make_button()
        bot.increment_button_clicks(bid)
        bot.increment_button_clicks(bid)
        bot.set_button_window(bid, "2026-11-08T12:30:00Z", "2026-11-10T12:30:00Z")
        text, _ents, btns = bot.build_custom_button_detail_payload(bid)
        self.assertIn("👆 2 taps", text)
        self.assertIn("08 Nov 2026", text)
        self.assertIn("Hello", text)
        datas = [b.type.data for row in btns for b in row]
        self.assertIn(f"adm_cb_sched_{bid}".encode(), datas)
        self.assertIn(f"adm_cb_del_{bid}".encode(), datas)

    async def test_router_opens_detail(self):
        bid = self._make_button()
        ev = await self._drive_router(f"adm_cb_detail_{bid}".encode())
        edits = [c for c in ev.calls if c[0] == "edit"]
        self.assertTrue(edits)
        self.assertIn("Hello", str(edits[0][1]))

    async def test_router_schedule_prompt_sets_state(self):
        bid = self._make_button()
        ev = await self._drive_router(f"adm_cb_sched_{bid}".encode())
        self.assertEqual(bot.admin_chat_state[111].get("step"), "cb_step_schedule")
        self.assertEqual(bot.admin_chat_state[111].get("btn_id"), bid)
        edits = [c for c in ev.calls if c[0] == "edit"]
        self.assertTrue(edits)
        self.assertIn("IST", str(edits[0][1]))

    def test_backup_restore_round_trips_clicks_and_window(self):
        bid = self._make_button()
        bot.increment_button_clicks(bid)
        bot.increment_button_clicks(bid)
        bot.set_button_window(bid, "2026-11-08T12:30:00Z", "2026-11-10T12:30:00Z")
        data = bot.build_backup_data()
        bot.custom_buttons.clear()
        bot.restore_from_dict(data)
        self.assertEqual(len(bot.custom_buttons), 1)
        restored = next(iter(bot.custom_buttons.values()))
        self.assertEqual(restored["clicks"], 2)
        self.assertEqual(restored["live_from"], "2026-11-08T12:30:00Z")
        self.assertEqual(restored["live_until"], "2026-11-10T12:30:00Z")

    def test_old_backup_without_clicks_restores_zero_and_no_window(self):
        self._make_button()
        data = bot.build_backup_data()
        for b in data["custom_buttons"]:
            b.pop("clicks", None)
            b.pop("live_from", None)
            b.pop("live_until", None)
        bot.custom_buttons.clear()
        bot.restore_from_dict(data)
        restored = next(iter(bot.custom_buttons.values()))
        self.assertEqual(restored.get("clicks"), 0)
        self.assertIsNone(restored.get("live_from"))
        self.assertIsNone(restored.get("live_until"))

    def test_old_schema_db_gains_clicks_and_window_columns(self):
        old_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_btn_"), "bot_data.db"
        )
        with sqlite3.connect(old_db) as conn:
            conn.execute(
                "CREATE TABLE custom_buttons (id INTEGER PRIMARY KEY "
                "AUTOINCREMENT, name TEXT UNIQUE NOT NULL, text TEXT NOT "
                "NULL, style TEXT NOT NULL DEFAULT 'blue', created_by "
                "INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, "
                "icon INTEGER, entities_json TEXT NOT NULL DEFAULT '[]', "
                "name_entities_json TEXT NOT NULL DEFAULT '[]')"
            )
            conn.execute(
                "INSERT INTO custom_buttons (name, text, style, "
                "created_by, created_at) VALUES ('Old', 'Hello', 'blue', "
                "111, '2026-11-07 10:00')"
            )
        bot.DB_PATH = type(bot.DB_PATH)(old_db)
        bot.init_db()
        with sqlite3.connect(old_db) as conn:
            cols = {
                row[1] for row in conn.execute("PRAGMA table_info(custom_buttons)")
            }
        self.assertIn("clicks", cols)
        self.assertIn("live_from", cols)
        self.assertIn("live_until", cols)
        bot.custom_buttons.clear()
        bot.load_from_db()
        self.assertEqual(len(bot.custom_buttons), 1)
        self.assertEqual(
            next(iter(bot.custom_buttons.values())).get("clicks"), 0
        )
        try:
            os.remove(old_db)
        except OSError:
            pass

class TestVipTiers(_TempDbTestCase):
    """VIP tiers (2026-11-07): the single vip 0/1 flag becomes tiers
    none / silver / gold / diamond. Top tier keeps the existing
    '👑 DIAMOND VIP' label. Existing vip=1 users migrate to diamond."""

    def _set_user(self, uid, **meta):
        bot.tracked_users[uid] = 1000 + uid
        base = {
            "referred_by": 0,
            "referrals": 0,
            "last_seen": "2026-11-07",
            "vip": 0,
            "tier": "none",
        }
        base.update(meta)
        bot.user_meta[uid] = base
        bot.user_join_dates[uid] = "2026-11-07"

    def test_normalise_legacy_vip_flag(self):
        self.assertEqual(bot.normalise_user_tier({"vip": 1}), "diamond")
        self.assertEqual(bot.normalise_user_tier({"vip": 0}), "none")
        self.assertEqual(bot.normalise_user_tier({"tier": "gold"}), "gold")
        self.assertEqual(bot.normalise_user_tier({"tier": "bogus", "vip": 0}), "none")
        self.assertEqual(bot.normalise_user_tier({}), "none")
        self.assertEqual(bot.normalise_user_tier(None), "none")
        self.assertEqual(bot.normalise_user_tier({"referrals": 5}), "diamond")
        # An explicit tier wins over the legacy flag.
        self.assertEqual(
            bot.normalise_user_tier({"tier": "silver", "vip": 1}), "silver"
        )

    def test_tier_labels(self):
        self.assertEqual(bot.VIP_TIER_LABELS["diamond"], "👑 DIAMOND VIP")
        self.assertEqual(bot.VIP_TIER_LABELS["gold"], "🥇 GOLD VIP")
        self.assertEqual(bot.VIP_TIER_LABELS["silver"], "🥈 SILVER VIP")
        self.assertEqual(bot.VIP_TIER_LABELS["none"], "🔹 Standard")

    def test_migration_vip1_becomes_diamond_on_load(self):
        bot.save_user(1001, 555, blocked=False)
        bot.save_user(1002, 556, blocked=False)
        with sqlite3.connect(str(bot.DB_PATH)) as conn:
            conn.execute("UPDATE users SET vip=1 WHERE user_id=1001")
        bot.tracked_users.clear()
        bot.user_meta.clear()
        bot.user_join_dates.clear()
        bot.load_from_db()
        self.assertEqual(bot.user_meta[1001]["tier"], "diamond")
        self.assertEqual(bot.user_meta[1002]["tier"], "none")

    def test_set_user_tier_persists(self):
        self._set_user(1003)
        bot.set_user_tier(1003, "gold")
        self.assertEqual(bot.user_meta[1003]["tier"], "gold")
        self.assertEqual(bot.user_meta[1003]["vip"], 0)
        bot.user_meta.clear()
        bot.tracked_users.clear()
        bot.user_join_dates.clear()
        bot.load_from_db()
        self.assertEqual(bot.user_meta[1003]["tier"], "gold")
        bot.set_user_tier(1003, "diamond")
        self.assertEqual(bot.user_meta[1003]["tier"], "diamond")
        self.assertEqual(bot.user_meta[1003]["vip"], 1)

    def test_set_user_tier_rejects_bad_tier(self):
        self._set_user(1004)
        with self.assertRaises(ValueError):
            bot.set_user_tier(1004, "platinum")

    def test_intercept_caption_shows_tier(self):
        caption = bot.build_intercept_caption("A", 999, "gold", False, "hi", None)
        self.assertIn("🥇 GOLD VIP", caption)
        self.assertIn("🆔 `999`", caption)
        caption2 = bot.build_intercept_caption("A", 999, "none", False, "hi", None)
        self.assertNotIn("Tier —", caption2)
        self.assertIn("🆔 `999`", caption2)

    def test_vip_lounge_card_shows_tier(self):
        self._set_user(1005, tier="silver", referrals=1)
        text, _ = bot.build_vip_lounge_card(1005)
        self.assertIn("🥈 SILVER VIP", text)
        self._set_user(1006, tier="none", referrals=0)
        text2, _ = bot.build_vip_lounge_card(1006)
        self.assertIn("STANDARD MEMBER", text2)
        # 5+ referrals still unlock diamond, as before.
        self._set_user(1007, tier="none", referrals=7)
        text3, _ = bot.build_vip_lounge_card(1007)
        self.assertIn("DIAMOND VIP", text3)

    async def test_dossier_shows_tier_and_set_tier_button(self):
        self._set_user(1008, tier="gold")
        old_client = bot.client

        class _NoEntity:
            async def get_entity(self, uid):
                raise ValueError("no entity in tests")

        bot.client = _NoEntity()
        try:
            ev = _FakeCallbackEvent(b"adm_dossier_1008")
            await bot.render_user_dossier(ev, 1008, is_edit=True)
        finally:
            bot.client = old_client
        edits = [c for c in ev.calls if c[0] == "edit"]
        self.assertTrue(edits)
        self.assertIn("🥇 GOLD VIP", str(edits[0][1]))
        btns = edits[0][2].get("buttons", [])
        datas = [b.type.data for row in btns for b in row]
        self.assertIn(b"adm_settier_1008", datas)

    async def test_set_tier_flow_via_router(self):
        self._set_user(1009)
        old_client = bot.client

        class _NoEntity:
            async def get_entity(self, uid):
                raise ValueError("no entity in tests")

        bot.client = _NoEntity()
        try:
            picker = await self._drive_router(b"adm_settier_1009")
            edits = [c for c in picker.calls if c[0] == "edit"]
            self.assertTrue(edits)
            datas = [b.type.data for row in edits[0][2].get("buttons", []) for b in row]
            for tier in ("none", "silver", "gold", "diamond"):
                self.assertIn(f"adm_settier_1009_{tier}".encode(), datas)
            done = await self._drive_router(b"adm_settier_1009_gold")
            self.assertEqual(bot.user_meta[1009]["tier"], "gold")
            edits2 = [c for c in done.calls if c[0] == "edit"]
            self.assertTrue(edits2)
            self.assertIn("🥇 GOLD VIP", str(edits2[0][1]))
        finally:
            bot.client = old_client
        # Persists across a reload.
        bot.user_meta.clear()
        bot.tracked_users.clear()
        bot.user_join_dates.clear()
        bot.load_from_db()
        self.assertEqual(bot.user_meta[1009]["tier"], "gold")

    async def test_togglevip_still_works_for_old_keyboards(self):
        self._set_user(1010)
        old_client = bot.client

        class _NoEntity:
            async def get_entity(self, uid):
                raise ValueError("no entity in tests")

        bot.client = _NoEntity()
        try:
            await self._drive_router(b"adm_togglevip_1010")
        finally:
            bot.client = old_client
        self.assertEqual(bot.user_meta[1010]["tier"], "diamond")
        self.assertEqual(bot.user_meta[1010]["vip"], 1)


class TestBroadcastAudience(_TempDbTestCase):
    """Targeted broadcast (2026-11-07): the hub gains an audience
    picker before confirming — All / VIPs / Non-VIP / one tier. The
    summary reports how many matched and how many were sent to."""

    def _seed_users(self):
        # uid: tier
        for uid, tier in (
            (2001, "none"),
            (2002, "silver"),
            (2003, "gold"),
            (2004, "diamond"),
            (2005, "gold"),
        ):
            bot.tracked_users[uid] = 1000 + uid
            bot.user_meta[uid] = {
                "referred_by": 0,
                "referrals": 0,
                "last_seen": "2026-11-07",
                "vip": 1 if tier == "diamond" else 0,
                "tier": tier,
            }
            bot.user_join_dates[uid] = "2026-11-07"

    def test_broadcast_targets_per_audience(self):
        self._seed_users()
        self.assertEqual(
            sorted(bot.broadcast_targets("all")), [2001, 2002, 2003, 2004, 2005]
        )
        self.assertEqual(
            sorted(bot.broadcast_targets("vip")), [2002, 2003, 2004, 2005]
        )
        self.assertEqual(sorted(bot.broadcast_targets("nonvip")), [2001])
        self.assertEqual(sorted(bot.broadcast_targets("silver")), [2002])
        self.assertEqual(sorted(bot.broadcast_targets("gold")), [2003, 2005])
        self.assertEqual(sorted(bot.broadcast_targets("diamond")), [2004])
        self.assertEqual(
            sorted(bot.broadcast_targets("bogus")), [2001, 2002, 2003, 2004, 2005]
        )

    def test_hub_shows_audience_counts(self):
        self._seed_users()
        text, _ = bot.build_broadcast_hub_payload()
        self.assertIn("TARGET TELEMETRY", text)
        self.assertIn("`5` peers", text)
        self.assertIn("VIP", text)

    async def test_audience_picker_flow(self):
        self._seed_users()
        # Pick "Standard Broadcast" -> audience picker appears.
        ev = await self._drive_router(b"adm_bc_normal")
        edits = [c for c in ev.calls if c[0] == "edit"]
        self.assertTrue(edits)
        self.assertIn("Audience", str(edits[0][1]))
        self.assertEqual(
            bot.admin_chat_state[111].get("step"), "broadcast_audience"
        )
        # Pick Gold -> payload prompt, audience stored.
        ev2 = await self._drive_router(b"adm_bc_aud_gold")
        self.assertEqual(bot.admin_chat_state[111].get("audience"), "gold")
        self.assertEqual(bot.admin_chat_state[111].get("step"), "broadcast_send")
        edits2 = [c for c in ev2.calls if c[0] == "edit"]
        self.assertTrue(edits2)
        self.assertIn("Gold", str(edits2[0][1]))

    async def test_execute_broadcast_sends_only_to_audience(self):
        self._seed_users()
        old_client = bot.client
        old_anim = bot.animations_enabled
        fake_client = _FakeBcClient()
        bot.client = fake_client
        bot.animations_enabled = False
        try:
            ev = _FakeBroadcastEvent()
            await bot.execute_broadcast(
                ev, False, manual_text="Hello Gold!", audience="gold"
            )
        finally:
            bot.client = old_client
            bot.animations_enabled = old_anim
        sent_to = [e for (e, _t, _k) in fake_client.sent]
        self.assertEqual(sorted(sent_to), [2003, 2005])
        # Summary reports matched + sent. NOTE: edit_premium renders
        # the markdown, so the captured summary is the PLAIN text —
        # backticks are stripped by tg_markdown.parse; assert the
        # rendered rows, not the markdown source.
        summary = ev.msg.calls[-1][1] if ev.msg.calls else ""
        self.assertIn("Matched", summary)
        self.assertIn("Matched — 2", summary)
        self.assertIn("Delivered — 2", summary)

    async def test_execute_broadcast_all_is_default(self):
        self._seed_users()
        old_client = bot.client
        old_anim = bot.animations_enabled
        fake_client = _FakeBcClient()
        bot.client = fake_client
        bot.animations_enabled = False
        try:
            ev = _FakeBroadcastEvent()
            await bot.execute_broadcast(ev, False, manual_text="Hello sabko!")
        finally:
            bot.client = old_client
            bot.animations_enabled = old_anim
        sent_to = [e for (e, _t, _k) in fake_client.sent]
        self.assertEqual(sorted(sent_to), [2001, 2002, 2003, 2004, 2005])

class _FlakyBcClient(_FakeBcClient):
    """Fake broadcast client that fails for chosen users, so the
    send-error handling can be tested without Telegram."""

    def __init__(self, fail_with=None, flood_then_ok=None):
        super().__init__()
        self.fail_with = fail_with or {}  # uid -> exception to raise
        self.flood_then_ok = flood_then_ok or {}  # uid -> floods before success
        self.attempts = {}

    async def get_input_entity(self, uid):
        self.attempts[uid] = self.attempts.get(uid, 0) + 1
        if uid in self.fail_with:
            raise self.fail_with[uid]
        return uid

    async def send_message(self, entity, text, **kwargs):
        if entity in self.flood_then_ok:
            if self.attempts.get(entity, 0) <= self.flood_then_ok[entity]:
                from telethon.errors import FloodWaitError

                raise FloodWaitError(request=None, capture=0)
        return await super().send_message(entity, text, **kwargs)


class _CancellingBcClient(_FakeBcClient):
    """Fake broadcast client that aborts the run on the first send
    (like the admin tapping Abort mid-transmission). The sleep(0)
    stands in for network latency: without it the first send would
    finish synchronously and the other in-flight sends would never
    start, so the concurrency window could not be observed."""

    async def send_message(self, entity, text, **kwargs):
        await asyncio.sleep(0)
        bot.broadcast_cancel_flag = True
        return await super().send_message(entity, text, **kwargs)


class TestBroadcastSendErrors(_TempDbTestCase):
    """Broadcast send hardening (2026-11-28): after the 19-day
    suspension the live logs filled with PeerIdInvalidError /
    UserIsBlockedError on button taps, support replies and menu
    sends, and broadcasts crawled at ~4 msg/s. A bad peer must be
    marked blocked (state + DB) and counted, never raise out of a
    handler; FloodWait backs off and retries; sends run in parallel
    with a live Abort."""

    def _seed_users(self):
        # uid: tier (same seed as TestBroadcastAudience).
        for uid, tier in (
            (2001, "none"),
            (2002, "silver"),
            (2003, "gold"),
            (2004, "diamond"),
            (2005, "gold"),
        ):
            bot.tracked_users[uid] = 1000 + uid
            bot.user_meta[uid] = {
                "referred_by": 0,
                "referrals": 0,
                "last_seen": "2026-11-07",
                "vip": 1 if tier == "diamond" else 0,
                "tier": tier,
            }
            bot.user_join_dates[uid] = "2026-11-07"

    async def _run_broadcast(self, fake_client, **kwargs):
        old_client = bot.client
        old_anim = bot.animations_enabled
        bot.client = fake_client
        bot.animations_enabled = False
        try:
            ev = _FakeBroadcastEvent()
            await bot.execute_broadcast(ev, False, **kwargs)
            return ev
        finally:
            bot.client = old_client
            bot.animations_enabled = old_anim

    def _summary(self, ev):
        return ev.msg.calls[-1][1] if ev.msg.calls else ""

    async def _wait_for_blocked_rows(self, uids, timeout=2.0):
        """Poll the temp DB until the background mark-blocked writes
        land (schedule_db is fire-and-forget)."""
        import asyncio
        import sqlite3

        deadline = time.time() + timeout
        rows = {}
        while time.time() < deadline:
            with sqlite3.connect(str(bot.DB_PATH), timeout=5) as conn:
                rows = {
                    r[0]: r[1]
                    for r in conn.execute(
                        "SELECT user_id, blocked FROM users WHERE user_id IN (%s)"
                        % ",".join("?" * len(uids)),
                        list(uids),
                    ).fetchall()
                }
            if all(rows.get(uid) == 1 for uid in uids):
                return rows
            await asyncio.sleep(0.1)
        return rows

    async def test_broadcast_marks_unreachable_peers_blocked(self):
        self._seed_users()
        from telethon.errors import PeerIdInvalidError, UserIsBlockedError

        fake_client = _FlakyBcClient(
            fail_with={
                2002: PeerIdInvalidError(request=None),
                2004: UserIsBlockedError(request=None),
            }
        )
        ev = await self._run_broadcast(
            fake_client, manual_text="Hello!", audience="all"
        )
        sent_to = [e for (e, _t, _k) in fake_client.sent]
        self.assertEqual(sorted(sent_to), [2001, 2003, 2005])
        # Both unreachable peers are blocked in memory at once, and
        # the next broadcast never targets them again.
        self.assertIn(2002, bot.blocked_users)
        self.assertIn(2004, bot.blocked_users)
        self.assertEqual(
            sorted(bot.broadcast_targets("all")), [2001, 2003, 2005]
        )
        summary = self._summary(ev)
        self.assertIn("Delivered — 3", summary)
        self.assertIn("Blocked — 2", summary)
        self.assertIn("Failed — 0", summary)
        # ... and the blocked flag reaches the DB.
        rows = await self._wait_for_blocked_rows([2002, 2004])
        self.assertEqual(rows.get(2002), 1)
        self.assertEqual(rows.get(2004), 1)

    async def test_broadcast_flood_wait_retries_and_succeeds(self):
        self._seed_users()
        fake_client = _FlakyBcClient(flood_then_ok={2003: 1})
        ev = await self._run_broadcast(
            fake_client, manual_text="Hello!", audience="all"
        )
        sent_to = [e for (e, _t, _k) in fake_client.sent]
        self.assertEqual(sorted(sent_to), [2001, 2002, 2003, 2004, 2005])
        self.assertEqual(fake_client.attempts[2003], 2)
        summary = self._summary(ev)
        self.assertIn("Delivered — 5", summary)
        self.assertIn("Flood-limited — 0", summary)
        self.assertNotIn(2003, bot.blocked_users)

    async def test_broadcast_flood_wait_exhausted_counts_as_flood(self):
        self._seed_users()
        fake_client = _FlakyBcClient(flood_then_ok={2003: 5})
        ev = await self._run_broadcast(
            fake_client, manual_text="Hello!", audience="all"
        )
        sent_to = [e for (e, _t, _k) in fake_client.sent]
        self.assertEqual(sorted(sent_to), [2001, 2002, 2004, 2005])
        summary = self._summary(ev)
        self.assertIn("Delivered — 4", summary)
        self.assertIn("Flood-limited — 1", summary)
        self.assertIn("Failed — 0", summary)
        self.assertNotIn(2003, bot.blocked_users)

    async def test_broadcast_cancel_stops_after_current_chunk(self):
        for uid in range(3001, 3031):
            bot.tracked_users[uid] = 1000 + uid
            bot.user_meta[uid] = {
                "referred_by": 0,
                "referrals": 0,
                "last_seen": "2026-11-07",
                "vip": 0,
                "tier": "none",
            }
            bot.user_join_dates[uid] = "2026-11-07"
        fake_client = _CancellingBcClient()
        ev = await self._run_broadcast(
            fake_client, manual_text="Hello!", audience="all"
        )
        summary = self._summary(ev)
        self.assertIn("TRANSMISSION ABORTED", summary)
        # Only the sends already in flight when Abort landed go out
        # (at most the 5-way concurrency window); the rest cancel.
        self.assertEqual(len(fake_client.sent), 5)
        self.assertIn("Processed — 5 / 30", summary)

    def test_mark_user_blocked_is_idempotent(self):
        self._seed_users()
        bot.mark_user_blocked(2001)
        bot.mark_user_blocked(2001)
        self.assertIn(2001, bot.blocked_users)
        self.assertEqual(
            sorted(bot.broadcast_targets("all")), [2002, 2003, 2004, 2005]
        )

    async def test_support_callback_unreachable_peer_marks_blocked(self):
        from telethon.errors import PeerIdInvalidError

        ev = _FakeCallbackEvent(b"usr_support", sender_id=999)
        ev.is_private = True

        async def _respond(text=None, **kwargs):
            raise PeerIdInvalidError(request=None)

        ev.respond = _respond
        # Must not raise: before the fix this escaped to Telethon as
        # "Unhandled exception on user_support_cb" with a traceback.
        await bot.user_support_cb(ev)
        self.assertIn(999, bot.blocked_users)

    async def test_menu_send_to_blocked_user_marks_blocked(self):
        from telethon.errors import UserIsBlockedError

        class _BlockingClient(_FakeBcClient):
            async def send_message(self, entity, text, **kwargs):
                raise UserIsBlockedError(request=None)

        old_client = bot.client
        bot.client = _BlockingClient()
        try:
            await bot.send_user_menu(999)
        finally:
            bot.client = old_client
        self.assertIn(999, bot.blocked_users)


class TestButtonAnalytics(_TempDbTestCase):
    """Button analytics (2026-11-07): every tap is recorded as an
    event (button, user, IST-day windows); the admin Button Analytics
    screen ranks buttons; a once-a-day digest goes to the admins.
    Reproduce-first: these fail on the old code (no events table, no
    record/analytics/digest helpers)."""

    NOW = None  # set in setUp: 2026-11-08 12:00 UTC = 17:30 IST

    def setUp(self):
        super().setUp()
        from datetime import datetime, timezone

        self.NOW = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)

    def _make_button(self, name="B", **kw):
        return bot.create_custom_button(name, "Hello", "blue", 111, **kw)

    def _seed_tap(self, btn_id, user_id, when, name=""):
        from datetime import datetime, timezone

        if isinstance(when, str):
            when = datetime.strptime(when, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc
            )
        return bot.record_button_tap(btn_id, user_id, name, when)

    def _events(self):
        with sqlite3.connect(self._tmp_db) as conn:
            return conn.execute(
                "SELECT button_id, user_id, user_name, clicked_at "
                "FROM button_click_events ORDER BY id"
            ).fetchall()

    async def test_tap_records_event_and_keeps_total_counter(self):
        bid = self._make_button()
        await self._tap(bid)
        await self._tap(bid, sender_id=555)
        events = self._events()
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0][0], bid)
        self.assertEqual(events[0][1], 999)
        self.assertEqual(events[1][1], 555)
        self.assertTrue(events[0][3].endswith("Z"))
        self.assertEqual(bot.custom_buttons[bid]["clicks"], 2)

    async def test_expired_tap_records_nothing(self):
        bid = self._make_button(
            live_until="2026-11-01T00:00:00Z",
        )
        ev = await self._tap(bid)
        answers = [c[1] for c in ev.calls if c[0] == "answer"]
        self.assertTrue(any("expire ho gaya" in (a or "") for a in answers))
        self.assertEqual(bot.custom_buttons[bid]["clicks"], 0)
        self.assertEqual(self._events(), [])

    async def test_future_tap_records_nothing(self):
        bid = self._make_button(
            live_from="2027-01-01T00:00:00Z",
        )
        ev = await self._tap(bid)
        answers = [c[1] for c in ev.calls if c[0] == "answer"]
        self.assertTrue(any("abhi live nahi hua" in (a or "") for a in answers))
        self.assertEqual(bot.custom_buttons[bid]["clicks"], 0)
        self.assertEqual(self._events(), [])

    def test_analytics_ranking_and_ist_windows(self):
        a = self._make_button("A")
        b = self._make_button("B")
        c = self._make_button("C")
        # A: 2 taps today (IST 2026-11-08), 1 tap 8 days ago (outside 7d).
        self._seed_tap(a, 101, "2026-11-08T10:00:00Z", "Rahul")
        self._seed_tap(a, 102, "2026-11-08T11:00:00Z", "Asha")
        self._seed_tap(a, 101, "2026-10-30T10:00:00Z", "Rahul")
        # B: 1 tap today.
        self._seed_tap(b, 103, "2026-11-08T09:00:00Z", "Vik")
        data = bot.get_button_analytics(self.NOW)
        self.assertEqual(data["total_all"], 4)
        self.assertEqual(data["total_today"], 3)
        self.assertEqual(data["total_7d"], 3)
        rows = data["buttons"]
        self.assertEqual([r["id"] for r in rows], [a, b, c])
        self.assertEqual(rows[0]["total"], 3)
        self.assertEqual(rows[0]["today"], 2)
        self.assertEqual(rows[0]["last7"], 2)
        self.assertEqual(rows[0]["unique_users"], 2)
        self.assertEqual(rows[0]["last_tapped_at"], "2026-11-08T11:00:00Z")
        self.assertEqual(rows[1]["total"], 1)
        self.assertEqual(rows[1]["today"], 1)
        self.assertEqual(rows[1]["unique_users"], 1)
        # A button with zero taps shows 0, not a blank.
        self.assertEqual(rows[2]["total"], 0)
        self.assertEqual(rows[2]["today"], 0)
        self.assertEqual(rows[2]["last7"], 0)
        self.assertEqual(rows[2]["unique_users"], 0)
        self.assertIsNone(rows[2]["last_tapped_at"])

    def test_analytics_detail_recent_tappers_newest_first(self):
        a = self._make_button("A")
        self._seed_tap(a, 101, "2026-11-07T10:00:00Z", "Rahul")
        self._seed_tap(a, 101, "2026-11-08T10:00:00Z", "Rahul")
        self._seed_tap(a, 102, "2026-11-08T11:00:00Z", "Asha")
        data = bot.get_button_analytics(self.NOW)
        row = [r for r in data["buttons"] if r["id"] == a][0]
        self.assertEqual(
            [(t["user_id"], t["user_name"]) for t in row["recent"]],
            [(102, "Asha"), (101, "Rahul"), (101, "Rahul")],
        )
        text, _btns = bot.build_button_click_detail_payload(a, self.NOW)
        self.assertIn("Asha", text)
        self.assertIn("Rahul", text)
        self.assertIn("`102`", text)
        self.assertIn("Total — `3`", text)

    def test_analytics_detail_zero_tap_button(self):
        a = self._make_button("A")
        text, _btns = bot.build_button_click_detail_payload(a, self.NOW)
        self.assertIn("Total — `0`", text)
        self.assertIn("koi tap nahi", text)

    def test_analytics_payload_empty_state_and_rows(self):
        a = self._make_button("A")
        self._seed_tap(a, 101, "2026-11-08T10:00:00Z", "Rahul")
        b = self._make_button("B")
        text, btns = bot.build_button_analytics_payload(self.NOW)
        self.assertIn("BUTTON ANALYTICS", text)
        self.assertIn("Total — `1`", text)
        self.assertIn("Aaj — `1`", text)
        self.assertIn("A", text)
        self.assertIn("B", text)
        self.assertTrue(
            any(
                bb.type.data == f"adm_btn_analytics_{a}".encode()
                for row in btns
                for bb in row
            )
        )
        # No taps at all: Hinglish empty state, buttons still show 0.
        with sqlite3.connect(self._tmp_db) as conn:
            conn.execute("DELETE FROM button_click_events")
        text, _btns = bot.build_button_analytics_payload(self.NOW)
        self.assertIn("koi button tap nahi", text)
        self.assertIn("`0`", text)

    def test_digest_yesterday_numbers_and_first_ever(self):
        a = self._make_button("A")
        b = self._make_button("B")
        c = self._make_button("C")
        d = self._make_button("D")
        # Yesterday (IST 2026-11-07): A x2, B x1, D x1. C tapped 3 days ago.
        self._seed_tap(a, 101, "2026-11-07T10:00:00Z", "Rahul")
        self._seed_tap(a, 102, "2026-11-07T12:00:00Z", "Asha")
        self._seed_tap(b, 103, "2026-11-07T11:00:00Z", "Vik")
        self._seed_tap(c, 104, "2026-11-05T10:00:00Z", "Neha")
        self._seed_tap(d, 105, "2026-11-07T13:00:00Z", "Om")
        self._seed_tap(d, 105, "2026-10-28T10:00:00Z", "Om")
        text = bot.build_button_analytics_digest(self.NOW)
        self.assertIsNotNone(text)
        self.assertIn("Total — `4`", text)
        self.assertIn("A", text)
        self.assertIn("B", text)
        # First-ever taps yesterday: A and B only (D tapped before).
        self.assertIn("🆕 Pehli baar tap: A, B", text)
        self.assertNotIn("D, ", text.split("Pehli baar tap:")[1])

    def test_digest_none_on_zero_tap_day(self):
        a = self._make_button("A")
        self._seed_tap(a, 101, "2026-11-05T10:00:00Z", "Rahul")
        self.assertIsNone(bot.build_button_analytics_digest(self.NOW))

    def test_should_send_digest_timing(self):
        from datetime import datetime

        ist = bot.IST
        # Before 09:00 IST — no.
        self.assertFalse(
            bot.should_send_button_digest(
                datetime(2026, 11, 8, 8, 59, tzinfo=ist), ""
            )
        )
        # 09:00 IST, never sent — yes.
        self.assertTrue(
            bot.should_send_button_digest(
                datetime(2026, 11, 8, 9, 0, tzinfo=ist), ""
            )
        )
        # Already sent today — no (no duplicate after a restart).
        self.assertFalse(
            bot.should_send_button_digest(
                datetime(2026, 11, 8, 15, 0, tzinfo=ist), "2026-11-08"
            )
        )
        # Sent yesterday only — yes.
        self.assertTrue(
            bot.should_send_button_digest(
                datetime(2026, 11, 8, 23, 0, tzinfo=ist), "2026-11-07"
            )
        )

    def test_backup_round_trips_events(self):
        a = self._make_button("A")
        self._seed_tap(a, 101, "2026-11-08T10:00:00Z", "Rahul")
        self._seed_tap(a, 102, "2026-11-08T11:00:00Z", "Asha")
        data = bot.build_backup_data()
        self.assertIn("button_click_events", data)
        self.assertEqual(len(data["button_click_events"]), 2)
        data = json.loads(json.dumps(data))
        with sqlite3.connect(self._tmp_db) as conn:
            conn.execute("DELETE FROM button_click_events")
        bot.restore_from_dict(data)
        events = self._events()
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0][1], 101)
        self.assertEqual(events[0][2], "Rahul")
        self.assertEqual(events[1][1], 102)

    def test_backup_caps_events_to_90_days(self):
        from datetime import datetime, timedelta, timezone

        a = self._make_button("A")
        now_real = datetime.now(timezone.utc)
        self._seed_tap(a, 101, now_real - timedelta(days=100), "Old")
        self._seed_tap(a, 102, now_real - timedelta(days=1), "New")
        data = bot.build_backup_data()
        self.assertEqual(len(data["button_click_events"]), 1)
        self.assertEqual(data["button_click_events"][0]["user_id"], 102)

    def test_old_backup_without_events_keeps_live_ones(self):
        a = self._make_button("A")
        self._seed_tap(a, 101, "2026-11-08T10:00:00Z", "Rahul")
        self._seed_tap(a, 102, "2026-11-08T11:00:00Z", "Asha")
        data = bot.build_backup_data()
        del data["button_click_events"]
        bot.restore_from_dict(data)
        self.assertEqual(len(self._events()), 2)

    def test_hub_has_button_analytics(self):
        # Button Analytics left the home hub (2026-11-29 easy-to-use
        # rework) for the Content group page — same callback, one
        # tap deeper. The hub's Content opener leads there.
        hub = bot.get_admin_inline_hub()
        datas = [b.type.data for row in hub for b in row]
        self.assertIn(b"adm_open_content", datas)
        content = bot.build_content_group_payload()[1]
        content_datas = [b.type.data for row in content for b in row]
        self.assertIn(b"adm_open_btn_analytics", content_datas)

    async def test_router_opens_analytics_and_detail(self):
        a = self._make_button("A")
        self._seed_tap(a, 101, "2026-11-08T10:00:00Z", "Rahul")
        ev = await self._drive_router(b"adm_open_btn_analytics")
        edits = [c for c in ev.calls if c[0] == "edit"]
        self.assertTrue(edits)
        self.assertIn("BUTTON ANALYTICS", edits[-1][1])
        ev = await self._drive_router(
            f"adm_btn_analytics_{a}".encode()
        )
        edits = [c for c in ev.calls if c[0] == "edit"]
        self.assertTrue(edits)
        self.assertIn("A", edits[-1][1])
        self.assertIn("Total", edits[-1][1])


class TestDmForwardCapture(unittest.IsolatedAsyncioTestCase):
    """DM forward capture — DISABLED 2026-12-04 by owner order: the
    owner asked for the forward system to be removed (every new
    user's /start was being forwarded to his DM). _forward_user_
    message_for_dm now always returns 0, so /start, first private
    DM and first group message must NEVER forward and must never
    persist a dm_forward_msg_id. The admin "NEW VIP PEER DETECTED"
    alerts are separate and still fire. These tests pin the
    disabled behaviour so a future change cannot silently
    re-enable the forwards."""

    UID = 999999
    FWD_ID = 777

    def setUp(self):
        self._old_db_path = bot.DB_PATH
        self._tmp_db = os.path.join(
            tempfile.mkdtemp(prefix="sigma_bro_fwd_"), "bot_data.db"
        )
        bot.DB_PATH = type(bot.DB_PATH)(self._tmp_db)
        bot.init_db()
        self._saved_state = {
            "tracked_users": dict(bot.state.tracked_users),
            "user_meta": {k: dict(v) for k, v in bot.state.user_meta.items()},
            "user_join_dates": dict(bot.state.user_join_dates),
            "blocked_users": set(bot.state.blocked_users),
            "banned_users": set(bot.state.banned_users),
            "recently_welcomed": set(bot.state.recently_welcomed),
            "saved_messages": dict(bot.state.saved_messages),
            "force_channels": list(bot.state.force_channels),
            "user_chat_state": dict(bot.state.user_chat_state),
            "rate_limit_bucket": dict(bot.state.rate_limit_bucket),
        }
        bot.state.tracked_users.clear()
        bot.state.user_meta.clear()
        bot.state.user_join_dates.clear()
        bot.state.blocked_users.clear()
        bot.state.banned_users.clear()
        bot.state.recently_welcomed.clear()
        bot.state.saved_messages.clear()
        bot.state.force_channels = []
        bot.state.user_chat_state.clear()
        bot.state.rate_limit_bucket.clear()
        bot.state.welcome_enabled = True

    def tearDown(self):
        bot.state.tracked_users.clear()
        bot.state.tracked_users.update(self._saved_state["tracked_users"])
        bot.state.user_meta.clear()
        bot.state.user_meta.update(self._saved_state["user_meta"])
        bot.state.user_join_dates.clear()
        bot.state.user_join_dates.update(self._saved_state["user_join_dates"])
        bot.state.blocked_users.clear()
        bot.state.blocked_users.update(self._saved_state["blocked_users"])
        bot.state.banned_users.clear()
        bot.state.banned_users.update(self._saved_state["banned_users"])
        bot.state.recently_welcomed.clear()
        bot.state.recently_welcomed.update(
            self._saved_state["recently_welcomed"]
        )
        bot.state.saved_messages.clear()
        bot.state.saved_messages.update(self._saved_state["saved_messages"])
        bot.state.force_channels = self._saved_state["force_channels"]
        bot.state.user_chat_state.clear()
        bot.state.user_chat_state.update(self._saved_state["user_chat_state"])
        bot.state.rate_limit_bucket.clear()
        bot.state.rate_limit_bucket.update(
            self._saved_state["rate_limit_bucket"]
        )
        bot.DB_PATH = self._old_db_path
        try:
            os.remove(self._tmp_db)
        except OSError:
            pass

    def _db_forward_id(self, uid):
        conn = sqlite3.connect(self._tmp_db)
        try:
            row = conn.execute(
                "SELECT dm_forward_msg_id FROM users WHERE user_id=?", (uid,)
            ).fetchone()
        finally:
            conn.close()
        return row[0] if row else None

    def _fake_user(self, uid, username=""):
        return SimpleNamespace(
            id=uid, username=username, first_name="Test",
            last_name="", is_bot=False,
        )

    def _fake_message(self, fwd_id=FWD_ID, fail=False):
        if fail:
            async def _raise(*args, **kwargs):
                raise RuntimeError("forward boom")

            return SimpleNamespace(id=1234, forward_to=_raise)
        return SimpleNamespace(
            id=1234,
            forward_to=AsyncMock(return_value=SimpleNamespace(id=fwd_id)),
        )

    def _start_event(self, uid, message):
        import re

        return SimpleNamespace(
            sender_id=uid,
            raw_text="/start",
            pattern_match=re.match(
                r"(?i)^(/start(?:\s+(.+))?|panel|menu|admin)$", "/start"
            ),
            message=message,
            get_sender=AsyncMock(return_value=self._fake_user(uid)),
        )

    def _tracked_user_without_id(self, uid):
        bot.state.tracked_users[uid] = 123456789
        bot.state.user_meta[uid] = {
            "referred_by": 0, "referrals": 0, "last_seen": "2026-12-04",
            "vip": 0, "tier": "none", "username": "",
            "dm_forward_msg_id": 0,
        }

    async def _run_start(self, event):
        from telethon.tl.types import InputPeerUser
        from unittest.mock import AsyncMock, patch

        async def _fake_get_input_entity(uid):
            return InputPeerUser(self.UID, 123456789)

        with (
            patch.object(
                bot.handlers.core.client, "get_input_entity",
                _fake_get_input_entity,
            ),
            patch.object(bot.handlers, "notify_admins_new_user", AsyncMock()),
            patch.object(bot.handlers, "send_user_menu", AsyncMock()),
            patch.object(
                bot.handlers.subscription, "is_suspended_for",
                return_value=False,
            ),
        ):
            await bot.start(event)
            await asyncio.sleep(0.5)

    async def test_start_never_forwards(self):
        msg = self._fake_message()
        await self._run_start(self._start_event(self.UID, msg))
        msg.forward_to.assert_not_awaited()
        self.assertEqual(
            bot.state.user_meta[self.UID].get("dm_forward_msg_id"), 0
        )
        self.assertEqual(self._db_forward_id(self.UID), 0)

    async def test_start_skips_forward_when_id_already_recorded(self):
        self._tracked_user_without_id(self.UID)
        bot.state.user_meta[self.UID]["dm_forward_msg_id"] = 555
        msg = self._fake_message()
        await self._run_start(self._start_event(self.UID, msg))
        msg.forward_to.assert_not_awaited()
        self.assertEqual(
            bot.state.user_meta[self.UID].get("dm_forward_msg_id"), 555
        )

    async def test_forward_helper_skips_admin(self):
        msg = self._fake_message()
        event = SimpleNamespace(sender_id=111, message=msg)
        self.assertEqual(await bot._forward_user_message_for_dm(event), 0)
        msg.forward_to.assert_not_awaited()

    async def test_forward_failure_returns_zero_without_crashing(self):
        msg = self._fake_message(fail=True)
        event = SimpleNamespace(sender_id=self.UID, message=msg)
        self.assertEqual(await bot._forward_user_message_for_dm(event), 0)

    async def test_first_dm_never_forwards(self):
        from unittest.mock import AsyncMock, patch

        self._tracked_user_without_id(self.UID)
        msg = self._fake_message()
        event = SimpleNamespace(
            sender_id=self.UID, raw_text="hello", message=msg,
            is_private=True,
        )
        with (
            patch.object(bot.chat, "send_premium", AsyncMock()),
            patch.object(
                bot.chat.subscription, "is_suspended_for",
                return_value=False,
            ),
        ):
            await bot.seamless_chat_handler(event)
            await asyncio.sleep(0.5)
        msg.forward_to.assert_not_awaited()
        self.assertEqual(
            bot.state.user_meta[self.UID].get("dm_forward_msg_id"), 0
        )
        # No forward -> no save_user call on this path -> no users
        # row is created at all for the first DM.
        self.assertIsNone(self._db_forward_id(self.UID))

    async def test_first_dm_ignores_commands(self):
        from unittest.mock import patch

        self._tracked_user_without_id(self.UID)
        msg = self._fake_message()
        event = SimpleNamespace(
            sender_id=self.UID, raw_text="/help", message=msg,
            is_private=True,
        )
        with patch.object(
            bot.chat.subscription, "is_suspended_for", return_value=False,
        ):
            await bot.seamless_chat_handler(event)
        msg.forward_to.assert_not_awaited()

    async def test_group_message_never_forwards(self):
        self._tracked_user_without_id(self.UID)
        msg = self._fake_message()
        event = SimpleNamespace(sender_id=self.UID, message=msg, is_group=True)
        await bot.group_message_forward_for_dm(event)
        await asyncio.sleep(0.5)
        msg.forward_to.assert_not_awaited()
        self.assertEqual(
            bot.state.user_meta[self.UID].get("dm_forward_msg_id"), 0
        )
        # No forward -> no save_user call on this path -> no users
        # row is created at all for the group message.
        self.assertIsNone(self._db_forward_id(self.UID))

    async def test_group_message_ignores_untracked_user(self):
        msg = self._fake_message()
        event = SimpleNamespace(sender_id=self.UID, message=msg, is_group=True)
        await bot.group_message_forward_for_dm(event)
        msg.forward_to.assert_not_awaited()

    async def test_group_message_ignores_user_with_id(self):
        self._tracked_user_without_id(self.UID)
        bot.state.user_meta[self.UID]["dm_forward_msg_id"] = 555
        msg = self._fake_message()
        event = SimpleNamespace(sender_id=self.UID, message=msg, is_group=True)
        await bot.group_message_forward_for_dm(event)
        msg.forward_to.assert_not_awaited()


class TestAuroraOperations(unittest.IsolatedAsyncioTestCase):
    async def test_snapshot_requires_token_and_has_no_fake_reachability(self):
        import dashboard

        with patch.object(dashboard.config, "DASHBOARD_TOKEN", "test-dashboard-token"), \
             patch.object(dashboard.state, "tracked_users", {}), \
             patch.object(dashboard.state, "blocked_users", {999}), \
             patch.object(dashboard, "get_growth_metrics", return_value=(0, 0, 0)):
            denied = await dashboard.web_handler(SimpleNamespace(query={}, headers={}))
            self.assertEqual(denied.status, 401)
            resp = await dashboard.web_handler(SimpleNamespace(
                query={"token": "test-dashboard-token"}, headers={}
            ))
            self.assertEqual(resp.status, 200)
            self.assertIn('"reachability_pct": null', resp.text)
            self.assertIn('id="exportSnapshot"', resp.text)
            self.assertIn('id="refreshInterval"', resp.text)
            self.assertEqual(resp.headers["Cache-Control"], "no-store")
            self.assertNotIn("test-dashboard-token", resp.text)

    def test_ops_snapshot_uses_only_tracked_blocked_users(self):
        import admin_slash

        with patch.object(admin_slash.state, "tracked_users", {101: 0, 102: 0}), \
             patch.object(admin_slash.state, "blocked_users", {102, 999}), \
             patch.object(admin_slash, "get_growth_metrics", return_value=(1, 2, 0)):
            text = admin_slash.build_ops_snapshot()
            self.assertIn("Not marked blocked** — `1`", text)
            self.assertNotIn("999", text)
            self.assertNotIn("102", text)

    async def test_ops_command_denies_non_admin(self):
        import admin_slash
        import handlers

        event = SimpleNamespace(sender_id=-999)
        with patch.object(handlers.state, "ADMIN_IDS", [111]), \
             patch.object(handlers, "reply_premium", new_callable=AsyncMock) as denied, \
             patch.object(admin_slash, "reply_premium", new_callable=AsyncMock) as report:
            await admin_slash.ops_snapshot_cmd(event)
            denied.assert_awaited_once()
            report.assert_not_awaited()
