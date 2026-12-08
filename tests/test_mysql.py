"""MySQL-mode tests for the Sigma_Bro SQLite -> MySQL migration.

Run against a REAL MySQL/MariaDB (e.g. the Hostinger database):

    SIGMA_TEST_MYSQL=1 MYSQL_HOST=... MYSQL_PORT=3306 MYSQL_DATABASE=... \
    MYSQL_USER=... MYSQL_PASSWORD=... python -m unittest discover -s tests -p "test_mysql.py"

Skipped entirely unless SIGMA_TEST_MYSQL=1 and the MYSQL_* env vars
point at a server, so the normal SQLite suite is untouched. Uses a
scratch database state (drop_all_tables in setUp/tearDown) — never
point it at a live database.

NOTE: the full 245-test suite in tests/test_bot.py stays SQLite-only:
~20 of its tests are inherently SQLite-file tests (old-schema
migrations built by writing legacy SQLite files, direct reads of the
temp .db file). The behaviours they cover are re-tested here through
the public helpers against MySQL instead.
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone

# Dummy env BEFORE importing bot (it reads env at import time).
os.environ.setdefault("API_ID", "12345")
os.environ.setdefault("API_HASH", "testhash")
os.environ.setdefault("BOT_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("ADMIN_IDS", "111,222")
os.environ.setdefault("DASHBOARD_TOKEN", "test-dashboard-token")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

_TMP = tempfile.mkdtemp(prefix="sigma_bro_mysql_test_")
os.chdir(_TMP)

import bot  # noqa: E402

MYSQL_MODE = os.environ.get("SIGMA_TEST_MYSQL") == "1" and bot.mysql_enabled()


def _reset_db():
    bot.drop_all_tables()
    bot.init_db()
    bot.tracked_users.clear()
    bot.user_meta.clear()
    bot.user_join_dates.clear()
    bot.blocked_users.clear()
    bot.banned_users.clear()
    bot.saved_messages.clear()
    bot.auto_replies.clear()
    bot.custom_buttons.clear()


@unittest.skipUnless(MYSQL_MODE, "MySQL mode not enabled (SIGMA_TEST_MYSQL=1 + MYSQL_*)")
class TestTranslator(unittest.TestCase):
    """_translate_sql is pure — tested without touching the server."""

    def test_placeholders(self):
        self.assertEqual(
            bot._translate_sql("SELECT * FROM users WHERE user_id=? AND vip=?"),
            "SELECT * FROM users WHERE user_id=%s AND vip=%s",
        )

    def test_placeholder_inside_string_literal_untouched(self):
        self.assertEqual(
            bot._translate_sql("SELECT 'is this?' FROM settings WHERE `key`=?"),
            "SELECT 'is this?' FROM settings WHERE `key`=%s",
        )

    def test_escaped_quote_inside_literal(self):
        self.assertEqual(
            bot._translate_sql("SELECT 'it''s ?' FROM t WHERE x=?"),
            "SELECT 'it''s ?' FROM t WHERE x=%s",
        )

    def test_insert_or_replace_and_ignore(self):
        self.assertEqual(
            bot._translate_sql("INSERT OR REPLACE INTO users (a) VALUES (?)"),
            "REPLACE INTO users (a) VALUES (%s)",
        )
        self.assertEqual(
            bot._translate_sql("INSERT OR IGNORE INTO banned (user_id) VALUES (?)"),
            "INSERT IGNORE INTO banned (user_id) VALUES (%s)",
        )

    def test_no_placeholders_unchanged(self):
        sql = "SELECT COUNT(*) FROM users"
        self.assertEqual(bot._translate_sql(sql), sql)

    def test_exit_skips_commit_in_autocommit_mode(self):
        # Perf (2026-11-07): __exit__ must not send COMMIT/ROLLBACK
        # when the pool is in autocommit mode (measured ~1 RTT each).
        # The guard reads the pool's recorded mode flag — NOT the
        # connection's .autocommit property, which itself runs
        # SELECT @@session.autocommit (a round trip of its own).
        # Pure unit test on a stub connection — no server round trip.
        class _StubCnx:
            def __init__(self):
                self.commits = 0
                self.rollbacks = 0
                self.closed = 0

            def cursor(self):
                class _Cur:
                    def execute(self, *a, **k):
                        pass

                    def close(self):
                        pass

                return _Cur()

            def commit(self):
                self.commits += 1

            def rollback(self):
                self.rollbacks += 1

            def close(self):
                self.closed += 1

        old_flag = bot._MYSQL_POOL_AUTOCOMMIT
        try:
            bot._MYSQL_POOL_AUTOCOMMIT = True
            stub = _StubCnx()
            bot._MYSQL_SESSION_CONFIGURED.add(id(stub))  # skip the SET
            try:
                wrapped = bot._MySQLConnection(stub)
                wrapped.__exit__(None, None, None)
                self.assertEqual(
                    (stub.commits, stub.rollbacks, stub.closed), (0, 0, 1)
                )
                wrapped2 = bot._MySQLConnection(stub)
                wrapped2.__exit__(ValueError, ValueError(), None)
                self.assertEqual(
                    (stub.commits, stub.rollbacks, stub.closed), (0, 0, 2)
                )
            finally:
                bot._MYSQL_SESSION_CONFIGURED.discard(id(stub))

            bot._MYSQL_POOL_AUTOCOMMIT = False
            stub2 = _StubCnx()
            bot._MYSQL_SESSION_CONFIGURED.add(id(stub2))
            try:
                wrapped3 = bot._MySQLConnection(stub2)
                wrapped3.__exit__(None, None, None)
                self.assertEqual((stub2.commits, stub2.rollbacks), (1, 0))
                wrapped4 = bot._MySQLConnection(stub2)
                wrapped4.__exit__(ValueError, ValueError(), None)
                self.assertEqual((stub2.commits, stub2.rollbacks), (1, 1))
            finally:
                bot._MYSQL_SESSION_CONFIGURED.discard(id(stub2))
        finally:
            bot._MYSQL_POOL_AUTOCOMMIT = old_flag


@unittest.skipUnless(MYSQL_MODE, "MySQL mode not enabled (SIGMA_TEST_MYSQL=1 + MYSQL_*)")
class TestMySQLCore(unittest.TestCase):
    def setUp(self):
        self._old = bot.DB_PATH
        _reset_db()

    def tearDown(self):
        # No drop here: setUp drops before every test, which is the
        # isolation point. Dropping twice doubles the suite wall time
        # on a ~0.5s link for no benefit.
        bot.DB_PATH = self._old

    def test_tables_created(self):
        self.assertEqual(bot.list_tables(), set(bot.MYSQL_TABLES))

    def test_user_save_load_big_ids(self):
        # Telegram ids / hashes exceed 32-bit INT — must survive BIGINT.
        bot.save_user(8973249673, 6234598469746952256)
        bot.save_user(111, 123)
        bot.load_from_db()
        self.assertIn(8973249673, bot.tracked_users)
        self.assertEqual(bot.tracked_users[8973249673], 6234598469746952256)
        # Upsert: same user, new hash replaces the row, no duplicate.
        bot.save_user(8973249673, 999)
        with bot.get_connection() as conn:
            n = conn.execute(
                "SELECT COUNT(*) FROM users WHERE user_id=?", (8973249673,)
            ).fetchone()[0]
            h = conn.execute(
                "SELECT access_hash FROM users WHERE user_id=?", (8973249673,)
            ).fetchone()[0]
        self.assertEqual(n, 1)
        self.assertEqual(h, 999)

    def test_settings_backtick_key(self):
        # `key` is a reserved word in MySQL; the SQL quotes it.
        bot.set_setting("welcome_enabled", "0")
        self.assertEqual(bot.get_setting("welcome_enabled"), "0")
        self.assertEqual(bot.get_setting("never_set", "dflt"), "dflt")
        bot.load_from_db()
        self.assertFalse(bot.welcome_enabled)

    def test_button_create_tap_analytics_emoji(self):
        bid = bot.create_custom_button("Test 🌸", "hello 🌸 ghost 👻", "blue", 111)
        self.assertEqual(bot.custom_buttons[bid]["name"], "Test 🌸")
        # Duplicate name, different case -> ValueError (IntegrityError path).
        with self.assertRaises(ValueError):
            bot.create_custom_button("test 🌸", "dup", "blue", 111)
        self.assertTrue(bot.record_button_tap(bid, 999, "Tester 🫶"))
        self.assertTrue(bot.record_button_tap(bid, 1000, "Second"))
        bot.increment_button_clicks(bid)
        ana = bot.get_button_analytics()
        self.assertEqual(ana["total_all"], 2)
        row = next(r for r in ana["buttons"] if r["id"] == bid)
        self.assertEqual(row["total"], 2)
        self.assertEqual(row["unique_users"], 2)
        # utf8mb4 round-trip: emoji text survives exactly.
        with bot.get_connection() as conn:
            txt = conn.execute(
                "SELECT text FROM custom_buttons WHERE id=?", (bid,)
            ).fetchone()[0]
        self.assertEqual(txt, "hello 🌸 ghost 👻")

    def test_combined_record_button_click(self):
        # Perf (2026-11-07): one tap = one DB block (counter UPDATE +
        # event INSERT), not two. The combined helper must do exactly
        # what the two old helpers did, together.
        bid = bot.create_custom_button("Tap 🌸", "tap me", "blue", 111)
        self.assertTrue(bot.record_button_click(bid, 999, "Tester 🫶"))
        self.assertEqual(bot.custom_buttons[bid]["clicks"], 1)
        self.assertTrue(bot.record_button_click(bid, 1000, "Second"))
        self.assertEqual(bot.custom_buttons[bid]["clicks"], 2)
        ana = bot.get_button_analytics()
        self.assertEqual(ana["total_all"], 2)
        row = next(r for r in ana["buttons"] if r["id"] == bid)
        self.assertEqual(row["total"], 2)
        self.assertEqual(row["unique_users"], 2)

    def test_session_wait_timeout_long(self):
        # Perf (2026-11-07): Hostinger kills idle sessions after 20s,
        # so each pooled connection gets SET SESSION wait_timeout=28800
        # once. Every pool slot must carry the long timeout — and the
        # SET must run once per PHYSICAL connection, not once per
        # borrow (the pool hands out a fresh wrapper every time, so
        # tracking the wrapper's id would re-run it on every block).
        # The configured set can hold one id per PHYSICAL connection
        # in the pool (at most _MYSQL_POOL_SIZE, accumulated across
        # tests in this process — the pool grew 2 -> 5 in perf-round2,
        # which is why the old <= 2 bound went stale).
        seen = set()
        held = []
        try:
            for _ in range(2):
                conn = bot.get_connection()
                held.append(conn)
                val = conn.execute(
                    "SELECT @@session.wait_timeout"
                ).fetchone()[0]
                seen.add(int(val))
        finally:
            for conn in held:
                conn.close()
        self.assertEqual(seen, {28800})
        self.assertLessEqual(
            len(bot._MYSQL_SESSION_CONFIGURED), bot._MYSQL_POOL_SIZE
        )

    def test_cursor_creation_sends_no_ping(self):
        # Perf (2026-11-07): connection.cursor() calls is_connected(),
        # which sends COM_PING — 1 RTT per cursor, and this wrapper
        # makes a cursor per execute(), so every statement paid 2
        # RTTs (ping + query). Cursors are now built directly on the
        # underlying connection (see _new_mysql_cursor). MariaDB has
        # no Com_ping status variable, so count cmd_ping calls on the
        # client instead: one `with` block with one SELECT must ping
        # exactly once (the pool borrow). Only applies to the
        # pure-Python connector; the C extension takes the factory
        # path in _new_mysql_cursor and would ping per cursor.
        import mysql.connector.connection as _mc_conn

        probe = bot.get_connection()
        try:
            if not isinstance(
                getattr(probe._cnx, "_cnx", None), _mc_conn.MySQLConnection
            ):
                self.skipTest("pure-Python connector only")
        finally:
            probe.close()

        pings = []
        orig_ping = _mc_conn.MySQLConnection.cmd_ping

        def _counting(self, *args, **kwargs):
            pings.append(1)
            return orig_ping(self, *args, **kwargs)

        _mc_conn.MySQLConnection.cmd_ping = _counting
        try:
            with bot.get_connection() as conn:
                conn.execute("SELECT 1").fetchone()
        finally:
            _mc_conn.MySQLConnection.cmd_ping = orig_ping
        self.assertEqual(pings, [1])

    def test_no_explicit_commit_on_block_exit(self):
        # Perf (2026-11-07): the pool runs in autocommit mode, so a
        # `with` block must NOT send COMMIT on exit — that was a whole
        # wasted round trip per block. Com_commit is per-session, so
        # the measurement must be taken on the SAME physical session
        # before and after the block. (The old code assumed the pool
        # was FIFO with size 2 and "borrowing twice cycles back" —
        # the pool is now size 5, so the re-borrowed connection was
        # a different session carrying other tests' commits.)
        def _com_commit(conn):
            return int(
                conn.execute(
                    "SHOW SESSION STATUS LIKE 'Com_commit'"
                ).fetchone()[1]
            )

        conn = bot.get_connection()
        before = _com_commit(conn)
        session_id = conn._cnx.connection_id
        conn.__enter__()
        conn.execute(
            "INSERT OR REPLACE INTO settings (`key`, value) "
            "VALUES ('perf_probe','1')"
        )
        conn.__exit__(None, None, None)  # returns conn to the pool
        # The other pooled connection must already see the row:
        # autocommit persisted it without any explicit COMMIT.
        other = bot.get_connection()
        try:
            row = other.execute(
                "SELECT value FROM settings WHERE `key`='perf_probe'"
            ).fetchone()
            self.assertEqual(row[0], "1")
        finally:
            other.close()
        # Borrow until the SAME physical session comes back (at most
        # pool-size borrows — the session was just returned to the
        # pool): its Com_commit must be unchanged — the write block
        # sent no COMMIT.
        held = []
        again = None
        try:
            for _ in range(bot._MYSQL_POOL_SIZE):
                candidate = bot.get_connection()
                if candidate._cnx.connection_id == session_id:
                    again = candidate
                    break
                held.append(candidate)
            self.assertIsNotNone(again, "original session not in pool")
            self.assertEqual(_com_commit(again), before)
        finally:
            for c in held:
                c.close()
            if again is not None:
                again.close()

    def test_ticket_flow(self):
        ticket, created = bot.create_ticket(555)
        self.assertTrue(created)
        same, created2 = bot.create_ticket(555)
        self.assertFalse(created2)
        self.assertEqual(same["id"], ticket["id"])
        bot.add_ticket_message(ticket["id"], "user", "help 🙏")
        bot.add_ticket_message(ticket["id"], "admin", "on it")
        self.assertEqual(len(bot.get_ticket_messages(ticket["id"])), 2)
        closed = bot.close_ticket(ticket["id"])
        self.assertEqual(closed["status"], "closed")
        reopened = bot.reopen_ticket(ticket["id"])
        self.assertEqual(reopened["status"], "open")
        self.assertEqual(len(bot.list_tickets("open")), 1)

    def test_uid_submission_one_hour_window(self):
        # The datetime('now') SQL was replaced by Python UTC params;
        # verify the 1-hour dedupe window behaves on MySQL.
        now = datetime.now(timezone.utc)
        with bot.get_connection() as conn:
            conn.execute(
                "INSERT INTO uid_submissions (telegram_id, uid, status, created_at) "
                "VALUES (?, ?, 'pending', ?)",
                (777, "1111111", bot._utc_iso(now)),
            )
            conn.execute(
                "INSERT INTO uid_submissions (telegram_id, uid, status, created_at) "
                "VALUES (?, ?, 'pending', ?)",
                (778, "2222222", bot._utc_iso(now - timedelta(hours=2))),
            )
        one_hour_ago = bot._utc_iso(now - timedelta(hours=1))
        with bot.get_connection() as conn:
            fresh = conn.execute(
                "SELECT id FROM uid_submissions WHERE telegram_id=? AND uid=? "
                "AND status='pending' AND created_at > ?",
                (777, "1111111", one_hour_ago),
            ).fetchone()
            stale = conn.execute(
                "SELECT id FROM uid_submissions WHERE telegram_id=? AND uid=? "
                "AND status='pending' AND created_at > ?",
                (778, "2222222", one_hour_ago),
            ).fetchone()
        self.assertIsNotNone(fresh)
        self.assertIsNone(stale)

    def test_column_migrations_from_old_schema(self):
        # Old MySQL DB without the tier column: init_db must add it.
        bot.drop_all_tables()
        with bot.get_connection() as conn:
            conn.execute(
                "CREATE TABLE users (user_id BIGINT NOT NULL PRIMARY KEY, "
                "access_hash BIGINT NOT NULL, blocked BIGINT DEFAULT 0, "
                "joined_date TEXT, referred_by BIGINT DEFAULT 0, "
                "referrals BIGINT DEFAULT 0, last_seen TEXT, "
                "vip BIGINT DEFAULT 0)"
            )
        bot.init_db()
        with bot.get_connection() as conn:
            self.assertIn("tier", bot.table_columns(conn, "users"))

    def _synthetic_backup(self, n_users=150):
        tracked = {str(1000 + i): 5000 + i for i in range(n_users)}
        meta = {
            str(1000 + i): {
                "referred_by": 0,
                "referrals": i % 6,
                "last_seen": "2026-11-07",
                "vip": 1 if i % 50 == 0 else 0,
            }
            for i in range(n_users)
        }
        return {
            "tracked": tracked,
            "blocked": [1001, 1002],
            "banned": [1003],
            "join_dates": {str(1000 + i): "2026-11-07" for i in range(n_users)},
            "user_meta": meta,
            "messages": {"1": {"type": "text", "text": "hi", "msg_id": 7, "from_chat": 111}},
            "auto_replies": {"hello": "hi there"},
            "db_admins": [999],
            "custom_buttons": [
                {
                    "name": "Btn 🌸",
                    "text": "first 🌸",
                    "style": "green",
                    "created_by": 111,
                    "created_at": "2026-11-07 10:00",
                    "icon": None,
                    "entities": [],
                    "messages": [
                        {"text": "first 🌸", "entities": [], "media": None},
                        {"text": "second", "entities": [], "media": None},
                    ],
                    "clicks": 5,
                }
            ],
            "uid_submissions": [
                {"telegram_id": 1001, "uid": "2439790", "status": "verified",
                 "created_at": "2026-11-07T10:00:00Z"}
            ],
            "support_tickets": [
                {"id": 1, "user_id": 1001, "status": "open",
                 "created_at": "2026-11-07 10:00", "closed_at": "",
                 "last_message_at": "2026-11-07 10:01",
                 "messages": [
                     {"sender": "user", "text": "help", "created_at": "2026-11-07 10:00"},
                     {"sender": "admin", "text": "ok", "created_at": "2026-11-07 10:01"},
                 ]},
            ],
            "button_click_events": [
                {"button_id": 1, "user_id": 1001, "user_name": "U 🌸",
                 "clicked_at": "2026-11-07T10:00:00Z"}
            ],
            "click_stats": {},
            "welcome": True,
            "animations_enabled": True,
            "maintenance_mode": False,
            "anim_style": "royal_gold",
            "user_menu_text": "hi",
            "support_username": "@x",
            "force_channel": [],
            "banner_config": {"msg_id": 0, "chat_id": 0},
        }

    def test_backup_restore_round_trip(self):
        data = self._synthetic_backup(150)
        bot.restore_from_dict(data)
        with bot.get_connection() as conn:
            def cnt(t):
                return conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            self.assertEqual(cnt("users"), 150)
            self.assertEqual(cnt("users") and conn.execute(
                "SELECT COUNT(*) FROM users WHERE blocked=1").fetchone()[0], 2)
            self.assertEqual(cnt("banned"), 1)
            self.assertEqual(cnt("custom_buttons"), 1)
            self.assertEqual(cnt("custom_button_messages"), 2)
            self.assertEqual(cnt("support_tickets"), 1)
            self.assertEqual(cnt("support_ticket_messages"), 2)
            self.assertEqual(cnt("button_click_events"), 1)
            self.assertEqual(cnt("uid_submissions"), 1)
            self.assertEqual(cnt("admins"), 1)
        bot.tracked_users.clear()
        bot.custom_buttons.clear()
        bot.load_from_db()
        self.assertEqual(len(bot.tracked_users), 150)
        self.assertEqual(len(bot.custom_buttons), 1)
        self.assertEqual(bot.get_button_analytics()["total_all"], 1)
        # Round-trip again through the backup builder: nothing lost.
        rebuilt = bot.build_backup_data()
        self.assertEqual(len(rebuilt["tracked"]), 150)
        self.assertEqual(len(rebuilt["support_tickets"]), 1)
        self.assertEqual(len(rebuilt["button_click_events"]), 1)

    def test_bulk_restore_1000_users_timing(self):
        data = self._synthetic_backup(1000)
        t0 = time.perf_counter()
        bot.restore_from_dict(data)
        dt = time.perf_counter() - t0
        print(f"\n[restore 1000 synthetic users: {dt:.1f}s]")
        with bot.get_connection() as conn:
            n = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        self.assertEqual(n, 1000)
        # Batched multi-row restore must stay far under the ~1s/row
        # cost of row-by-row over this link.
        self.assertLess(dt, 120)


@unittest.skipUnless(MYSQL_MODE, "MySQL mode not enabled (SIGMA_TEST_MYSQL=1 + MYSQL_*)")
class TestPoolConcurrency(unittest.TestCase):
    """Connection-burn regression (2026-11-08): under thread bursts
    the old get_connection() dropped the whole pool on PoolError, so
    every exhaustion abandoned 5 checked-out connections (they
    returned to the orphaned pool and were never reused) and the
    fresh pool opened 5 new logins — hundreds/hour, tripping the
    server's max_connections_per_hour (1226) and killing the live
    bot's writes. Borrows are now gated by a semaphore sized to the
    pool: a 6th concurrent borrower WAITS for a free slot, and the
    pool is never reset on exhaustion."""

    def setUp(self):
        # Fresh pool so the physical-login count starts at zero.
        bot._reset_mysql_pool()

    def tearDown(self):
        bot._reset_mysql_pool()

    def _counted_connects(self):
        """Count physical logins: patch MySQLConnection.connect and
        return (count_list, orig, patched). Restore in a finally."""
        import mysql.connector.connection as _mc_conn

        count = [0]
        orig = _mc_conn.MySQLConnection.connect

        def counted(self, *a, **k):
            count[0] += 1
            return orig(self, *a, **k)

        return count, orig, counted

    def test_burst_does_not_burn_connections(self):
        import mysql.connector.connection as _mc_conn

        count, orig, counted = self._counted_connects()
        errors = []
        done = [0]
        lock = threading.Lock()
        pool_before = None
        try:
            _mc_conn.MySQLConnection.connect = counted
            # Warm up: one borrow creates the pool object to compare.
            with bot.get_connection() as conn:
                conn.execute("SELECT 1").fetchone()
            pool_before = bot._MYSQL_POOL

            def worker():
                for _ in range(8):
                    try:
                        with bot.get_connection() as conn:
                            conn.execute("SELECT 1").fetchone()
                            time.sleep(0.05)
                        with lock:
                            done[0] += 1
                    except Exception as exc:  # noqa: BLE001 - counted
                        with lock:
                            errors.append(str(exc)[:100])

            threads = [threading.Thread(target=worker) for _ in range(20)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            _mc_conn.MySQLConnection.connect = orig

        self.assertEqual(errors, [])
        self.assertEqual(done[0], 160)
        # ~5 physical logins for 160 borrows (one spare allowed for
        # a stray reconnect); the old code burned 300+ here.
        self.assertLessEqual(count[0], bot._MYSQL_POOL_SIZE + 1)
        # Same pool object throughout: no reset happened.
        self.assertIs(bot._MYSQL_POOL, pool_before)

    def test_rate_limit_error_never_resets_or_retries(self):
        # 1226 (max_connections_per_hour): the server is refusing
        # NEW logins. A retry or a pool rebuild would only burn more
        # attempts — get_connection must surface it immediately,
        # with no retry and no pool reset.
        import db as _db
        import mysql.connector as _mc

        calls = [0]

        class _FailingPool:
            def get_connection(self):
                calls[0] += 1
                raise _mc.errors.DatabaseError(
                    "User has exceeded the 'max_connections_per_hour' "
                    "resource",
                    errno=1226,
                )

        with _db.get_connection() as conn:
            conn.execute("SELECT 1").fetchone()
        pool_before = _db._MYSQL_POOL
        orig = _db._get_mysql_pool
        try:
            _db._get_mysql_pool = lambda: _FailingPool()
            with self.assertRaises(_mc.errors.DatabaseError):
                _db.get_connection()
        finally:
            _db._get_mysql_pool = orig
        self.assertEqual(calls[0], 1)  # no retry
        self.assertIs(_db._MYSQL_POOL, pool_before)  # no reset

    def test_exhaustion_waits_instead_of_failing(self):
        # Hold every pool slot, then a 6th borrow must WAIT and
        # succeed — not raise PoolError, and not trigger a reset.
        holding = []
        holding_lock = threading.Lock()

        def holder():
            with bot.get_connection() as conn:
                with holding_lock:
                    holding.append(True)
                time.sleep(0.6)
                conn.execute("SELECT 1").fetchone()

        threads = [threading.Thread(target=holder) for _ in range(5)]
        pool_before = None
        try:
            # Warm up so the pool object exists to compare.
            with bot.get_connection() as conn:
                conn.execute("SELECT 1").fetchone()
            pool_before = bot._MYSQL_POOL
            for t in threads:
                t.start()
            deadline = time.monotonic() + 10
            while len(holding) < 5 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(len(holding), 5)
            t0 = time.monotonic()
            with bot.get_connection() as conn:
                conn.execute("SELECT 1").fetchone()
            waited = time.monotonic() - t0
        finally:
            for t in threads:
                t.join()

        # It waited for a holder to release (not instant), but well
        # inside the borrow timeout — and the pool was never reset.
        self.assertGreater(waited, 0.2)
        self.assertLess(waited, 10)
        self.assertIs(bot._MYSQL_POOL, pool_before)


if __name__ == "__main__":
    unittest.main()
