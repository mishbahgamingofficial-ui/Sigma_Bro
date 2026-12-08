"""Tests for the monthly subscription / payment reminders
(subscription.py) — stdlib unittest only.

No network, no Telegram login. Importing bot.py only builds the
Telethon client object; it never connects. Tests run in a temp dir so
the bot_session file and bot_data.db never land in the repo.
"""
import asyncio
import os
import sys
import tempfile
import unittest
from datetime import date

# Dummy env BEFORE importing bot (it reads env at import time).
os.environ.setdefault("API_ID", "12345")
os.environ.setdefault("API_HASH", "testhash")
os.environ.setdefault("BOT_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("ADMIN_IDS", "111,222")
os.environ.setdefault("DASHBOARD_TOKEN", "test-dashboard-token")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

_TMP = tempfile.mkdtemp(prefix="sigma_bro_sub_test_")
os.chdir(_TMP)

import bot  # noqa: E402
import db  # noqa: E402
import state  # noqa: E402
import subscription  # noqa: E402


def _sub(due="2026-11-29", **over):
    sub = dict(subscription.DEFAULT_SUBSCRIPTION)
    sub["due_date"] = due
    sub.update(over)
    return sub


class TestAmountCalc(unittest.TestCase):
    def test_one_two_three_months(self):
        self.assertEqual(subscription.amount_for_months(1), 300)
        self.assertEqual(subscription.amount_for_months(2), 600)
        self.assertEqual(subscription.amount_for_months(3), 900)

    def test_invalid_months(self):
        with self.assertRaises(ValueError):
            subscription.amount_for_months(0)
        with self.assertRaises(ValueError):
            subscription.amount_for_months(-2)


class TestUpiString(unittest.TestCase):
    def test_exact_format(self):
        self.assertEqual(
            subscription.upi_string(300),
            "upi://pay?pa=mishbahahmad09@fam&pn=Mishbah%20Ahmad&am=300&cu=INR",
        )
        self.assertEqual(
            subscription.upi_string(600),
            "upi://pay?pa=mishbahahmad09@fam&pn=Mishbah%20Ahmad&am=600&cu=INR",
        )
        self.assertEqual(
            subscription.upi_string(900),
            "upi://pay?pa=mishbahahmad09@fam&pn=Mishbah%20Ahmad&am=900&cu=INR",
        )


class TestDueDateAdvance(unittest.TestCase):
    def test_first_cycle(self):
        # 29 Nov 2026 + 30 days = 29 Dec 2026.
        self.assertEqual(
            subscription.advance_due_date("2026-11-29", 1), "2026-12-29"
        )

    def test_two_and_three_months(self):
        self.assertEqual(
            subscription.advance_due_date("2026-11-29", 2), "2027-01-28"
        )
        self.assertEqual(
            subscription.advance_due_date("2026-11-29", 3), "2027-02-27"
        )

    def test_mark_paid_advances_from_due_date(self):
        sub = _sub(due="2026-11-29")
        subscription.mark_paid(sub, 1, today=date(2026, 11, 29))
        self.assertEqual(sub["due_date"], "2026-12-29")
        self.assertEqual(sub["last_paid_date"], "2026-11-29")
        self.assertEqual(sub["months_paid"], 1)
        self.assertEqual(sub["status"], "active")

    def test_mark_paid_late_advances_from_today(self):
        # Paid late (5 Dec) must not leave the next due already past.
        sub = _sub(due="2026-11-29")
        subscription.mark_paid(sub, 1, today=date(2026, 12, 5))
        self.assertEqual(sub["due_date"], "2027-01-04")

    def test_mark_paid_clears_suspension(self):
        sub = _sub(due="2026-11-29", status="suspended")
        subscription.mark_paid(sub, 2, today=date(2026, 12, 5))
        self.assertEqual(sub["status"], "active")
        self.assertEqual(sub["due_date"], "2027-02-03")


class TestReminderSchedule(unittest.TestCase):
    def test_three_days_before(self):
        sub = _sub(due="2026-11-29")
        self.assertEqual(
            subscription.reminder_kind(sub, date(2026, 11, 26)), "3day"
        )

    def test_one_day_before(self):
        sub = _sub(due="2026-11-29")
        self.assertEqual(
            subscription.reminder_kind(sub, date(2026, 11, 28)), "1day"
        )

    def test_due_date(self):
        sub = _sub(due="2026-11-29")
        self.assertEqual(
            subscription.reminder_kind(sub, date(2026, 11, 29)), "due"
        )

    def test_overdue_daily(self):
        sub = _sub(due="2026-11-29")
        self.assertEqual(
            subscription.reminder_kind(sub, date(2026, 12, 3)), "overdue"
        )

    def test_no_reminder_on_quiet_days(self):
        sub = _sub(due="2026-11-29")
        self.assertIsNone(subscription.reminder_kind(sub, date(2026, 11, 27)))
        self.assertIsNone(subscription.reminder_kind(sub, date(2026, 11, 25)))

    def test_at_most_one_reminder_per_day(self):
        sub = _sub(due="2026-11-29", last_reminder_date="2026-11-29")
        self.assertIsNone(subscription.reminder_kind(sub, date(2026, 11, 29)))


class TestReminderText(unittest.TestCase):
    def test_contains_amount_due_date_and_warning(self):
        sub = _sub(due="2026-11-29")
        text = subscription.build_reminder_text(sub, date(2026, 11, 29), "due")
        self.assertIn("₹300", text)
        self.assertIn("2026-11-29", text)
        self.assertIn("payment nahi hua to bot ruk jayega", text.lower())
        self.assertIn("mishbahahmad09@fam", text)

    def test_overdue_amount_grows_per_cycle(self):
        # 31 days overdue (a full 30-day cycle + 1) -> 2 months due (Rs 600).
        sub = _sub(due="2026-11-29")
        text = subscription.build_reminder_text(sub, date(2026, 12, 30), "overdue")
        self.assertIn("₹600", text)

    def test_month_choice_text_lists_all_plans(self):
        text = subscription.build_month_choice_text()
        self.assertIn("₹300", text)
        self.assertIn("₹600", text)
        self.assertIn("₹900", text)
        self.assertIn("mishbahahmad09@fam", text)


class TestSuspendedGating(unittest.TestCase):
    def test_not_suspended_before_due(self):
        sub = _sub(due="2026-11-29")
        self.assertFalse(subscription.is_suspended(sub, date(2026, 11, 29)))

    def test_grace_period_two_days(self):
        sub = _sub(due="2026-11-29")
        # 1 and 2 days past due: overdue, NOT suspended.
        self.assertEqual(
            subscription.update_status(dict(sub), date(2026, 11, 30)), "overdue"
        )
        self.assertEqual(
            subscription.update_status(dict(sub), date(2026, 12, 1)), "overdue"
        )
        # 3rd day past due: suspended.
        self.assertEqual(
            subscription.update_status(dict(sub), date(2026, 12, 2)), "suspended"
        )

    def test_non_admin_blocked_when_suspended(self):
        state.subscription = _sub(due="2026-11-29", status="suspended")
        # 999 is not in ADMIN_IDS ([111, 222] in test env).
        self.assertTrue(subscription.is_suspended_for(999, date(2026, 12, 2)))

    def test_admin_never_blocked(self):
        state.subscription = _sub(due="2026-11-29", status="suspended")
        for admin in (111, 222):
            self.assertFalse(
                subscription.is_suspended_for(admin, date(2026, 12, 2))
            )

    def test_status_text(self):
        sub = _sub(due="2026-11-29")
        text = subscription.build_status_text(sub, date(2026, 11, 29))
        self.assertIn("9123256058", text)
        self.assertIn("7056291013", text)
        self.assertIn("2026-11-29", text)
        self.assertIn("₹300", text)
        self.assertIn("ACTIVE", text)


class TestRecipients(unittest.TestCase):
    """Two payers (29 Nov 15:24 IST): 9123256058 AND 7056291013 —
    either one's payment covers the month."""

    def test_payers_get_plain_owner_gets_labelled_copy(self):
        recipients = subscription._recipients(_sub())
        self.assertEqual(
            recipients,
            [(9123256058, False), (7056291013, False), (8455891912, True)],
        )

    def test_recipients_single_payer_only(self):
        recipients = subscription._recipients(_sub(), only_payer=7056291013)
        self.assertEqual(
            recipients, [(7056291013, False), (8455891912, True)]
        )

    def test_resolve_returns_both_by_default(self):
        self.assertEqual(
            subscription.resolve_payer_ids(), [9123256058, 7056291013]
        )
        self.assertEqual(subscription.resolve_payer_id(), 9123256058)
        self.assertNotIn(7132153590, subscription.resolve_payer_ids())
        self.assertNotIn(6097181868, subscription.resolve_payer_ids())

    def test_resolve_env_list_wins(self):
        old = os.environ.get("SUBSCRIPTION_PAYER_IDS")
        os.environ["SUBSCRIPTION_PAYER_IDS"] = "111, 222"
        try:
            self.assertEqual(subscription.resolve_payer_ids(), [111, 222])
        finally:
            if old is None:
                os.environ.pop("SUBSCRIPTION_PAYER_IDS", None)
            else:
                os.environ["SUBSCRIPTION_PAYER_IDS"] = old

    def test_resolve_legacy_single_env_fallback(self):
        old_list = os.environ.get("SUBSCRIPTION_PAYER_IDS")
        old_single = os.environ.get("SUBSCRIPTION_PAYER_ID")
        os.environ.pop("SUBSCRIPTION_PAYER_IDS", None)
        os.environ["SUBSCRIPTION_PAYER_ID"] = "333"
        try:
            self.assertEqual(subscription.resolve_payer_ids(), [333])
        finally:
            if old_list is None:
                os.environ.pop("SUBSCRIPTION_PAYER_IDS", None)
            else:
                os.environ["SUBSCRIPTION_PAYER_IDS"] = old_list
            if old_single is None:
                os.environ.pop("SUBSCRIPTION_PAYER_ID", None)
            else:
                os.environ["SUBSCRIPTION_PAYER_ID"] = old_single


class TestQrGeneration(unittest.TestCase):
    def test_qr_png_is_a_real_png(self):
        try:
            import qrcode  # noqa: F401
        except ImportError:
            self.skipTest("qrcode not installed")
        png = subscription.make_qr_png(subscription.upi_string(300))
        self.assertIsNotNone(png)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))


