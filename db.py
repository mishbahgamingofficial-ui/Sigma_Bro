"""Database backend (SQLite/MySQL), DDL, init, users/settings CRUD,
tiers, backup/restore (split from bot.py)."""

from contextlib import contextmanager, nullcontext
from copy import deepcopy
from types import SimpleNamespace

import config
import state
from datetime import datetime
from datetime import timedelta
from datetime import timezone
import asyncio
import base64
import json
import os
import re
import sqlite3
import threading
import time
from emojis import VALID_COLOUR_NAMES



# ------------------ DATABASE BACKEND (SQLite / MySQL) ------------------
# All data lives behind get_connection(). SQLite (bot_data.db) is the
# default and behaves exactly as before. When MYSQL_* env vars are set
# (Hostinger MySQL: MYSQL_HOST, MYSQL_PORT=3306, MYSQL_DATABASE,
# MYSQL_USER, MYSQL_PASSWORD) the same code talks to MySQL instead.
# The switch is read lazily on every get_connection() call so tests
# can flip it, and the SQLite path is never touched by the MySQL code.
#
# MySQL notes (why this shape):
# - One small wrapper translates the SQLite-flavoured SQL the code
#   already writes (? placeholders, INSERT OR REPLACE / OR IGNORE)
#   into MySQL at a single choke point, instead of touching 40+
#   call sites. The SQLite path never sees the translation.
# - mysql-connector-python connection POOL (5 warm connections):
#   every call site borrows one per operation, so without a pool
#   each tiny query would pay a fresh TCP + auth round trip to
#   Hostinger (Render -> Hostinger is a network hop; measured
#   ~0.3-0.65s RTT from this VM, ~1.8s per fresh connection). The
#   pool keeps connections warm; pool_reset_session is OFF because
#   the reset costs an extra ~1.5s per borrow on this link and the
#   code never leaves session state behind. Pool size 5 (was 2):
#   DB work now runs in worker threads via run_db()/schedule_db()
#   below, so several operations can be in flight at once and a
#   2-connection pool would raise PoolError under concurrent taps.
#   CONCURRENCY RULE (2026-11-08, connection-burn fix): the pool
#   itself raises PoolError IMMEDIATELY when all 5 connections are
#   checked out — it never waits. get_connection() used to catch
#   ANY such error, drop the whole pool object and build a fresh
#   one; the 5 checked-out connections then returned to the
#   orphaned pool and were never reused, while the fresh pool
#   opened 5 new logins. Under thread bursts that burned hundreds
#   of logins/hour and tripped the server's max_connections_per_hour
#   (1226). So borrows are now gated by a BoundedSemaphore sized to
#   the pool (see _MYSQL_BORROW_SEMAPHORE): a 6th concurrent
#   borrower WAITS for a free slot instead of failing, and the pool
#   is NEVER reset on exhaustion — only on a genuine connect
#   failure, and never on a server rate-limit error (1226/1203),
#   where a reset would only burn more logins. No code path borrows
#   nested in the same thread (audited 2026-11-08), so a plain
#   semaphore cannot deadlock here.
# - autocommit=True (perf, 2026-11-07): each statement costs a full
#   round trip, and an explicit COMMIT would cost another one, so
#   the pool commits nothing itself — see _mysql_config.
# - Hostinger's MariaDB kills idle sessions after wait_timeout=20s,
#   so each pooled connection gets SET SESSION wait_timeout=28800
#   once (see _configure_mysql_session); without it the first tap
#   after any >20s gap paid a gone-away reconnect (~2-3s). A stale
#   connection is still detected and retried once as a backstop.
# - Cursors are built directly on the underlying connection (see
#   _new_mysql_cursor): connection.cursor() pings once per cursor,
#   and this wrapper makes a cursor per execute(), so every
#   statement used to pay 2 round trips (ping + query).
# - All id/hash columns are BIGINT in MySQL: Telegram ids and
#   access_hashes exceed 32-bit INT. TEXT stays TEXT (utf8mb4, so
#   emoji / premium-emoji text stores correctly). The only columns
#   that cannot stay TEXT are the keyed ones (MySQL forbids UNIQUE /
#   PRIMARY KEY on TEXT without a length): settings.key,
#   auto_replies.keyword -> VARCHAR(191), custom_buttons.name ->
#   VARCHAR(64) (names are capped at 30 chars in code). With the
#   utf8mb4_unicode_ci collation those UNIQUEs stay case-insensitive,
#   as the button-name rule requires.
# - `key` is a reserved word in MySQL, so the settings SQL quotes it
#   with backticks — SQLite accepts backticks as identifier quotes
#   too, so that SQL is identical in both modes.
MYSQL_TABLES = (
    "users", "messages", "settings", "auto_replies", "admins", "banned",
    "uid_submissions", "custom_buttons", "custom_button_messages",
    "support_tickets", "support_ticket_messages", "button_click_events",
    "subscription", "subscription_utrs",
)


