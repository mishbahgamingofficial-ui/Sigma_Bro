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
  menu is now just Contact Support (+ `/vip` for the VIP card).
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
- **`/help` removed (2026-11-07):** no /help command anymore, and /start no longer mentions it — typing /help does nothing.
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
- **Tests:** `python3 -m unittest discover -s tests` — 49 tests, all passing.

## Premium emojis + button colour system (2026-11-07)

**How premium emojis work here.** Same approach as VerifyHub, adapted for
Telethon: inline buttons carry a premium icon via
`Button.inline(..., icon=<document_id>)`, and message text carries premium
emojis via `MessageEntityCustomEmoji` in `formatting_entities=`. Every
document ID lives in one map, `PREMIUM_EMOJI` at the top of `bot.py`
(261 entries: the original 34 from VerifyHub, each verified there with
`getCustomEmojiStickers`, plus 38 more resolved 2026-11-07 from all 24
user-supplied emoji sets via Bot API `getStickerSet`, plus 3 more
(🌟 😁 ✔️) from the same sets, plus 186 more from 6 further sets
added 2026-11-07 — ZEROX_660_by_TgEmodziBot, mermaidbluegillet,
emj_81438_by_TgEmojis_bot, Decoration_Pack (Udif7rr7_by_fStikBot
and NewsEmoji were already recorded) — every ID re-verified with
`getCustomEmojiStickers`, 1625/1625 across 28 sets; the full
resolution is saved in `tests/emoji_sets.json`, set name →
{unicode emoji: custom_emoji_id}); they are ints because Telethon wants
a 64-bit document ID. The Unicode character stays in the text as the
fallback, so if an ID ever stops rendering the message still reads
fine. Helpers: `premium_emoji_id(name)`, `premium_entities_for(text)`,
`render_premium(text)` (parses the bot's markdown exactly like Telethon's
default parse mode, then adds the custom-emoji entities), plus
`reply_premium` / `respond_premium` / `edit_premium` / `send_premium`.
To change or add one: find the custom emoji's document ID (e.g. via
`getCustomEmojiStickers` on its sticker set), add it to `PREMIUM_EMOJI`
with its Unicode fallback in `PREMIUM_PLACEHOLDERS`, and it works
everywhere that emoji appears. Never invent an ID — a fake one renders
blank, which is worse than Unicode. Reply-keyboard buttons carry a
Unicode emoji in the label text (📊 Stats, 👑 Manage Admins, …): the
Bot API offers custom-emoji icons for inline buttons only, so premium
animation is impossible on reply keyboards, and they have no colours
either — but they are no longer plain, and never the coloured dots.