class TestPinFailureIsHarmless(unittest.IsolatedAsyncioTestCase):
    async def test_try_pin_swallow_failure(self):
        class _FailingClient:
            async def pin_message(self, *a, **kw):
                raise RuntimeError("CHAT_NOT_MODIFIED / not supported")

        import core

        real = core.client
        core.client = _FailingClient()
        try:
            # Must not raise even though pinning fails (private DM).
            await subscription._try_pin(9123256058, [type("M", (), {"id": 1})()])
        finally:
            core.client = real


class TestPersistence(unittest.TestCase):
    def test_save_and_load_round_trip(self):
        db.init_db()
        db.load_from_db()
        sub = _sub(due="2026-11-29", months_paid=2, last_paid_date="2026-11-29")
        subscription.mark_paid(
            sub, 1, today=date(2026, 11, 29), paid_by=7056291013
        )
        asyncio.run(db.run_db(subscription.save_subscription, dict(sub)))
        state.subscription = {}
        db.load_from_db()
        loaded = state.subscription
        self.assertEqual(loaded["payer_id"], 9123256058)
        self.assertEqual(loaded["payer_ids"], [9123256058, 7056291013])
        self.assertEqual(loaded["last_paid_by"], 7056291013)
        self.assertEqual(loaded["due_date"], "2026-12-29")
        self.assertEqual(loaded["months_paid"], 3)
        self.assertEqual(loaded["status"], "active")

    def test_load_with_no_row_uses_defaults(self):
        db.init_db()
        state.subscription = {}
        db.load_from_db()
        sub = subscription.get_subscription()
        self.assertEqual(sub["payer_id"], 9123256058)
        self.assertEqual(sub["payer_ids"], [9123256058, 7056291013])
        # First due date is 2026-12-29 (changed 29 Nov 13:59 IST —
        # NOT 2026-11-29); cycle still starts 2026-11-29.
        self.assertEqual(sub["cycle_start"], "2026-11-29")
        self.assertEqual(sub["due_date"], "2026-12-29")

    def test_load_old_row_without_payer_ids_gets_both(self):
        """A row saved before the multi-payer change has no payer_ids
        column value — the default list (both payers) must apply,
        NOT a silent fallback to the single stored payer_id."""
        db.init_db()
        with db.get_connection() as conn:
            conn.execute("DELETE FROM subscription")
            conn.execute(
                "INSERT OR REPLACE INTO subscription "
                "(id, payer_id, due_date, cycle_start, last_paid_date, "
                "months_paid, status, last_reminder_date, "
                "last_reminder_kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (1, 9123256058, "2026-12-29", "2026-11-29", "", 0,
                 "active", "", ""),
            )
        state.subscription = {}
        db.load_from_db()
        sub = subscription.get_subscription()
        self.assertEqual(sub["payer_ids"], [9123256058, 7056291013])


class TestFirstDueDate(unittest.TestCase):
    """First cycle (Mishbah 29 Nov 13:59 IST): cycle starts 29 Nov
    2026, first Rs 300 due 29 Dec 2026 — nothing before 26 Dec."""

    def test_default_due_date_is_29_dec(self):
        self.assertEqual(subscription.CYCLE_START, "2026-11-29")
        self.assertEqual(subscription.FIRST_DUE_DATE, "2026-12-29")
        self.assertEqual(
            subscription.DEFAULT_SUBSCRIPTION["due_date"], "2026-12-29"
        )

    def test_no_reminder_before_26_dec(self):
        sub = _sub(due="2026-12-29")
        self.assertIsNone(subscription.reminder_kind(sub, date(2026, 11, 29)))
        self.assertIsNone(subscription.reminder_kind(sub, date(2026, 12, 1)))
        self.assertIsNone(subscription.reminder_kind(sub, date(2026, 12, 25)))

    def test_first_reminder_is_26_dec(self):
        sub = _sub(due="2026-12-29")
        self.assertEqual(
            subscription.reminder_kind(sub, date(2026, 12, 26)), "3day"
        )
        self.assertEqual(
            subscription.reminder_kind(sub, date(2026, 12, 28)), "1day"
        )
        self.assertEqual(
            subscription.reminder_kind(sub, date(2026, 12, 29)), "due"
        )

    def test_paid_1_from_29_dec_due(self):
        sub = _sub(due="2026-12-29")
        subscription.mark_paid(sub, 1, today=date(2026, 12, 29))
        self.assertEqual(sub["due_date"], "2027-01-28")
        self.assertEqual(sub["last_paid_date"], "2026-12-29")