# MySQL DDL, mirroring the SQLite CREATE TABLEs in init_db()
# (INTEGER -> BIGINT, AUTOINCREMENT -> AUTO_INCREMENT, keyed TEXT ->
# VARCHAR, everything utf8mb4 / utf8mb4_unicode_ci).
_MYSQL_DDL = {
    "users": (
        "CREATE TABLE IF NOT EXISTS users ("
        "user_id BIGINT NOT NULL PRIMARY KEY, access_hash BIGINT NOT NULL, "
        "blocked BIGINT DEFAULT 0, joined_date TEXT, "
        "referred_by BIGINT DEFAULT 0, referrals BIGINT DEFAULT 0, "
        "last_seen TEXT, vip BIGINT DEFAULT 0, "
        "tier TEXT DEFAULT 'none', username VARCHAR(32) DEFAULT '', dm_forward_msg_id BIGINT DEFAULT 0) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    "messages": (
        "CREATE TABLE IF NOT EXISTS messages ("
        "step BIGINT NOT NULL PRIMARY KEY, msg_type TEXT, text TEXT, "
        "msg_id BIGINT, from_chat BIGINT) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    "settings": (
        "CREATE TABLE IF NOT EXISTS settings ("
        "`key` VARCHAR(191) NOT NULL PRIMARY KEY, value TEXT) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    "auto_replies": (
        "CREATE TABLE IF NOT EXISTS auto_replies ("
        "keyword VARCHAR(191) NOT NULL PRIMARY KEY, response TEXT) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    "admins": (
        "CREATE TABLE IF NOT EXISTS admins ("
        "user_id BIGINT NOT NULL PRIMARY KEY) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    "banned": (
        "CREATE TABLE IF NOT EXISTS banned ("
        "user_id BIGINT NOT NULL PRIMARY KEY) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    "uid_submissions": (
        "CREATE TABLE IF NOT EXISTS uid_submissions ("
        "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, "
        "telegram_id BIGINT NOT NULL, uid TEXT NOT NULL, "
        "status TEXT DEFAULT 'pending', created_at TEXT NOT NULL) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    "custom_buttons": (
        "CREATE TABLE IF NOT EXISTS custom_buttons ("
        "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, "
        "name VARCHAR(64) NOT NULL UNIQUE, text TEXT NOT NULL, "
        "style TEXT NOT NULL DEFAULT 'blue', "
        "created_by BIGINT NOT NULL DEFAULT 0, created_at TEXT NOT NULL, "
        "icon BIGINT, entities_json TEXT NOT NULL DEFAULT '[]', "
        "name_entities_json TEXT NOT NULL DEFAULT '[]', "
        "clicks BIGINT NOT NULL DEFAULT 0, live_from TEXT, live_until TEXT) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    "custom_button_messages": (
        "CREATE TABLE IF NOT EXISTS custom_button_messages ("
        "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, "
        "button_id BIGINT NOT NULL, position BIGINT NOT NULL, "
        "text TEXT NOT NULL, entities_json TEXT NOT NULL DEFAULT '[]', "
        "media_json TEXT NOT NULL DEFAULT '', "
        "UNIQUE KEY uq_button_position (button_id, position)) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    "support_tickets": (
        "CREATE TABLE IF NOT EXISTS support_tickets ("
        "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, "
        "user_id BIGINT NOT NULL, status TEXT NOT NULL DEFAULT 'open', "
        "created_at TEXT NOT NULL, closed_at TEXT, last_message_at TEXT) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    "support_ticket_messages": (
        "CREATE TABLE IF NOT EXISTS support_ticket_messages ("
        "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, "
        "ticket_id BIGINT NOT NULL, sender TEXT NOT NULL, "
        "text TEXT NOT NULL, created_at TEXT NOT NULL) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    "button_click_events": (
        "CREATE TABLE IF NOT EXISTS button_click_events ("
        "id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, "
        "button_id BIGINT NOT NULL, user_id BIGINT NOT NULL, "
        "user_name TEXT NOT NULL DEFAULT '', clicked_at TEXT NOT NULL) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    # Monthly subscription (2026-11-29): one row (id=1). See subscription.py.
    # payer_ids is a comma-separated list (multi-payer since 29 Nov
    # 15:24 IST); last_paid_by is the payer who paid last; the
    # pending_* columns are the UTR review (29 Nov 2026). VARCHAR
    # (not TEXT) for the string columns: MySQL forbids DEFAULT on
    # TEXT, so a TEXT column def would fail on production MySQL.
    "subscription": (
        "CREATE TABLE IF NOT EXISTS subscription ("
        "id BIGINT NOT NULL PRIMARY KEY, "
        "payer_id BIGINT NOT NULL, payer_ids VARCHAR(255) NOT NULL DEFAULT '', "
        "due_date TEXT NOT NULL, "
        "cycle_start TEXT NOT NULL, last_paid_date TEXT NOT NULL DEFAULT '', "
        "last_paid_by BIGINT NOT NULL DEFAULT 0, "
        "months_paid BIGINT NOT NULL DEFAULT 0, "
        "status TEXT NOT NULL DEFAULT 'active', "
        "last_reminder_date TEXT NOT NULL DEFAULT '', "
        "last_reminder_kind TEXT NOT NULL DEFAULT '', "
        "pending_utr VARCHAR(12) NOT NULL DEFAULT '', "
        "pending_amount BIGINT NOT NULL DEFAULT 0, "
        "pending_months BIGINT NOT NULL DEFAULT 0, "
        "pending_at VARCHAR(32) NOT NULL DEFAULT '', "
        "pending_payer_id BIGINT NOT NULL DEFAULT 0) "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
    # Seen payment UTRs (2026-11-29): one row per confirmed payment,
    # UTR is the PK so a replayed receipt can never pay twice.
    # See subscription.confirm_payment_sync().
    "subscription_utrs": (
        "CREATE TABLE IF NOT EXISTS subscription_utrs ("
        "utr VARCHAR(12) NOT NULL PRIMARY KEY, "
        "amount BIGINT NOT NULL, months BIGINT NOT NULL, "
        "sender VARCHAR(120) NOT NULL DEFAULT '', "
        "used_at TEXT NOT NULL DEFAULT '') "
        "DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    ),
}


_MYSQL_POOL = None

# Autocommit mode of the live pool (recorded at creation; see
# _MySQLConnection.__exit__ — the connector's .autocommit property
# costs a round trip to read, so it is never read per block).
_MYSQL_POOL_AUTOCOMMIT = None



def mysql_enabled() -> bool:
    """True when the MYSQL_* env vars point at a server. The password
    may be empty; host / database / user must be set."""
    return bool(
        os.environ.get("MYSQL_HOST")
        and os.environ.get("MYSQL_DATABASE")
        and os.environ.get("MYSQL_USER")
    )



def _mysql_config() -> dict:
    return {
        "host": os.environ.get("MYSQL_HOST", ""),
        "port": int(os.environ.get("MYSQL_PORT", "3306") or 3306),
        "database": os.environ.get("MYSQL_DATABASE", ""),
        "user": os.environ.get("MYSQL_USER", ""),
        "password": os.environ.get("MYSQL_PASSWORD", ""),
        "charset": "utf8mb4",
        "collation": "utf8mb4_unicode_ci",
        # autocommit=True (perf, 2026-11-07): every statement to
        # Hostinger costs a full network round trip (~0.3-0.65s from
        # Render/this VM), and an explicit COMMIT is another round
        # trip. With autocommit each statement is durable on its own
        # round trip, so the `with`-block commit disappears entirely
        # (see _MySQLConnection.__exit__: it skips commit/rollback
        # when the connection is in autocommit mode). Cost: a block
        # with several writes is no longer all-or-nothing — each
        # statement commits on its own. Only two blocks write more
        # than one statement (delete_custom_button's two DELETEs;
        # restore_from_dict's wipe+load, which is re-runnable and
        # verified afterwards), and every single statement stays
        # atomic either way.
        "autocommit": True,
        # 30s: the VM -> Hostinger link stalls occasionally (a 10s
        # timeout tripped during pool creation in testing).
        "connection_timeout": 30,
    }



# Pool size. One number: the connector pool, the borrow semaphore
# and the wait_timeout test bound all read it, so they cannot drift.
_MYSQL_POOL_SIZE = 5

# Guards _get_mysql_pool() creation: two threads racing a cold
# start must not build two pools (one would leak its connections).
_MYSQL_POOL_LOCK = threading.Lock()

# Borrow gate (see the header note): one semaphore slot per pool
# connection. A borrower holds a slot from get_connection() until
# the _MySQLConnection wrapper is closed, so at most pool_size
# threads can hold pool connections at once and a 6th borrower
# WAITS instead of tripping a PoolError. Module-level (not per
# pool object): it counts outstanding borrows, so it stays correct
# across the rare genuine pool reset.
_MYSQL_BORROW_SEMAPHORE = threading.BoundedSemaphore(_MYSQL_POOL_SIZE)

# Max time a borrower waits for a free slot / a free pool
# connection before failing cleanly with PoolError. Normal holds
# are <1s (a query or two); a bulk restore holds one slot for
# ~60s, the other four slots keep cycling, so 30s is generous.
_MYSQL_BORROW_SLOT_TIMEOUT = 30.0
_MYSQL_BORROW_WAIT_SECS = 10.0


def _get_mysql_pool():
    global _MYSQL_POOL, _MYSQL_POOL_AUTOCOMMIT
    if _MYSQL_POOL is None:
        with _MYSQL_POOL_LOCK:
            if _MYSQL_POOL is None:
                import mysql.connector.pooling as _pooling

                _MYSQL_POOL = _pooling.MySQLConnectionPool(
                    pool_name="sigma_bro",
                    pool_size=_MYSQL_POOL_SIZE,
                    pool_reset_session=False,
                    **_mysql_config(),
                )
                _MYSQL_POOL_AUTOCOMMIT = bool(
                    _mysql_config().get("autocommit", False)
                )
    return _MYSQL_POOL



def _reset_mysql_pool() -> None:
    """Drop the cached pool (genuine connect failure, or tests
    forcing a fresh pool, e.g. after the MYSQL_* env vars change).
    Idle connections held by the old pool are disconnected first so
    they do not linger as orphaned server sessions; checked-out
    connections return to the orphaned pool when closed and are
    reaped with it. NEVER call this on pool exhaustion (PoolError):
    exhaustion means "wait", not "rebuild" — resetting there is
    what burned hundreds of logins/hour (see the header note)."""
    global _MYSQL_POOL, _MYSQL_POOL_AUTOCOMMIT
    old = _MYSQL_POOL
    if old is not None:
        try:
            old._remove_connections()
        except Exception:
            pass
    _MYSQL_POOL = None
    _MYSQL_POOL_AUTOCOMMIT = None
    # ids of underlying connections may be reused after the old pool
    # is garbage-collected; forget which ones got the long timeout.
    _MYSQL_SESSION_CONFIGURED.clear()



def _is_rate_limit_error(exc: BaseException) -> bool:
    """True for server-side connection-limit errors: 1226
    (max_connections_per_hour) and 1203 (max_user_connections).
    Retrying or resetting on these only burns MORE logins — the
    only remedy is to stop opening connections and wait."""
    return getattr(exc, "errno", None) in (1226, 1203)



def _borrow_from_pool():
    """Borrow one raw pooled connection from the CURRENT pool.
    On PoolError (exhausted) waits briefly and retries on the SAME
    pool — never resets it, never builds a new one. Other errors
    (e.g. a dead connection failing its reconnect) propagate to the
    caller, which decides whether a pool rebuild is warranted.
    No semaphore is taken here: callers that hold a borrow slot
    (_acquire_mysql_connection, _MySQLConnection._reacquire) call
    this directly."""
    import mysql.connector as _mc

    pool = _get_mysql_pool()
    deadline = time.monotonic() + _MYSQL_BORROW_WAIT_SECS
    while True:
        try:
            return pool.get_connection()
        except _mc.errors.PoolError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)



def _acquire_mysql_connection():
    """Borrow one raw pooled connection, gated by the borrow
    semaphore. The caller owns the semaphore slot until the
    connection is closed (see _MySQLConnection.close); the slot is
    released on ANY failure here, so a failed borrow never leaks
    a slot. Raises PoolError if no slot frees within
    _MYSQL_BORROW_SLOT_TIMEOUT."""
    import mysql.connector as _mc

    if not _MYSQL_BORROW_SEMAPHORE.acquire(
        timeout=_MYSQL_BORROW_SLOT_TIMEOUT
    ):
        raise _mc.errors.PoolError(
            "Timed out waiting for a free DB connection"
        )
    try:
        return _borrow_from_pool()
    except Exception:
        _MYSQL_BORROW_SEMAPHORE.release()
        raise




def _translate_sql(sql: str) -> str:
    """SQLite-flavoured SQL -> MySQL. Only applied in MySQL mode.
    - `?` placeholders -> `%s`, but only outside single-quoted
      string literals (a `?` inside '...' is data, not a param).
    - INSERT OR REPLACE -> REPLACE INTO (same upsert semantics here:
      no foreign keys, PK/UNIQUE conflict replaces the row).
    - INSERT OR IGNORE -> INSERT IGNORE INTO."""
    sql = re.sub(r"(?i)\bINSERT\s+OR\s+REPLACE\b", "REPLACE", sql)
    sql = re.sub(r"(?i)\bINSERT\s+OR\s+IGNORE\b", "INSERT IGNORE", sql)
    out = []
    in_str = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if in_str:
            out.append(ch)
            if ch == "'":
                if i + 1 < len(sql) and sql[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                in_str = False
        elif ch == "'":
            in_str = True
            out.append(ch)
        elif ch == "?":
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)



def _new_mysql_cursor(cnx):
    """Create a cursor on a (possibly pooled) connection WITHOUT the
    extra round trip that connection.cursor() costs.

    mysql-connector's connection.cursor() calls is_connected() first,
    which sends COM_PING — one full RTT per cursor. This wrapper
    makes a cursor per execute(), so every statement paid 2 RTTs
    (ping + query). Constructing MySQLCursor directly on the
    underlying connection is exactly what the factory returns for
    the default (non-buffered, non-raw) options, and the cursor's
    own execute() does no liveness check — a dead connection fails
    at execute() and is already covered by the gone-away retry.
    Only used for the pure-Python connection class; anything else
    (e.g. the C extension) falls back to the factory.
    """
    from mysql.connector.connection import MySQLConnection as _PureCnx
    from mysql.connector.cursor import MySQLCursor as _PureCur

    underlying = getattr(cnx, "_cnx", None) or cnx
    if isinstance(underlying, _PureCnx):
        return _PureCur(underlying)
    return cnx.cursor()



class _MySQLCursor:
    """mysql-connector cursor with the sqlite3-cursor API the code
    uses: execute / executemany / fetchone / fetchall / lastrowid.
    Translates SQL, maps duplicate-key errors to
    sqlite3.IntegrityError (the one error type call sites catch),
    and retries once when the server dropped an idle pooled
    connection (2006/2013/2055)."""

    _GONE_AWAY = (2006, 2013, 2055)

    def __init__(self, conn):
        self._conn = conn  # _MySQLConnection
        self._cur = _new_mysql_cursor(conn._cnx)

    def _reconnect(self):
        try:
            self._cur.close()
        except Exception:
            pass
        self._conn._reacquire()
        self._cur = _new_mysql_cursor(self._conn._cnx)

    def execute(self, sql, params=None):
        import mysql.connector as _mc

        sql = _translate_sql(sql)
        try:
            self._cur.execute(sql, params)
        except _mc.errors.IntegrityError as exc:
            raise sqlite3.IntegrityError(str(exc)) from exc
        except _mc.errors.OperationalError as exc:
            if exc.errno in self._GONE_AWAY and not self._conn._in_transaction:
                self._reconnect()
                try:
                    self._cur.execute(sql, params)
                except _mc.errors.IntegrityError as exc2:
                    raise sqlite3.IntegrityError(str(exc2)) from exc2
            else:
                raise
        return self

    def executemany(self, sql, seq_of_params):
        import mysql.connector as _mc

        sql = _translate_sql(sql)
        try:
            self._cur.executemany(sql, seq_of_params)
        except _mc.errors.IntegrityError as exc:
            raise sqlite3.IntegrityError(str(exc)) from exc
        except _mc.errors.OperationalError as exc:
            if exc.errno in self._GONE_AWAY and not self._conn._in_transaction:
                self._reconnect()
                try:
                    self._cur.executemany(sql, seq_of_params)
                except _mc.errors.IntegrityError as exc2:
                    raise sqlite3.IntegrityError(str(exc2)) from exc2
            else:
                raise
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    @property
    def rowcount(self):
        return self._cur.rowcount

    @property
    def lastrowid(self):
        return self._cur.lastrowid

    def close(self):
        self._cur.close()



# Physical pooled connections already given a long session
# wait_timeout (see _MySQLConnection._configure_session), by
# id() of the underlying mysql-connector connection object.
_MYSQL_SESSION_CONFIGURED: set = set()



def _configure_mysql_session(cnx) -> None:
    """Give one physical pooled connection a long idle timeout, once.
    Hostinger's MariaDB kills idle sessions after wait_timeout=20s,
    so without this every first tap after a >20s gap paid a
    gone-away reconnect (~2-3s). 8h covers an overnight gap; the
    server-side default is 20s, the session value is per-connection
    and needs no privilege. Best-effort: if the SET ever fails, the
    existing gone-away retry still covers the tap.
    NOTE: the pool hands out a FRESH PooledMySQLConnection wrapper on
    every borrow, so id() must be taken on the physical connection
    underneath it (cnx._cnx) — id() of the wrapper changes on every
    borrow and would run the SET every single time."""
    try:
        underlying = getattr(cnx, "_cnx", None) or cnx
        if id(underlying) in _MYSQL_SESSION_CONFIGURED:
            return
        cur = _new_mysql_cursor(cnx)
        try:
            cur.execute("SET SESSION wait_timeout = 28800")
        finally:
            cur.close()
        _MYSQL_SESSION_CONFIGURED.add(id(underlying))
    except Exception:
        pass



class _MySQLConnection:
    """Pooled MySQL connection with the sqlite3-connection API the
    code uses: execute / cursor / executescript / commit / rollback /
    close, and the `with` protocol. The pool runs in autocommit mode
    (see _mysql_config), so `__exit__` does NOT send a COMMIT — that
    would cost a whole network round trip per block for nothing
    (mysql-connector's commit() sends COMMIT even in autocommit
    mode, measured ~1 RTT). In SQLite mode the returned object is a
    plain sqlite3 connection, whose own `__exit__` still commits as
    before. Closing returns the connection to the pool instead of
    dropping the TCP session."""

    def __init__(self, cnx, slot_held: bool = False):
        self._cnx = cnx
        # True only when built by get_connection(), which acquired a
        # borrow-semaphore slot for this wrapper (see
        # _acquire_mysql_connection). Test stubs construct the
        # wrapper directly with no slot — default False keeps their
        # close() from releasing a slot that was never acquired.
        self._slot_held = slot_held
        self._closed = False
        self._in_transaction = False
        _configure_mysql_session(cnx)

    def _reacquire(self):
        # Replacement borrow inside the slot this wrapper already
        # holds: close the dead raw connection (it returns to the
        # pool) and borrow a fresh one WITHOUT taking another
        # semaphore slot. _borrow_from_pool waits briefly if the
        # pool is momentarily exhausted instead of failing.
        try:
            self._cnx.close()
        except Exception:
            pass
        self._cnx = _borrow_from_pool()
        _configure_mysql_session(self._cnx)

    def cursor(self):
        return _MySQLCursor(self)

    def execute(self, sql, params=None):
        return self.cursor().execute(sql, params)

    def executemany(self, sql, seq_of_params):
        return self.cursor().executemany(sql, seq_of_params)

    def executescript(self, sql):
        # DDL only in this codebase; split on ';' (no statement here
        # contains a ';' inside a string literal).
        cur = self.cursor()
        for stmt in sql.split(";"):
            if stmt.strip():
                cur.execute(stmt)
        return cur

    @contextmanager
    def transaction(self):
        self.execute("START TRANSACTION")
        self._in_transaction = True
        try:
            yield
            self.commit()
        except BaseException:
            self.rollback()
            raise
        finally:
            self._in_transaction = False

    def commit(self):
        self._cnx.commit()

    def rollback(self):
        self._cnx.rollback()

    def close(self):
        # Idempotent: the raw pooled close() must run exactly once —
        # calling PooledMySQLConnection.close() twice makes the
        # connector CREATE a fresh physical connection on the second
        # call (add_connection(None)), i.e. a login leak. Return the
        # connection to the pool first, then release the borrow
        # semaphore slot so the next waiter finds a free pool slot.
        if self._closed:
            return
        self._closed = True
        try:
            self._cnx.close()
        except Exception:
            pass
        finally:
            if self._slot_held:
                self._slot_held = False
                _MYSQL_BORROW_SEMAPHORE.release()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        # Autocommit mode: every statement is already durable, so a
        # COMMIT/ROLLBACK here would be a wasted network round trip
        # (measured ~1 RTT each). Only commit/rollback when the pool
        # is NOT in autocommit mode (currently never, but the guard
        # keeps the wrapper correct if the config ever changes).
        # NOTE: do NOT read self._cnx.autocommit here — that property
        # runs SELECT @@session.autocommit, i.e. a round trip of its
        # own, which would cost exactly what skipping the COMMIT
        # saves. The pool's mode is recorded at creation instead.
        try:
            if not _MYSQL_POOL_AUTOCOMMIT:
                if exc_type is None:
                    self._cnx.commit()
                else:
                    self._cnx.rollback()
        finally:
            self.close()
        return False



def get_connection():
    """Open a DB connection: MySQL (pooled) when MYSQL_* is set,
    else SQLite on DB_PATH exactly as before. Every call site uses
    `with get_connection() as conn:`; in SQLite mode the returned
    object is a plain sqlite3 connection, in MySQL mode it is a
    _MySQLConnection with the same API."""
    if mysql_enabled():
        # Borrow through the semaphore gate: under thread bursts a
        # 6th borrower WAITS for a free slot (up to
        # _MYSQL_BORROW_SLOT_TIMEOUT) instead of failing. A PoolError
        # here means "no slot freed in time" — fail cleanly, never
        # rebuild the pool: resetting on exhaustion is what burned
        # hundreds of logins/hour (see the header note).
        try:
            return _MySQLConnection(_acquire_mysql_connection(), slot_held=True)
        except Exception as exc:
            import mysql.connector as _mc

            if isinstance(exc, _mc.errors.PoolError):
                raise
            if _is_rate_limit_error(exc):
                # 1226/1203: the server is refusing NEW logins. A
                # retry or a pool rebuild would only burn more
                # attempts — surface it immediately and let the
                # caller log/fail; the remedy is to stop opening
                # connections until the hourly window clears.
                raise
            # Genuine connect failure (e.g. handshake stall/timeout
            # on this link): the pool may hold dead connections, so
            # rebuild it once and retry once. Retrying a *connect*
            # is always safe — unlike retrying a query, nothing has
            # executed yet.
            _reset_mysql_pool()
            return _MySQLConnection(_acquire_mysql_connection(), slot_held=True)
    return sqlite3.connect(str(config.DB_PATH))



async def run_db(func, *args, **kwargs):
    """Run a blocking sync DB call in a worker thread and await it.

    Perf (2026-11-08): mysql-connector is synchronous and every
    query costs a 0.3-0.65s round trip to Hostinger. Calling it
    directly from an async handler blocks the bot's single event
    loop for the whole query — every other user's tap, and even
    /health, queues behind it (a trivial /health showed 0.4-0.6s
    TTFB while the loop was busy). Awaiting run_db() keeps the
    same wall time for this caller but frees the loop meanwhile.
    """
    return await asyncio.to_thread(func, *args, **kwargs)



def schedule_db(func, *args, **kwargs):
    """Fire-and-forget run_db() for best-effort persistence writes
    (analytics counters, save_user): the caller never waits, and a
    failed write is logged, never raised. Only for writes whose
    in-memory state is already updated — never for reads or for
    writes a later line depends on."""
    async def _runner():
        try:
            await asyncio.to_thread(func, *args, **kwargs)
        except Exception as exc:
            config.logger.warning(f"Background DB write failed: {exc}")

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    return loop.create_task(_runner())



def table_columns(conn, table: str) -> set:
    """Column names of `table`: PRAGMA table_info in SQLite mode,
    INFORMATION_SCHEMA in MySQL mode. Replaces the 9 inline PRAGMA
    calls (SQLite-only) so migrations work on both backends."""
    if mysql_enabled():
        rows = conn.execute(
            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ?",
            (table,),
        ).fetchall()
        return {row[0] for row in rows}
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {row[1] for row in rows}



def _ddl_for(table: str, sqlite_ddl: str) -> str:
    """The CREATE TABLE for `table`: the MySQL DDL in MySQL mode,
    the original SQLite DDL otherwise."""
    return _MYSQL_DDL[table] if mysql_enabled() else sqlite_ddl



def _ddl_col_def(sqlite_def: str) -> str:
    """A migration column definition for the active backend:
    INTEGER -> BIGINT in MySQL (Telegram ids/hashes exceed 32-bit),
    unchanged in SQLite mode."""
    if not mysql_enabled():
        return sqlite_def
    return re.sub(r"\bINTEGER\b", "BIGINT", sqlite_def)



def list_tables() -> set:
    """All table names in the active database (tests + diagnostics):
    sqlite_master in SQLite mode, INFORMATION_SCHEMA in MySQL mode."""
    with get_connection() as conn:
        if mysql_enabled():
            rows = conn.execute(
                "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
                "WHERE TABLE_SCHEMA = DATABASE()"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        return {row[0] for row in rows}



def drop_all_tables() -> None:
    """Drop all 12 app tables (tests only — gives the MySQL-mode
    suite a fresh DB per test class, the way a temp SQLite file does
    in SQLite mode)."""
    with get_connection() as conn:
        for table in MYSQL_TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table}")



def _bulk_execute(conn, sql, rows, chunk=100):
    """Insert many rows with one multi-row statement per chunk.
    `sql` is a single-row INSERT/REPLACE statement, `rows` a list of
    param tuples. Rewritten per chunk as
    "<prefix> VALUES (...), (...), ...". Valid in both SQLite and
    MySQL (the wrapper translates ? -> %s in MySQL mode).
    Why: one round trip per row over a ~0.5s link would make the
    5,331-user restore take over an hour; chunked multi-row does it
    in ~50 statements. Chunk 100 keeps the param count (<=900) under
    even old SQLite's 999-variable limit."""
    if not rows:
        return
    s = sql.strip()
    m = re.search(r"(?i)\bVALUES\b\s*(\([^)]*\))\s*$", s)
    if not m:
        for row in rows:
            conn.execute(sql, row)
        return
    prefix, group = s[: m.start(1)], m.group(1)
    for i in range(0, len(rows), chunk):
        part = rows[i : i + chunk]
        stmt = prefix + ", ".join([group] * len(part))
        params = tuple(v for row in part for v in row)
        conn.execute(stmt, params)


# ------------------ VIP TIERS ------------------
# Advance (2026-11-07): the single vip 0/1 flag became tiers none /
# silver / gold / diamond. Top tier keeps the existing "👑 DIAMOND
# VIP" label. The DB keeps a `vip` INTEGER column (1 = diamond) for
# backward compatibility, plus a `tier` TEXT column; the tier is the
# source of truth. Migration: vip=1 users load as diamond.
VIP_TIERS = ("none", "silver", "gold", "diamond")

VIP_TIER_LABELS = {
    "none": "🔹 Standard",
    "silver": "🥈 SILVER VIP",
    "gold": "🥇 GOLD VIP",
    "diamond": "👑 DIAMOND VIP",
}



def normalise_user_tier(meta) -> str:
    """A user's effective tier. An explicit valid "tier" wins; else
    the legacy vip flag (vip=1 = diamond); else 5+ referrals unlock
    diamond (the original invite rule); else none. Never raises."""
    meta = meta or {}
    tier = meta.get("tier")
    if isinstance(tier, str) and tier in VIP_TIERS:
        return tier
    if meta.get("vip"):
        return "diamond"
    try:
        if int(meta.get("referrals") or 0) >= 5:
            return "diamond"
    except (TypeError, ValueError):
        pass
    return "none"



def user_tier_label(meta) -> str:
    """The display label for a user's effective tier."""
    return VIP_TIER_LABELS[normalise_user_tier(meta)]



def set_user_tier(uid: int, tier: str) -> dict:
    """Set a user's tier (admin action): updates the in-memory meta
    and persists it via save_user (vip column stays 1 for diamond).
    Raises ValueError on an unknown tier. Returns the meta dict."""
    if tier not in VIP_TIERS:
        raise ValueError(
            "❌ Tier sirf ye ho sakta hai: none, silver, gold, diamond."
        )
    meta = state.user_meta.setdefault(
        uid,
        {"referred_by": 0, "referrals": 0, "last_seen": "Unknown", "vip": 0},
    )
    meta["tier"] = tier
    meta["vip"] = 1 if tier == "diamond" else 0
    save_user(
        uid,
        state.tracked_users.get(uid, 0),
        blocked=(uid in state.blocked_users),
    )
    return meta



# ------------------ DATABASE ENGINE ------------------
def init_db():
    with get_connection() as conn:
        if mysql_enabled():
            for _stmt in _MYSQL_DDL.values():
                conn.execute(_stmt)
        else:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    access_hash INTEGER NOT NULL,
                    blocked INTEGER DEFAULT 0,
                    joined_date TEXT,
                    referred_by INTEGER DEFAULT 0,
                    referrals INTEGER DEFAULT 0,
                    last_seen TEXT,
                    vip INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS messages (
                    step INTEGER PRIMARY KEY,
                    msg_type TEXT,
                    text TEXT,
                    msg_id INTEGER,
                    from_chat INTEGER
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                CREATE TABLE IF NOT EXISTS auto_replies (
                    keyword TEXT PRIMARY KEY,
                    response TEXT
                );
                CREATE TABLE IF NOT EXISTS admins (
                    user_id INTEGER PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS banned (
                    user_id INTEGER PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS uid_submissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_id INTEGER NOT NULL,
                    uid TEXT NOT NULL,
                    status TEXT DEFAULT 'pending',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS custom_buttons (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL,
                    text TEXT NOT NULL,
                    style TEXT NOT NULL DEFAULT 'blue',
                    created_by INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    icon INTEGER,
                    entities_json TEXT NOT NULL DEFAULT '[]',
                    name_entities_json TEXT NOT NULL DEFAULT '[]',
                    clicks INTEGER NOT NULL DEFAULT 0,
                    live_from TEXT,
                    live_until TEXT
                );
                CREATE TABLE IF NOT EXISTS custom_button_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    button_id INTEGER NOT NULL,
                    position INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    entities_json TEXT NOT NULL DEFAULT '[]',
                    media_json TEXT NOT NULL DEFAULT '',
                    UNIQUE(button_id, position)
                );
                CREATE TABLE IF NOT EXISTS support_tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL,
                    closed_at TEXT,
                    last_message_at TEXT
                );
                CREATE TABLE IF NOT EXISTS support_ticket_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_id INTEGER NOT NULL,
                    sender TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS button_click_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    button_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    user_name TEXT NOT NULL DEFAULT '',
                    clicked_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS subscription (
                    id INTEGER PRIMARY KEY,
                    payer_id INTEGER NOT NULL,
                    payer_ids TEXT NOT NULL DEFAULT '',
                    due_date TEXT NOT NULL,
                    cycle_start TEXT NOT NULL,
                    last_paid_date TEXT NOT NULL DEFAULT '',
                    last_paid_by INTEGER NOT NULL DEFAULT 0,
                    months_paid INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'active',
                    last_reminder_date TEXT NOT NULL DEFAULT '',
                    last_reminder_kind TEXT NOT NULL DEFAULT '',
                    pending_utr TEXT NOT NULL DEFAULT '',
                    pending_amount INTEGER NOT NULL DEFAULT 0,
                    pending_months INTEGER NOT NULL DEFAULT 0,
                    pending_at TEXT NOT NULL DEFAULT '',
                    pending_payer_id INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS subscription_utrs (
                    utr TEXT PRIMARY KEY,
                    amount INTEGER NOT NULL,
                    months INTEGER NOT NULL,
                    sender TEXT NOT NULL DEFAULT '',
                    used_at TEXT NOT NULL DEFAULT ''
                );
                """
            )
        cur = conn.cursor()
        existing_cols = table_columns(conn, "users")
        migrations = [
            ("referred_by", "INTEGER DEFAULT 0"),
            ("referrals", "INTEGER DEFAULT 0"),
            ("last_seen", "TEXT"),
            ("vip", "INTEGER DEFAULT 0"),
            ("tier", "TEXT DEFAULT 'none'"),
            # Public username (2026-12-04): the DM userbot resolves
            # users by username — Telegram's access_hash is per-account,
            # so the bot's stored hash is unusable from a user account.
            # VARCHAR (not TEXT): MySQL forbids DEFAULT on TEXT.
            ("username", "VARCHAR(32) DEFAULT ''"),
            # Forwarded /start msg id in the owner dialog (2026-12-04):
            # the DM userbot references that copy via
            # InputPeerUserFromMessage to DM users who have no public
            # username. BIGINT: a Telegram message id.
            ("dm_forward_msg_id", "BIGINT DEFAULT 0"),
        ]
        for col_name, col_def in migrations:
            if col_name not in existing_cols:
                try:
                    conn.execute(f"ALTER TABLE users ADD COLUMN {col_name} {_ddl_col_def(col_def)}")
                except Exception:
                    pass
        # Custom buttons gained icon + entities_json in 2026-11-07
        # (premium-emoji preservation fix): existing DBs get them here.
        # Clicks + live window came the same day (buttons advance):
        # clicks counts every user tap; live_from/live_until are UTC
        # ISO timestamps ("...Z") bounding when the button is live.
        btn_cols = table_columns(conn, "custom_buttons")
        for col_name, col_def in [
            ("icon", "INTEGER"),
            ("entities_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("name_entities_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("clicks", "INTEGER NOT NULL DEFAULT 0"),
            ("live_from", "TEXT"),
            ("live_until", "TEXT"),
        ]:
            if col_name not in btn_cols:
                try:
                    conn.execute(
                        f"ALTER TABLE custom_buttons ADD COLUMN {col_name} {_ddl_col_def(col_def)}"
                    )
                except Exception:
                    pass
        # Button messages gained media_json in 2026-11-07 (video in
        # buttons): existing DBs get the column here.
        msg_cols = table_columns(conn, "custom_button_messages")
        if "media_json" not in msg_cols:
            try:
                conn.execute(
                    "ALTER TABLE custom_button_messages "
                    "ADD COLUMN media_json TEXT NOT NULL DEFAULT ''"
                )
            except Exception:
                pass
        # Subscription gained pending-UTR review columns in 2026-11-29
        # (UTR flow) and multi-payer columns the same day: existing DBs
        # (already deployed with the first subscription version) get
        # them here. VARCHAR (not TEXT): MySQL forbids DEFAULT on
        # TEXT, so a TEXT migration would fail silently (the
        # except-pass below would swallow it) and the column would
        # never exist on production — this also fixes the pending_utr
        # / pending_at defs shipped with the UTR flow.
        sub_cols = table_columns(conn, "subscription")
        for col_name, col_def in [
            ("pending_utr", "VARCHAR(12) NOT NULL DEFAULT ''"),
            ("pending_amount", "INTEGER NOT NULL DEFAULT 0"),
            ("pending_months", "INTEGER NOT NULL DEFAULT 0"),
            ("pending_at", "VARCHAR(32) NOT NULL DEFAULT ''"),
            ("payer_ids", "VARCHAR(255) NOT NULL DEFAULT ''"),
            ("last_paid_by", "INTEGER NOT NULL DEFAULT 0"),
            ("pending_payer_id", "INTEGER NOT NULL DEFAULT 0"),
        ]:
            if col_name not in sub_cols:
                try:
                    conn.execute(
                        f"ALTER TABLE subscription ADD COLUMN {col_name} "
                        f"{_ddl_col_def(col_def)}"
                    )
                except Exception:
                    pass



def load_from_db():

    with get_connection() as conn:
        cur = conn.cursor()

        cur.execute("SELECT user_id FROM admins")
        for (uid,) in cur.fetchall():
            if uid not in state.ADMIN_IDS:
                state.ADMIN_IDS.append(uid)

        cur.execute("SELECT user_id FROM banned")
        for (uid,) in cur.fetchall():
            state.banned_users.add(uid)

        _user_cols = table_columns(conn, "users")
        _has_tier = "tier" in _user_cols
        _has_username = "username" in _user_cols
        _has_dm_forward = "dm_forward_msg_id" in _user_cols
        cur.execute(
            "SELECT user_id, access_hash, blocked, joined_date, referred_by, referrals, last_seen, vip "
            + (", tier " if _has_tier else ", 'none' ")
            + (", username " if _has_username else ", '' ")
            + (", dm_forward_msg_id " if _has_dm_forward else ", 0 ")
            + "FROM users"
        )
        for uid, hsh, blk, jdate, ref_by, refs, lseen, vip_flag, tier_val, username_val, dm_fwd in cur.fetchall():
            state.tracked_users[uid] = hsh
            if jdate:
                state.user_join_dates[uid] = jdate[:10]
            if blk:
                state.blocked_users.add(uid)
            _tier = tier_val if isinstance(tier_val, str) and tier_val in VIP_TIERS else None
            # Migration: the tier column defaults to 'none' on old
            # rows, so vip=1 must win over a mere default 'none'
            # (an explicit tier is always kept in sync with vip by
            # set_user_tier, so vip=1 + tier='none' can only be an
            # old row that has never been tiered).
            if _tier is None or (_tier == "none" and vip_flag):
                _tier = "diamond" if vip_flag else "none"
            state.user_meta[uid] = {
                "referred_by": ref_by or 0,
                "referrals": refs or 0,
                "last_seen": lseen or (jdate[:10] if jdate else "Unknown"),
                "vip": int(vip_flag or 0),
                "tier": _tier if _tier is not None else ("diamond" if vip_flag else "none"),
                "username": username_val or "",
                "dm_forward_msg_id": int(dm_fwd or 0),
            }

        cur.execute("SELECT step, msg_type, text, msg_id, from_chat FROM messages")
        for step, mtype, text, mid, fchat in cur.fetchall():
            state.saved_messages[step] = {
                "type": mtype,
                "text": text,
                "msg_id": mid,
                "from_chat": fchat,
            }

        cur.execute("SELECT `key`, value FROM settings")
        for k, v in cur.fetchall():
            if k == "welcome_enabled":
                state.welcome_enabled = v == "1"
            elif k == "animations_enabled":
                state.animations_enabled = v == "1"
            elif k == "maintenance_mode":
                state.maintenance_mode = v == "1"
            elif k == "user_menu_text":
                state.user_menu_text = v
            elif k == "support_username":
                state.support_username = v
            elif k == "anim_style":
                if v in ("royal_gold", "cyberpunk", "matrix", "quantum", "stealth"):
                    state.anim_style = v
            elif k == "force_channel":
                if v:
                    try:
                        parsed = json.loads(v)
                        if isinstance(parsed, list):
                            state.force_channels = [str(x).lstrip("@") for x in parsed if x]
                        else:
                            state.force_channels = [str(v).lstrip("@")]
                    except Exception:
                        state.force_channels = [
                            ch.strip().lstrip("@") for ch in v.split(",") if ch.strip()
                        ]
                else:
                    state.force_channels = []
            elif k == "banner_config":
                try:
                    state.banner_config = json.loads(v)
                except Exception:
                    pass
            elif k == "click_stats":
                try:
                    loaded_stats = json.loads(v)
                    # Only keep keys this version still tracks; old
                    # hack/prediction counters from pre-removal backups
                    # are dropped instead of resurrecting dead modules.
                    state.click_stats.update(
                        {
                            key: val
                            for key, val in loaded_stats.items()
                            if key in state.click_stats
                        }
                    )
                except Exception:
                    pass

        cur.execute("SELECT keyword, response FROM auto_replies")
        for kw, resp in cur.fetchall():
            state.auto_replies[kw] = resp

        # Monthly subscription (2026-11-29): one row, id=1. A missing
        # table/row (pre-migration DB) just leaves the defaults in
        # subscription.get_subscription().
        try:
            from subscription import load_subscription_row

            load_subscription_row(conn)
        except Exception:
            pass

        _btn_cols = table_columns(conn, "custom_buttons")
        has_name_ents = "name_entities_json" in _btn_cols
        has_clicks = "clicks" in _btn_cols
        has_live_from = "live_from" in _btn_cols
        has_live_until = "live_until" in _btn_cols
        cur.execute(
            "SELECT id, name, text, style, created_by, created_at, icon, entities_json "
            + (", name_entities_json " if has_name_ents else ", '[]' ")
            + (", clicks " if has_clicks else ", 0 ")
            + (", live_from " if has_live_from else ", NULL ")
            + (", live_until " if has_live_until else ", NULL ")
            + "FROM custom_buttons ORDER BY id"
        )
        state.custom_buttons.clear()
        for bid, name, text, style, created_by, created_at, icon, entities_json, name_entities_json, clicks, live_from, live_until in cur.fetchall():
            try:
                entities = json.loads(entities_json) if entities_json else []
                if not isinstance(entities, list):
                    entities = []
            except Exception:
                entities = []
            try:
                name_entities = (
                    json.loads(name_entities_json) if name_entities_json else []
                )
                if not isinstance(name_entities, list):
                    name_entities = []
            except Exception:
                name_entities = []
            state.custom_buttons[bid] = {
                "name": name,
                "text": text,
                "style": style if style in VALID_COLOUR_NAMES else "blue",
                "created_by": created_by,
                "created_at": created_at,
                "icon": icon if isinstance(icon, int) and icon > 0 else None,
                "entities": entities,
                "name_entities": name_entities,
                "clicks": int(clicks or 0),
                "live_from": live_from if isinstance(live_from, str) and live_from else None,
                "live_until": live_until if isinstance(live_until, str) and live_until else None,
            }

        # Multi-message buttons (2026-11-07): every message of a button
        # lives in custom_button_messages, position 0 first. A button
        # with no rows (created before this, or a DB whose table was
        # never created) falls back to its single stored text.
        # media_json holds a media reference (2026-11-07 video
        # fix); DBs pre-dating that column select '' for it.
        grouped_messages: dict[int, list[dict]] = {}
        try:
            _msg_cols = table_columns(conn, "custom_button_messages")
            _has_media = "media_json" in _msg_cols
            cur.execute(
                "SELECT button_id, position, text, entities_json "
                + (", media_json " if _has_media else ", '' ")
                + "FROM custom_button_messages ORDER BY button_id, position"
            )
            for mbid, _pos, mtext, ments_json, media_json in cur.fetchall():
                if mbid not in state.custom_buttons:
                    continue
                try:
                    ments = json.loads(ments_json) if ments_json else []
                    if not isinstance(ments, list):
                        ments = []
                except Exception:
                    ments = []
                try:
                    media = (
                        json.loads(media_json) if media_json else None
                    )
                except Exception:
                    media = None
                grouped_messages.setdefault(mbid, []).append(
                    {
                        "text": mtext,
                        "entities": ments,
                        "media": _clean_button_media(media),
                    }
                )
        except Exception:
            grouped_messages = {}
        for bid, btn in state.custom_buttons.items():
            btn["messages"] = grouped_messages.get(bid) or [
                {
                    "text": btn["text"],
                    "entities": btn.get("entities") or [],
                    "media": None,
                }
            ]

    config.logger.info(
        f"Loaded {len(state.tracked_users)} users, {len(state.auto_replies)} auto-replies, {len(state.ADMIN_IDS)} admins."
    )

    # 2026-12-06 (owner order): the member-menu prompt changes from
    # the old Hindi text to "Select An Option Below 👇". One-time
    # migration — it only fires when the stored text is the old
    # prompt, so a later admin-panel edit is never overwritten.
    if "Neeche se option chuno" in (state.user_menu_text or ""):
        state.user_menu_text = "Select An Option Below 👇"
        set_setting("user_menu_text", state.user_menu_text)
        config.logger.info("Menu prompt migrated to the new English text.")



def save_user(uid: int, access_hash: int, blocked: bool = False):
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    jdate = state.user_join_dates.get(uid) or now_str[:10]
    state.user_join_dates[uid] = jdate
    meta = state.user_meta.setdefault(
        uid, {"referred_by": 0, "referrals": 0, "last_seen": now_str, "vip": 0}
    )
    meta["last_seen"] = now_str
    # The tier is the source of truth; the legacy vip column stays
    # 1 for diamond so old backups/code keep working.
    tier = normalise_user_tier(meta)
    meta["tier"] = tier
    vip_flag = 1 if tier == "diamond" else 0
    meta["vip"] = vip_flag
    # Public username, captured at /start (see send_welcome_sequence):
    # the DM userbot resolves users by username because Telegram's
    # access_hash is per-account. Empty when the user has none.
    # Telegram usernames are at most 32 chars.
    username = (meta.get("username") or "")[:32]
    # Forwarded /start msg id in the owner dialog (see
    # handlers._forward_start_for_dm): the DM userbot references that
    # copy via InputPeerUserFromMessage to DM users with no public
    # username. 0 when never forwarded.
    dm_forward_msg_id = int(meta.get("dm_forward_msg_id") or 0)
    with get_connection() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO users 
               (user_id, access_hash, blocked, joined_date, referred_by, referrals, last_seen, vip, tier, username, dm_forward_msg_id)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                uid,
                access_hash,
                int(blocked),
                jdate,
                meta["referred_by"],
                meta["referrals"],
                meta["last_seen"],
                vip_flag,
                tier,
                username,
                dm_forward_msg_id,
            ),
        )



def mark_user_blocked(uid: int):
    """One unreachable peer: skip it in every future broadcast /
    menu send (state + DB). A send that raises UserIsBlockedError
    or PeerIdInvalidError means Telegram will not deliver to this
    peer — retrying it on every broadcast only spams the logs.
    Idempotent. Self-heals: /start un-blocks a user who messages
    again (see handlers.start)."""
    if uid in state.blocked_users:
        return
    state.blocked_users.add(uid)
    schedule_db(save_user, uid, state.tracked_users.get(uid, 0), blocked=True)


def save_message_step(step: int, data: dict):
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO messages (step, msg_type, text, msg_id, from_chat) VALUES (?,?,?,?,?)",
            (
                step,
                data.get("type"),
                data.get("text"),
                data.get("msg_id"),
                data.get("from_chat"),
            ),
        )



def set_setting(key: str, value: str):
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (`key`, value) VALUES (?,?)", (key, value)
        )



def get_setting(key: str, default: str = "") -> str:
    """A stored setting value, or `default` when it was never set."""
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE `key`=?", (key,)
            ).fetchone()
    except Exception:
        return default
    return row[0] if row else default



def increment_click(key: str):
    state.click_stats[key] = state.click_stats.get(key, 0) + 1
    set_setting("click_stats", json.dumps(state.click_stats))



async def increment_click_async(key: str):
    """Async increment_click: the in-memory counter updates on the
    loop right now (so rapid taps count in order), only the
    settings-table write runs in a worker thread. Never raises.
    Use from async handlers; the sync version stays for tests and
    sync callers."""
    state.click_stats[key] = state.click_stats.get(key, 0) + 1
    try:
        await asyncio.to_thread(
            set_setting, "click_stats", json.dumps(state.click_stats)
        )
    except Exception:
        pass



def list_uid_submissions() -> list[dict]:
    """All UID verify submissions, oldest first (for backups)."""
    try:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT telegram_id, uid, status, created_at "
                "FROM uid_submissions ORDER BY id"
            ).fetchall()
    except Exception:
        return []
    return [
        {
            "telegram_id": int(tg),
            "uid": str(uid),
            "status": str(st or "pending"),
            "created_at": str(ca),
        }
        for tg, uid, st, ca in rows
    ]



def list_uid_submissions() -> list[dict]:
    """All UID verify submissions, oldest first (for backups)."""
    try:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT telegram_id, uid, status, created_at "
                "FROM uid_submissions ORDER BY id"
            ).fetchall()
    except Exception:
        return []
    return [
        {
            "telegram_id": int(tg),
            "uid": str(uid),
            "status": str(st or "pending"),
            "created_at": str(ca),
        }
        for tg, uid, st, ca in rows
    ]



def _ticket_row_to_dict(row) -> dict:
    return {
        "id": int(row[0]),
        "user_id": int(row[1]),
        "status": str(row[2] or "open"),
        "created_at": str(row[3] or ""),
        "closed_at": str(row[4] or "") if row[4] else "",
        "last_message_at": str(row[5] or "") if row[5] else "",
    }



def get_ticket_messages(ticket_id: int) -> list[dict]:
    """A ticket's messages, oldest first."""
    try:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT id, sender, text, created_at FROM support_ticket_messages "
                "WHERE ticket_id=? ORDER BY id",
                (int(ticket_id),),
            ).fetchall()
    except Exception:
        return []
    return [
        {
            "id": int(r[0]),
            "sender": str(r[1]),
            "text": str(r[2]),
            "created_at": str(r[3] or ""),
        }
        for r in rows
    ]



def list_support_tickets() -> list[dict]:
    """All tickets with their messages, oldest first (for backups)."""
    try:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT id, user_id, status, created_at, closed_at, last_message_at "
                "FROM support_tickets ORDER BY id"
            ).fetchall()
    except Exception:
        return []
    out = []
    for r in rows:
        d = _ticket_row_to_dict(r)
        d["messages"] = get_ticket_messages(d["id"])
        out.append(d)
    return out



def build_backup_data() -> dict:
    """The full backup dict — manual backup and the 6h auto backup
    share this, so nothing backed up in one place is missing in the
    other. Covers users, settings, auto-replies, custom buttons
    (with all their messages) AND uid_submissions: a UID a user
    submitted for verification must survive an update exactly like
    everything else. Button tap events are included too, capped to
    the last 90 days (see list_button_click_events). Old backups
    without a key still restore fine — restore only touches a section
    when its key is present."""
    db_admins = [a for a in state.ADMIN_IDS if a not in config.ROOT_ADMINS]
    return {
        "tracked": state.tracked_users,
        "blocked": list(state.blocked_users),
        "banned": list(state.banned_users),
        "join_dates": state.user_join_dates,
        "user_meta": {str(k): v for k, v in state.user_meta.items()},
        "messages": {str(k): v for k, v in state.saved_messages.items()},
        "welcome": state.welcome_enabled,
        "animations_enabled": state.animations_enabled,
        "maintenance_mode": state.maintenance_mode,
        "anim_style": state.anim_style,
        "user_menu_text": state.user_menu_text,
        "support_username": state.support_username,
        "force_channel": json.dumps(state.force_channels),
        "banner_config": state.banner_config,
        "click_stats": state.click_stats,
        "auto_replies": state.auto_replies,
        "custom_buttons": list_custom_buttons(),
        "button_click_events": list_button_click_events(),
        "uid_submissions": list_uid_submissions(),
        "support_tickets": list_support_tickets(),
        "db_admins": db_admins,
    }



# ------------------ VIDEO / PHOTO / FULL MEDIA IN CUSTOM BUTTONS ------------------
# BUG (2026-11-07, live): an admin could not even ADD a video to a
# custom button. The creation handler only read event.raw_text, and a
# video-only message HAS no text — so the MESSAGE TEXT step rejected
# it ("Message text khaali nahi ho sakta") and the flow stalled; a
# video WITH a caption stored only the caption and silently dropped
# the video; on tap only text was ever sent. Fix: capture the media
# reference (Telegram document/photo id + access_hash + file_reference)
# at creation, store it per message (media_json), and re-send it on
# tap. A file_id only replays while Telegram still hosts that file —
# it is a reference, not an uploaded backup (see README).
# FOLLOW-UP (2026-11-07, live): the same bug for generic FILES — a
# document (APK/PDF/ZIP) returned None from extract_media_reference
# and only its caption arrived. Extended the same capture to EVERY
# media kind: document, audio, voice, sticker, GIF. Replay is the
# stored InputDocument, so Telegram replays the exact document type.
# Captions: GIF + audio + document + video + photo send WITH their
# caption in one send; voice notes and stickers do NOT support
# captions, so on tap the media goes first and the caption follows
# as its own text message — neither is ever dropped.
_BUTTON_MEDIA_KINDS = ("video", "photo", "document", "audio", "voice", "sticker", "gif")




def _clean_button_media(media) -> dict | None:
    """A stored button-media dict, or None when it is missing or
    corrupt. Never raises — a bad media ref must not break a button."""
    if not isinstance(media, dict):
        return None
    if media.get("kind") not in _BUTTON_MEDIA_KINDS:
        return None
    try:
        mid = int(media["id"])
        ahash = int(media["access_hash"])
        ref = base64.b64decode(str(media.get("file_reference") or ""))
    except (KeyError, TypeError, ValueError):
        return None
    if mid <= 0:
        return None
    out = {
        "kind": media["kind"],
        "id": mid,
        "access_hash": ahash,
        "file_reference": base64.b64encode(ref).decode(),
    }
    if media.get("mime_type"):
        out["mime_type"] = str(media["mime_type"])
    return out



def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")



# ------------------ BUTTON ANALYTICS ------------------
# (2026-11-07): the total `clicks` counter says HOW MANY times a
# button was tapped, but not WHEN or by WHOM. Every tap is also
# recorded as an event (button, user, UTC timestamp) in
# button_click_events, so the admin gets all-time / today / 7-day
# windows, unique users, last-tap times and a once-a-day digest.
# TIMEZONE RULE (same as the live windows): day boundaries are IST
# calendar days; timestamps are stored as UTC ISO-8601 with "Z".
# Privacy: aggregates for everyone; individual user IDs/names appear
# ONLY in the admin-only detail view, never in the user menu or a
# broadcast.
_BUTTON_ANALYTICS_BACKUP_DAYS = 90



def list_button_click_events(days: int = _BUTTON_ANALYTICS_BACKUP_DAYS) -> list[dict]:
    """Tap events for backups, oldest first, capped to the last
    `days` days — the events table grows forever, the backup must not."""
    cutoff = _utc_iso(datetime.now(timezone.utc) - timedelta(days=days))
    try:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT button_id, user_id, user_name, clicked_at "
                "FROM button_click_events WHERE clicked_at >= ? ORDER BY id",
                (cutoff,),
            ).fetchall()
    except Exception:
        return []
    return [
        {
            "button_id": int(bid),
            "user_id": int(uid),
            "user_name": str(uname or ""),
            "clicked_at": str(when),
        }
        for bid, uid, uname, when in rows
    ]



def list_custom_buttons() -> list[dict]:
    """All custom buttons in creation order."""
    return [dict({"id": i}, **b) for i, b in sorted(state.custom_buttons.items())]



def validate_backup(data: dict):
    """Check the snapshot shape before offering to replace existing data."""
    if not isinstance(data, dict) or not isinstance(data.get("tracked"), dict):
        raise ValueError("Backup must contain a tracked users mapping.")
    for key in ("join_dates", "user_meta", "messages", "click_stats", "auto_replies", "banner_config"):
        if key in data and not isinstance(data[key], dict):
            raise ValueError(f"Invalid backup section: {key}")
    for key in ("blocked", "banned", "db_admins"):
        if key in data and not isinstance(data[key], list):
            raise ValueError(f"Invalid backup section: {key}")
        for uid in data.get(key, []):
            int(uid)
    for uid, access_hash in data["tracked"].items():
        int(uid)
        int(access_hash)
    for key in ("custom_buttons", "uid_submissions", "support_tickets", "button_click_events"):
        if data.get(key) is not None and not isinstance(data[key], list):
            raise ValueError(f"Invalid backup section: {key}")


def restore_from_dict(data: dict):
    validate_backup(data)
    fields = (
        "ADMIN_IDS",
        "anim_style",
        "animations_enabled",
        "auto_replies",
        "banned_users",
        "banner_config",
        "blocked_users",
        "click_stats",
        "custom_buttons",
        "force_channels",
        "maintenance_mode",
        "saved_messages",
        "support_username",
        "tracked_users",
        "user_join_dates",
        "user_menu_text",
        "user_meta",
        "welcome_enabled",
    )
    restored = SimpleNamespace(**{name: getattr(state, name) for name in fields})
    restored.click_stats = state.click_stats.copy()
    restored.custom_buttons = deepcopy(state.custom_buttons)

    restored.tracked_users = {int(k): int(v) for k, v in data.get("tracked", {}).items()}
    restored.blocked_users = set(int(u) for u in data.get("blocked", []))
    restored.banned_users = set(int(u) for u in data.get("banned", []))
    restored.user_join_dates = {int(k): str(v) for k, v in data.get("join_dates", {}).items()}
    restored.user_meta = {int(k): deepcopy(v) for k, v in data.get("user_meta", {}).items()}
    # Old backups pre-date tiers: give every restored meta an
    # explicit tier (vip=1 -> diamond) so the in-memory shape is
    # uniform; normalise_user_tier would also cover it.
    for _m in restored.user_meta.values():
        if isinstance(_m, dict):
            _m["tier"] = normalise_user_tier(_m)
            _m["vip"] = 1 if _m["tier"] == "diamond" else 0
    restored.saved_messages = {int(k): v for k, v in data.get("messages", {}).items()}
    restored.welcome_enabled = data.get("welcome", True)
    restored.animations_enabled = data.get("animations_enabled", True)
    restored.maintenance_mode = data.get("maintenance_mode", False)
    restored.anim_style = data.get("anim_style", "royal_gold")
    restored.user_menu_text = data.get("user_menu_text", restored.user_menu_text)
    restored.support_username = data.get("support_username", restored.support_username)

    raw_fc = data.get("force_channel", "")
    if isinstance(raw_fc, list):
        restored.force_channels = [str(c).lstrip("@") for c in raw_fc if c]
    elif isinstance(raw_fc, str) and raw_fc:
        try:
            parsed = json.loads(raw_fc)
            restored.force_channels = (
                [str(c).lstrip("@") for c in parsed if c]
                if isinstance(parsed, list)
                else [raw_fc.lstrip("@")]
            )
        except Exception:
            restored.force_channels = [
                c.strip().lstrip("@") for c in raw_fc.split(",") if c.strip()
            ]
    else:
        restored.force_channels = []

    restored.banner_config = data.get("banner_config", {"msg_id": 0, "chat_id": 0})
    restored.click_stats.update(
        {k: v for k, v in data.get("click_stats", {}).items() if k in restored.click_stats}
    )
    restored.auto_replies = data.get("auto_replies", {})
    db_admins = data.get("db_admins", [])
    # Custom buttons: only touch them when the backup actually has
    # them — old backups (pre-2026-11-07) without the key must still
    # restore fine and must not wipe the live buttons.
    restored_buttons = data.get("custom_buttons")

    restored_tickets = data.get("support_tickets")
    restored_events = data.get("button_click_events")
    with get_connection() as conn:
        conn.execute(
            _ddl_for(
                "custom_button_messages",
                "CREATE TABLE IF NOT EXISTS custom_button_messages ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, button_id INTEGER NOT NULL, "
                "position INTEGER NOT NULL, text TEXT NOT NULL, "
                "entities_json TEXT NOT NULL DEFAULT '[]', "
                "media_json TEXT NOT NULL DEFAULT '', UNIQUE(button_id, position))",
            )
        )
        # Old DBs pre-date the icon/entities/name_entities columns;
        # make sure they exist before the restore INSERTs use them.
        # Same for clicks + live window (2026-11-07 buttons advance).
        _btn_cols = table_columns(conn, "custom_buttons")
        for _col, _def in [
            ("icon", "INTEGER"),
            ("entities_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("name_entities_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("clicks", "INTEGER NOT NULL DEFAULT 0"),
            ("live_from", "TEXT"),
            ("live_until", "TEXT"),
        ]:
            if _col not in _btn_cols:
                try:
                    conn.execute(
                        f"ALTER TABLE custom_buttons ADD COLUMN {_col} {_ddl_col_def(_def)}"
                    )
                except Exception:
                    pass
        # Button messages gained media_json in 2026-11-07 (video in
        # buttons): old DBs get the column before the INSERTs use it.
        _msg_cols = table_columns(conn, "custom_button_messages")
        if "media_json" not in _msg_cols:
            try:
                conn.execute(
                    "ALTER TABLE custom_button_messages "
                    "ADD COLUMN media_json TEXT NOT NULL DEFAULT ''"
                )
            except Exception:
                pass
        # Users gained a tier column (2026-11-07 VIP tiers); old DBs
        # get it before the INSERTs below use it.
        _u_cols = table_columns(conn, "users")
        if "tier" not in _u_cols:
            try:
                conn.execute(
                    "ALTER TABLE users ADD COLUMN tier TEXT DEFAULT 'none'"
                )
            except Exception:
                pass
        # Users gained a username column (2026-12-04, DM userbot
        # username resolution); same pattern. VARCHAR: MySQL forbids
        # DEFAULT on TEXT.
        if "username" not in _u_cols:
            try:
                conn.execute(
                    "ALTER TABLE users ADD COLUMN username VARCHAR(32) DEFAULT ''"
                )
            except Exception:
                pass
        # Users gained a dm_forward_msg_id column (2026-12-04, DM
        # userbot forward-message resolution); same pattern.
        if "dm_forward_msg_id" not in _u_cols:
            try:
                conn.execute(
                    "ALTER TABLE users ADD COLUMN dm_forward_msg_id BIGINT DEFAULT 0"
                )
            except Exception:
                pass

        if restored_tickets is not None:
            conn.execute(
                _ddl_for(
                    "support_tickets",
                    "CREATE TABLE IF NOT EXISTS support_tickets ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, "
                    "status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL, "
                    "closed_at TEXT, last_message_at TEXT)",
                )
            )
            conn.execute(
                _ddl_for(
                    "support_ticket_messages",
                    "CREATE TABLE IF NOT EXISTS support_ticket_messages ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER NOT NULL, "
                    "sender TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL)",
                )
            )
        if restored_events is not None:
            conn.execute(
                _ddl_for(
                    "button_click_events",
                    "CREATE TABLE IF NOT EXISTS button_click_events ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, button_id INTEGER NOT NULL, "
                    "user_id INTEGER NOT NULL, user_name TEXT NOT NULL DEFAULT '', "
                    "clicked_at TEXT NOT NULL)",
                )
            )
        transaction = conn.transaction() if isinstance(conn, _MySQLConnection) else nullcontext()
        with transaction:
            conn.execute("DELETE FROM users")
            conn.execute("DELETE FROM messages")
            conn.execute("DELETE FROM auto_replies")
            conn.execute("DELETE FROM admins")
            conn.execute("DELETE FROM banned")

            _user_rows = []
            for uid, hsh in restored.tracked_users.items():
                jdate = restored.user_join_dates.get(uid, datetime.now().strftime("%Y-%m-%d"))
                meta = restored.user_meta.get(
                    uid, {"referred_by": 0, "referrals": 0, "last_seen": jdate, "vip": 0}
                )
                _rtier = normalise_user_tier(meta)
                _user_rows.append(
                    (
                        uid,
                        hsh,
                        int(uid in restored.blocked_users),
                        jdate,
                        meta.get("referred_by", 0),
                        meta.get("referrals", 0),
                        meta.get("last_seen", jdate),
                        1 if _rtier == "diamond" else 0,
                        _rtier,
                        (meta.get("username") or "")[:32],
                        int(meta.get("dm_forward_msg_id") or 0),
                    )
                )
            _bulk_execute(
                conn,
                """INSERT OR REPLACE INTO users
                   (user_id, access_hash, blocked, joined_date, referred_by, referrals, last_seen, vip, tier, username, dm_forward_msg_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                _user_rows,
            )
            for uid in restored.banned_users:
                conn.execute("INSERT OR IGNORE INTO banned (user_id) VALUES (?)", (uid,))
            for step, d in restored.saved_messages.items():
                conn.execute(
                    "INSERT OR REPLACE INTO messages (step, msg_type, text, msg_id, from_chat) VALUES (?,?,?,?,?)",
                    (step, d.get("type"), d.get("text"), d.get("msg_id"), d.get("from_chat")),
                )
            for kw, resp in restored.auto_replies.items():
                conn.execute(
                    "INSERT OR REPLACE INTO auto_replies (keyword, response) VALUES (?,?)",
                    (kw, resp),
                )
            if restored_buttons is not None:
                conn.execute("DELETE FROM custom_button_messages")
                conn.execute("DELETE FROM custom_buttons")
                restored.custom_buttons.clear()
                for b in restored_buttons:
                    try:
                        style = b.get("style") if isinstance(b, dict) else None
                        if style not in VALID_COLOUR_NAMES:
                            style = "blue"
                        restored_entities = b.get("entities") or b.get("entities_json") or []
                        if isinstance(restored_entities, str):
                            try:
                                restored_entities = json.loads(restored_entities)
                            except Exception:
                                restored_entities = []
                        if not isinstance(restored_entities, list):
                            restored_entities = []
                        restored_icon = b.get("icon")
                        if not isinstance(restored_icon, int) or restored_icon <= 0:
                            restored_icon = None
                        restored_name_entities = b.get("name_entities") or []
                        if isinstance(restored_name_entities, str):
                            try:
                                restored_name_entities = json.loads(restored_name_entities)
                            except Exception:
                                restored_name_entities = []
                        if not isinstance(restored_name_entities, list):
                            restored_name_entities = []
                        restored_name_entities = [
                            d
                            for d in restored_name_entities
                            if isinstance(d, dict)
                            and isinstance(d.get("offset"), int)
                            and isinstance(d.get("length"), int)
                        ]
                        # Multi-messages: the backup's "messages" list if
                        # present, else the button's single text (old
                        # backups pre-date multi-messages). A message
                        # counts with text OR media — a media-only message
                        # has no text (2026-11-07 video fix); backups
                        # pre-dating media just have no "media" key.
                        raw_msgs = b.get("messages")
                        norm_msgs = []
                        if isinstance(raw_msgs, list):
                            for m in raw_msgs:
                                if isinstance(m, dict) and (
                                    m.get("text") or m.get("media")
                                ):
                                    ments = m.get("entities")
                                    if not isinstance(ments, list):
                                        ments = []
                                    norm_msgs.append(
                                        {
                                            "text": m.get("text") or "",
                                            "entities": ments,
                                            "media": _clean_button_media(
                                                m.get("media")
                                            ),
                                        }
                                    )
                        if not norm_msgs:
                            norm_msgs = [
                                {
                                    "text": b["text"],
                                    "entities": restored_entities,
                                    "media": None,
                                }
                            ]
                        # Clicks + live window (2026-11-07 buttons
                        # advance): the backed-up count is kept, never
                        # silently reset; old backups without the keys
                        # restore as 0 clicks and no window.
                        try:
                            restored_clicks = int(b.get("clicks") or 0)
                        except (TypeError, ValueError):
                            restored_clicks = 0
                        restored_from = b.get("live_from")
                        if not isinstance(restored_from, str) or not restored_from:
                            restored_from = None
                        restored_until = b.get("live_until")
                        if not isinstance(restored_until, str) or not restored_until:
                            restored_until = None
                        cur = conn.execute(
                            "INSERT INTO custom_buttons (name, text, style, created_by, created_at, icon, entities_json, name_entities_json, clicks, live_from, live_until) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (
                                b["name"],
                                b["text"],
                                style,
                                b.get("created_by", 0),
                                b.get("created_at", ""),
                                restored_icon,
                                json.dumps(restored_entities),
                                json.dumps(restored_name_entities),
                                restored_clicks,
                                restored_from,
                                restored_until,
                            ),
                        )
                        for pos, m in enumerate(norm_msgs):
                            conn.execute(
                                "INSERT INTO custom_button_messages (button_id, position, text, entities_json, media_json) "
                                "VALUES (?,?,?,?,?)",
                                (
                                    cur.lastrowid,
                                    pos,
                                    m["text"],
                                    json.dumps(m["entities"]),
                                    json.dumps(m.get("media"))
                                    if m.get("media")
                                    else "",
                                ),
                            )
                        restored.custom_buttons[cur.lastrowid] = {
                            "name": b["name"],
                            "text": b["text"],
                            "style": style,
                            "created_by": b.get("created_by", 0),
                            "created_at": b.get("created_at", ""),
                            "icon": restored_icon,
                            "entities": restored_entities,
                            "messages": norm_msgs,
                            "name_entities": restored_name_entities,
                            "clicks": restored_clicks,
                            "live_from": restored_from,
                            "live_until": restored_until,
                        }
                    except (KeyError, TypeError, ValueError) as exc:
                        raise ValueError("Invalid custom button in backup.") from exc
            # UID submissions: only touch them when the backup actually
            # has them — old backups (like the user's 4884-user file)
            # pre-date UID verify and must still restore fine.
            restored_subs = data.get("uid_submissions")
            if restored_subs is not None:
                conn.execute("DELETE FROM uid_submissions")
                for s in restored_subs:
                    if not isinstance(s, dict):
                        continue
                    try:
                        conn.execute(
                            "INSERT INTO uid_submissions "
                            "(telegram_id, uid, status, created_at) "
                            "VALUES (?,?,?,?)",
                            (
                                int(s["telegram_id"]),
                                str(s["uid"]),
                                str(s.get("status") or "pending"),
                                str(s.get("created_at") or ""),
                            ),
                        )
                    except (KeyError, TypeError, ValueError):
                        continue
            # Support tickets: only touch them when the backup actually
            # has them — old backups pre-date tickets and must still
            # restore fine and keep live tickets.
            if restored_tickets is not None:
                conn.execute("DELETE FROM support_ticket_messages")
                conn.execute("DELETE FROM support_tickets")
                _ticket_rows = []
                _ticket_msg_rows = []
                for t in restored_tickets:
                    if not isinstance(t, dict):
                        continue
                    try:
                        _ticket_rows.append(
                            (
                                int(t["id"]),
                                int(t["user_id"]),
                                str(t.get("status") or "open"),
                                str(t.get("created_at") or ""),
                                str(t.get("closed_at") or "") or None,
                                str(t.get("last_message_at") or "") or None,
                            )
                        )
                        for m in t.get("messages") or []:
                            if not isinstance(m, dict) or not m.get("text"):
                                continue
                            _ticket_msg_rows.append(
                                (
                                    int(t["id"]),
                                    "admin" if m.get("sender") == "admin" else "user",
                                    str(m["text"]),
                                    str(m.get("created_at") or ""),
                                )
                            )
                    except (KeyError, TypeError, ValueError):
                        continue
                _bulk_execute(
                    conn,
                    "INSERT INTO support_tickets "
                    "(id, user_id, status, created_at, closed_at, last_message_at) "
                    "VALUES (?,?,?,?,?,?)",
                    _ticket_rows,
                )
                _bulk_execute(
                    conn,
                    "INSERT INTO support_ticket_messages "
                    "(ticket_id, sender, text, created_at) "
                    "VALUES (?,?,?,?)",
                    _ticket_msg_rows,
                )
            # Button click events: only touch them when the backup has
            # them — old backups pre-date analytics and must keep live
            # events. Events restore even when their button is gone from
            # the backup (the analytics screen labels those rows).
            if restored_events is not None:
                conn.execute("DELETE FROM button_click_events")
                _event_rows = []
                for ev in restored_events:
                    if not isinstance(ev, dict):
                        continue
                    try:
                        _event_rows.append(
                            (
                                int(ev["button_id"]),
                                int(ev["user_id"]),
                                str(ev.get("user_name") or ""),
                                str(ev.get("clicked_at") or ""),
                            )
                        )
                    except (KeyError, TypeError, ValueError):
                        continue
                _bulk_execute(
                    conn,
                    "INSERT INTO button_click_events "
                    "(button_id, user_id, user_name, clicked_at) "
                    "VALUES (?,?,?,?)",
                    _event_rows,
                )
            restored.ADMIN_IDS = list(config.ROOT_ADMINS)
            for admin_id in db_admins:
                conn.execute(
                    "INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (admin_id,)
                )
                if admin_id not in restored.ADMIN_IDS:
                    restored.ADMIN_IDS.append(admin_id)

            for key, value in (
                ("welcome_enabled", "1" if restored.welcome_enabled else "0"),
                ("animations_enabled", "1" if restored.animations_enabled else "0"),
                ("maintenance_mode", "1" if restored.maintenance_mode else "0"),
                ("anim_style", restored.anim_style),
                ("user_menu_text", restored.user_menu_text),
                ("support_username", restored.support_username),
                ("force_channel", json.dumps(restored.force_channels)),
                ("banner_config", json.dumps(restored.banner_config)),
                ("click_stats", json.dumps(restored.click_stats)),
            ):
                conn.execute(
                    "INSERT OR REPLACE INTO settings (`key`, value) VALUES (?,?)",
                    (key, value),
                )

    for name in fields:
        setattr(state, name, getattr(restored, name))
    return len(db_admins)