**Button colour system (real colours, no dots).** The old pass faked
colour with leading dot emojis (🟢 🔴 …) — the user hated the dots, so
they are gone. Inline buttons now use the real Bot API 9.4 `style=`
field, exactly like VerifyHub: `ibtn(text, data, style=..., icon=...)`
in `bot.py` maps to Telethon's `Button.inline(..., style=..., icon=...)`
(`primary` = blue, `success` = green, `danger` = red, no style = default
grey; verified against Telethon 1.45.0's `_get_style`). The meaning is
the same on every screen: primary = the main/open action, success =
go / confirm / verify / join / send / promote / unban, danger = ban /
revoke / delete / wipe / abort, neutral = back / home / dismiss / view /
settings / info. **Only these three colours + grey exist** — Telegram
offers no other button colours (no yellow, purple, orange, …); the user
asked whether more colours were possible, and the answer is no, that is
the whole palette the Bot API exposes. Every inline button additionally
carries a premium icon. Reply-keyboard buttons have no style/icon
support in Telegram, so they carry Unicode emojis in the label text
instead (no dots); their labels, `ADMIN_KB_LABELS` and matching
patterns were updated together so dispatch still works. Older Telegram
clients ignore `style` and show the default grey button (same caveat as
VerifyHub). The web pages the bot serves (`/` dashboard and `/verify`)
use real CSS colours with the same meaning: `.btn-primary` emerald,
`.btn-gold` gold, `.btn-danger` red, `.btn-neutral` slate — all with
hover/focus states. Button labels' wording (minus the dots), callback
data and handlers are unchanged.

**Premium emojis everywhere.** Every user-facing message send goes
through `reply_premium` / `respond_premium` / `edit_premium` /
`send_premium`, so the animated premium custom emojis render in all
message text (headers, /start, VIP card, admin console, Manage
Admins, Find User, support, broadcast, stats) — including the 🟢/🔴
status lights, which now have animated versions (NewsEmoji). Emojis
with no premium version in any of the 28 resolved sets (⚙️ 🎬 🆔 💾
📁 📅 📋 📡 📨 📭 🔁 🔹 🕒 🕵 🪪 ✖️) stay Unicode in message text —
no ID is ever invented.

## Custom message buttons (2026-11-07)

The old Contact Support reply-keyboard button is gone — the user menu
has no reply keyboard at all anymore. Instead, admins create **custom
message buttons**: inline buttons that show a stored message when a
user taps them. Nothing is forwarded and there is no URL or web app —
tapping a button replies to that user with the message the admin wrote
for it, rendered with the premium emojis (see above).

**How an admin creates one — conversational flow:** Admin Panel →
**Manage Buttons** → **Create Button**, then send (1) the button NAME
(1–30 characters, unique — this is the label users see), (2) the
MESSAGE shown when tapped — text, or any media with or without a
caption: photo, video, file (APK/PDF/ZIP…), audio, voice note, sticker
or GIF (see "All media in buttons" below), (3) **"Aur message add
karna hai?"** —
tap **➕ Add another** to add more messages (each one captured the
same way, premium emojis included) or **✅ Bas, ho gaya** to finish,
(4) the COLOUR — tap 🔵 Blue, 🟢 Green, 🔴 Red or ⚪ Grey (real
Telegram inline-button colours, chosen per button), then Confirm on
the preview (all messages shown numbered, in order). **Tapping the
button sends every message, one after another, in the order set** —
if one message fails to send, the rest still go out. **Slash
commands:** `/createbutton <name> | <msg1> | <msg2> | ...` (colour
defaults to blue, add `| green|red|grey` at the end — every pipe part
after the name is a message except a trailing colour word),
`/listbuttons`, `/delbutton <id or name>`. Delete from the button's detail screen too (Manage list → tap a
button → 🗑 Delete, with confirm — deletes the button and all its
messages). There is no edit — delete the button and create it again.
Buttons are stored in the `custom_buttons` table plus
`custom_button_messages` (one row per message, in order) in SQLite
and included in Backup/Restore (old backups without them still
restore fine, and a button made before multi-messages keeps working
as a single-message button). The Manage list shows the message count,
tap count and live window per button (see "Click counts & active
window" below). Users without any custom button just see the menu prompt
text; **support still works without any button** — a user just sends
a message to the bot and it is relayed straight to the admins.

**Premium emojis in custom buttons — preserved exactly (2026-11-07
fix).** If the admin types a premium (animated) emoji from their own
pack into the button NAME or MESSAGE TEXT, Telegram sends it as a
`MessageEntityCustomEmoji` entity over the plain character — the bot
captures that entity at creation time and stores the original
document ID per button (`icon` + `entities_json` columns, migrated
automatically on old databases). Tapping the button then shows the
admin's exact emoji, and the button itself uses that emoji as its
`icon=`; a plain Unicode emoji in the 261-map still renders premium
via the map. Before this fix the document ID was thrown away at
creation, so the tap re-mapped the character through the 261-map (a
different pack's version of the emoji) or showed plain Unicode when
the character was not in the map at all. The creation preview renders
on the same path as the tap, so preview and tap can no longer diverge.

**All media in buttons (2026-11-07 fix, then extended).** First
the video bug: an admin could not even ADD a video — a video-only
message has no text, so the MESSAGE step rejected it ("Message text
khaali nahi ho sakta") and the flow stalled, and a video WITH a
caption stored only the caption — the video was silently dropped, and
the tap only ever sent text. Then the same bug for FILES: a generic
document (APK/PDF/ZIP…) uploaded as a button message stored only its
caption and the tap sent text only — `extract_media_reference()` knew
video/photo and its `.media` fallback only accepted video-mime
documents, so a plain document returned no media at all. Both are
fixed, and the fix covers every media kind Telegram sends as a
button message: 📁 File, 🎵 Audio, 🎙 Voice, ✨ Sticker, 🎞 GIF,
plus 🎬 Video and 🖼 Photo. The creation step accepts any of them,
with or without a caption, at both message steps, and stores the
Telegram media reference (document/photo id + access_hash +
file_reference, `media_json` on `custom_button_messages`, migrated
automatically on old databases) alongside the caption text and premium
entities. A GIF is classified before video (Telegram marks a GIF with
a video attribute too); a video sent as a plain document stays
"video". On tap the stored `InputDocument` re-sends the exact media
type, in order with the button's other messages. Caption rules:
photo / video / GIF / audio / file send WITH the caption in one
message; voice notes and stickers do NOT support captions in
Telegram, so the tap sends the voice/sticker first and the caption as
a separate following text message — neither is ever dropped. The
preview, Manage list and delete-confirm show a tag per kind
(📁 File / 🎵 Audio / 🎙 Voice / ✨ Sticker / 🎞 GIF / 🎬 Video /
🖼 Photo). A file reference only replays while Telegram still hosts
that file — it is a reference, not an uploaded file backup, so media
deleted from Telegram will fail to send (logged, other messages
still go out). Backup/Restore round-trips every kind; old backups
without media restore fine.

**Premium-emoji fixes, live screenshots 2026-11-07 1:44–1:47 PM.**
Two artifacts survived the fix above and are fixed here. (a) BUTTON
NAME LOCKED echoed the name through the map only, so a 🌟 (missing
from the map despite a verified ID in the then-24 resolved sets) showed as
a normal emoji, and a 👑 showed the map's pack instead of the
admin's. The map then also covered 🌟 😁 ✔️ (verified emoji_H_M IDs,
75 entries at the time — 261 now, after the 6 new sets), and the LOCKED message — plus the "Button ban
gaya!" echoes — re-apply the admin's original name entities, so the
echo shows exactly the emoji the admin sent. (b) A tap showed
"So hello 😁+✔️": Telegram delivers some custom emojis (the
black-check badge) with a '+' in front of the underlying character,
and the sender's client renders the badge over the '+', so the admin
never sees it — but the stored text re-sent as-is exposed a literal
'+'. Creation now extends the badge entity over an immediately
preceding uncovered '+' (and the tap does the same for buttons
created before this fix), so the tap shows what the admin saw. The
creation → storage → tap path itself was verified faithful for every
entity shape (back-to-back custom emojis, entity covering "+✔️",
entity on "+" itself, reversed order, /createbutton rebasing) — the
bot never inserted the '+', and no offset arithmetic was changed.

**Trailing custom emoji — Manage list showed plain alt characters
(2026-11-07 2:20 PM screenshots).** Admin created "Bak 👻" (ghost at
the END of the name) and message "Nuvvu 👻" — after the fix above was
live. The tap, BUTTON NAME LOCKED echo and "Button ban gaya!" echo
were all verified correct (full-flow run with real Telethon entities:
the admin's document ID survives creation, storage and tap). The
broken path was the **Manage Buttons list** (and delete confirm /
`/listbuttons`, same pattern): it rendered button names and message
previews through the map only, so a custom emoji whose alt character
isn't in the map showed as plain Unicode — the list showed "Bak 🌸"
and "_Nuvvu🫶_" while the admin had sent a ghost (🌸/🫶 are the
ghost's alt characters). Fix: the name's original entities are now
stored too (`name_entities_json` column, migrated on old DBs), and
the list / delete confirm / `/listbuttons` re-apply the stored name
and first-message entities on top of the map rendering — originals
win on overlap. Buttons created before this fix only kept `icon`,
so the list attaches the icon to the trailing emoji char of the
name as a legacy repair. The /start button LABEL itself can never
render a custom emoji in its text — Telegram inline-button text is
plain Unicode, only `icon=` renders premium (the small ghost icon
on the left of "Bak" in the screenshot IS the premium emoji
working); the label will always show the alt character (🌸). That
part is a Telegram limit, not a bug.

**Contact Support is a message button now (2026-11-07).** The user menu
(/start) always ends with a blue **Contact Support** inline button
(headphone premium icon). Tapping it opens a support session and tells
the user to type their message — the seamless relay forwards it to the
admins and admin replies come back in the same chat, with an End Support
button to close the session. It is NOT a reply-keyboard button anymore.

**Support tickets (2026-11-07).** Contact Support works as a ticket
system: tapping it (or sending a first DM) opens the user's ONE open
ticket — "🎫 Ticket #N khul gaya!" (tapping again while it is open
reuses it: "Ticket #N pehle se khula hai"). Every user message and
every admin reply in the ticket is stored (`support_tickets` +
`support_ticket_messages` tables). Admins see "🎫 Ticket #N • OPEN" on
the intercept card, with a **Close Ticket** button next to Quick Reply /
Dossier / Wipe / Ban; replying to the card still relays to the user
exactly as before. Admin Panel → **Tickets** (or admin-only `/tickets`)
lists open tickets first, then closed — tap one for its messages plus
**Close / Reopen / Quick Reply**. Closing notifies the user ("Ticket #N
band ho gaya") and a later DM from them opens a NEW ticket; the user
closing via End Support also closes their open ticket. Tickets are
included in Backup/Restore (`support_tickets` key; old backups without
it restore fine and keep live tickets).

**Admin panel UI upgrade (2026-11-07, UI-only).** One design system
for every admin screen — `admin_header()` (slim bold title + small
subtitle + thin rule), `admin_section()` (labelled bullet key-value
rows), `admin_empty()` (standard 📭 empty state) — replacing the old
heavy ASCII boxes (`╭━━━✦ … ┏━━━ … ┗━━━`) that rendered noisy on
phone screens. The hub is grouped by section in the same order as the
section map on the admin home card: 📊 Analytics (Live Analytics ·
Broadcast Hub · Button Analytics), 🎨 Content (Theme · Menu & Banner · Buttons), 🎧
Support (Tickets · Auto-Replies · Force Join), ⚙️ System
(Maintenance · User Preview). Stats, Status, Tickets list/detail,
intercept card, dossier, Manage Buttons, broadcast, theme studio and
every confirm/prompt screen use the same layout. Nothing functional
changed: every callback data string, command, flow and the plain
reply keyboard are exactly as before, and user-facing screens
(force-join gate, VIP card, welcome, support) still use the old
`ui_header()` look.

**Click counts & active window (2026-11-07 advance).** Every tap
on a custom button is counted per button (`clicks` column on
`custom_buttons`, migrated automatically on old DBs) and shown in the
Manage list rows and in the button detail/preview ("👆 N tap(s)").
Admins can also set a live window per button: Manage list → tap a
button → **📅 Schedule**, then type the live-from and live-until as
`FROM | UNTIL` (either side may be empty; a date alone means 00:00 /
23:59 that day; type `clear` to remove the window). Date-times are
typed in **IST** and stored as UTC ISO-8601 with "Z", so the window
means the same thing whatever the server's timezone is. Buttons
outside their window are hidden from the user menu; tapping one via
an old message answers in Hinglish that it expired ("⏰ Ye button
expire ho gaya — … tak live tha.") or is not live yet ("⏰ Ye button
abhi live nahi hua — … se live hoga.") — and that tap is NOT counted.
No window set = always live, exactly as before. Counts and windows
round-trip in Backup/Restore (a restore keeps the backed-up count,
never resets it); old backups without them restore as 0 clicks and
no window.

**Button analytics (2026-11-07).** The total counter says HOW MANY
times a button was tapped, not WHEN or by WHOM — so every tap is now
also recorded as an event (`button_click_events`: button, user, UTC
timestamp) in the `usr_btn` handler, right next to the total counter.
Expired / not-yet-live taps are NOT recorded, exactly like the
counter. Admin hub → Analytics → **📊 Button Analytics** shows total
taps all-time / today / last 7 days (IST calendar days), and every
custom button ranked by taps — zero-tap buttons show 0, not a blank.
Tapping a button's row opens its detail: totals, unique users, last
tap time, and the last 5 tappers (name + ID). Individual names/IDs
appear ONLY in this admin-only detail view, never in the user menu or
a broadcast. **Daily digest:** once a day (~09:00 IST) the bot sends
all admins yesterday's digest — total taps, top 3 buttons, and any
button that got its first-ever tap. A zero-tap day sends nothing, and
the sent day is stored in settings, so a mid-day restart never
double-sends. Tap events round-trip in Backup/Restore
(`button_click_events` key), capped to the last 90 days so the backup
stays small; old backups without the key restore fine and keep live
events.

**VIP tiers (2026-11-07 advance).** The single vip 0/1 flag is now
four tiers — none / silver / gold / diamond — with the labels
🔹 Standard, 🥈 SILVER VIP, 🥇 GOLD VIP and 👑 DIAMOND VIP (the top
tier keeps the existing "👑 DIAMOND VIP" label). Admins set a user's
tier from the dossier (**🎖 Set Tier**; the old Grant/Revoke VIP toggle
still works for keyboards already in flight — it flips diamond on/off).
The tier shows in the dossier, on the intercept card (where the VIP tag
already appeared) and on the user's VIP card/menu (where the VIP tag
already appeared). Migration is idempotent and lossless: existing
vip=1 users become diamond, vip=0 stay none (the `vip` column is kept
in sync — 1 for diamond — so old backups and code keep working, and
the `tier` column is added automatically on old DBs). The referral
rule is unchanged: 5 invites unlocks diamond.

**Targeted broadcast (2026-11-07 advance).** The Broadcast Hub now
shows the audience counts (VIPs / Non-VIP / Silver / Gold / Diamond)
and, after a mode is tapped (Standard / Auto-Pin / Scheduled), an
audience picker appears BEFORE the message is asked for: 👥 All Users
(the default, as before) / 👑 VIPs Only (any tier) / 🔹 Non-VIP /
🥈 Silver / 🥇 Gold / 👑 Diamond. Only the matched, reachable users
are ever sent to (blocked users never are); the summary reports the
audience, how many matched and how many were delivered ("Audience —
🥇 Gold", "Matched — 2", "Delivered — 2"). The scheduled flow keeps
the audience through the timer step. Everything else is unchanged:
broadcast-to-all stays the default and `/broadcast` still sends to
everyone.

**Button label strips the emoji (2026-11-07, user report).** The
label showed premium icon first, then the text, then the emoji's alt
character as a plain emoji at the end ("Bak 🌸" — ghost icon, "Bak",
plain 🌸). The icon already shows the premium emoji, so
`custom_button_label()` now strips emoji characters from the
user-menu label only: chars covered by the stored name entities,
mapped placeholder chars, and emoji-symbol characters. "Bak 🌸" →
"Bak", "👑 Hello 👑" → "Hello", "Mishri 🌟" → "Mishri" (icon still
the admin's premium emoji; a name that is only an emoji keeps its
original text so the button is never empty). The stored name is
untouched — Manage list, previews and tap messages still show the
full name with its premium emoji.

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
**Safe update workflow:** before any update, take a manual Backup from
the bot (it sends `backup.json`); after the deploy, reply to that file
with `/restore` (or Restore in the admin panel). The backup covers
users (tracked/blocked/banned + join dates + meta), settings, auto-replies,
custom buttons with all their messages, and UID submissions
(`uid_submissions` was missing from backups before 2026-11-07 and is
now included via the shared `build_backup_data()`); restore also
persists settings to the settings table so they survive a restart.
Old backups without a section still restore fine — restore only touches
a section when its key is present. Verified 2026-11-07: the user's
4884-user backup file restores 4884 users + 1 admin. Note the old file
has no custom buttons and no UID submissions (it pre-dates both), and
its `button_forwards` (hack/prediction) are dead — that system was
removed, so those entries are ignored on restore.

## MySQL mode (permanent database, branch `mysql-migration`)

SQLite is the default. Set `MYSQL_HOST`, `MYSQL_DATABASE`, `MYSQL_USER`
(`MYSQL_PASSWORD`, `MYSQL_PORT=3306`) and the bot uses MySQL instead —
same code, same behaviour, data survives deploys. Without those vars it
keeps using `bot_data.db`, so rollback is just removing the env vars.
The MySQL database must allow remote access from Render (Hostinger:
Remote MySQL → Any Host `%`). Tables are `utf8mb4` /
`utf8mb4_unicode_ci`, ids are `BIGINT`. Cutover: deploy the branch,
then restore a fresh backup JSON into MySQL (`/restore` in the bot) —
the restore is batched, a ~5,300-user backup takes ~75s over the
Render→Hostinger link. Note the link is slow (~0.5s round trip), so
each bot DB operation costs ~1s; the bot still works, just less snappy
than on local SQLite. Tests: `python -m unittest discover -s tests`
(SQLite, 245 tests); `SIGMA_TEST_MYSQL=1` + `MYSQL_*` runs
`tests/test_mysql.py` against a real MySQL/MariaDB.

Source: transferred from `mishbahgamingofficial-ui/Arsh_admin` (only the
necessary bot files — `index.html` and the Pages workflow were left out).