class TestSubdemo(unittest.IsolatedAsyncioTestCase):
    """ /subdemo sends ONLY to Mishbah (8455891912) — NEITHER payer
    (9123256058, 7056291013) is contacted. """

    async def test_demo_goes_only_to_owner(self):
        import core
        import emojis

        contacted = []

        class _FakeClient:
            async def send_file(self, peer, *a, **kw):
                contacted.append(int(peer))
                return type("M", (), {"id": 7})()

            async def pin_message(self, *a, **kw):
                return None

        async def _fake_send_premium(entity, text, **kwargs):
            contacted.append(int(entity))
            return type("M", (), {"id": 8})()

        real_client = core.client
        real_send_premium = emojis.send_premium
        core.client = _FakeClient()
        emojis.send_premium = _fake_send_premium
        try:
            sent = await subscription.send_demo_to_owner()
        finally:
            core.client = real_client
            emojis.send_premium = real_send_premium
        self.assertTrue(sent)
        self.assertTrue(contacted)
        self.assertEqual(set(contacted), {8455891912})
        self.assertNotIn(9123256058, contacted)
        self.assertNotIn(7056291013, contacted)

    def test_demo_text_is_labelled(self):
        text = subscription.build_demo_text()
        self.assertIn("DEMO", text)
        self.assertIn("₹300", text)
        self.assertIn("₹600", text)
        self.assertIn("₹900", text)
        self.assertIn("9123256058", text)
        self.assertIn("7056291013", text)


class TestValidateUtr(unittest.TestCase):
    def test_valid_12_digits(self):
        self.assertTrue(subscription.validate_utr("789204033688"))
        self.assertTrue(subscription.validate_utr("  789204033688  "))
        self.assertTrue(subscription.validate_utr(789204033688))

    def test_invalid(self):
        self.assertFalse(subscription.validate_utr("78920403368"))  # 11
        self.assertFalse(subscription.validate_utr("7892040336881"))  # 13
        self.assertFalse(subscription.validate_utr("78920403368A"))  # letter
        self.assertFalse(subscription.validate_utr(""))
        self.assertFalse(subscription.validate_utr(None))


class TestFamappReceiptMatch(unittest.TestCase):
    """match_famapp_receipt: sender LAXMAN KUMAR + 300/600/900 +
    12-digit UTR + date on/after 2026-11-29."""

    def test_ok_amounts(self):
        self.assertEqual(
            subscription.match_famapp_receipt(
                "LAXMAN KUMAR", 300, "789204033688", "2026-12-29"
            ),
            (1, 300),
        )
        self.assertEqual(
            subscription.match_famapp_receipt(
                "laxman kumar", 600, "131510050045", "2026-12-30"
            ),
            (2, 600),
        )
        self.assertEqual(
            subscription.match_famapp_receipt(
                "from LAXMAN KUMAR", 900, "131510050045", "2027-01-05"
            ),
            (3, 900),
        )

    def test_cycle_start_day_ok(self):
        self.assertEqual(
            subscription.match_famapp_receipt(
                "LAXMAN KUMAR", 300, "789204033688", "2026-11-29"
            ),
            (1, 300),
        )

    def test_custom_amount_1200_is_4_months(self):
        # Custom months (29 Nov 15:50 IST): 4 months = Rs 1200.
        self.assertEqual(
            subscription.match_famapp_receipt(
                "LAXMAN KUMAR", 1200, "789204033688", "2026-12-29"
            ),
            (4, 1200),
        )
        # Not a multiple of 300 -> still rejected.
        self.assertIsNone(
            subscription.match_famapp_receipt(
                "LAXMAN KUMAR", 1000, "789204033688", "2026-12-29"
            )
        )

    def test_wrong_sender_rejected(self):
        # The 28 Nov Rs 300 from 9973109786@axl is NOT Sigma.
        self.assertIsNone(
            subscription.match_famapp_receipt(
                "9973109786@axl", 300, "131510050045", "2026-12-29"
            )
        )
        self.assertIsNone(
            subscription.match_famapp_receipt(
                "Ramesh Kumar", 300, "131510050045", "2026-12-29"
            )
        )

    def test_wrong_amount_rejected(self):
        # The 28 Nov Rs 1000 from LAXMAN KUMAR is pre-cycle AND not
        # a 300/600/900 plan amount — rejected either way.
        self.assertIsNone(
            subscription.match_famapp_receipt(
                "LAXMAN KUMAR", 1000, "789204033688", "2026-11-28"
            )
        )
        self.assertIsNone(
            subscription.match_famapp_receipt(
                "LAXMAN KUMAR", 1000, "789204033688", "2026-12-29"
            )
        )
        self.assertIsNone(
            subscription.match_famapp_receipt(
                "LAXMAN KUMAR", 299, "789204033688", "2026-12-29"
            )
        )

    def test_date_before_cycle_start_rejected(self):
        self.assertIsNone(
            subscription.match_famapp_receipt(
                "LAXMAN KUMAR", 300, "789204033688", "2026-11-28"
            )
        )

    def test_bad_utr_rejected(self):
        self.assertIsNone(
            subscription.match_famapp_receipt(
                "LAXMAN KUMAR", 300, "123", "2026-12-29"
            )
        )


class TestPendingUtr(unittest.TestCase):
    """Pending-UTR helpers: set / approve / reject (pure)."""

    def test_set_and_clear(self):
        sub = _sub(due="2026-12-29")
        subscription.set_pending_utr(sub, "789204033688", 300, 1,
                                     today=date(2026, 12, 29))
        self.assertEqual(sub["pending_utr"], "789204033688")
        self.assertEqual(sub["pending_amount"], 300)
        self.assertEqual(sub["pending_months"], 1)
        subscription.clear_pending_utr(sub)
        self.assertEqual(sub["pending_utr"], "")
        self.assertEqual(sub["pending_amount"], 0)

    def test_set_rejects_bad_utr(self):
        with self.assertRaises(ValueError):
            subscription.set_pending_utr(_sub(), "123", 300, 1)

    def test_approve_advances_due_date(self):
        sub = _sub(due="2026-12-29")
        subscription.set_pending_utr(sub, "789204033688", 300, 1,
                                     today=date(2026, 12, 29))
        result = subscription.approve_pending_utr(
            sub, "789204033688", today=date(2026, 12, 29)
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["next_due"], "2027-01-28")
        self.assertEqual(sub["due_date"], "2027-01-28")
        self.assertEqual(sub["pending_utr"], "")
        self.assertEqual(sub["months_paid"], 1)

    def test_approve_wrong_utr_fails_without_change(self):
        sub = _sub(due="2026-12-29")
        subscription.set_pending_utr(sub, "789204033688", 300, 1)
        result = subscription.approve_pending_utr(sub, "111111111111")
        self.assertFalse(result["ok"])
        self.assertEqual(sub["due_date"], "2026-12-29")
        self.assertEqual(sub["pending_utr"], "789204033688")

    def test_reject_clears_without_moving_due_date(self):
        sub = _sub(due="2026-12-29")
        subscription.set_pending_utr(sub, "789204033688", 600, 2)
        result = subscription.reject_pending_utr(sub, "789204033688")
        self.assertTrue(result["ok"])
        self.assertEqual(sub["due_date"], "2026-12-29")
        self.assertEqual(sub["pending_utr"], "")
        self.assertEqual(sub["months_paid"], 0)

    def test_pending_round_trip_in_db(self):
        db.init_db()
        db.load_from_db()
        sub = _sub(due="2026-12-29")
        subscription.set_pending_utr(sub, "789204033688", 300, 1,
                                     today=date(2026, 12, 29))
        asyncio.run(db.run_db(subscription.save_subscription, dict(sub)))
        state.subscription = {}
        db.load_from_db()
        loaded = state.subscription
        self.assertEqual(loaded["pending_utr"], "789204033688")
        self.assertEqual(loaded["pending_amount"], 300)
        self.assertEqual(loaded["pending_months"], 1)


