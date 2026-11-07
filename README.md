# Sigma_Bro

Telegram admin bot (Telethon) — ProBot-X v4.0, next-level build (2026-11-07).

## Files

- `bot.py` — the bot: admin console, broadcast, force-join, VIP/referrals,
  support chat, backup/restore, web telemetry, and the UID verify flow
- `requirements.txt` — pinned: Telethon, aiohttp, python-dotenv
- `render.yaml` — Render Web Service deploy config (free plan)
- `.env.example` — every env var the bot needs (copy to `.env`, never commit it)
- `tests/test_bot.py` — stdlib unittest suite, no network / no Telegram login

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env   # fill in your own values
python bot.py
```

Env vars: `API_ID`, `API_HASH`, `BOT_TOKEN`, `ADMIN_IDS`
(comma-separated Telegram IDs), optional `SESSION_STRING`, `PORT`
(default 10000), and `DASHBOARD_TOKEN` (required for the `/` dashboard).

## What changed in the next-level build (2026-11-07)

- **Forward system removed completely.** The Hack / Colour Trading buttons
  only forwarded admin-configured files, so they are gone: no
  `send_button_forward`, no `button_msgs` table, no `/setbutton`,
  `/addbutton`, `/clearbutton`, no Set/Clear Button admin menu. The user
  menu is now just 🎧 Contact Support (+ `/vip` for the VIP card).
- **Dashboard is now private.** `GET /` needs `DASHBOARD_TOKEN`
  (`?token=...` or `X-Dashboard-Token` header): 401 without it, 503 if the
  token isn't set at all. `GET /health` returns only
  `{"status": "ok", "uptime": ...}` — no user/admin/click counts.
- **Honest wording.** The fake "99.4% / 99.6% / 99.8% accuracy",
  "SHA-256 bypass" and "cracking" animation claims are gone, along with the
  whole `ANIM_THEMES` hack/prediction pack. There is no prediction logic in
  this bot and nothing here claims otherwise.
- **Live UID verify flow.** `GET /verify` serves a small verify page and
  `POST /api/submit-uid` validates Telegram WebApp `initData` (HMAC-SHA256
  against `BOT_TOKEN`), stores the submission in `uid_submissions`, and
  alerts all admins. Same UID from the same user within an hour is deduped.
- **`/help` command** listing user + admin commands, mentioned in `/start`.
- **Force-join still works** — it used to be enforced only behind the removed
  buttons, so `/start` now checks it for non-admins instead.
- **Bug fixes:** `init_db()` no longer returns a closed connection;
  `admin_only` keeps the wrapped function (functools.wraps) and returns its
  result; callback-router `int()` parses can't crash on bad data;
  force-join fails closed on API errors instead of silently passing;
  rate-limit buckets are pruned; cleanup also drops stale user meta;
  broadcast cancel flag resets before a scheduled wait; backup files are
  always removed after sending; restore uses `INSERT OR IGNORE` for admins
  and drops old hack/prediction counters; `/send` no longer builds
  `InputPeerUser` with a zero access hash; restore file-name checks handle
  missing names; the welcome-cooldown set can't leak on early returns;
  `main()` fails fast with a clear message when env config is missing.
- **Tests:** `python3 -m unittest discover -s tests` — 19 tests, all passing.

## Deploy on Render

1. Push to this repo, then in Render (new account) create a **Web Service**
   from it — `render.yaml` is already there (free plan, health check `/health`).
2. Set the env vars in the Render dashboard: `API_ID`, `API_HASH`,
   `BOT_TOKEN`, `ADMIN_IDS`, `DASHBOARD_TOKEN` (long random value).
   `SESSION_STRING` is optional; without it the bot uses a `bot_session` file.
3. Open the service URL `/health` — it should return `{"status": "ok", ...}`.
   Open `/` with `?token=<DASHBOARD_TOKEN>` for the telemetry dashboard.

Note: Render's free disk is ephemeral, so `bot_data.db` does not survive a
redeploy/restart. The bot sends a JSON auto-backup to root admins every
6 hours — use Backup/Restore in the bot to bring users and settings back.

Source: transferred from `mishbahgamingofficial-ui/Arsh_admin` (only the
necessary bot files — `index.html` and the Pages workflow were left out).
