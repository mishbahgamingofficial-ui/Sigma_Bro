# Sigma_Bro (ProBot-X v4.0)

Telegram admin bot built with Telethon 1.45.0, aiohttp, and SQLite / MySQL.

## Project Layout

- `bot.py` — Thin entrypoint, fail-fast startup validation, and compatibility facade
- `config.py` — Environment loading, safe integer parsing, IST timezone, and `validate_config()`
- `core.py` — Lazy Telethon `TelegramClient` construction (no network at import)
- `state.py` — Shared runtime-mutable state stores
- `db.py` — SQLite / pooled MySQL backend (`MYSQL_POOL_SIZE = 5`), DDL, migrations, CRUD, VIP tiers, backup/restore
- `emojis.py` — 261 verified custom emoji IDs (`PREMIUM_EMOJI`), Unicode fallbacks, Bot API 9.4 button `style=` helpers, entity preservation
- `ui.py` — Admin console design system, user card headers, progress bars, rate-limit bucket pruner, animation engine
- `buttons.py` — Custom message buttons, full media capture/replay, IST live windows, tap analytics, daily digest
- `tickets.py` — Support ticket lifecycle, paginated open-only/all admin list, stale auto-close
- `dashboard.py` — Private web telemetry (`/` guarded by `DASHBOARD_TOKEN`), minimal `/health`, `/verify` page, and `POST /api/submit-uid`
- `handlers.py` — `/start`, multi-channel force-join (fails closed), welcome sequence with cooldown, VIP/referrals, custom button tap handler, background jobs
- `admin.py` — Admin reply-keyboard handlers, dossier, broadcast audience builders, sub-menu builders
- `admin_router.py` — Admin inline callback router, broadcast engine with cancel, multi-step admin chat state processor
- `admin_slash.py` — Admin slash commands (`/cancel`, `/del`, `/send`, `/broadcast`, `/setmsg`, `/addadmin`, `/deladmin`, `/createbutton`, `/tickets`, `/restore`, etc.)
- `chat.py` — Two-way user/admin support chat relay, greeting flood guard, keyword auto-replies
- `requirements.txt` — Pinned dependencies (`Telethon==1.45.0`, `aiohttp==3.14.5`, `python-dotenv==1.2.4`, `mysql-connector-python==26.10.0`)
- `render.yaml` — Render Web Service deployment config
- `.env.example` — Template of all environment variables (placeholders only; never commit `.env`)
- `tests/` — `test_bot.py` (SQLite unit suite), `test_mysql.py` (live MySQL suite), `test_improvements.py` (rebuild fixes & regression tests), `emoji_sets.json`

## How to Run

```bash
pip install -r requirements.txt
cp .env.example .env
# Edit .env and fill in API_ID, API_HASH, BOT_TOKEN, ADMIN_IDS (and DASHBOARD_TOKEN / MYSQL_* as needed)
python bot.py
```

If any required environment variable (`API_ID`, `API_HASH`, `BOT_TOKEN`, `ADMIN_IDS`) is missing or invalid, `bot.py` exits immediately with a clear error message naming the missing variables.

## Running Tests

Run the full offline unit test suite (SQLite mode, no network or Telegram login required):

```bash
python3 -m unittest discover -s tests
```

Run the MySQL integration suite against a scratch MySQL/MariaDB database:

```bash
SIGMA_TEST_MYSQL=1 MYSQL_HOST=... MYSQL_PORT=3306 MYSQL_DATABASE=... \
MYSQL_USER=... MYSQL_PASSWORD=... \
python3 -m unittest discover -s tests -p "test_mysql.py"
```

## Notes

- **Privacy & Security**: `GET /` requires `DASHBOARD_TOKEN` (`?token=...` or `X-Dashboard-Token` header; 503 if unset, 401 if invalid). `GET /health` returns only `{"status": "ok", "uptime": "..."}` with no counts.
- **Honesty**: The bot contains no prediction logic, accuracy claims, or bypass/cracking claims; it only delivers admin-configured content.
- **Database**: SQLite (`bot_data.db`) is used by default; setting `MYSQL_HOST`, `MYSQL_DATABASE`, and `MYSQL_USER` switches transparently to pooled MySQL (`utf8mb4`).