class TestConfirmEndpoint(unittest.IsolatedAsyncioTestCase):
    """POST /subscription/confirm: token gate + duplicate UTR +
    amount/months checks. Uses a fake aiohttp request + temp DB."""

    def setUp(self):
        import dashboard
        import emojis

        self._old_token = os.environ.get("SUBSCRIPTION_WEBHOOK_TOKEN")
        os.environ["SUBSCRIPTION_WEBHOOK_TOKEN"] = "test-hook-token"
        db.init_db()
        # Isolate: earlier tests share this temp DB — clear the
        # subscription rows so a confirmed UTR cannot leak in.
        with db.get_connection() as conn:
            conn.execute("DELETE FROM subscription")
            conn.execute("DELETE FROM subscription_utrs")
        state.subscription = {}
        db.load_from_db()
        self.sent = []

        async def _fake_send_premium(entity, text, **kwargs):
            self.sent.append((int(entity), text))
            return type("M", (), {"id": 9})()

        self._real_send = dashboard.send_premium
        dashboard.send_premium = _fake_send_premium
        self._real_emoji_send = emojis.send_premium
        emojis.send_premium = _fake_send_premium

    def tearDown(self):
        import dashboard
        import emojis

        if self._old_token is None:
            os.environ.pop("SUBSCRIPTION_WEBHOOK_TOKEN", None)
        else:
            os.environ["SUBSCRIPTION_WEBHOOK_TOKEN"] = self._old_token
        dashboard.send_premium = self._real_send
        emojis.send_premium = self._real_emoji_send

    def _req(self, payload, token="test-hook-token", header=None):
        import dashboard  # noqa: F401  (ensures handler importable)

        class _FakeRequest:
            def __init__(self, payload, token, header):
                self._payload = payload
                self.query = {"token": token} if token else {}
                self.headers = (
                    {"X-Subscription-Token": header} if header else {}
                )

            async def json(self):
                return self._payload

        return _FakeRequest(payload, token, header)

    def test_payment_write_failures_roll_back(self):
        from unittest.mock import patch

        before = subscription.get_subscription()
        utr = "123456789012"
        for helper in ("record_utr", "_write_subscription"):
            with self.subTest(helper=helper), patch.object(subscription, helper, side_effect=OSError):
                result = subscription.confirm_payment_sync(1, utr, 300, "test payer")
                self.assertFalse(result["ok"])
                self.assertFalse(subscription.is_utr_used(utr))
                self.assertEqual(subscription.get_subscription(), before)
        self.assertTrue(subscription.confirm_payment_sync(1, utr, 300, "test payer")["ok"])

    async def test_valid_confirm_marks_paid(self):
        import dashboard
        import json

        payload = {
            "months": 1,
            "utr": "789204033688",
            "amount": 300,
            "sender": "LAXMAN KUMAR",
            "date": "2026-12-29",
        }
        resp = await dashboard.subscription_confirm_handler(self._req(payload))
        body = json.loads(resp.text)
        self.assertEqual(resp.status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["next_due"], "2027-01-28")
        self.assertEqual(body["months"], 1)
        # BOTH payers + owner notified.
        self.assertIn(9123256058, {p for p, _ in self.sent})
        self.assertIn(7056291013, {p for p, _ in self.sent})
        self.assertIn(8455891912, {p for p, _ in self.sent})

    async def test_duplicate_utr_rejected(self):
        import dashboard
        import json

        payload = {
            "months": 1,
            "utr": "789204033688",
            "amount": 300,
            "sender": "LAXMAN KUMAR",
            "date": "2026-12-29",
        }
        first = await dashboard.subscription_confirm_handler(self._req(payload))
        self.assertEqual(first.status, 200)
        second = await dashboard.subscription_confirm_handler(self._req(payload))
        body = json.loads(second.text)
        self.assertEqual(second.status, 409)
        self.assertFalse(body["ok"])
        self.assertIn("already used", body["error"])

    async def test_wrong_token_rejected(self):
        import dashboard
        import json

        payload = {
            "months": 1,
            "utr": "111111111111",
            "amount": 300,
            "sender": "LAXMAN KUMAR",
            "date": "2026-12-29",
        }
        resp = await dashboard.subscription_confirm_handler(
            self._req(payload, token="wrong-token")
        )
        body = json.loads(resp.text)
        self.assertEqual(resp.status, 403)
        self.assertFalse(body["ok"])

    async def test_missing_token_env_disables_endpoint(self):
        import dashboard
        import json

        os.environ.pop("SUBSCRIPTION_WEBHOOK_TOKEN", None)
        payload = {
            "months": 1,
            "utr": "111111111111",
            "amount": 300,
            "sender": "LAXMAN KUMAR",
            "date": "2026-12-29",
        }
        resp = await dashboard.subscription_confirm_handler(self._req(payload))
        body = json.loads(resp.text)
        self.assertEqual(resp.status, 403)
        self.assertFalse(body["ok"])

    async def test_amount_months_mismatch_rejected(self):
        import dashboard
        import json

        payload = {
            "months": 1,
            "utr": "222222222222",
            "amount": 600,
            "sender": "LAXMAN KUMAR",
            "date": "2026-12-29",
        }
        resp = await dashboard.subscription_confirm_handler(self._req(payload))
        body = json.loads(resp.text)
        self.assertEqual(resp.status, 400)
        self.assertFalse(body["ok"])

    async def test_custom_months_4_confirms(self):
        """Custom months via webhook: 4 months / Rs 1200 confirms
        and advances the due date 120 days."""
        import dashboard
        import json

        payload = {
            "months": 4,
            "utr": "444444444444",
            "amount": 1200,
            "sender": "LAXMAN KUMAR",
            "date": "2026-12-29",
        }
        resp = await dashboard.subscription_confirm_handler(self._req(payload))
        body = json.loads(resp.text)
        self.assertEqual(resp.status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["next_due"], "2027-04-28")
        self.assertEqual(body["months"], 4)

    async def test_wrong_sender_rejected(self):
        import dashboard
        import json

        payload = {
            "months": 1,
            "utr": "333333333333",
            "amount": 300,
            "sender": "9973109786@axl",
            "date": "2026-12-29",
        }
        resp = await dashboard.subscription_confirm_handler(self._req(payload))
        body = json.loads(resp.text)
        self.assertEqual(resp.status, 400)
        self.assertFalse(body["ok"])


