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
        self.assertIn("8669862297", text)
        self.assertIn("2026-11-29", text)
        self.assertIn("₹300", text)
        self.assertIn("ACTIVE", text)


class TestRecipients(unittest.TestCase):
    def test_payer_gets_plain_owner_gets_labelled_copy(self):
        recipients = subscription._recipients(_sub(payer_id=8669862297))
        self.assertEqual(recipients, [(8669862297, False), (8455891912, True)])

    def test_payer_is_confirmed_id(self):
        self.assertEqual(subscription.resolve_payer_id(), 8669862297)
        self.assertNotEqual(subscription.resolve_payer_id(), 7132153590)
        self.assertNotEqual(subscription.resolve_payer_id(), 6097181868)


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
            await subscription._try_pin(8669862297, [type("M", (), {"id": 1})()])
        finally:
            core.client = real


class TestPersistence(unittest.TestCase):
    def test_save_and_load_round_trip(self):
        db.init_db()
        db.load_from_db()
        sub = _sub(due="2026-11-29", months_paid=2, last_paid_date="2026-11-29")
        subscription.mark_paid(sub, 1, today=date(2026, 11, 29))
        asyncio.run(db.run_db(subscription.save_subscription, dict(sub)))
        state.subscription = {}
        db.load_from_db()
        loaded = state.subscription
        self.assertEqual(loaded["payer_id"], 8669862297)
        self.assertEqual(loaded["due_date"], "2026-12-29")
        self.assertEqual(loaded["months_paid"], 3)
        self.assertEqual(loaded["status"], "active")

    def test_load_with_no_row_uses_defaults(self):
        db.init_db()
        state.subscription = {}
        db.load_from_db()
        sub = subscription.get_subscription()
        self.assertEqual(sub["payer_id"], 8669862297)
        # First due date is 2026-12-29 (changed 29 Nov 13:59 IST —
        # NOT 2026-11-29); cycle still starts 2026-11-29.
        self.assertEqual(sub["cycle_start"], "2026-11-29")
        self.assertEqual(sub["due_date"], "2026-12-29")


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
    """ /subdemo sends ONLY to Mishbah (8455891912) — the payer
    (8669862297) is never contacted. """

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
        self.assertNotIn(8669862297, contacted)

    def test_demo_text_is_labelled(self):
        text = subscription.build_demo_text()
        self.assertIn("DEMO", text)
        self.assertIn("₹300", text)
        self.assertIn("₹600", text)
        self.assertIn("₹900", text)
        self.assertIn("8669862297", text)


if __name__ == "__main__":
    unittest.main()