class TestUtrReviewCallback(unittest.IsolatedAsyncioTestCase):
    """Approve/Reject callback: owner-only, advances due date on
    approve, clears without moving it on reject."""

    def setUp(self):
        import emojis

        db.init_db()
        with db.get_connection() as conn:
            conn.execute("DELETE FROM subscription")
            conn.execute("DELETE FROM subscription_utrs")
        state.subscription = {}
        db.load_from_db()
        self.sent = []

        async def _fake_send_premium(entity, text, **kwargs):
            self.sent.append((int(entity), text))
            return type("M", (), {"id": 9})()

        self._real_emoji_send = emojis.send_premium
        emojis.send_premium = _fake_send_premium

    def tearDown(self):
        import emojis

        emojis.send_premium = self._real_emoji_send

    def _event(self, sender_id, data):
        import re

        class _FakeEvent:
            def __init__(self, sender_id, data):
                self.sender_id = sender_id
                self.pattern_match = re.match(
                    rb"^sub_utr_(ok|no):(\d{12})$", data
                )
                self.answers = []

            async def answer(self, text=None, alert=False):
                self.answers.append((text, alert))

        return _FakeEvent(sender_id, data)

    async def _set_pending(self, payer_id=9123256058):
        sub = subscription.get_subscription()
        subscription.set_pending_utr(
            sub, "789204033688", 300, 1, today=date(2026, 12, 29),
            payer_id=payer_id,
        )
        await db.run_db(subscription.save_subscription, dict(sub))

    async def test_approve_by_owner_advances_due_date(self):
        await self._set_pending()
        event = self._event(8455891912, b"sub_utr_ok:789204033688")
        await subscription.subscription_utr_review_cb(event)
        sub = subscription.get_subscription()
        self.assertEqual(sub["due_date"], "2027-01-28")
        self.assertEqual(sub["pending_utr"], "")
        self.assertEqual(sub["last_paid_by"], 9123256058)
        # BOTH payers notified, not just the one who paid.
        self.assertIn(9123256058, {p for p, _ in self.sent})
        self.assertIn(7056291013, {p for p, _ in self.sent})
        # UTR is now recorded as used.
        self.assertTrue(subscription.is_utr_used("789204033688"))

    async def test_approve_second_payer_utr(self):
        """Second payer (7056291013) pays: due advances, last_paid_by
        records them, and the FIRST payer is notified too."""
        await self._set_pending(payer_id=7056291013)
        event = self._event(8455891912, b"sub_utr_ok:789204033688")
        await subscription.subscription_utr_review_cb(event)
        sub = subscription.get_subscription()
        self.assertEqual(sub["due_date"], "2027-01-28")
        self.assertEqual(sub["pending_utr"], "")
        self.assertEqual(sub["last_paid_by"], 7056291013)
        self.assertIn(9123256058, {p for p, _ in self.sent})
        self.assertIn(7056291013, {p for p, _ in self.sent})
        self.assertTrue(subscription.is_utr_used("789204033688"))

    async def test_reject_by_owner_clears_without_moving_due(self):
        await self._set_pending()
        event = self._event(8455891912, b"sub_utr_no:789204033688")
        await subscription.subscription_utr_review_cb(event)
        sub = subscription.get_subscription()
        self.assertEqual(sub["due_date"], "2026-12-29")
        self.assertEqual(sub["pending_utr"], "")
        self.assertIn(9123256058, {p for p, _ in self.sent})

    async def test_reject_second_payer_notifies_only_them(self):
        """Reject goes back only to the payer who sent that UTR —
        the first payer is NOT told to resend."""
        await self._set_pending(payer_id=7056291013)
        event = self._event(8455891912, b"sub_utr_no:789204033688")
        await subscription.subscription_utr_review_cb(event)
        sub = subscription.get_subscription()
        self.assertEqual(sub["due_date"], "2026-12-29")
        self.assertEqual(sub["pending_utr"], "")
        self.assertIn(7056291013, {p for p, _ in self.sent})
        self.assertNotIn(9123256058, {p for p, _ in self.sent})

    async def test_non_owner_cannot_approve(self):
        await self._set_pending()
        event = self._event(9123256058, b"sub_utr_ok:789204033688")
        await subscription.subscription_utr_review_cb(event)
        sub = subscription.get_subscription()
        self.assertEqual(sub["due_date"], "2026-12-29")
        self.assertEqual(sub["pending_utr"], "789204033688")
        self.assertTrue(event.answers and event.answers[0][1] is True)


class TestUtrMessageHandler(unittest.IsolatedAsyncioTestCase):
    """Payer's UTR text while awaiting: valid UTR stores pending +
    forwards review to Mishbah; bad UTR keeps waiting; a command
    clears waiting without swallowing it."""

    def setUp(self):
        import emojis

        db.init_db()
        with db.get_connection() as conn:
            conn.execute("DELETE FROM subscription")
            conn.execute("DELETE FROM subscription_utrs")
        state.subscription = {}
        db.load_from_db()
        self.sent = []

        async def _fake_send_premium(entity, text, **kwargs):
            self.sent.append((int(entity), text, kwargs.get("buttons")))
            return type("M", (), {"id": 9})()

        self._real_emoji_send = emojis.send_premium
        emojis.send_premium = _fake_send_premium

    def tearDown(self):
        import emojis

        emojis.send_premium = self._real_emoji_send
        subscription._awaiting_utr.clear()

    def _event(self, sender_id, text):
        from telethon import events as _tg_events

        class _FakeEvent:
            def __init__(self, sender_id, text):
                self.sender_id = sender_id
                self.raw_text = text
                self.is_private = True

        return _FakeEvent(sender_id, text), _tg_events

    async def test_valid_utr_stores_pending_and_forwards_review(self):
        from telethon import events as _tg_events

        subscription._awaiting_utr[9123256058] = {"months": 1, "amount": 300}
        event, _ = self._event(9123256058, "789204033688")
        with self.assertRaises(_tg_events.StopPropagation):
            await subscription.subscription_utr_message(event)
        sub = subscription.get_subscription()
        self.assertEqual(sub["pending_utr"], "789204033688")
        self.assertEqual(sub["pending_amount"], 300)
        self.assertNotIn(9123256058, subscription._awaiting_utr)
        # Review went to Mishbah with Approve/Reject buttons.
        owner_sends = [(t, b) for p, t, b in self.sent if p == 8455891912]
        self.assertTrue(owner_sends)
        self.assertTrue(any(b for _, b in owner_sends))
        self.assertTrue(any("789204033688" in t for t, _ in owner_sends))

    async def test_valid_utr_from_second_payer_records_who(self):
        """UTR from 7056291013: pending stores pending_payer_id so
        Approve records them as last_paid_by and Reject goes back
        to them."""
        from telethon import events as _tg_events

        subscription._awaiting_utr[7056291013] = {"months": 1, "amount": 300}
        event, _ = self._event(7056291013, "789204033688")
        with self.assertRaises(_tg_events.StopPropagation):
            await subscription.subscription_utr_message(event)
        sub = subscription.get_subscription()
        self.assertEqual(sub["pending_utr"], "789204033688")
        self.assertEqual(sub["pending_payer_id"], 7056291013)
        self.assertNotIn(7056291013, subscription._awaiting_utr)
        owner_sends = [(t, b) for p, t, b in self.sent if p == 8455891912]
        self.assertTrue(owner_sends)
        self.assertTrue(any("7056291013" in t for t, _ in owner_sends))

    async def test_bad_utr_keeps_waiting(self):
        from telethon import events as _tg_events

        subscription._awaiting_utr[9123256058] = {"months": 1, "amount": 300}
        event, _ = self._event(9123256058, "12345")
        with self.assertRaises(_tg_events.StopPropagation):
            await subscription.subscription_utr_message(event)
        self.assertIn(9123256058, subscription._awaiting_utr)
        sub = subscription.get_subscription()
        self.assertEqual(sub["pending_utr"], "")

    async def test_command_while_waiting_is_not_swallowed(self):
        subscription._awaiting_utr[9123256058] = {"months": 1, "amount": 300}
        event, _ = self._event(9123256058, "/start")
        # Must NOT raise StopPropagation — other handlers run.
        await subscription.subscription_utr_message(event)
        self.assertNotIn(9123256058, subscription._awaiting_utr)


class TestEasyToUsePaymentFlow(unittest.IsolatedAsyncioTestCase):
    """Payment flow simplification (2026-11-29): month choice + QR
    both carry a ⬅ Back row to the main menu, the QR caption is
    one line of plain instructions, and the admin Payment page
    shows status + mark-paid buttons (same work as /substatus +
    /paid, no command typing). Amounts, due dates and payer are
    unchanged — see TestAmountCalc / TestDueDateAdvance."""

    def test_month_choice_buttons_end_with_back(self):
        rows = subscription.month_choice_buttons()
        self.assertEqual(len(rows), 5)
        datas = [b.type.data for row in rows for b in row]
        self.assertEqual(
            datas[:3], [b"sub_pay_1", b"sub_pay_2", b"sub_pay_3"]
        )
        self.assertEqual(datas[3], b"sub_pay_custom")
        self.assertEqual(datas[4], b"sub_back_home")
        self.assertEqual(rows[4][0].text, "⬅ Back")

    def test_paid_button_ends_with_back(self):
        rows = subscription.paid_button()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][0].type.data, b"sub_paid")
        self.assertEqual(rows[1][0].type.data, b"sub_back_home")
        self.assertEqual(rows[1][0].text, "⬅ Back")

    def test_payment_admin_payload(self):
        import state

        old_sub = state.subscription
        state.subscription = dict(
            subscription.DEFAULT_SUBSCRIPTION,
            due_date="2026-12-29",
            payer_id=9123256058,
            last_paid_by=7056291013,
        )
        try:
            text, rows = subscription.build_payment_admin_payload(
                viewer_id=subscription.OWNER_ID
            )
        finally:
            state.subscription = old_sub
        self.assertIn("SUBSCRIPTION", text)
        self.assertIn("2026-12-29", text)
        self.assertIn("9123256058", text)
        self.assertIn("7056291013", text)
        datas = [b.type.data for row in rows for b in row]
        self.assertIn(b"adm_pay_1", datas)
        self.assertIn(b"adm_pay_2", datas)
        self.assertIn(b"adm_pay_3", datas)
        self.assertIn(b"adm_open_pay", datas)
        self.assertIn(b"adm_home", datas)

    async def test_qr_caption_is_one_line_instructions(self):
        import core
        import re
        import state

        old_sub = state.subscription
        state.subscription = dict(
            subscription.DEFAULT_SUBSCRIPTION,
            due_date="2026-12-29",
            payer_id=9123256058,
        )
        captions = []

        class _FakeClient:
            async def send_file(self, peer, *a, **kw):
                captions.append(kw.get("caption", ""))
                return type("M", (), {"id": 7})()

        real_client = core.client
        core.client = _FakeClient()
        try:
            event = type(
                "E", (), {
                    "sender_id": 9123256058,
                    "pattern_match": re.match(rb"^sub_pay_([123])$", b"sub_pay_2"),
                    "answer": staticmethod(lambda *a, **k: asyncio.sleep(0)),
                },
            )()
            await subscription.subscription_pay_cb(event)
        finally:
            core.client = real_client
            state.subscription = old_sub
        self.assertTrue(captions)
        payer_caption = captions[0]
        self.assertIn("₹600", payer_caption)
        self.assertIn("QR scan karo", payer_caption)
        self.assertIn("Maine Payment Kar Diya", payer_caption)
        self.assertIn("12-digit UTR", payer_caption)
        self.assertIn("mishbahahmad09@fam", payer_caption)

    async def test_back_home_clears_utr_wait_and_shows_menu(self):
        import handlers

        subscription._awaiting_utr[9123256058] = {"months": 1, "amount": 300}
        shown = []

        async def _fake_menu(peer):
            shown.append(peer)

        old_menu = handlers.send_user_menu
        handlers.send_user_menu = _fake_menu
        try:
            class _FakeEvent:
                sender_id = 9123256058

                async def answer(self, *a, **k):
                    return None

                async def delete(self):
                    return None

            await subscription.subscription_back_home_cb(_FakeEvent())
        finally:
            handlers.send_user_menu = old_menu
        self.assertNotIn(9123256058, subscription._awaiting_utr)
        self.assertEqual(shown, [9123256058])


class TestMultiPayer(unittest.IsolatedAsyncioTestCase):
    """Two payers (29 Nov 15:24 IST): reminders + month-choice + QR
    go to BOTH 9123256058 and 7056291013, copy to Mishbah only;
    either one's payment covers the month."""

    def setUp(self):
        import emojis

        db.init_db()
        with db.get_connection() as conn:
            conn.execute("DELETE FROM subscription")
            conn.execute("DELETE FROM subscription_utrs")
        state.subscription = {}
        db.load_from_db()
        self.sent = []

        async def _fake_send_premium(entity, text, **kwargs):
            self.sent.append((int(entity), text))
            return type("M", (), {"id": 9})()

        self._real_emoji_send = emojis.send_premium
        emojis.send_premium = _fake_send_premium

    def tearDown(self):
        import emojis

        emojis.send_premium = self._real_emoji_send

    def test_mark_paid_records_paid_by(self):
        sub = _sub(due="2026-12-29")
        subscription.mark_paid(
            sub, 1, today=date(2026, 12, 29), paid_by=7056291013
        )
        self.assertEqual(sub["due_date"], "2027-01-28")
        self.assertEqual(sub["last_paid_by"], 7056291013)

    def test_mark_paid_without_paid_by_keeps_last(self):
        sub = _sub(due="2026-12-29", last_paid_by=9123256058)
        subscription.mark_paid(sub, 1, today=date(2026, 12, 29))
        self.assertEqual(sub["due_date"], "2027-01-28")
        self.assertEqual(sub["last_paid_by"], 9123256058)

    async def test_send_month_choice_goes_to_both_payers(self):
        sent = await subscription.send_month_choice()
        self.assertTrue(sent)
        contacted = {p for p, _ in self.sent}
        self.assertIn(9123256058, contacted)
        self.assertIn(7056291013, contacted)
        self.assertIn(8455891912, contacted)
        # Owner gets ONE labelled copy, payers get the plain text.
        owner_texts = [t for p, t in self.sent if p == 8455891912]
        self.assertEqual(len(owner_texts), 1)
        self.assertIn("[COPY", owner_texts[0])
        payer_texts = [
            t for p, t in self.sent if p in (9123256058, 7056291013)
        ]
        self.assertEqual(len(payer_texts), 2)
        self.assertTrue(all("[COPY" not in t for t in payer_texts))

    async def test_send_month_choice_single_payer_only(self):
        sent = await subscription.send_month_choice(payer_id=7056291013)
        self.assertTrue(sent)
        contacted = {p for p, _ in self.sent}
        self.assertEqual(contacted, {7056291013, 8455891912})

    async def test_send_reminder_goes_to_both_payers(self):
        import core

        sent_files = []

        class _FakeClient:
            async def send_file(self, peer, *a, **kw):
                sent_files.append(int(peer))
                return type("M", (), {"id": 7})()

            async def pin_message(self, *a, **kw):
                return None

        real_client = core.client
        core.client = _FakeClient()
        try:
            sent = await subscription.send_subscription_reminder(
                today=date(2026, 12, 26)
            )
        finally:
            core.client = real_client
        self.assertTrue(sent)
        # QR photos go to BOTH payers + the owner copy.
        self.assertIn(9123256058, sent_files)
        self.assertIn(7056291013, sent_files)
        self.assertIn(8455891912, sent_files)

    async def test_notify_payers_hits_both(self):
        await subscription.notify_payers("test ping")
        contacted = {p for p, _ in self.sent}
        self.assertEqual(contacted, {9123256058, 7056291013})


class TestOwnerOnlyPayment(unittest.IsolatedAsyncioTestCase):
    """Owner-only confirmation page + custom months + /setdue
    (29 Nov 15:50 IST live-bug fix): a non-owner admin saw the
    Payment confirmation page and tapped '3 Month', wrongly
    marking 3 months paid (due 2027-03-29) with no payment
    received. Only Mishbah (8455891912) sees the confirmation
    page; everyone else gets the payer payment flow."""

    def setUp(self):
        import emojis

        db.init_db()
        with db.get_connection() as conn:
            conn.execute("DELETE FROM subscription")
            conn.execute("DELETE FROM subscription_utrs")
        state.subscription = {}
        db.load_from_db()
        self.sent = []

        async def _fake_send_premium(entity, text, **kwargs):
            self.sent.append((int(entity), text))
            return type("M", (), {"id": 9})()

        self._real_emoji_send = emojis.send_premium
        emojis.send_premium = _fake_send_premium
        # Owner must pass @admin_only in the command tests.
        self._owner_added = subscription.OWNER_ID not in state.ADMIN_IDS
        if self._owner_added:
            state.ADMIN_IDS.append(subscription.OWNER_ID)

    def tearDown(self):
        import emojis

        emojis.send_premium = self._real_emoji_send
        subscription._awaiting_utr.clear()
        subscription._awaiting_custom_months.clear()
        subscription._last_qr.clear()
        if self._owner_added and subscription.OWNER_ID in state.ADMIN_IDS:
            state.ADMIN_IDS.remove(subscription.OWNER_ID)

    # --- Payload: owner vs everyone else ---
    def test_owner_sees_confirmation_page(self):
        text, rows = subscription.build_payment_admin_payload(
            viewer_id=subscription.OWNER_ID
        )
        self.assertIn("SUBSCRIPTION", text)
        self.assertIn("2026-12-29", text)
        datas = [b.type.data for row in rows for b in row]
        self.assertIn(b"adm_pay_1", datas)
        self.assertIn(b"adm_pay_2", datas)
        self.assertIn(b"adm_pay_3", datas)

    def test_payer_sees_payment_flow_not_confirmation(self):
        text, rows = subscription.build_payment_admin_payload(
            viewer_id=9123256058
        )
        self.assertIn("₹300", text)
        datas = [b.type.data for row in rows for b in row]
        self.assertIn(b"sub_pay_1", datas)
        self.assertIn(b"sub_pay_2", datas)
        self.assertIn(b"sub_pay_3", datas)
        self.assertIn(b"sub_pay_custom", datas)
        self.assertNotIn(b"adm_pay_1", datas)
        self.assertNotIn(b"adm_pay_2", datas)
        self.assertNotIn(b"adm_pay_3", datas)
        self.assertNotIn("SUBSCRIPTION", text)

    def test_non_owner_admin_sees_payment_flow(self):
        # 111 is an admin in the test env, but NOT the owner.
        text, rows = subscription.build_payment_admin_payload(viewer_id=111)
        datas = [b.type.data for row in rows for b in row]
        self.assertIn(b"sub_pay_1", datas)
        self.assertNotIn(b"adm_pay_1", datas)

    def test_unknown_viewer_defaults_to_payment_flow(self):
        # viewer_id=None is the SAFE default — never the
        # confirmation page.
        text, rows = subscription.build_payment_admin_payload()
        datas = [b.type.data for row in rows for b in row]
        self.assertIn(b"sub_pay_1", datas)
        self.assertNotIn(b"adm_pay_1", datas)

    def test_is_owner(self):
        self.assertTrue(subscription.is_owner(8455891912))
        self.assertFalse(subscription.is_owner(9123256058))
        self.assertFalse(subscription.is_owner(111))
        self.assertFalse(subscription.is_owner("not-a-number"))

    # --- Custom months ---
    def test_custom_months_button_present(self):
        datas = [
            b.type.data
            for row in subscription.month_choice_buttons()
            for b in row
        ]
        self.assertIn(b"sub_pay_custom", datas)

    async def test_custom_callback_asks_for_months(self):
        class _FakeEvent:
            sender_id = 9123256058

            async def answer(self, *a, **k):
                return None

        await subscription.subscription_pay_custom_cb(_FakeEvent())
        self.assertIn(9123256058, subscription._awaiting_custom_months)
        self.assertTrue(any("1 se 12" in t for _, t in self.sent))

    async def test_custom_callback_rejects_non_payer(self):
        class _FakeEvent:
            sender_id = 999999
            answers = []

            async def answer(self, text=None, alert=False):
                self.answers.append((text, alert))

        ev = _FakeEvent()
        await subscription.subscription_pay_custom_cb(ev)
        self.assertNotIn(999999, subscription._awaiting_custom_months)
        self.assertTrue(ev.answers and ev.answers[0][1] is True)

    async def test_custom_months_4_sends_1200_qr(self):
        import core

        captions = []

        class _FakeClient:
            async def send_file(self, peer, *a, **kw):
                captions.append((int(peer), kw.get("caption", "")))
                return type("M", (), {"id": 7})()

        real_client = core.client
        core.client = _FakeClient()
        try:
            subscription._awaiting_custom_months[9123256058] = True
            event = type(
                "E", (), {
                    "sender_id": 9123256058,
                    "raw_text": "4",
                    "is_private": True,
                },
            )()
            from telethon import events as _tg_events

            with self.assertRaises(_tg_events.StopPropagation):
                await subscription.subscription_custom_months_message(event)
        finally:
            core.client = real_client
        self.assertNotIn(9123256058, subscription._awaiting_custom_months)
        self.assertEqual(
            subscription._last_qr[9123256058],
            {"months": 4, "amount": 1200},
        )
        payer_caption = [c for p, c in captions if p == 9123256058][0]
        self.assertIn("₹1200", payer_caption)
        self.assertIn("4 months", payer_caption)

    async def test_custom_months_invalid_keeps_waiting(self):
        for bad in ("0", "13", "abc", ""):
            subscription._awaiting_custom_months[9123256058] = True
            event = type(
                "E", (), {
                    "sender_id": 9123256058,
                    "raw_text": bad,
                    "is_private": True,
                },
            )()
            from telethon import events as _tg_events

            with self.assertRaises(_tg_events.StopPropagation):
                await subscription.subscription_custom_months_message(event)
            self.assertIn(
                9123256058, subscription._awaiting_custom_months, bad
            )
            self.assertNotIn(
                9123256058, subscription._last_qr, bad
            )
        self.assertTrue(any("1 se 12" in t for _, t in self.sent))

    async def test_custom_months_command_not_swallowed(self):
        subscription._awaiting_custom_months[9123256058] = True
        event = type(
            "E", (), {
                "sender_id": 9123256058,
                "raw_text": "/start",
                "is_private": True,
            },
        )()
        await subscription.subscription_custom_months_message(event)
        self.assertNotIn(9123256058, subscription._awaiting_custom_months)

    async def test_custom_utr_flow_advances_4_months(self):
        """End-to-end custom flow: '4' -> QR Rs 1200 -> 'I Paid'
        -> UTR -> owner Approve -> due date +4 months."""
        import core
        from telethon import events as _tg_events

        class _FakeClient:
            async def send_file(self, peer, *a, **kw):
                return type("M", (), {"id": 7})()

        real_client = core.client
        core.client = _FakeClient()
        try:
            # 1) Payer sends "4".
            subscription._awaiting_custom_months[9123256058] = True
            msg_event = type(
                "E", (), {
                    "sender_id": 9123256058,
                    "raw_text": "4",
                    "is_private": True,
                },
            )()
            with self.assertRaises(_tg_events.StopPropagation):
                await subscription.subscription_custom_months_message(
                    msg_event
                )
            self.assertEqual(
                subscription._last_qr[9123256058],
                {"months": 4, "amount": 1200},
            )
            # 2) Payer taps "I Paid".
            paid_event = type(
                "E", (), {
                    "sender_id": 9123256058,
                    "answer": staticmethod(
                        lambda *a, **k: asyncio.sleep(0)
                    ),
                },
            )()
            await subscription.subscription_paid_cb(paid_event)
            self.assertEqual(
                subscription._awaiting_utr[9123256058],
                {"months": 4, "amount": 1200},
            )
            # 3) Payer sends the UTR.
            utr_event = type(
                "E", (), {
                    "sender_id": 9123256058,
                    "raw_text": "789204033688",
                    "is_private": True,
                },
            )()
            with self.assertRaises(_tg_events.StopPropagation):
                await subscription.subscription_utr_message(utr_event)
            sub = subscription.get_subscription()
            self.assertEqual(sub["pending_months"], 4)
            self.assertEqual(sub["pending_amount"], 1200)
            # 4) Owner approves — due 2026-12-29 + 120 days.
            import re

            review_event = type(
                "E", (), {
                    "sender_id": 8455891912,
                    "pattern_match": re.match(
                        rb"^sub_utr_(ok|no):(\d{12})$",
                        b"sub_utr_ok:789204033688",
                    ),
                    "answers": [],
                },
            )()

            async def _answer(text=None, alert=False):
                review_event.answers.append((text, alert))

            review_event.answer = _answer
            await subscription.subscription_utr_review_cb(review_event)
            sub = subscription.get_subscription()
            self.assertEqual(sub["due_date"], "2027-04-28")
            self.assertEqual(sub["months_paid"], 4)
            self.assertEqual(sub["last_paid_by"], 9123256058)
        finally:
            core.client = real_client

    # --- /setdue (pure helper) ---
    def test_set_due_date_repairs_wrong_state(self):
        sub = _sub(
            due="2027-03-29", months_paid=3, status="active",
            last_paid_date="2026-11-29", last_paid_by=111,
        )
        result = subscription.set_due_date(
            sub, "2026-12-29", months_paid=0, today=date(2026, 11, 29)
        )
        self.assertTrue(result["ok"])
        self.assertEqual(sub["due_date"], "2026-12-29")
        self.assertEqual(sub["months_paid"], 0)
        self.assertEqual(sub["last_paid_date"], "")
        self.assertEqual(sub["last_paid_by"], 0)
        self.assertEqual(sub["status"], "active")

    def test_set_due_date_clears_suspension(self):
        sub = _sub(due="2026-11-29", status="suspended")
        result = subscription.set_due_date(
            sub, "2026-12-29", today=date(2026, 11, 29)
        )
        self.assertTrue(result["ok"])
        self.assertEqual(sub["status"], "active")

    def test_set_due_date_rejects_bad_input(self):
        sub = _sub(due="2026-12-29")
        self.assertFalse(
            subscription.set_due_date(sub, "29-12-2026")["ok"]
        )
        self.assertFalse(
            subscription.set_due_date(sub, "not-a-date")["ok"]
        )
        self.assertFalse(
            subscription.set_due_date(sub, "2026-12-29",
                                      months_paid="abc")["ok"]
        )
        self.assertFalse(
            subscription.set_due_date(sub, "2026-12-29",
                                      months_paid=-1)["ok"]
        )
        self.assertEqual(sub["due_date"], "2026-12-29")

    # --- /paid and /setdue commands (owner-only) ---
    def _cmd_event(self, sender_id, pattern, text):
        import re

        class _FakeEvent:
            def __init__(self, sender_id, pattern_match):
                self.sender_id = sender_id
                self.pattern_match = pattern_match
                self.raw_text = text

        return _FakeEvent(sender_id, re.match(pattern, text))

    async def test_paid_cmd_owner_marks_paid(self):
        import admin_slash

        replies = []

        async def _fake_reply(event, text, **kwargs):
            replies.append(text)

        old_reply = admin_slash.reply_premium
        admin_slash.reply_premium = _fake_reply
        try:
            event = self._cmd_event(
                8455891912, r"^/paid(?:\s+(\d+))?$", "/paid 2"
            )
            await admin_slash.paid_cmd(event)
        finally:
            admin_slash.reply_premium = old_reply
        sub = subscription.get_subscription()
        self.assertEqual(sub["due_date"], "2027-02-27")
        self.assertEqual(sub["months_paid"], 2)
        self.assertTrue(any("Payment received" in t for t in replies))

    async def test_paid_cmd_non_owner_rejected(self):
        import admin_slash

        replies = []

        async def _fake_reply(event, text, **kwargs):
            replies.append(text)

        old_reply = admin_slash.reply_premium
        admin_slash.reply_premium = _fake_reply
        try:
            event = self._cmd_event(
                111, r"^/paid(?:\s+(\d+))?$", "/paid 2"
            )
            await admin_slash.paid_cmd(event)
        finally:
            admin_slash.reply_premium = old_reply
        sub = subscription.get_subscription()
        self.assertEqual(sub["due_date"], "2026-12-29")
        self.assertEqual(sub["months_paid"], 0)
        self.assertTrue(any("sirf owner" in t for t in replies))

    async def test_setdue_cmd_owner_repairs_state(self):
        import admin_slash

        replies = []

        async def _fake_reply(event, text, **kwargs):
            replies.append(text)

        old_reply = admin_slash.reply_premium
        admin_slash.reply_premium = _fake_reply
        state.subscription = _sub(
            due="2027-03-29", months_paid=3, status="active",
            last_paid_date="2026-11-29", last_paid_by=111,
        )
        try:
            event = self._cmd_event(
                8455891912, r"^/setdue(?:\s+(.+))?$",
                "/setdue 2026-12-29 0",
            )
            await admin_slash.setdue_cmd(event)
        finally:
            admin_slash.reply_premium = old_reply
        sub = subscription.get_subscription()
        self.assertEqual(sub["due_date"], "2026-12-29")
        self.assertEqual(sub["months_paid"], 0)
        self.assertTrue(any("Due date set" in t for t in replies))

    async def test_setdue_cmd_non_owner_rejected(self):
        import admin_slash

        replies = []

        async def _fake_reply(event, text, **kwargs):
            replies.append(text)

        old_reply = admin_slash.reply_premium
        admin_slash.reply_premium = _fake_reply
        state.subscription = _sub(due="2027-03-29", months_paid=3)
        try:
            event = self._cmd_event(
                111, r"^/setdue(?:\s+(.+))?$", "/setdue 2026-12-29 0"
            )
            await admin_slash.setdue_cmd(event)
        finally:
            admin_slash.reply_premium = old_reply
        sub = subscription.get_subscription()
        self.assertEqual(sub["due_date"], "2027-03-29")
        self.assertEqual(sub["months_paid"], 3)
        self.assertTrue(any("sirf owner" in t for t in replies))

    async def test_setdue_cmd_bad_date_rejected(self):
        import admin_slash

        replies = []

        async def _fake_reply(event, text, **kwargs):
            replies.append(text)

        old_reply = admin_slash.reply_premium
        admin_slash.reply_premium = _fake_reply
        try:
            event = self._cmd_event(
                8455891912, r"^/setdue(?:\s+(.+))?$",
                "/setdue 29-12-2026",
            )
            await admin_slash.setdue_cmd(event)
        finally:
            admin_slash.reply_premium = old_reply
        sub = subscription.get_subscription()
        self.assertEqual(sub["due_date"], "2026-12-29")
        self.assertTrue(any("YYYY-MM-DD" in t for t in replies))

    async def test_setdue_cmd_no_args_shows_usage(self):
        import admin_slash

        replies = []

        async def _fake_reply(event, text, **kwargs):
            replies.append(text)

        old_reply = admin_slash.reply_premium
        admin_slash.reply_premium = _fake_reply
        try:
            event = self._cmd_event(
                8455891912, r"^/setdue(?:\s+(.+))?$", "/setdue"
            )
            await admin_slash.setdue_cmd(event)
        finally:
            admin_slash.reply_premium = old_reply
        self.assertTrue(any("Usage" in t for t in replies))


if __name__ == "__main__":
    unittest.main()
