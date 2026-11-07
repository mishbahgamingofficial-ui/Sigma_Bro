import os
import re
import time
import base64
import json
import asyncio
import functools
import hashlib
import hmac
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from aiohttp import web
from dotenv import load_dotenv
from telethon import TelegramClient, events, Button
from telethon.extensions import markdown as tg_markdown
from telethon.sessions import StringSession
from telethon.tl.functions.channels import GetParticipantRequest
from telethon.tl.types import (
    DocumentAttributeAnimated,
    DocumentAttributeAudio,
    DocumentAttributeSticker,
    DocumentAttributeVideo,
    InputDocument,
    InputPeerUser,
    InputPhoto,
    MessageEntityBold,
    MessageEntityCode,
    MessageEntityCustomEmoji,
    MessageEntityItalic,
    MessageEntityPre,
    MessageEntitySpoiler,
    MessageEntityStrike,
    MessageEntityTextUrl,
    MessageEntityUnderline,
    UpdateBotChatInviteRequester,
    PeerUser,
    PeerChannel,
)
from telethon.errors import (
    UserIsBlockedError,
    FloodWaitError,
    UserNotParticipantError,
    PeerIdInvalidError,
    ChatInvalidError,
    ChannelInvalidError,
    MessageIdInvalidError,
)

# ------------------ ENVIRONMENT ------------------
load_dotenv()
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("ProBotX")

API_ID = int(os.environ.get("API_ID", 0))
API_HASH = os.environ.get("API_HASH", "")
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
PORT = int(os.environ.get("PORT", 10000))
SESSION_STRING = os.environ.get("SESSION_STRING", "")
DASHBOARD_TOKEN = os.environ.get("DASHBOARD_TOKEN", "")

START_TIME = time.time()


# ------------------ PREMIUM CUSTOM EMOJIS ------------------
# Same approach as VerifyHub, adapted for Telethon (MTProto):
# - VerifyHub (python-telegram-bot) uses Bot API `icon_custom_emoji_id` on
#   inline buttons and `MessageEntity.CUSTOM_EMOJI` in message text.
# - Telethon equivalents: `Button.inline(..., icon=<document_id>)` renders
#   the same icon beside an inline button, and
#   `MessageEntityCustomEmoji(offset, length, document_id)` in
#   `formatting_entities=` renders a custom emoji inside message text
#   (offsets/lengths are UTF-16 code units, as Telegram requires).
# - Every document_id below is a REAL custom emoji from a public Telegram
#   sticker set, copied from VerifyHub's bot.py where each ID was verified
#   individually with getCustomEmojiStickers (2026-11-06). They are ints
#   here because Telethon wants a 64-bit document_id, not a string.
#   They were NOT re-verified against the live Telegram API in this
#   change (no Telegram login was available here); if an ID ever stops
#   rendering, its Unicode fallback below still shows, and the ID can be
#   swapped in this one map.
# - The Unicode character next to each ID is the FALLBACK: it stays in
#   the message text, so if Telegram cannot render the custom emoji the
#   plain Unicode emoji still shows and nothing ever looks blank.
# - Reply-keyboard buttons (Button.text) carry a UNICODE emoji in the
#   label text (added 2026-11-07, user request) — Telegram offers NO
#   premium custom-emoji icons and NO colours on reply keyboards, so
#   they stay Unicode, and never the coloured dots (removed 2d96936).
#   Inline buttons keep real style= colours + premium icon=.
# - Every user-facing message send goes through reply_premium /
#   respond_premium / edit_premium / send_premium below, so the premium
#   (animated) custom emojis render everywhere in message text too.
#   Emojis with no premium version in ANY of the 28 resolved sets
#   (⚙ 🎬 🆔 💾 📁 📅 📋 📡 📨 📭 🔁 🔹 🕒 🕵 🪪 ✖️ ↩️ ⌨️ and
#   friends) stay Unicode in message text. The 🟢/🔴 status lights
#   now DO have animated premium versions (NewsEmoji), so they render
#   animated in message text too — they are status lights, not dots.
PREMIUM_EMOJI: dict[str, int] = {
    "crown": 6052853159204757225,      # 👑 emoji_H_M_by_TgEmodziBot
    "chart": 5190806721286657692,      # 📊 FinanceEmoji
    "diamond": 6053338597883386982,    # 💎 emoji_H_M_by_TgEmodziBot
    "check": 6055128392360010233,      # ✅ emoji_H_M_by_TgEmodziBot
    "target": 5310278924616356636,     # 🎯 FinanceEmoji
    "chart_up": 5197503331215361533,   # 📈 FinanceEmoji
    "lightning": 6068835900744277567,  # ⚡ emoji_H_M_by_TgEmodziBot
    "chat": 5303138782004924588,       # 💬 FinanceEmoji
    "inbox": 5443127283898405358,      # 📥 FinanceEmoji
    "globe": 6055235126592282879,      # 🌐 emoji_H_M_by_TgEmodziBot
    "point_down": 6055178175325936442,  # 👇 emoji_H_M_by_TgEmodziBot
    "star": 6055620720166182154,       # ⭐ emoji_H_M_by_TgEmodziBot
    "write": 5197269100878907942,      # ✍️ FinanceEmoji
    "cross": 5210952531676504517,      # ❌ NewsEmoji
    "info": 5334544901428229844,       # ℹ️ NewsEmoji
    "hourglass": 5319190934510904031,  # ⏳ Decoration_Pack2
    "search": 5206473031110631274,     # 🔎 IslomjonAnimeEmoji
    "magnifier": 5319230516929502602,  # 🔍 Decoration_Pack2
    "plus": 5319293665833656034,       # ➕ Decoration_Pack2
    "bell": 5458603043203327669,       # 🔔 NewsEmoji
    "warning": 5314346928660554905,    # ⚠️ Decoration_Pack2
    "megaphone": 5424818078833715060,  # 📣 NewsEmoji
    "page": 5384280979198195486,       # 📄 UxPostTools
    "pin": 5397782960512444700,        # 📌 NewsEmoji
    "people": 5453957997418004470,     # 👥 GameEmoji
    "refresh": 5375338737028841420,    # 🔄 NewsEmoji
    "trophy": 5316979941181496594,     # 🏆 Decoration_Pack2
    "gold": 5440539497383087970,       # 🥇 NewsEmoji
    "silver": 5447203607294265305,     # 🥈 NewsEmoji
    "left": 5316820778283442341,       # ⬅️ Decoration_Pack2
    "right": 5314651154079032181,      # ➡️ Decoration_Pack2
    "mail": 5316899676832670505,       # 📩 Decoration_Pack2
    "white_circle": 5418106131576789858,  # ⚪ IslomjonAnimeEmoji
    "new": 5317044902561849319,        # 🆕 Decoration_Pack2
    # --- Added 2026-11-07: all 24 user-supplied sets resolved via
    # getStickerSet, every ID verified with getCustomEmojiStickers.
    # Animated first where a set offered one; static/video only where
    # no animated version exists (minus: static, speaker: video).
    "stopwatch": 5382194935057372936,  # ⏱ FinanceEmoji (animated)
    "sparkles": 6334867575217850170,   # ✨ peachgomaemoji (animated)
    "minus": 6069122040055471376,      # ➖ emoji_H_M_by_TgEmodziBot (static)
    "seedling": 5366350371205695465,   # 🌱 AttractivePack (animated)
    "gift": 5235826903490764103,       # 🎁 IslomjonAnimeEmoji (animated)
    "party": 5461151367559141950,      # 🎉 NewsEmoji (animated)
    "medal": 5229045747130843073,      # 🎖 GameEmoji (animated)
    "headphone": 5436366434143843798,  # 🎧 VariousAnimations (animated)
    "palette": 5197444326954650210,    # 🎨 Round_Pack (animated)
    "home": 5416041192905265756,       # 🏠 NewsEmoji (animated)
    "label": 5240228673738527951,      # 🏷 FinanceEmoji (animated)
    "eye": 5228822494730797152,        # 👁 GameEmoji (animated)
    "point_right": 5463392464314315076,  # 👉 GameEmoji (animated)
    "person": 6055124668623365116,     # 👤 PraveshOp (animated)
    "ghost": 5239975081689498076,      # 👻 IslomjonAnimeEmoji (animated)
    "bulb": 5262844652964303985,       # 💡 FinanceEmoji (animated)
    "package": 5463172695132745432,    # 📦 GameEmoji (animated)
    "speaker": 5318799366637494428,    # 🔊 Decoration_Pack2 (video)
    "battery": 5454125707300978880,    # 🔋 GameEmoji (animated)
    "lock_key": 5350619413533958825,   # 🔐 IslomjonAnimeEmoji (animated)
    "key": 6176966310920983412,        # 🔑 DSPSIR_by_TgEmojis_bot (animated)
    "lock": 5296369303661067030,       # 🔒 NewsEmoji (animated)
    "unlock": 5465443379917629504,     # 🔓 GameEmoji (animated)
    "link": 5271604874419647061,       # 🔗 NewsEmoji (animated)
    "numbers": 5211007082056138654,    # 🔢 AttractivePack (animated)
    "fire": 5424972470023104089,       # 🔥 NewsEmoji (animated)
    "red_circle": 5411225014148014586,  # 🔴 NewsEmoji (animated)
    "frame": 5262517101578443800,      # 🖼 FinanceEmoji (animated)
    "trash": 5445267414562389170,      # 🗑 NewsEmoji (animated)
    "rocket": 5195033767969839232,     # 🚀 FinanceEmoji (animated)
    "no_entry": 5240241223632954241,   # 🚫 NewsEmoji (animated)
    "stop": 5438372364259702287,       # 🛑 VariousAnimations (animated)
    "tools": 5462921117423384478,      # 🛠 GameEmoji (animated)
    "green_circle": 5416081784641168838,  # 🟢 NewsEmoji (animated)
    "robot": 5436015659869812817,      # 🤖 VariousAnimations (animated)
    "bronze": 5453902265922376865,     # 🥉 NewsEmoji (animated)
    "brain": 5226639745106330551,      # 🧠 GameEmoji (animated)
    "broom": 5039751080808809534,      # 🧹 Udif7rr7_by_fStikBot (animated)
    # --- Added 2026-11-07 (live screenshot bug): these three had verified
    # IDs in the 28 resolved sets (tests/emoji_sets.json) but were never
    # added to the map, so 🌟/😁/✔️ rendered as plain Unicode everywhere
    # (BUTTON NAME LOCKED showed a normal 🌟 for "Mishri 🌟").
    "glowing_star": 6053312054985498098,  # 🌟 emoji_H_M_by_TgEmodziBot
    "grin": 6055522532918828000,          # 😁 emoji_H_M_by_TgEmodziBot
    "check_mark": 6055387696715537977,    # ✔️ emoji_H_M_by_TgEmodziBot
    # --- Added 2026-11-07: 6 more user-supplied sets resolved via
    # getStickerSet + getCustomEmojiStickers (tests/emoji_sets.json,
    # 28 sets, 1625/1625 verified). Every alt character not already
    # in the map gets a premium version here, so bot text using
    # these emojis renders premium instead of plain Unicode.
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

# Unicode placeholder (base character, without any variation selector)
# -> premium emoji name. Emojis with no premium version in any of the
# 28 resolved sets (✖️ ↩️ 📋 🔁 📅 🎬 🆔 💾 📁 📡 📨 📭 🔹 🕒 🕵 🪪 ⚙️
# and friends) are simply absent here and stay Unicode.
PREMIUM_PLACEHOLDERS: dict[str, str] = {
    "👑": "crown",
    "📊": "chart",
    "💎": "diamond",
    "✅": "check",
    "✔": "check_mark",
    "🎯": "target",
    "📈": "chart_up",
    "⚡": "lightning",
    "💬": "chat",
    "📥": "inbox",
    "🌐": "globe",
    "👇": "point_down",
    "⭐": "star",
    "🌟": "glowing_star",
    "✍": "write",
    "❌": "cross",
    "ℹ": "info",
    "⏳": "hourglass",
    "🔎": "search",
    "🔍": "magnifier",
    "➕": "plus",
    "🔔": "bell",
    "⚠": "warning",
    "📣": "megaphone",
    "📄": "page",
    "📌": "pin",
    "👥": "people",
    "🔄": "refresh",
    "🏆": "trophy",
    "🥇": "gold",
    "🥈": "silver",
    "⬅": "left",
    "➡": "right",
    "📩": "mail",
    "⚪": "white_circle",
    "🆕": "new",
    "⏱": "stopwatch",
    "✨": "sparkles",
    "➖": "minus",
    "🌱": "seedling",
    "🎁": "gift",
    "🎉": "party",
    "🎖": "medal",
    "🎧": "headphone",
    "🎨": "palette",
    "🏠": "home",
    "🏷": "label",
    "👁": "eye",
    "👉": "point_right",
    "👤": "person",
    "👻": "ghost",
    "💡": "bulb",
    "📦": "package",
    "🔊": "speaker",
    "🔋": "battery",
    "🔐": "lock_key",
    "🔑": "key",
    "🔒": "lock",
    "🔓": "unlock",
    "🔗": "link",
    "🔢": "numbers",
    "🔥": "fire",
    "🔴": "red_circle",
    "🖼": "frame",
    "🗑": "trash",
    "🚀": "rocket",
    "🚫": "no_entry",
    "🛑": "stop",
    "🛠": "tools",
    "🟢": "green_circle",
    "🤖": "robot",
    "🥉": "bronze",
    "🧠": "brain",
    "🧹": "broom",
    "😁": "grin",
    "⏰": "alarm_clock",
    "🍎": "apple",
    "🎈": "balloon",
    "🍌": "banana",
    "🦇": "bat",
    "🐦": "bird",
    "🫦": "biting_lip",
    "🐈‍⬛": "black_cat",
    "💙": "blue_heart",
    "🟦": "blue_square",
    "😊": "blush_smile",
    "🦋": "butterfly",
    "🗓": "calendar",
    "🤙": "call_me_hand",
    "⛓": "chains",
    "🎄": "christmas_tree",
    "☁": "cloud",
    "🤡": "clown",
    "🍸": "cocktail_glass",
    "😓": "cold_sweat",
    "☄": "comet",
    "💻": "computer",
    "🆒": "cool",
    "😎": "cool_face",
    "❎": "cross_mark",
    "😭": "crying",
    "🧁": "cupcake",
    "💠": "diamond_dot",
    "😞": "disappointed",
    "➗": "divide",
    "🤿": "diving_mask",
    "💫": "dizzy",
    "😵‍💫": "dizzy_face",
    "⬇": "down_arrow",
    "🐉": "dragon",
    "💧": "droplet",
    "🦆": "duck",
    "✉": "envelope",
    "❗": "exclamation",
    "👁‍🗨": "eye_in_speech_bubble",
    "👀": "eyes",
    "🤦‍♂": "face_palm",
    "🍂": "fallen_leaf",
    "⏬": "fast_down",
    "😨": "fearful",
    "🪶": "feather",
    "🎞": "film_frames",
    "🎆": "fireworks",
    "⚜": "fleur_de_lis",
    "🙏": "folded_hands",
    "🦶": "foot",
    "🌕": "full_moon",
    "👺": "goblin",
    "🍏": "green_apple",
    "🟩": "green_square",
    "💗": "growing_heart",
    "😇": "halo",
    "🤭": "hand_over_mouth",
    "🤝": "handshake",
    "❤": "heart",
    "💟": "heart_decoration",
    "❣": "heart_exclamation",
    "😍": "heart_eyes",
    "🫶": "heart_hands",
    "❤️‍🔥": "heart_on_fire",
    "💘": "heart_with_arrow",
    "😈": "horns_smile",
    "🐎": "horse",
    "⌛": "hourglass_empty",
    "💯": "hundred_points",
    "👿": "imp",
    "♾": "infinity",
    "🔡": "input_latin_letters",
    "😂": "joy",
    "0️⃣": "keycap_0",
    "1️⃣": "keycap_1",
    "🔟": "keycap_10",
    "2️⃣": "keycap_2",
    "3️⃣": "keycap_3",
    "😘": "kiss",
    "😽": "kissing_cat",
    "🔪": "kitchen_knife",
    "🐞": "ladybug",
    "⭕": "large_circle",
    "😆": "laughing",
    "🎚": "level_slider",
    "🦁": "lion",
    "🍭": "lollipop",
    "📢": "loudspeaker",
    "📬": "mailbox",
    "🕺": "man_dancing",
    "👨‍🏫": "man_teacher",
    "🫠": "melting_face",
    "🎤": "microphone",
    "🪩": "mirror_ball",
    "🗿": "moai",
    "📱": "mobile",
    "💰": "money_bag",
    "🤑": "money_face",
    "💸": "money_with_wings",
    "🧐": "monocle",
    "👄": "mouth",
    "🎥": "movie_camera",
    "💪": "muscle",
    "🎵": "musical_note",
    "🎼": "musical_score",
    "📛": "name_badge",
    "🌚": "new_moon_face",
    "🥷": "ninja",
    "🙅": "no_good",
    "😶": "no_mouth",
    "🔩": "nut_and_bolt",
    "🐙": "octopus",
    "👌": "ok_hand",
    "🟠": "orange_circle",
    "🦉": "owl",
    "🐼": "panda_face",
    "🥳": "partying_face",
    "✌": "peace",
    "🫣": "peeking_face",
    "✏": "pencil",
    "💩": "pile_of_poo",
    "🏓": "ping_pong",
    "▶": "play_button",
    "🫵": "point_at_viewer",
    "👆": "point_up",
    "🐻‍❄": "polar_bear",
    "🤴": "prince",
    "🟣": "purple_circle",
    "💜": "purple_heart",
    "❓": "question",
    "🚟": "railway",
    "🟥": "red_square",
    "🔂": "repeat_one",
    "↪": "return_arrow",
    "🪐": "ringed_planet",
    "🤣": "rofl",
    "🌹": "rose",
    "📍": "round_pushpin",
    "🧂": "salt_shaker",
    "🙈": "see_no_evil",
    "🛡": "shield",
    "⛩": "shinto_shrine",
    "🚨": "siren",
    "💀": "skull",
    "☠": "skull_crossbones",
    "💤": "sleeping",
    "😴": "sleepy",
    "🙂": "slight_smile",
    "😄": "smile_eyes",
    "😃": "smiley_open",
    "🥰": "smiling_hearts",
    "🚬": "smoking",
    "❄": "snowflake",
    "🔜": "soon",
    "🆘": "sos",
    "🕷": "spider",
    "🕸": "spider_web",
    "🤩": "star_eyes",
    "⏹": "stop_square",
    "🌩": "storm_cloud",
    "🎙": "studio_microphone",
    "☀": "sun",
    "🦸": "superhero",
    "🦖": "t_rex",
    "📞": "telephone_receiver",
    "🤔": "thinking",
    "💭": "thought_balloon",
    "👎": "thumbs_down",
    "👍": "thumbs_up",
    "🔝": "top",
    "🚦": "traffic_light",
    "🚛": "truck",
    "💕": "two_hearts",
    "🔞": "under_18",
    "🎮": "video_game",
    "🏐": "volleyball",
    "👋": "wave",
    "🐋": "whale",
    "🤍": "white_heart",
    "🍷": "wine_glass",
    "👩‍💻": "woman_technologist",
    "💁‍♀": "woman_tipping_hand",
    "😮": "wow",
    "💛": "yellow_heart",
    "😋": "yummy",
}


# ------------------ BUTTON STYLE SYSTEM ------------------
# Real coloured buttons, exactly like VerifyHub — no dot emojis.
# VerifyHub (python-telegram-bot 22.8) uses Bot API 9.4 `style=` on
# InlineKeyboardButton: 'primary' (blue), 'success' (green),
# 'danger' (red); no style = default grey. Telethon 1.45.0 supports
# the SAME field: Button.inline(..., style=..., icon=...) maps to
# KeyboardButtonStyle(bg_primary/bg_success/bg_danger, icon=...).
# Verified in this environment against Telethon 1.45.0 source
# (telethon/tl/custom/button.py `_get_style`): valid styles are only
# 'primary', 'danger', 'success' or None — anything else raises
# ValueError. Older Telegram clients ignore `style` and show the
# default grey button (same caveat as VerifyHub).
# Style meaning, kept consistent on every screen:
#   primary (blue)   — the main / open action of a screen
#   success (green)  — go / confirm / verify / join / send / create /
#                      promote / grant / unban / enable
#   danger  (red)    — ban / revoke / delete / wipe / abort / disable
#   neutral (grey)   — back / home / dismiss / cancel / view / preview /
#                      settings / theme / roster / info
# `icon=` carries the premium custom-emoji icon beside the label
# (same document IDs as PREMIUM_EMOJI above). Reply-keyboard buttons
# have no style/icon support in Telegram, so they stay plain text.
BUTTON_STYLES: dict[str, str | None] = {
    "primary": "primary",
    "success": "success",
    "danger": "danger",
    "neutral": None,
}


def button_style(kind: str) -> str | None:
    """Style string for a button kind ('primary'/'success'/'danger'/
    'neutral'), or None for the default grey button."""
    return BUTTON_STYLES.get(kind)


def ibtn(text, data=None, style=None, icon=None):
    """Inline button with a real coloured background (VerifyHub-style).

    `style` is 'primary' (blue), 'success' (green), 'danger' (red)
    or None (default grey); `icon` is a PREMIUM_EMOJI document ID.
    """
    return Button.inline(text, data=data, style=style, icon=icon)


def ubtn(text, url, style=None, icon=None):
    """URL button with a real coloured background (VerifyHub-style)."""
    return Button.url(text, url, style=style, icon=icon)


def _utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def premium_emoji_id(name: str) -> int | None:
    """Document ID for a premium emoji name, or None (Unicode fallback)."""
    doc_id = PREMIUM_EMOJI.get(name)
    return doc_id if doc_id else None


def premium_entities_for(text: str) -> list:
    """Build MessageEntityCustomEmoji entities for every Unicode
    placeholder in `text`. Offsets/lengths are UTF-16 code units.
    The placeholder (with an optional variation selector, e.g. ℹ️) stays
    in the text, so it is the visible fallback if the custom emoji
    cannot render. Unknown or empty document IDs are skipped."""
    entities = []
    for placeholder, name in PREMIUM_PLACEHOLDERS.items():
        doc_id = PREMIUM_EMOJI.get(name)
        if not doc_id:
            continue
        pattern = re.compile(re.escape(placeholder) + r"\uFE0F?")
        for m in pattern.finditer(text):
            entities.append(
                MessageEntityCustomEmoji(
                    _utf16_len(text[: m.start()]),
                    _utf16_len(m.group(0)),
                    doc_id,
                )
            )
    entities.sort(key=lambda e: e.offset)
    return entities


def render_premium(text: str) -> tuple[str, list]:
    """Parse the bot's markdown (**bold**, `code`, [text](url)) exactly
    as Telethon's default markdown parse mode does, and add premium
    custom-emoji entities for the placeholders in the result.
    Returns (plain_text, entities) for `formatting_entities=` (which
    makes Telethon skip its own parse, so nothing is double-parsed).
    NOTE: Telethon's markdown parser leaves single-asterisk *italic*
    literal, exactly as the bot already rendered it — unchanged here."""
    try:
        plain, entities = tg_markdown.parse(text)
    except Exception:
        plain, entities = text, []
    merged = list(entities) + premium_entities_for(plain)
    merged.sort(key=lambda e: (e.offset, e.length))
    return plain, merged


async def reply_premium(event, text: str, **kwargs):
    """event.reply() with premium emojis rendered in `text`."""
    plain, entities = render_premium(text)
    return await event.reply(plain, formatting_entities=entities, **kwargs)


async def respond_premium(event, text: str, **kwargs):
    """event.respond() with premium emojis rendered in `text`."""
    plain, entities = render_premium(text)
    return await event.respond(plain, formatting_entities=entities, **kwargs)


async def edit_premium(target, text: str, **kwargs):
    """target.edit() (event or Message) with premium emojis in `text`."""
    plain, entities = render_premium(text)
    return await target.edit(plain, formatting_entities=entities, **kwargs)


async def send_premium(entity, text: str, **kwargs):
    """client.send_message() with premium emojis rendered in `text`."""
    plain, entities = render_premium(text)
    return await client.send_message(
        entity, plain, formatting_entities=entities, **kwargs
    )


# ------------------ PRESERVING THE ADMIN'S OWN CUSTOM EMOJIS ------------------
# BUG (2026-11-07, live): an admin types a premium custom emoji into a
# custom button (name or message text) and a PLAIN Unicode emoji shows
# up instead — on the button AND on tap. Root cause, proven: Telegram
# sends a premium custom emoji as a MessageEntityCustomEmoji entity
# over the emoji's plain Unicode character in the message text. The
# bot stored only `event.raw_text` (the character) and threw the entity
# — i.e. the original document_id — away. On tap, render_premium then
# re-mapped the character through the 261-entry PREMIUM_EMOJI map, so
# an emoji from any other pack came back as OUR pack's version of that
# character (wrong emoji), and an emoji whose character is not in the
# map at all came back with no entity (plain Unicode, no premium).
# The button itself had the same loss twice over: build_custom_button_rows
# forced icon=PREMIUM_EMOJI["label"] on EVERY custom button.
# Fix: capture the incoming entities at creation time, store them per
# button (entities_json + icon columns), and re-apply them on tap and
# in the preview — the admin's original document_id wins over the
# 261-map on any overlap. Plain Unicode emojis in the 261-map still
# render premium via premium_entities_for, as before.
_RESENDABLE_ENTITY_TYPES = {
    "MessageEntityCustomEmoji": MessageEntityCustomEmoji,
    "MessageEntityBold": MessageEntityBold,
    "MessageEntityItalic": MessageEntityItalic,
    "MessageEntityCode": MessageEntityCode,
    "MessageEntityPre": MessageEntityPre,
    "MessageEntityTextUrl": MessageEntityTextUrl,
    "MessageEntityUnderline": MessageEntityUnderline,
    "MessageEntityStrike": MessageEntityStrike,
    "MessageEntitySpoiler": MessageEntitySpoiler,
}


def entity_to_dict(ent) -> dict | None:
    """A Telethon message entity as a JSON-able dict (UTF-16 offsets)."""
    name = type(ent).__name__
    if name not in _RESENDABLE_ENTITY_TYPES:
        return None
    d = {"type": name, "offset": int(ent.offset), "length": int(ent.length)}
    if name == "MessageEntityCustomEmoji":
        d["document_id"] = int(ent.document_id)
    elif name == "MessageEntityTextUrl":
        d["url"] = str(ent.url)
    elif name == "MessageEntityPre":
        d["language"] = str(getattr(ent, "language", "") or "")
    return d


def entity_from_dict(d: dict):
    """Rebuild a Telethon entity from an entity_to_dict dict."""
    cls = _RESENDABLE_ENTITY_TYPES.get(d.get("type", ""))
    if cls is None:
        return None
    if d["type"] == "MessageEntityCustomEmoji":
        return cls(int(d["offset"]), int(d["length"]), int(d["document_id"]))
    if d["type"] == "MessageEntityTextUrl":
        return cls(int(d["offset"]), int(d["length"]), str(d.get("url", "")))
    if d["type"] == "MessageEntityPre":
        return cls(int(d["offset"]), int(d["length"]), str(d.get("language", "")))
    return cls(int(d["offset"]), int(d["length"]))


def _utf16_to_char_index(text: str, utf16_offset: int) -> int:
    """Python char index for a UTF-16 code-unit offset in `text`."""
    used = 0
    for i, ch in enumerate(text):
        if used >= utf16_offset:
            return i
        used += _utf16_len(ch)
    return len(text)


def _char_to_utf16_offset(text: str, char_index: int) -> int:
    return _utf16_len(text[:char_index])


def extract_message_entities(event) -> list:
    """Custom-emoji (+ other re-sendable) entities from an incoming
    event, as dicts in the event's raw_text UTF-16 coordinates.
    Returns [] when the event carries no entities (plain text)."""
    msg = getattr(event, "message", None)
    ents = getattr(msg, "entities", None) if msg is not None else None
    if not ents:
        ents = getattr(event, "entities", None) or []
    out = []
    for ent in ents:
        d = entity_to_dict(ent)
        if d is not None:
            out.append(d)
    return out


def shift_entities(entities: list, delta_utf16: int, max_utf16: int | None = None) -> list:
    """Shift entity offsets by `delta_utf16` (negative = rebase into a
    substring), dropping entities that fall outside [0, max_utf16)."""
    out = []
    for d in entities:
        off = int(d["offset"]) + delta_utf16
        length = int(d["length"])
        if off < 0:
            continue
        if max_utf16 is not None:
            if off >= max_utf16:
                continue
            length = min(length, max_utf16 - off)
        if length <= 0:
            continue
        nd = dict(d)
        nd["offset"] = off
        nd["length"] = length
        out.append(nd)
    return out


def extract_entities_for_text(event, text: str) -> list:
    """Entities from `event`, rebased into `text` (a stripped slice of
    event.raw_text). Handles the leading whitespace `handle_admin_chat_state`
    strips off, so offsets line up with the stored text."""
    raw = event.raw_text or ""
    lead_chars = len(raw) - len(raw.lstrip())
    lead_utf16 = _utf16_len(raw[:lead_chars])
    return shift_entities(
        extract_message_entities(event), -lead_utf16, _utf16_len(text)
    )


def _align_raw_to_plain(raw: str, plain: str) -> list:
    """Map each raw char index to its plain char index (or None if the
    char was deleted by markdown parsing). `plain` is a subsequence of
    `raw` — tg_markdown.parse only deletes delimiter characters — so a
    greedy left-to-right alignment is exact."""
    mapping: list = [None] * len(raw)
    j = 0
    for i, ch in enumerate(raw):
        if j < len(plain) and ch == plain[j]:
            mapping[i] = j
            j += 1
    return mapping


def _remap_entities_through_markdown(raw_text: str, raw_entities: list) -> tuple[str, list]:
    """Run tg_markdown.parse on `raw_text` and remap `raw_entities`
    (UTF-16 offsets in raw_text) into the parsed plain text's
    coordinates. Markdown entities from the parse are merged in too,
    so **bold** / `code` / links typed by the admin survive as well."""
    plain, md_entities = tg_markdown.parse(raw_text)
    mapping = _align_raw_to_plain(raw_text, plain)
    remapped = []
    for d in raw_entities:
        start_char = _utf16_to_char_index(raw_text, int(d["offset"]))
        end_char = _utf16_to_char_index(raw_text, int(d["offset"]) + int(d["length"]))
        if start_char >= len(raw_text) or mapping[start_char] is None:
            continue
        plain_start = mapping[start_char]
        plain_end = plain_start
        for ci in range(start_char, end_char):
            if mapping[ci] is not None:
                plain_end = mapping[ci] + 1
        if plain_end <= plain_start:
            continue
        nd = dict(d)
        nd["offset"] = _char_to_utf16_offset(plain, plain_start)
        nd["length"] = _char_to_utf16_offset(plain, plain_end) - nd["offset"]
        remapped.append(nd)
    merged = list(remapped)
    seen = {
        (d["type"], d["offset"], d["length"], d.get("document_id"), d.get("url"))
        for d in merged
    }
    for ent in md_entities:
        d = entity_to_dict(ent)
        if d is None:
            continue
        key = (d["type"], d["offset"], d["length"], d.get("document_id"), d.get("url"))
        if key not in seen:
            seen.add(key)
            merged.append(d)
    merged.sort(key=lambda d: (d["offset"], d["length"]))
    return plain, merged


def _cover_leading_plus(text: str, entities: list) -> list:
    """Extend a MessageEntityCustomEmoji left by one UTF-16 unit when
    the character immediately before it is an uncovered '+'.

    Telegram inserts some custom emojis (e.g. the black-check badge)
    with a '+' in front of the underlying character; the sender's own
    client renders the badge over the '+', so the sender never sees
    it — but a re-send with the entity only on the underlying
    character exposes a literal '+' (live bug 2026-11-07: tap showed
    'So hello 😁+✔️' while the admin's own message showed no '+').
    Covering the '+' reproduces exactly what the sender saw. A '+'
    that is itself covered by another entity is left alone, and a '+'
    anywhere else is untouched. Trade-off, stated plainly: a '+'
    deliberately typed immediately before a custom emoji will also be
    hidden under that emoji — the same way the sender's client shows
    it — because the two cases are indistinguishable on the wire."""
    if not text or not entities:
        return entities
    covered = [
        (int(d["offset"]), int(d["offset"]) + int(d["length"]))
        for d in entities
    ]
    out = []
    for d in entities:
        nd = dict(d)
        if d.get("type") == "MessageEntityCustomEmoji":
            off = int(d["offset"])
            if off > 0:
                ci = _utf16_to_char_index(text, off)
                # '+' is one UTF-16 unit, so the char before the
                # entity sits at UTF-16 offset off - 1.
                if ci > 0 and text[ci - 1] == "+":
                    plus_off = off - 1
                    if not any(s <= plus_off < e for s, e in covered):
                        nd["offset"] = plus_off
                        nd["length"] = int(d["length"]) + 1
        out.append(nd)
    return out


def prepare_button_text(raw_text: str, raw_entities: list | None) -> tuple[str, list]:
    """What a custom button stores: the markdown-parsed plain text plus
    the admin's original entities remapped into it. Call this once, at
    creation time, with the entities exactly as the admin sent them.
    A custom emoji preceded by an uncovered '+' has its entity
    extended over the '+' (see _cover_leading_plus), so the tap shows
    what the admin saw instead of a literal '+'."""
    plain, entities = _remap_entities_through_markdown(
        raw_text, raw_entities or []
    )
    return plain, _cover_leading_plus(plain, entities)


def _entities_overlap(a: dict, b) -> bool:
    a_off, a_len = int(a["offset"]), int(a["length"])
    b_off, b_len = int(b.offset), int(b.length)
    return a_off < b_off + b_len and b_off < a_off + a_len


def render_button_message(text: str, stored_entities: list | None) -> tuple[str, list]:
    """Render a stored custom-button message for sending: the stored
    (admin's original) entities first, then premium_entities_for for
    any plain Unicode emoji in the premium map — stored entities win on
    any overlap, so an admin's own pack is never replaced by ours.
    Stored entities are normalised with _cover_leading_plus first, so
    buttons created before that fix (badge entity only on '✔️', with
    a literal '+' in front of it) also tap clean."""
    stored = _cover_leading_plus(text, list(stored_entities or []))
    entities = [e for e in (entity_from_dict(d) for d in stored) if e is not None]
    for extra in premium_entities_for(text):
        if not any(_entities_overlap(d, extra) for d in stored):
            entities.append(extra)
    entities.sort(key=lambda e: (e.offset, e.length))
    return text, entities


def button_icon_from_entities(entities: list | None) -> int | None:
    """Document ID of the first premium custom emoji in `entities`
    (the admin's own emoji), or None when there is none."""
    for d in entities or []:
        if d.get("type") == "MessageEntityCustomEmoji" and d.get("document_id"):
            return int(d["document_id"])
    return None


def render_premium_with_name(
    text: str, name: str, name_entities: list | None
) -> tuple[str, list]:
    """render_premium, plus the admin's ORIGINAL entities for `name`
    (a substring of the rendered text, e.g. the button name echoed in
    BUTTON NAME LOCKED) re-applied on top — originals win on overlap.

    render_premium alone maps by Unicode, so a 🌟 (or any premium
    emoji not in the map) renders as plain Unicode in the echo, and a
    mapped 👑 renders as our pack instead of the admin's own pack
    (live bug 2026-11-07: BUTTON NAME LOCKED showed a normal 🌟/👑).
    Only overlapping MessageEntityCustomEmoji entities are replaced;
    bold/code/etc. stay, because Telegram renders a custom emoji
    inside a bold span fine. Falls back to plain render_premium when
    the name is not found (e.g. markdown changed it) or has no
    entities."""
    plain, entities = render_premium(text)
    if not name or not name_entities:
        return plain, entities
    idx = plain.find(name)
    if idx < 0:
        return plain, entities
    shift = _utf16_len(plain[:idx])
    merged = list(entities)
    for d in name_entities:
        if d.get("type") != "MessageEntityCustomEmoji":
            continue
        nd = dict(d)
        nd["offset"] = int(nd["offset"]) + shift
        merged = [
            e
            for e in merged
            if not (
                type(e).__name__ == "MessageEntityCustomEmoji"
                and _entities_overlap(nd, e)
            )
        ]
        e = entity_from_dict(nd)
        if e is not None:
            merged.append(e)
    merged.sort(key=lambda e: (e.offset, e.length))
    return plain, merged


def button_name_render_entities(btn: dict) -> list[dict]:
    """Entities that render a stored button's NAME with the admin's
    own premium emoji. Prefers the stored name_entities; buttons
    created before those were stored only kept `icon` (the first
    custom emoji's document ID) — attach it to the LAST surrogate-pair
    emoji char in the name, which is where the admin's custom emoji
    sits in every live case so far ("Bak 👻", "Hello 👑", "Mishri 🌟"
    — the custom emoji is at the end of the name). Returns [] when
    the name has no custom emoji at all."""
    ents = btn.get("name_entities")
    if isinstance(ents, list) and ents:
        return [
            dict(d)
            for d in ents
            if isinstance(d, dict)
            and isinstance(d.get("offset"), int)
            and isinstance(d.get("length"), int)
        ]
    icon = btn.get("icon")
    if not isinstance(icon, int) or icon <= 0:
        return []
    name = btn.get("name") or ""
    for i in range(len(name) - 1, -1, -1):
        if _utf16_len(name[i]) == 2:
            return [
                {
                    "type": "MessageEntityCustomEmoji",
                    "offset": _utf16_len(name[:i]),
                    "length": 2,
                    "document_id": icon,
                }
            ]
    return []


def _shift_and_merge_entities(base_entities, plain, needle, needle_entities, start=0):
    """Re-apply `needle_entities` (UTF-16 coords inside `needle`) onto
    `plain` at the needle's first occurrence at/after char `start`.
    Returns (merged_entities, end_char_index). Originals replace map
    entities on overlap; entities falling outside the needle (e.g. a
    truncated preview) are dropped."""
    if not needle or not needle_entities:
        return list(base_entities), start
    idx = plain.find(needle, start)
    if idx < 0:
        return list(base_entities), start
    shift = _utf16_len(plain[:idx])
    needle_end = shift + _utf16_len(needle)
    out = list(base_entities)
    for d in needle_entities:
        nd = dict(d)
        nd["offset"] = int(nd["offset"]) + shift
        nd["length"] = int(nd["length"])
        if nd["offset"] < shift or nd["offset"] + nd["length"] > needle_end:
            continue
        out = [
            e
            for e in out
            if not (
                type(e).__name__ == "MessageEntityCustomEmoji"
                and _entities_overlap(nd, e)
            )
        ]
        e = entity_from_dict(nd)
        if e is not None:
            out.append(e)
    out.sort(key=lambda e: (e.offset, e.length))
    return out, idx + len(needle)


def _shift_entity_objects(entities, delta_utf16: int) -> list:
    """Shift entity objects' offsets by `delta_utf16` (composing two
    rendered parts into one message)."""
    out = []
    for e in entities:
        d = entity_to_dict(e)
        if d is None:
            continue
        d["offset"] = int(d["offset"]) + delta_utf16
        rebuilt = entity_from_dict(d)
        if rebuilt is not None:
            out.append(rebuilt)
    return out


def render_text_with_button_entities(text: str, btn: dict, preview: str | None = None) -> tuple[str, list]:
    """render_premium(text), then re-apply a stored button's name
    entities (at the name) and its first message's entities (at the
    preview — defaulting to the full first message, or the given
    preview substring). Originals win on overlap, like
    render_premium_with_name. Use this anywhere a stored button's
    name/message is echoed in a normal message (delete confirm,
    list lines) — render_premium alone would show the custom
    emoji's alt character as plain Unicode."""
    plain, entities = render_premium(text)
    entities, pos = _shift_and_merge_entities(
        entities, plain, btn.get("name") or "", button_name_render_entities(btn), 0
    )
    first = get_button_messages(btn)[0]
    preview_text = preview if preview is not None else first["text"]
    preview_ents = shift_entities(
        first.get("entities") or [], 0, _utf16_len(preview_text)
    )
    entities, _ = _shift_and_merge_entities(
        entities, plain, preview_text, preview_ents, pos
    )
    return plain, entities


def _apply_stored_button_entities(plain, entities, buttons) -> list:
    """Re-apply each stored button's name + first-message-preview
    entities onto `plain` (already rendered by render_premium).
    Buttons are matched in order, so repeated text can't attach to
    the wrong button. The preview is the 40-char form the Manage
    list and /listbuttons show."""
    pos = 0
    for btn in buttons:
        preview = btn["text"].replace("\n", " ")[:40]
        entities, pos = _shift_and_merge_entities(
            entities, plain, btn.get("name") or "", button_name_render_entities(btn), pos
        )
        first = get_button_messages(btn)[0]
        preview_ents = shift_entities(
            first.get("entities") or [], 0, _utf16_len(preview)
        )
        entities, pos = _shift_and_merge_entities(
            entities, plain, preview, preview_ents, pos
        )
    return entities


def preview_custom_button_multi(name: str, colour: str, messages) -> tuple[str, list]:
    """The cb_confirm preview for a button with one or more messages,
    rendered on the SAME path as the tap: header via render_premium,
    each message via render_button_message, entities shifted into
    place. Preview and tap can no longer diverge. With exactly one
    message the text is identical to preview_custom_button's old
    layout (header + message, no label), so the single-message
    preview is unchanged. `messages` are (text, entities) pairs or
    (text, entities, media) triples or {"text","entities","media"}
    dicts; a media message shows its tag (🎬 Video / 🖼 Photo / 📁 File
    / 🎵 Audio / 🎙 Voice / ✨ Sticker / 🎞 GIF) after its caption
    (or alone when there is no caption)."""
    norm = []
    for m in (messages or []):
        if isinstance(m, dict):
            norm.append(
                (
                    m.get("text") or "",
                    m.get("entities") or [],
                    _clean_button_media(m.get("media")),
                )
            )
        elif isinstance(m, (list, tuple)):
            norm.append(
                (
                    m[0] or "",
                    m[1] if len(m) > 1 else [],
                    _clean_button_media(m[2]) if len(m) > 2 else None,
                )
            )
    msgs = [(t, e, md) for (t, e, md) in norm if t or md]
    if not msgs:
        msgs = [("", [], None)]
    header = (
        f"{admin_header('🔘 PREVIEW MESSAGE BUTTON', 'STEP 4/4: CONFIRM')}\n\n"
        f"**Button** — `{name}`\n"
        f"**Colour** — `{colour}`\n"
    )
    if len(msgs) == 1:
        header += "💬 **Tap karne par ye message dikhega:**\n"
    else:
        header += (
            f"💬 **Tap karne par ye {len(msgs)} messages dikhenge (is order me):**\n"
        )
    header_plain, header_ents = render_premium(header)
    plain = header_plain
    all_dicts = [d for d in (entity_to_dict(e) for e in header_ents) if d is not None]
    for i, (text, entities, media) in enumerate(msgs):
        btn_plain, btn_ents = render_button_message(text, entities)
        if media is not None:
            # Tag goes AFTER the caption, so the caption's entity
            # offsets stay valid.
            tag = _media_tag(media)
            btn_plain = (btn_plain + "\n" + tag) if btn_plain else tag
        if len(msgs) > 1:
            plain += f"\n\n💬 Message {i + 1}:\n"
        shift = _utf16_len(plain)
        plain += btn_plain
        for d in (entity_to_dict(e) for e in btn_ents):
            if d is None:
                continue
            nd = dict(d)
            nd["offset"] = int(nd["offset"]) + shift
            all_dicts.append(nd)
    all_dicts.sort(key=lambda d: (d["offset"], d["length"]))
    return plain, [
        e for e in (entity_from_dict(d) for d in all_dicts) if e is not None
    ]


def preview_custom_button(name: str, colour: str, text: str, entities: list | None) -> tuple[str, list]:
    """Single-message preview — the multi preview with one message."""
    return preview_custom_button_multi(name, colour, [(text, entities)])


def pipe_part_starts(arg: str) -> list:
    """Char start index of each `|`-separated part of `arg`, so
    entities captured on the whole message can be rebased into the
    name / text part a /createbutton arg refers to."""
    parts = arg.split("|")
    starts: list = []
    pos = 0
    for part in parts:
        stripped = part.strip()
        start = arg.find(stripped, pos) if stripped else pos
        starts.append(start)
        pos = start + len(stripped)
    return starts


def parse_admin_ids(env_string):
    ids = []
    for uid in env_string.split(","):
        uid = uid.strip()
        if uid.lstrip("-").isdigit():
            ids.append(int(uid))
    return ids


ROOT_ADMINS = parse_admin_ids(os.environ.get("ADMIN_IDS", "0"))
ADMIN_IDS = list(ROOT_ADMINS)

# ------------------ DATABASE & STATE ------------------
DB_PATH = Path("bot_data.db")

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
# - mysql-connector-python connection POOL (2 warm connections):
#   every call site borrows one per operation, so without a pool
#   each tiny query would pay a fresh TCP + auth round trip to
#   Hostinger (Render -> Hostinger is a network hop; measured
#   ~0.3-0.65s RTT from this VM, ~1.8s per fresh connection). The
#   pool keeps connections warm; pool_reset_session is OFF because
#   the reset costs an extra ~1.5s per borrow on this link and the
#   code never leaves session state behind. Pool size 2 is already
#   spare: all DB access runs on the single-threaded asyncio event
#   loop, so at most one connection is ever borrowed at a time.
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
        "tier TEXT DEFAULT 'none') "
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


def _get_mysql_pool():
    global _MYSQL_POOL, _MYSQL_POOL_AUTOCOMMIT
    if _MYSQL_POOL is None:
        import mysql.connector.pooling as _pooling

        _MYSQL_POOL = _pooling.MySQLConnectionPool(
            pool_name="sigma_bro",
            pool_size=2,
            pool_reset_session=False,
            **_mysql_config(),
        )
        _MYSQL_POOL_AUTOCOMMIT = bool(_mysql_config().get("autocommit", False))
    return _MYSQL_POOL


def _reset_mysql_pool() -> None:
    """Drop the cached pool (tests only — forces a fresh pool, e.g.
    after the MYSQL_* env vars change)."""
    global _MYSQL_POOL, _MYSQL_POOL_AUTOCOMMIT
    _MYSQL_POOL = None
    _MYSQL_POOL_AUTOCOMMIT = None
    # ids of underlying connections may be reused after the old pool
    # is garbage-collected; forget which ones got the long timeout.
    _MYSQL_SESSION_CONFIGURED.clear()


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
            if exc.errno in self._GONE_AWAY:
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
            if exc.errno in self._GONE_AWAY:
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

    def __init__(self, cnx):
        self._cnx = cnx
        _configure_mysql_session(cnx)

    def _reacquire(self):
        try:
            self._cnx.close()
        except Exception:
            pass
        self._cnx = _get_mysql_pool().get_connection()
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

    def commit(self):
        self._cnx.commit()

    def rollback(self):
        self._cnx.rollback()

    def close(self):
        self._cnx.close()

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
            self._cnx.close()
        return False


def get_connection():
    """Open a DB connection: MySQL (pooled) when MYSQL_* is set,
    else SQLite on DB_PATH exactly as before. Every call site uses
    `with get_connection() as conn:`; in SQLite mode the returned
    object is a plain sqlite3 connection, in MySQL mode it is a
    _MySQLConnection with the same API."""
    if mysql_enabled():
        # Connect-time stalls happen on this link (read timeouts
        # during the handshake); retry once with a fresh pool before
        # giving up. Retrying a *connect* is always safe — unlike
        # retrying a query, nothing has executed yet.
        try:
            return _MySQLConnection(_get_mysql_pool().get_connection())
        except Exception:
            import mysql.connector as _mc

            _reset_mysql_pool()
            try:
                return _MySQLConnection(_get_mysql_pool().get_connection())
            except _mc.errors.Error:
                raise
    return sqlite3.connect(str(DB_PATH))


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

tracked_users: dict[int, int] = {}
blocked_users: set[int] = set()
banned_users: set[int] = set()
user_join_dates: dict[int, str] = {}
user_meta: dict[int, dict] = {}  # {uid: {"referred_by": int, "referrals": int, "last_seen": str, "vip": int, "tier": str}}
saved_messages: dict[int, dict] = {}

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
    meta = user_meta.setdefault(
        uid,
        {"referred_by": 0, "referrals": 0, "last_seen": "Unknown", "vip": 0},
    )
    meta["tier"] = tier
    meta["vip"] = 1 if tier == "diamond" else 0
    save_user(
        uid,
        tracked_users.get(uid, 0),
        blocked=(uid in blocked_users),
    )
    return meta

welcome_enabled = True
animations_enabled = True
maintenance_mode = False
broadcast_cancel_flag = False
bot_username_cache = ""

# Default "👇" रखा है जैसा तेरे इस कोड में था (Admin Panel से बदल भी सकते हो)
user_menu_text = "👇"
support_username = "@SAHILOFFICIAL_0"
force_channels: list[str] = []  # Supports multiple channels!
banner_config = {"msg_id": 0, "chat_id": 0}
click_stats = {"support": 0, "vip_profile": 0}
anim_style = "royal_gold"  # royal_gold | cyberpunk | matrix | quantum | stealth

recently_welcomed: set[int] = set()
user_chat_state: dict[int, bool] = {}
admin_chat_state: dict[int, dict] = {}
auto_replies: dict[str, str] = {}
custom_buttons: dict[int, dict] = {}  # {id: {"name","text","style","created_by","created_at"}}
# Per-button colours, chosen by the admin at creation time.
# Telegram inline style names: blue -> primary, green -> success,
# red -> danger, grey -> None (the default grey button).
BUTTON_STYLE_BY_COLOUR: dict[str, str | None] = {
    "blue": "primary",
    "green": "success",
    "red": "danger",
    "grey": None,
}
VALID_COLOUR_NAMES = ("blue", "green", "red", "grey")
admin_msg_map: dict[tuple, list] = {}
rate_limit_bucket: dict[int, list[float]] = {}  # Anti-flood tracking

# Bare labels (typed) + emoji-prefixed labels (tapped on the reply
# keyboard, which now carries a Unicode emoji per button). Both must
# stay in sync with get_admin_keyboard() / send_user_menu().
ADMIN_KB_LABELS = {
    "stats", "status", "broadcast", "send message",
    "set sequence", "menu & banner",
    "force join", "auto-replies", "manage admins", "toggle welcome",
    "backup", "restore", "cleanup", "find user", "maintenance",
    "anim theme", "panel", "menu", "admin",
    "📊 stats", "📈 status", "📣 broadcast", "✉️ send message",
    "🎬 set sequence", "🖼️ menu & banner",
    "🔗 force join", "💬 auto-replies", "👑 manage admins",
    "👋 toggle welcome",
    "💾 backup", "🔄 restore", "🧹 cleanup", "🔍 find user",
    "🛠️ maintenance", "🎨 anim theme",
}

HOME_BACK_ROW = [
    ibtn("Console Home", data=b"adm_home", icon=PREMIUM_EMOJI["left"]),
    ibtn("Dismiss", data=b"adm_cancel", icon=PREMIUM_EMOJI["cross"]),
]
CANCEL_BTN = [
    [
        ibtn("Back to Console", data=b"adm_home", icon=PREMIUM_EMOJI["left"]),
        ibtn("Cancel", data=b"adm_cancel", icon=PREMIUM_EMOJI["cross"]),
    ]
]
SPINNER_FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]


# ------------------ LUXURY UI BOX & PROGRESS HELPERS ------------------
def ui_header(title: str, subtitle: str = "PROBOT-X LUXURY SUITE") -> str:
    return (
        f"╭━━━✦ **💎 {title}** ✦━━━╮\n"
        f"┆  *{subtitle}*\n"
        f"╰━━━━━━━━━━━━━━━━━━━━━━━╯"
    )


def ui_divider() -> str:
    return "━━━━━━━━━━━━━━━━━━━━━━━"


# ------------------ ADMIN CONSOLE DESIGN SYSTEM ------------------
# ONE look for every admin screen (2026-11-07 admin UI upgrade):
# slim header, light section labels, bullet key-value rows, thin
# rules. The old heavy ASCII boxes (╭━━━✦ ... ┏━━━ ... ┗━━━)
# rendered noisy on phone screens. ui_header() is left untouched —
# user-facing screens still use it; only admin screens use these.
ADMIN_RULE = "─────────────────────"


def admin_header(title: str, subtitle: str = "") -> str:
    """Slim admin header: bold title, small subtitle, thin rule."""
    head = f"**{title}**"
    if subtitle:
        head += f"\n*{subtitle}*"
    return f"{head}\n{ADMIN_RULE}"


def admin_section(label: str, rows: list[str]) -> str:
    """A labelled section of bullet rows, e.g.
    **👥 AUDIENCE**
    • Total Peers — `4,884`
    Rows are pre-formatted strings (label + value)."""
    return f"**{label}**\n" + "\n".join(f"• {r}" for r in rows)


def admin_empty(text: str) -> str:
    """Standard empty state for admin lists."""
    return f"📭 *{text}*"


def make_bar(pct: int, length: int = 10, style: str = "modern") -> str:
    pct = max(0, min(100, pct))
    filled = int((pct / 100) * length)
    if style == "gold":
        return "▰" * filled + "▱" * (length - filled)
    elif style == "dots":
        return "⬤" * filled + "○" * (length - filled)
    return "█" * filled + "░" * (length - filled)


def get_uptime():
    seconds = int(time.time() - START_TIME)
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if days > 0:
        return f"{days}d {hours}h {minutes}m"
    elif hours > 0:
        return f"{hours}h {minutes}m {seconds}s"
    return f"{minutes}m {seconds}s"


def format_eta(seconds: float) -> str:
    if seconds <= 0 or seconds > 86400:
        return "Calculating..."
    m, s = divmod(int(seconds), 60)
    if m > 0:
        return f"{m}m {s}s"
    return f"{s}s"


def check_rate_limit(uid: int, max_events: int = 7, window: float = 4.0) -> bool:
    """Returns True if user is flooding and should be throttled."""
    if uid in ADMIN_IDS:
        return False
    now = time.time()
    history = [t for t in rate_limit_bucket.get(uid, []) if now - t < window]
    history.append(now)
    rate_limit_bucket[uid] = history
    # Prune stale buckets so the dict cannot grow forever as new
    # users arrive (previously entries were never removed).
    if len(rate_limit_bucket) > 1000:
        for old_uid in [
            u for u, h in rate_limit_bucket.items() if not h or now - h[-1] >= window
        ]:
            rate_limit_bucket.pop(old_uid, None)
    return len(history) > max_events


# ------------------ ANIMATION ENGINE ------------------
async def play_animation(
    event_or_msg,
    frames: list[tuple[str, float]],
    is_edit: bool = False,
    use_reply: bool = True,
):
    """Plays a multi-frame animation smoothly with FloodWait protection."""
    if is_edit:
        msg = event_or_msg
    else:
        msg = await (
            event_or_msg.reply(frames[0][0])
            if use_reply
            else event_or_msg.respond(frames[0][0])
        )

    if not animations_enabled or anim_style == "stealth":
        return msg

    start_idx = 0 if is_edit else 1
    for i in range(start_idx, len(frames)):
        text_frame, delay = frames[i]
        await asyncio.sleep(delay)
        try:
            await msg.edit(text_frame)
        except FloodWaitError as e:
            await asyncio.sleep(min(e.seconds, 2))
        except Exception:
            pass
    return msg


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


def load_from_db():
    global tracked_users, blocked_users, banned_users, user_join_dates, user_meta, saved_messages
    global welcome_enabled, animations_enabled, maintenance_mode, user_menu_text, support_username
    global force_channels, banner_config, click_stats, anim_style, auto_replies, ADMIN_IDS
    global custom_buttons

    with get_connection() as conn:
        cur = conn.cursor()

        cur.execute("SELECT user_id FROM admins")
        for (uid,) in cur.fetchall():
            if uid not in ADMIN_IDS:
                ADMIN_IDS.append(uid)

        cur.execute("SELECT user_id FROM banned")
        for (uid,) in cur.fetchall():
            banned_users.add(uid)

        _user_cols = table_columns(conn, "users")
        _has_tier = "tier" in _user_cols
        cur.execute(
            "SELECT user_id, access_hash, blocked, joined_date, referred_by, referrals, last_seen, vip "
            + (", tier " if _has_tier else ", 'none' ")
            + "FROM users"
        )
        for uid, hsh, blk, jdate, ref_by, refs, lseen, vip_flag, tier_val in cur.fetchall():
            tracked_users[uid] = hsh
            if jdate:
                user_join_dates[uid] = jdate[:10]
            if blk:
                blocked_users.add(uid)
            _tier = tier_val if isinstance(tier_val, str) and tier_val in VIP_TIERS else None
            # Migration: the tier column defaults to 'none' on old
            # rows, so vip=1 must win over a mere default 'none'
            # (an explicit tier is always kept in sync with vip by
            # set_user_tier, so vip=1 + tier='none' can only be an
            # old row that has never been tiered).
            if _tier is None or (_tier == "none" and vip_flag):
                _tier = "diamond" if vip_flag else "none"
            user_meta[uid] = {
                "referred_by": ref_by or 0,
                "referrals": refs or 0,
                "last_seen": lseen or (jdate[:10] if jdate else "Unknown"),
                "vip": int(vip_flag or 0),
                "tier": _tier if _tier is not None else ("diamond" if vip_flag else "none"),
            }

        cur.execute("SELECT step, msg_type, text, msg_id, from_chat FROM messages")
        for step, mtype, text, mid, fchat in cur.fetchall():
            saved_messages[step] = {
                "type": mtype,
                "text": text,
                "msg_id": mid,
                "from_chat": fchat,
            }

        cur.execute("SELECT `key`, value FROM settings")
        for k, v in cur.fetchall():
            if k == "welcome_enabled":
                welcome_enabled = v == "1"
            elif k == "animations_enabled":
                animations_enabled = v == "1"
            elif k == "maintenance_mode":
                maintenance_mode = v == "1"
            elif k == "user_menu_text":
                user_menu_text = v
            elif k == "support_username":
                support_username = v
            elif k == "anim_style":
                if v in ("royal_gold", "cyberpunk", "matrix", "quantum", "stealth"):
                    anim_style = v
            elif k == "force_channel":
                if v:
                    try:
                        parsed = json.loads(v)
                        if isinstance(parsed, list):
                            force_channels = [str(x).lstrip("@") for x in parsed if x]
                        else:
                            force_channels = [str(v).lstrip("@")]
                    except Exception:
                        force_channels = [
                            ch.strip().lstrip("@") for ch in v.split(",") if ch.strip()
                        ]
                else:
                    force_channels = []
            elif k == "banner_config":
                try:
                    banner_config = json.loads(v)
                except Exception:
                    pass
            elif k == "click_stats":
                try:
                    loaded_stats = json.loads(v)
                    # Only keep keys this version still tracks; old
                    # hack/prediction counters from pre-removal backups
                    # are dropped instead of resurrecting dead modules.
                    click_stats.update(
                        {
                            key: val
                            for key, val in loaded_stats.items()
                            if key in click_stats
                        }
                    )
                except Exception:
                    pass

        cur.execute("SELECT keyword, response FROM auto_replies")
        for kw, resp in cur.fetchall():
            auto_replies[kw] = resp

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
        custom_buttons.clear()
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
            custom_buttons[bid] = {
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
                if mbid not in custom_buttons:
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
        for bid, btn in custom_buttons.items():
            btn["messages"] = grouped_messages.get(bid) or [
                {
                    "text": btn["text"],
                    "entities": btn.get("entities") or [],
                    "media": None,
                }
            ]

    logger.info(
        f"Loaded {len(tracked_users)} users, {len(auto_replies)} auto-replies, {len(ADMIN_IDS)} admins."
    )


def save_user(uid: int, access_hash: int, blocked: bool = False):
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    jdate = user_join_dates.get(uid) or now_str[:10]
    user_join_dates[uid] = jdate
    meta = user_meta.setdefault(
        uid, {"referred_by": 0, "referrals": 0, "last_seen": now_str, "vip": 0}
    )
    meta["last_seen"] = now_str
    # The tier is the source of truth; the legacy vip column stays
    # 1 for diamond so old backups/code keep working.
    tier = normalise_user_tier(meta)
    meta["tier"] = tier
    vip_flag = 1 if tier == "diamond" else 0
    meta["vip"] = vip_flag
    with get_connection() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO users 
               (user_id, access_hash, blocked, joined_date, referred_by, referrals, last_seen, vip, tier)
               VALUES (?,?,?,?,?,?,?,?,?)""",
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
            ),
        )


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
    click_stats[key] = click_stats.get(key, 0) + 1
    set_setting("click_stats", json.dumps(click_stats))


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


# ------------------ SUPPORT TICKETS ------------------
# Contact Support works as a ticket system (2026-11-07): every user
# gets ONE open ticket at a time. A tap on Contact Support or a first
# DM opens (or reuses) it; every user/admin message in the ticket is
# stored, admins see "Ticket #N" on the intercept card and in the
# Tickets list, and closing it notifies the user. A later DM opens a
# NEW ticket. All helpers are plain SQLite — no Telegram needed.
def _ticket_now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _ticket_row_to_dict(row) -> dict:
    return {
        "id": int(row[0]),
        "user_id": int(row[1]),
        "status": str(row[2] or "open"),
        "created_at": str(row[3] or ""),
        "closed_at": str(row[4] or "") if row[4] else "",
        "last_message_at": str(row[5] or "") if row[5] else "",
    }


def get_open_ticket(user_id: int) -> dict | None:
    """The user's open ticket, if any — one open ticket per user."""
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT id, user_id, status, created_at, closed_at, last_message_at "
                "FROM support_tickets WHERE user_id=? AND status='open' "
                "ORDER BY id DESC LIMIT 1",
                (int(user_id),),
            ).fetchone()
    except Exception:
        return None
    return _ticket_row_to_dict(row) if row else None


def get_ticket(ticket_id: int) -> dict | None:
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT id, user_id, status, created_at, closed_at, last_message_at "
                "FROM support_tickets WHERE id=?",
                (int(ticket_id),),
            ).fetchone()
    except Exception:
        return None
    return _ticket_row_to_dict(row) if row else None


def list_tickets(status: str | None = None) -> list[dict]:
    """All tickets — open first, then closed, newest first. With a
    status, only that status."""
    try:
        with get_connection() as conn:
            if status:
                rows = conn.execute(
                    "SELECT id, user_id, status, created_at, closed_at, last_message_at "
                    "FROM support_tickets WHERE status=? ORDER BY id DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, user_id, status, created_at, closed_at, last_message_at "
                    "FROM support_tickets ORDER BY "
                    "CASE status WHEN 'open' THEN 0 ELSE 1 END, id DESC"
                ).fetchall()
    except Exception:
        return []
    return [_ticket_row_to_dict(r) for r in rows]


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


def create_ticket(user_id: int) -> tuple[dict, bool]:
    """Open a ticket for the user — or reuse their open one.
    Returns (ticket, created_now)."""
    existing = get_open_ticket(user_id)
    if existing:
        return existing, False
    now = _ticket_now()
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO support_tickets "
            "(user_id, status, created_at, last_message_at) "
            "VALUES (?, 'open', ?, ?)",
            (int(user_id), now, now),
        )
        ticket_id = cur.lastrowid
    ticket = get_ticket(ticket_id)
    return ticket, True


def add_ticket_message(ticket_id: int, sender: str, text: str) -> None:
    """Store one message on a ticket and bump last_message_at."""
    sender = "admin" if sender == "admin" else "user"
    now = _ticket_now()
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO support_ticket_messages "
            "(ticket_id, sender, text, created_at) VALUES (?,?,?,?)",
            (int(ticket_id), sender, str(text or ""), now),
        )
        conn.execute(
            "UPDATE support_tickets SET last_message_at=? WHERE id=?",
            (now, int(ticket_id)),
        )


def close_ticket(ticket_id: int) -> dict | None:
    """Close a ticket (sets status + closed_at). Returns the ticket,
    or None when it does not exist."""
    ticket = get_ticket(ticket_id)
    if not ticket:
        return None
    now = _ticket_now()
    with get_connection() as conn:
        conn.execute(
            "UPDATE support_tickets SET status='closed', closed_at=? WHERE id=?",
            (now, int(ticket_id)),
        )
    ticket["status"] = "closed"
    ticket["closed_at"] = now
    return ticket


def reopen_ticket(ticket_id: int) -> dict | None:
    """Reopen a closed ticket. Returns the ticket, or None when it
    does not exist."""
    ticket = get_ticket(ticket_id)
    if not ticket:
        return None
    now = _ticket_now()
    with get_connection() as conn:
        conn.execute(
            "UPDATE support_tickets SET status='open', closed_at=NULL, "
            "last_message_at=? WHERE id=?",
            (now, int(ticket_id)),
        )
    ticket["status"] = "open"
    ticket["closed_at"] = ""
    ticket["last_message_at"] = now
    return ticket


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


def build_tickets_payload() -> tuple[str, list]:
    """Admin Tickets list: open tickets first, then closed, newest
    first. Each row opens that ticket's detail."""
    tickets = list_tickets()
    open_n = sum(1 for t in tickets if t["status"] == "open")
    text = (
        f"{admin_header('🎫 SUPPORT TICKETS', 'CONTACT SUPPORT')}\n\n"
        f"**Open** — `{open_n}` · **Total** — `{len(tickets)}`\n\n"
    )
    if not tickets:
        text += admin_empty("Abhi koi ticket nahi hai.")
        return text, [HOME_BACK_ROW]
    lines = []
    btns = []
    for t in tickets:
        mark = "🟢 OPEN" if t["status"] == "open" else "🔴 CLOSED"
        lines.append(
            f"• `#{t['id']}` — `{t['user_id']}` · {mark} · `{t['created_at']}`"
        )
        btns.append(
            [
                ibtn(
                    f"#{t['id']} • {t['user_id']} • {t['status'].upper()}",
                    data=f"adm_ticket_{t['id']}".encode(),
                    style="primary" if t["status"] == "open" else None,
                    icon=PREMIUM_EMOJI["chat"],
                )
            ]
        )
    text += "\n".join(lines)
    btns.append(HOME_BACK_ROW)
    return text, btns


def build_ticket_detail_payload(ticket_id: int) -> tuple[str, list]:
    """One ticket's detail: user, status, last messages, and
    Close / Reopen / Quick Reply / back-to-list actions."""
    ticket = get_ticket(ticket_id)
    if not ticket:
        return "⚠️ *Ticket nahi mila.*", [HOME_BACK_ROW]
    mark = "🟢 OPEN" if ticket["status"] == "open" else "🔴 CLOSED"
    rows = [
        f"Ticket — `#{ticket['id']}` · {mark}",
        f"User — `{ticket['user_id']}`",
        f"Khula — `{ticket['created_at']}`",
    ]
    if ticket["status"] == "closed":
        rows.append(f"Band — `{ticket['closed_at']}`")
    text = (
        f"{admin_header('🎫 SUPPORT TICKET', 'TICKET #' + str(ticket['id']))}\n\n"
        + admin_section("🎫 TICKET", rows)
        + "\n"
    )
    msgs = get_ticket_messages(ticket_id)[-10:]
    if msgs:
        text += "\n**💬 Messages:**\n"
        for m in msgs:
            who = "👤 User" if m["sender"] == "user" else "👑 Admin"
            preview = m["text"].replace("\n", " ")
            if len(preview) > 120:
                preview = preview[:117] + "..."
            text += f"• *{who}:* {preview}\n"
    else:
        text += "\n" + admin_empty("Is ticket me abhi koi message nahi hai.") + "\n"
    btns = []
    if ticket["status"] == "open":
        btns.append(
            [
                ibtn(
                    "Close Ticket",
                    data=f"adm_close_ticket_{ticket['id']}".encode(),
                    style="danger",
                    icon=PREMIUM_EMOJI["lock"],
                )
            ]
        )
    else:
        btns.append(
            [
                ibtn(
                    "Reopen Ticket",
                    data=f"adm_reopen_ticket_{ticket['id']}".encode(),
                    style="success",
                    icon=PREMIUM_EMOJI["unlock"],
                )
            ]
        )
    btns.append(
        [
            ibtn(
                "Quick Reply",
                data=f"adm_quickdm_{ticket['user_id']}".encode(),
                style="primary",
                icon=PREMIUM_EMOJI["mail"],
            ),
            ibtn(
                "Back to Tickets",
                data=b"adm_open_tickets",
                icon=PREMIUM_EMOJI["chat"],
            ),
        ]
    )
    btns.append(HOME_BACK_ROW)
    return text, btns


def build_intercept_caption(
    name: str,
    user_id: int,
    tier,
    auto_replied: bool,
    raw_text: str,
    ticket: dict | None,
) -> str:
    """The admin intercept card for a user message — with the ticket
    number in the header so admins always know which ticket it is.
    `tier` is a tier name ("none"/"silver"/"gold"/"diamond"); a
    legacy True/False reads as diamond/none."""
    if tier is True:
        tier = "diamond"
    elif tier is False or tier is None:
        tier = "none"
    ticket_line = ""
    if ticket:
        ticket_line = (
            f"🎫 **Ticket #{ticket['id']}** • "
            f"`{ticket['status'].upper()}`\n\n"
        )
    # NOTE: the `🆔 `id`` line below is load-bearing — an admin
    # replying to this card is routed back to the user by matching
    # that exact pattern. Do not reword it.
    sender_rows = [
        f"From — [{name}](tg://user?id={user_id})",
        f"🆔 `{user_id}`",
    ]
    if tier != "none":
        sender_rows.append(f"Tier — `{VIP_TIER_LABELS.get(tier, tier)}`")
    if auto_replied:
        sender_rows.append("AI Status — `Auto-Replied`")
    caption = (
        f"{admin_header('🎧 CONCIERGE INTERCEPT', 'INCOMING USER TRANSMISSION')}\n\n"
        f"{ticket_line}"
        + admin_section("👤 SENDER", sender_rows)
    )
    if raw_text:
        caption += f"\n\n💬 **Message:**\n> {raw_text}"
    caption += "\n\n👇 *(Reply directly to this card or use quick actions)*"
    return caption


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
    db_admins = [a for a in ADMIN_IDS if a not in ROOT_ADMINS]
    return {
        "tracked": tracked_users,
        "blocked": list(blocked_users),
        "banned": list(banned_users),
        "join_dates": user_join_dates,
        "user_meta": {str(k): v for k, v in user_meta.items()},
        "messages": {str(k): v for k, v in saved_messages.items()},
        "welcome": welcome_enabled,
        "animations_enabled": animations_enabled,
        "maintenance_mode": maintenance_mode,
        "anim_style": anim_style,
        "user_menu_text": user_menu_text,
        "support_username": support_username,
        "force_channel": json.dumps(force_channels),
        "banner_config": banner_config,
        "click_stats": click_stats,
        "auto_replies": auto_replies,
        "custom_buttons": list_custom_buttons(),
        "button_click_events": list_button_click_events(),
        "uid_submissions": list_uid_submissions(),
        "support_tickets": list_support_tickets(),
        "db_admins": db_admins,
    }


# ------------------ CUSTOM MESSAGE BUTTONS ------------------
# NEW system (2026-11-07): admin-created inline MESSAGE buttons.
# Tapping one shows that button's own stored text to the user —
# nothing is forwarded, no URL, no web app. This is NOT the removed
# forward system: the message text lives in the custom_buttons table,
# written by the admin at creation time. Button names keep any emoji
# the admin typed (premium or Unicode) — names are never stripped.
def validate_button_colour(colour: str | None) -> str | None:
    """Normalised colour name ('blue'/'green'/'red'/'grey') or None."""
    if colour is None:
        return None
    cleaned = str(colour).strip().lower()
    return cleaned if cleaned in VALID_COLOUR_NAMES else None


def parse_createbutton_args(arg_text: str) -> tuple[str, list, str]:
    """Parse `/createbutton <name> | <msg1> [| <msg2> ...] [| colour]`.

    Returns (name, [messages...], style). Every pipe part after the
    name is a message, in order, except a trailing colour word
    (blue/green/red/grey) — a trailing word that is not a colour is
    a message, not an error. Colour defaults to 'blue'. Raises
    ValueError with a user-facing message on bad input."""
    parts = [p.strip() for p in (arg_text or "").split("|")]
    if len(parts) < 2 or not parts[0]:
        raise ValueError(
            "❌ Format: `/createbutton <name> | <message text>` — "
            "optional `| blue|green|red|grey` at the end, aur zyada "
            "messages ke liye `| <message 2> | <message 3>`."
        )
    name = parts[0]
    if len(name) > 30:
        raise ValueError("❌ Button name 30 characters se zyada nahi ho sakta.")
    rest = parts[1:]
    style = "blue"
    if len(rest) >= 2 and validate_button_colour(rest[-1]) is not None:
        style = validate_button_colour(rest[-1])
        rest = rest[:-1]
    texts = rest
    for text in texts:
        if not text:
            raise ValueError("❌ Koi message khaali nahi ho sakta.")
        if len(text) > 4000:
            raise ValueError("❌ Message text 4000 characters se zyada nahi ho sakta.")
    return name, texts, style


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

# Caption rules per kind (Telegram Bot API / MTProto): voice notes
# and stickers take no caption; everything else does.
_MEDIA_KINDS_WITHOUT_CAPTION = ("voice", "sticker")

_MEDIA_TAGS = {
    "video": "🎬 Video",
    "photo": "🖼 Photo",
    "document": "📁 File",
    "audio": "🎵 Audio",
    "voice": "🎙 Voice",
    "sticker": "✨ Sticker",
    "gif": "🎞 GIF",
}


def _media_tag(media) -> str:
    """The preview/list tag for a stored button media dict ("" when
    there is no media)."""
    if not isinstance(media, dict):
        return ""
    return _MEDIA_TAGS.get(media.get("kind"), "")


def _classify_document(doc) -> str:
    """'video' | 'audio' | 'voice' | 'sticker' | 'gif' | 'document'
    for a Telethon Document, from its attributes first (a GIF is a
    document with DocumentAttributeAnimated AND a Video attribute,
    so attributes decide before the mime type does) and its mime
    type second. A video sent as a plain document (video mime, no
    Video attribute) stays kind "video" — never reclassified."""
    for attr in getattr(doc, "attributes", None) or []:
        if isinstance(attr, DocumentAttributeSticker):
            return "sticker"
        if isinstance(attr, DocumentAttributeAudio):
            return "voice" if getattr(attr, "voice", False) else "audio"
        if isinstance(attr, DocumentAttributeAnimated):
            return "gif"
        if isinstance(attr, DocumentAttributeVideo):
            return "video"
    if str(getattr(doc, "mime_type", "") or "").startswith("video/"):
        return "video"
    return "document"


def _doc_media_dict(kind: str, doc) -> dict | None:
    """A Telethon Document as a clean stored media dict, or None."""
    try:
        return _clean_button_media(
            {
                "kind": kind,
                "id": int(doc.id),
                "access_hash": int(doc.access_hash),
                "file_reference": base64.b64encode(
                    bytes(getattr(doc, "file_reference", b"") or b"")
                ).decode(),
                "mime_type": str(getattr(doc, "mime_type", "") or ""),
            }
        )
    except (AttributeError, TypeError, ValueError):
        return None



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


def extract_media_reference(event) -> dict | None:
    """The media reference of an incoming event, or None for a
    text-only message. Reads Telethon's typed attributes first —
    .gif BEFORE .video (a GIF carries a Video attribute too), then
    .photo, .sticker, .voice, .audio, .document — then falls back
    to .media (MessageMediaDocument/Photo) and classifies the raw
    document from its attributes/mime, so a file that arrives with
    no typed attribute still captures (as "document", or "video"
    for a video-mime plain document). A text message with only a
    link web-preview is NOT captured: the fallback reads
    media.document, which only exists on a real media document."""
    gif = getattr(event, "gif", None)
    if gif is not None:
        ref = _doc_media_dict("gif", gif)
        if ref is not None:
            return ref
    video = getattr(event, "video", None)
    if video is not None:
        ref = _doc_media_dict("video", video)
        if ref is not None:
            return ref
    photo = getattr(event, "photo", None)
    if photo is not None:
        try:
            return _clean_button_media(
                {
                    "kind": "photo",
                    "id": int(photo.id),
                    "access_hash": int(photo.access_hash),
                    "file_reference": base64.b64encode(
                        bytes(getattr(photo, "file_reference", b"") or b"")
                    ).decode(),
                }
            )
        except (AttributeError, TypeError, ValueError):
            pass
    sticker = getattr(event, "sticker", None)
    if sticker is not None:
        ref = _doc_media_dict("sticker", sticker)
        if ref is not None:
            return ref
    voice = getattr(event, "voice", None)
    if voice is not None:
        ref = _doc_media_dict("voice", voice)
        if ref is not None:
            return ref
    audio = getattr(event, "audio", None)
    if audio is not None:
        ref = _doc_media_dict("audio", audio)
        if ref is not None:
            return ref
    media = getattr(event, "media", None)
    if media is not None:
        doc = getattr(media, "document", None)
        if doc is not None:
            ref = _doc_media_dict(_classify_document(doc), doc)
            if ref is not None:
                return ref
        ph = getattr(media, "photo", None)
        if ph is not None:
            try:
                return _clean_button_media(
                    {
                        "kind": "photo",
                        "id": int(ph.id),
                        "access_hash": int(ph.access_hash),
                        "file_reference": base64.b64encode(
                            bytes(getattr(ph, "file_reference", b"") or b"")
                        ).decode(),
                    }
                )
            except (AttributeError, TypeError, ValueError):
                pass
    return None


def media_to_input_file(media: dict | None):
    """A stored button-media dict as a Telethon InputDocument /
    InputPhoto for sending, or None when there is no usable media."""
    clean = _clean_button_media(media)
    if clean is None:
        return None
    ref = base64.b64decode(clean["file_reference"])
    if clean["kind"] == "photo":
        return InputPhoto(clean["id"], clean["access_hash"], ref)
    return InputDocument(clean["id"], clean["access_hash"], ref)


def _normalise_button_messages(messages, text: str, entities) -> list[dict]:
    """Normalise a button's messages to [{"text", "entities",
    "media"}] in order. Accepts (text, entities) or (text, entities,
    media) tuples or {"text","entities","media"} dicts; without
    `messages`, the single stored text is the only message."""
    if not messages:
        return [{"text": text, "entities": list(entities or []), "media": None}]
    out = []
    for m in messages:
        if isinstance(m, dict):
            out.append(
                {
                    "text": m.get("text") or "",
                    "entities": list(m.get("entities") or []),
                    "media": _clean_button_media(m.get("media")),
                }
            )
        else:
            mtext = m[0] if len(m) > 0 else ""
            ments = m[1] if len(m) > 1 else []
            mmedia = m[2] if len(m) > 2 else None
            out.append(
                {
                    "text": mtext or "",
                    "entities": list(ments or []),
                    "media": _clean_button_media(mmedia),
                }
            )
    return out


def get_button_messages(btn: dict) -> list[dict]:
    """A button's messages in tap order. Buttons stored before
    multi-messages (no "messages" key, or no rows in the table)
    fall back to their single stored text. A message counts when it
    has text OR media — a video-only message has no text and must
    not be dropped."""
    msgs = btn.get("messages")
    if isinstance(msgs, list) and msgs:
        return [
            {
                "text": m.get("text") or "",
                "entities": m.get("entities") or [],
                "media": _clean_button_media(m.get("media")),
            }
            for m in msgs
            if isinstance(m, dict) and (m.get("text") or m.get("media"))
        ]
    return [
        {"text": btn["text"], "entities": btn.get("entities") or [], "media": None}
    ]


# ------------------ BUTTON CLICKS & ACTIVE WINDOWS ------------------
# Advance (2026-11-07): every tap on a custom button is counted
# (clicks, persisted in the DB), and an admin can set a live window
# (live_from / live_until) per button. TIMEZONE RULE: the admin types
# the window in IST (Asia/Kolkata, UTC+5:30, no daylight saving); it
# is stored as UTC ISO-8601 with a "Z" suffix and compared against
# datetime.now(timezone.utc). Display converts back to IST. No window
# set = always live, exactly the old behaviour.
IST = timezone(timedelta(hours=5, minutes=30))


def _parse_window_dt(text: str, end_of_day: bool = False) -> datetime:
    """One side of a window ("YYYY-MM-DD HH:MM" or "YYYY-MM-DD"),
    as an aware UTC datetime. Date-only means 00:00 IST for a start
    and 23:59 IST for an end. Raises ValueError on bad input."""
    text = (text or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if fmt == "%Y-%m-%d" and end_of_day:
            dt = dt.replace(hour=23, minute=59)
        return dt.replace(tzinfo=IST).astimezone(timezone.utc)
    raise ValueError(
        "❌ Time galat hai — format: `YYYY-MM-DD HH:MM` (IST), "
        "jaise `2026-11-08 18:00`."
    )


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_button_window(text: str) -> tuple[str | None, str | None]:
    """Parse "FROM | UNTIL" (IST) into (live_from, live_until) UTC
    ISO strings. Either side may be empty (open-ended). Raises
    ValueError with a user-facing message on bad input, or when
    from >= until."""
    raw = (text or "").strip()
    if "|" not in raw:
        raise ValueError(
            "❌ Format: `FROM | UNTIL` — jaise "
            "`2026-11-08 18:00 | 2026-11-10 18:00` (IST). Koi ek side "
            "khaali bhi ho sakti hai."
        )
    from_s, until_s = (p.strip() for p in raw.split("|", 1))
    if not from_s and not until_s:
        raise ValueError("❌ Dono side khaali hain — kam se kam ek time do.")
    live_from = _parse_window_dt(from_s) if from_s else None
    live_until = _parse_window_dt(until_s, end_of_day=True) if until_s else None
    if (
        live_from is not None
        and live_until is not None
        and live_from >= live_until
    ):
        raise ValueError("❌ 'From' time 'Until' se pehle hona chahiye.")
    return (
        _utc_iso(live_from) if live_from else None,
        _utc_iso(live_until) if live_until else None,
    )


def _parse_stored_window(iso) -> datetime | None:
    """A stored window bound ("...Z", or a naive "YYYY-MM-DD HH:MM"
    treated as UTC) as an aware UTC datetime, or None."""
    if not iso:
        return None
    text = str(iso).strip()
    try:
        if text.endswith("Z"):
            return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc
            )
        return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return None


def format_window_ist(iso) -> str:
    """A stored window bound as "08 Nov 2026, 18:00 IST" ("—" when
    empty or unparseable)."""
    dt = _parse_stored_window(iso)
    if dt is None:
        return "—"
    return dt.astimezone(IST).strftime("%d %b %Y, %H:%M") + " IST"


def button_window_status(btn: dict, now=None) -> tuple[str, str | None]:
    """("live", None) | ("future", live_from) | ("expired",
    live_until) for a button's stored window."""
    now = now or datetime.now(timezone.utc)
    live_from = _parse_stored_window((btn or {}).get("live_from"))
    live_until = _parse_stored_window((btn or {}).get("live_until"))
    if live_from is not None and now < live_from:
        return ("future", (btn or {}).get("live_from"))
    if live_until is not None and now > live_until:
        return ("expired", (btn or {}).get("live_until"))
    return ("live", None)


def button_is_live(btn: dict, now=None) -> bool:
    """True when a button is inside its live window (or has none)."""
    return button_window_status(btn, now)[0] == "live"


def button_window_line(btn: dict, now=None) -> str:
    """One short window-status line for the Manage list / detail,
    or "" when no window is set."""
    live_from = (btn or {}).get("live_from")
    live_until = (btn or {}).get("live_until")
    if not live_from and not live_until:
        return ""
    status, _when = button_window_status(btn, now)
    if status == "expired":
        return f"⏰ Expired — `{format_window_ist(live_until)}` tak live tha"
    if status == "future":
        return f"⏳ Live hoga — `{format_window_ist(live_from)}` se"
    if live_from and live_until:
        return (
            f"🗓 `{format_window_ist(live_from)}` → "
            f"`{format_window_ist(live_until)}`"
        )
    if live_from:
        return f"🗓 `{format_window_ist(live_from)}` se live"
    return f"🗓 `{format_window_ist(live_until)}` tak live"


def increment_button_clicks(btn_id: int) -> None:
    """Count one tap, in memory and in the DB. Never raises — a
    failed count must not break the tap."""
    btn = custom_buttons.get(btn_id)
    if btn is None:
        return
    btn["clicks"] = int(btn.get("clicks") or 0) + 1
    try:
        with get_connection() as conn:
            conn.execute(
                "UPDATE custom_buttons SET clicks=? WHERE id=?",
                (btn["clicks"], btn_id),
            )
    except Exception:
        pass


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


def record_button_tap(btn_id: int, user_id: int, user_name: str = "", when=None) -> bool:
    """Record one tap event. `when` is an aware UTC datetime (now by
    default). Returns True on success. Never raises — a failed record
    must not break the tap."""
    if when is None:
        when = datetime.now(timezone.utc)
    elif when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO button_click_events "
                "(button_id, user_id, user_name, clicked_at) VALUES (?,?,?,?)",
                (int(btn_id), int(user_id), str(user_name or ""), _utc_iso(when)),
            )
        return True
    except Exception:
        return False


def record_button_click(btn_id: int, user_id: int, user_name: str = "", when=None) -> bool:
    """Count one tap AND record its analytics event in a single DB
    block (perf, 2026-11-07): the tap handler used to call
    increment_button_clicks() then record_button_tap(), two separate
    `with get_connection()` blocks — two borrows and (before
    autocommit) two commits, ~2x the round trips for one tap. The
    two writes stay independent best-effort, exactly as before: a
    failed counter update must not drop the event, and vice versa.
    Returns True when the event row was recorded. Never raises.
    The two older helpers stay for tests/other callers."""
    btn = custom_buttons.get(btn_id)
    if when is None:
        when = datetime.now(timezone.utc)
    elif when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    recorded = False
    if btn is not None:
        btn["clicks"] = int(btn.get("clicks") or 0) + 1
    try:
        with get_connection() as conn:
            if btn is not None:
                try:
                    conn.execute(
                        "UPDATE custom_buttons SET clicks=? WHERE id=?",
                        (btn["clicks"], btn_id),
                    )
                except Exception:
                    pass
            try:
                conn.execute(
                    "INSERT INTO button_click_events "
                    "(button_id, user_id, user_name, clicked_at) VALUES (?,?,?,?)",
                    (int(btn_id), int(user_id), str(user_name or ""), _utc_iso(when)),
                )
                recorded = True
            except Exception:
                pass
    except Exception:
        pass
    return recorded


def _ist_window_bounds(now_utc: datetime) -> tuple[str, str]:
    """(today_start, week_start) as UTC ISO strings — the start of
    today (IST calendar day) and of 6 days ago, i.e. the last 7 IST
    days including today."""
    ist_now = now_utc.astimezone(IST)
    today_start = datetime(
        ist_now.year, ist_now.month, ist_now.day, tzinfo=IST
    ).astimezone(timezone.utc)
    week_start = today_start - timedelta(days=6)
    return _utc_iso(today_start), _utc_iso(week_start)


def _fetch_button_events():
    """All tap events, oldest first: (button_id, user_id, user_name,
    clicked_at). Empty list when the table is missing or unreadable."""
    try:
        with get_connection() as conn:
            return conn.execute(
                "SELECT button_id, user_id, user_name, clicked_at "
                "FROM button_click_events ORDER BY id"
            ).fetchall()
    except Exception:
        return []


def get_button_analytics(now=None) -> dict:
    """Tap aggregates: totals all-time / today / last 7 IST days, and
    one row per custom button (zero-tap buttons included, showing 0),
    ranked by total taps desc. `now` is an aware datetime (UTC now by
    default) — tests pass a fixed one. Each row also carries its last
    5 tappers, newest first."""
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    today_start, week_start = _ist_window_bounds(now_utc)
    events = _fetch_button_events()
    total_all = len(events)
    total_today = sum(1 for e in events if e[3] >= today_start)
    total_7d = sum(1 for e in events if e[3] >= week_start)
    by_button: dict[int, dict] = {}
    for bid, uid, uname, clicked_at in events:
        row = by_button.setdefault(
            bid,
            {
                "total": 0,
                "today": 0,
                "last7": 0,
                "users": set(),
                "last": None,
                "recent": [],
            },
        )
        row["total"] += 1
        if clicked_at >= today_start:
            row["today"] += 1
        if clicked_at >= week_start:
            row["last7"] += 1
        row["users"].add(uid)
        if row["last"] is None or clicked_at > row["last"]:
            row["last"] = clicked_at
        row["recent"].append(
            {"user_id": int(uid), "user_name": str(uname or ""), "clicked_at": str(clicked_at)}
        )
    buttons = []
    for btn in list_custom_buttons():
        bid = btn["id"]
        stats = by_button.get(bid)
        recent = (
            sorted(stats["recent"], key=lambda t: t["clicked_at"], reverse=True)[:5]
            if stats
            else []
        )
        buttons.append(
            {
                "id": bid,
                "name": btn["name"],
                "total": stats["total"] if stats else 0,
                "today": stats["today"] if stats else 0,
                "last7": stats["last7"] if stats else 0,
                "unique_users": len(stats["users"]) if stats else 0,
                "last_tapped_at": stats["last"] if stats else None,
                "recent": recent,
            }
        )
    buttons.sort(key=lambda r: (-r["total"], r["name"]))
    return {
        "total_all": total_all,
        "total_today": total_today,
        "total_7d": total_7d,
        "buttons": buttons,
    }


def build_button_analytics_payload(now=None) -> tuple[str, list]:
    """Admin Button Analytics: totals + top buttons ranked by taps.
    Every custom button shows, even with zero taps (0, not a blank)."""
    data = get_button_analytics(now)
    text = (
        f"{admin_header('📊 BUTTON ANALYTICS', 'TAPS · TOP BUTTONS')}\n\n"
        + admin_section(
            "📊 OVERVIEW",
            [
                f"Total — `{data['total_all']}`",
                f"Aaj — `{data['total_today']}`",
                f"Last 7 din — `{data['total_7d']}`",
            ],
        )
    )
    if data["total_all"] == 0:
        text += "\n\n" + admin_empty("Abhi koi button tap nahi hua hai.")
    btns = []
    rows = data["buttons"]
    if rows:
        lines = []
        for i, r in enumerate(rows[:10], start=1):
            lines.append(
                f"{i}. **{r['name']}** — `{r['total']}` taps · "
                f"Aaj `{r['today']}` · 7 din `{r['last7']}` · `{r['unique_users']}` users"
            )
            btns.append(
                [
                    ibtn(
                        f"{r['name']} • {r['total']} taps",
                        data=f"adm_btn_analytics_{r['id']}".encode(),
                        icon=PREMIUM_EMOJI["chart"],
                    )
                ]
            )
        text += "\n\n**🏆 TOP BUTTONS**\n" + "\n".join(lines)
        if len(rows) > 10:
            text += f"\n\n*+{len(rows) - 10} aur buttons hain.*"
    btns.append(HOME_BACK_ROW)
    return text, btns


def build_button_click_detail_payload(btn_id: int, now=None) -> tuple[str, list]:
    """One button's analytics detail: totals, unique users, last tap
    and the last 5 tappers (admin-only: names/IDs never leave here)."""
    data = get_button_analytics(now)
    row = next((r for r in data["buttons"] if r["id"] == btn_id), None)
    if row is None:
        return "⚠️ *Button nahi mila.*", [HOME_BACK_ROW]
    last = (
        format_window_ist(row["last_tapped_at"])
        if row["last_tapped_at"]
        else "—"
    )
    text = (
        f"{admin_header('📊 BUTTON DETAIL', row['name'].upper())}\n\n"
        + admin_section(
            "📊 TAPS",
            [
                f"Button — `{row['name']}`",
                f"Total — `{row['total']}`",
                f"Aaj — `{row['today']}`",
                f"Last 7 din — `{row['last7']}`",
                f"Unique users — `{row['unique_users']}`",
                f"Last tap — `{last}`",
            ],
        )
    )
    if row["recent"]:
        lines = []
        for t in row["recent"]:
            who = (
                f"[{t['user_name']}](tg://user?id={t['user_id']})"
                if t["user_name"]
                else f"`{t['user_id']}`"
            )
            lines.append(
                f"• {who} — `{t['user_id']}` · "
                f"`{format_window_ist(t['clicked_at'])}`"
            )
        text += "\n\n**👥 Last tappers:**\n" + "\n".join(lines)
    else:
        text += "\n\n" + admin_empty("Is button pe abhi koi tap nahi hua hai.")
    btns = [
        [
            ibtn(
                "Button Analytics",
                data=b"adm_open_btn_analytics",
                icon=PREMIUM_EMOJI["chart"],
            )
        ],
        HOME_BACK_ROW,
    ]
    return text, btns


def build_button_analytics_digest(now=None) -> str | None:
    """Yesterday's (IST calendar day) button digest, or None when
    there were zero taps yesterday — the loop then sends nothing."""
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    ist_now = now_utc.astimezone(IST)
    yday = ist_now.date() - timedelta(days=1)
    y_start = _utc_iso(
        datetime(yday.year, yday.month, yday.day, tzinfo=IST).astimezone(timezone.utc)
    )
    y_end = _utc_iso(
        datetime(
            ist_now.year, ist_now.month, ist_now.day, tzinfo=IST
        ).astimezone(timezone.utc)
    )
    events = [e for e in _fetch_button_events() if y_start <= e[3] < y_end]
    if not events:
        return None
    names = {b["id"]: b["name"] for b in list_custom_buttons()}
    counts: dict[int, int] = {}
    for bid, _uid, _uname, _when in events:
        counts[bid] = counts.get(bid, 0) + 1
    top = sorted(counts.items(), key=lambda kv: (-kv[1], names.get(kv[0], "")))[:3]
    top_txt = " · ".join(
        f"`{names.get(bid, f'Deleted button #{bid}')} ({n})`" for bid, n in top
    )
    earliest: dict[int, str] = {}
    for bid, _uid, _uname, clicked_at in _fetch_button_events():
        if bid not in earliest or clicked_at < earliest[bid]:
            earliest[bid] = clicked_at
    first_ever = sorted(
        names.get(bid, f"Deleted button #{bid}")
        for bid in counts
        if earliest.get(bid, "") >= y_start
    )
    rows = [
        f"Total — `{len(events)}`",
        f"Top — {top_txt}",
    ]
    if first_ever:
        rows.append(f"🆕 Pehli baar tap: {', '.join(first_ever)}")
    day_txt = datetime(yday.year, yday.month, yday.day).strftime("%d %b %Y")
    return (
        f"{admin_header('📊 BUTTON DIGEST', 'KAL · ' + day_txt)}\n\n"
        + admin_section("📊 KAL KE TAPS", rows)
    )


def should_send_button_digest(now_ist: datetime, last_sent: str) -> bool:
    """True once a day, from 09:00 IST, unless a digest was already
    sent today (IST date) — so a mid-day restart never double-sends."""
    today = now_ist.strftime("%Y-%m-%d")
    return now_ist.hour >= 9 and last_sent != today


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


def set_button_window(btn_id: int, live_from, live_until) -> bool:
    """Store a live window (UTC ISO strings or None) on a button, in
    memory and in the DB. Returns False when the button is gone."""
    btn = custom_buttons.get(btn_id)
    if btn is None:
        return False
    btn["live_from"] = live_from
    btn["live_until"] = live_until
    try:
        with get_connection() as conn:
            conn.execute(
                "UPDATE custom_buttons SET live_from=?, live_until=? "
                "WHERE id=?",
                (live_from, live_until, btn_id),
            )
    except Exception:
        pass
    return True


def create_custom_button(name: str, text: str, style: str, created_by: int, entities=None, icon=None, messages=None, name_entities=None, clicks: int = 0, live_from=None, live_until=None) -> int:
    """Save a new custom button. Returns its id.

    `text` must already be the stored plain text (see
    prepare_button_text) and `entities` its stored entities in that
    text's UTF-16 coordinates; `icon` is the button's premium icon
    document_id (from the admin's emoji in the name), or None for the
    default label icon. `messages` is the full ordered message list
    (each a (text, entities) or (text, entities, media) tuple or
    {"text","entities","media"} dict) — when omitted, the single
    `text` is the only message. A message may carry any media
    (video/photo/document/audio/voice/sticker/GIF) instead of (or
    with) text: its media reference (document id + access_hash +
    file reference) is stored per message and re-sent on tap. The FIRST
    message is also kept in custom_buttons.text/entities_json, so
    old code and old backups keep working; every message (first
    included) is stored in custom_button_messages in order.
    `name_entities` are the admin's original entities for the NAME
    (same capture as the message entities) — the Manage list and the
    delete confirm re-apply them, so a custom emoji at the end of
    the name shows as the admin's premium emoji there instead of
    its plain alt character (live bug 2026-11-07 2:20 PM: the list
    showed "Bak 🌸" / "Nuvvu🫶" while the admin had sent a ghost).
    Raises ValueError on a bad/duplicate name or bad colour."""
    name = (name or "").strip()
    # `text` arrives already prepared (prepare_button_text strips it);
    # strip again only when no entities ride along, or offsets would drift.
    if not entities:
        text = (text or "").strip()
    else:
        text = text or ""
    style = validate_button_colour(style)
    norm_messages = _normalise_button_messages(messages, text, entities)
    for m in norm_messages:
        # A message is valid with text OR media: a media-only message
        # has no text at all (2026-11-07 video bug).
        if len(m["text"]) > 4000:
            raise ValueError("❌ Message text 4000 characters se zyada nahi ho sakta.")
        if not m["text"] and not m.get("media"):
            raise ValueError(
                "❌ Message khaali nahi ho sakta — text bhejo ya koi media (photo/video/file/audio/voice/sticker/GIF)."
            )
    # The first message is the canonical one on the button row.
    text = norm_messages[0]["text"]
    entities = norm_messages[0]["entities"]
    if not name or len(name) > 30:
        raise ValueError("❌ Button name 1–30 characters ka hona chahiye.")
    if style is None:
        raise ValueError("❌ Colour sirf ye ho sakta hai: blue, green, red, grey.")
    if any(b["name"].lower() == name.lower() for b in custom_buttons.values()):
        raise ValueError(f"❌ Button `{name}` pehle se hai — koi aur naam do.")
    stored_entities = []
    for d in entities or []:
        if isinstance(d, dict) and isinstance(d.get("offset"), int) and isinstance(d.get("length"), int):
            stored_entities.append(d)
    stored_name_entities = []
    for d in name_entities or []:
        if isinstance(d, dict) and isinstance(d.get("offset"), int) and isinstance(d.get("length"), int):
            stored_name_entities.append(d)
    if icon is not None:
        try:
            icon = int(icon)
        except (TypeError, ValueError):
            icon = None
        if icon is not None and icon <= 0:
            icon = None
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    try:
        clicks = int(clicks or 0)
    except (TypeError, ValueError):
        clicks = 0
    live_from = live_from if isinstance(live_from, str) and live_from else None
    live_until = live_until if isinstance(live_until, str) and live_until else None
    try:
        with get_connection() as conn:
            cur = conn.execute(
                "INSERT INTO custom_buttons (name, text, style, created_by, created_at, icon, entities_json, name_entities_json, clicks, live_from, live_until) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (name, text, style, created_by, now_str, icon, json.dumps(stored_entities), json.dumps(stored_name_entities), clicks, live_from, live_until),
            )
            btn_id = cur.lastrowid
            for pos, m in enumerate(norm_messages):
                msg_ents = [
                    d
                    for d in (m["entities"] or [])
                    if isinstance(d, dict)
                    and isinstance(d.get("offset"), int)
                    and isinstance(d.get("length"), int)
                ]
                conn.execute(
                    "INSERT INTO custom_button_messages (button_id, position, text, entities_json, media_json) "
                    "VALUES (?,?,?,?,?)",
                    (
                        btn_id,
                        pos,
                        m["text"],
                        json.dumps(msg_ents),
                        json.dumps(m.get("media")) if m.get("media") else "",
                    ),
                )
    except sqlite3.IntegrityError:
        raise ValueError(f"❌ Button `{name}` pehle se hai — koi aur naam do.")
    custom_buttons[btn_id] = {
        "name": name,
        "text": text,
        "style": style,
        "created_by": created_by,
        "created_at": now_str,
        "icon": icon,
        "entities": stored_entities,
        "messages": norm_messages,
        "name_entities": stored_name_entities,
        "clicks": clicks,
        "live_from": live_from,
        "live_until": live_until,
    }
    return btn_id


def delete_custom_button(btn_id: int) -> bool:
    """Delete a custom button by id, with all its messages. Returns True if one existed."""
    if btn_id not in custom_buttons:
        return False
    with get_connection() as conn:
        conn.execute("DELETE FROM custom_button_messages WHERE button_id=?", (btn_id,))
        conn.execute("DELETE FROM custom_buttons WHERE id=?", (btn_id,))
    del custom_buttons[btn_id]
    return True


def resolve_custom_button(ref: str) -> int | None:
    """Resolve an id or a name (case-insensitive) to a button id."""
    ref = (ref or "").strip()
    if ref.lstrip("-").isdigit() and int(ref) in custom_buttons:
        return int(ref)
    for btn_id, btn in custom_buttons.items():
        if btn["name"].lower() == ref.lower():
            return btn_id
    return None


def list_custom_buttons() -> list[dict]:
    """All custom buttons in creation order."""
    return [dict({"id": i}, **b) for i, b in sorted(custom_buttons.items())]


def custom_button_label(name: str, name_entities: list | None) -> str:
    """User-menu label for a custom button: the name WITHOUT its emoji.

    The button's premium emoji already renders as the button `icon`
    (left of the text). Telegram inline-button text is plain Unicode,
    so any emoji character left in the name renders as a NORMAL emoji
    after the text: premium icon first, then the text, then a plain
    emoji at the end. Strip exactly that: characters covered by the
    stored name entities, plus any remaining mapped premium placeholder
    character, plus any remaining emoji-symbol character (category So,
    variation selector, ZWJ). Collapse the gaps and strip. If nothing
    is left (the name was only an emoji), keep the original name so the
    button is never empty. The stored name itself is untouched — the
    Manage list, previews and tap messages still show the full name.
    """
    drop = set()
    for d in name_entities or []:
        if not isinstance(d, dict) or d.get("type") != "MessageEntityCustomEmoji":
            continue
        try:
            start = _utf16_to_char_index(name, int(d["offset"]))
            end = _utf16_to_char_index(name, int(d["offset"]) + int(d["length"]))
        except (TypeError, ValueError):
            continue
        drop.update(range(start, end))
    import unicodedata

    kept = []
    for i, ch in enumerate(name):
        if i in drop:
            continue
        if ch in PREMIUM_PLACEHOLDERS:
            continue
        if unicodedata.category(ch) == "So" or ch in ("\uFE0F", "\u200D"):
            continue
        kept.append(ch)
    label = " ".join("".join(kept).split())
    return label or name


def build_custom_button_rows() -> list:
    """Inline MESSAGE buttons for the user menu — one per custom
    button, in creation order, each in its admin-chosen colour.
    Callback buttons only: no url, no web app, no forwarding. Only
    LIVE buttons show: a button outside its active window is hidden
    here (tapping it via an old message answers that it is expired
    / not live yet)."""
    rows = []
    for btn in list_custom_buttons():
        if not button_is_live(btn):
            continue
        rows.append(
            [
                ibtn(
                    custom_button_label(btn["name"], btn.get("name_entities")),
                    data=f"usr_btn_{btn['id']}".encode(),
                    style=BUTTON_STYLE_BY_COLOUR[btn["style"]],
                    # The admin's own premium emoji from the button
                    # NAME is the icon; only buttons created before
                    # this fix (icon=None) keep the label icon.
                    icon=btn.get("icon") or PREMIUM_EMOJI["label"],
                )
            ]
        )
    return rows


def build_custom_buttons_payload() -> tuple[str, list, list]:
    """Admin Manage Buttons screen: list + create + delete per row.
    Returns (plain_text, entities, buttons). Each button's name
    renders with the admin's OWN stored premium emoji, and its
    first-message preview with its stored entities — render_premium
    alone would show the custom emoji's alt character (e.g. 🌸/🫶)
    as plain Unicode, or the map's pack instead of the admin's
    (live bug 2026-11-07 2:20 PM: the list showed "Bak 🌸" /
    "Nuvvu🫶" while the admin had sent a ghost)."""
    btns = [
        [
            ibtn("Create Button", data=b"adm_cb_create", style="success", icon=PREMIUM_EMOJI["plus"]),
            ibtn("Refresh", data=b"adm_open_cb", icon=PREMIUM_EMOJI["refresh"]),
        ]
    ]
    for btn in list_custom_buttons():
        btns.append(
            [
                ibtn(
                    f"🔘 {btn['name']}",
                    data=f"adm_cb_detail_{btn['id']}".encode(),
                    # The admin's own premium emoji from the button
                    # NAME is the icon; buttons created before the
                    # icon fix (icon=None) keep the label icon.
                    icon=PREMIUM_EMOJI["label"]
                    if not btn.get("icon")
                    else btn.get("icon"),
                )
            ]
        )
    lines = []
    if not custom_buttons:
        lines.append(admin_empty("Abhi koi custom button nahi hai."))
    else:
        for btn in list_custom_buttons():
            first = get_button_messages(btn)[0]
            preview = first["text"].replace("\n", " ")[:40]
            if not preview and first.get("media") is not None:
                preview = _media_tag(first["media"])
            n = len(get_button_messages(btn))
            clicks = int(btn.get("clicks") or 0)
            win = button_window_line(btn)
            line = (
                f"• `#{btn['id']}` **{btn['name']}** — `{btn['style']}` · {n} message{'s' if n != 1 else ''} · 👆 {clicks} tap{'s' if clicks != 1 else ''}\n"
                f"  _{preview}{'…' if len(btn['text']) > 40 else ''}_"
            )
            if win:
                line += f"\n  {win}"
            lines.append(line)
    text = (
        f"{admin_header('🔘 CUSTOM MESSAGE BUTTONS', 'ADMIN-CREATED MENU BUTTONS')}\n\n"
        f"**Total Buttons** — `{len(custom_buttons)}`\n\n"
        + "\n".join(lines)
        + "\n\n👇 *Create par tap karo — naam, ek ya zyada messages (text ya koi media) aur colour do — "
        "ya kisi button ko delete karne ke liye uske 🗑 button par tap karo.*"
    )
    btns.append(HOME_BACK_ROW)
    plain, entities = render_premium(text)
    entities = _apply_stored_button_entities(plain, entities, list_custom_buttons())
    return plain, entities, btns


def build_custom_button_detail_payload(btn_id: int):
    """One button's detail: colour, tap count, live window and its
    messages in tap order, with Schedule / Delete / back-to-list
    actions. Returns None when the button is gone."""
    btn = custom_buttons.get(btn_id)
    if btn is None:
        return None
    msgs = get_button_messages(btn)
    clicks = int(btn.get("clicks") or 0)
    win = button_window_line(btn)
    meta_rows = [
        f"Colour — `{btn['style']}`",
        f"Taps — `👆 {clicks} tap{'s' if clicks != 1 else ''}`",
        f"Window — {win or '`Always live`'}",
    ]
    header = (
        f"{admin_header('🔘 BUTTON DETAIL', f'#{btn_id} · ' + btn['name'])}\n\n"
        + admin_section("📋 DETAILS", meta_rows)
        + "\n\n💬 **Messages (tap order):**"
    )
    header_plain, header_ents = render_premium(header)
    plain = header_plain
    all_dicts = [d for d in (entity_to_dict(e) for e in header_ents) if d is not None]
    for i, m in enumerate(msgs):
        btn_plain, btn_ents = render_button_message(
            m["text"], m.get("entities") or []
        )
        tag = _media_tag(m.get("media"))
        if tag:
            btn_plain = (btn_plain + "\n" + tag) if btn_plain else tag
        if len(msgs) > 1:
            plain += f"\n\n💬 Message {i + 1}:\n"
        else:
            plain += "\n"
        shift = _utf16_len(plain)
        plain += btn_plain
        for d in (entity_to_dict(e) for e in btn_ents):
            if d is None:
                continue
            nd = dict(d)
            nd["offset"] = int(nd["offset"]) + shift
            all_dicts.append(nd)
    all_dicts.sort(key=lambda d: (d["offset"], d["length"]))
    entities = [e for e in (entity_from_dict(d) for d in all_dicts) if e is not None]
    entities = _apply_stored_button_entities(plain, entities, [btn])
    btns = [
        [
            ibtn(
                "📅 Schedule",
                data=f"adm_cb_sched_{btn_id}".encode(),
                icon=PREMIUM_EMOJI["stopwatch"],
            ),
            ibtn(
                "🗑 Delete",
                data=f"adm_cb_del_{btn_id}".encode(),
                style="danger",
                icon=PREMIUM_EMOJI["trash"],
            ),
        ],
        [
            ibtn(
                "⬅ Back to Buttons",
                data=b"adm_open_cb",
                icon=PREMIUM_EMOJI["left"],
            ),
        ],
        HOME_BACK_ROW,
    ]
    return plain, entities, btns




def get_growth_metrics():
    today_str = datetime.now().strftime("%Y-%m-%d")
    yesterday_str = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    joined_today = sum(1 for d in user_join_dates.values() if d == today_str)
    joined_yesterday = sum(1 for d in user_join_dates.values() if d == yesterday_str)
    # "DIAMOND VIPs" counts the top tier only, not every VIP.
    vip_count = sum(
        1 for m in user_meta.values() if normalise_user_tier(m) == "diamond"
    )
    return joined_today, joined_yesterday, vip_count


# ------------------ CLIENT ------------------
client = TelegramClient(
    StringSession(SESSION_STRING) if SESSION_STRING else "bot_session",
    API_ID,
    API_HASH,
)


# ------------------ GLASSMORPHISM LUXURY WEB DASHBOARD & API ------------------
def dashboard_authorized(request) -> bool:
    """True only when a correct DASHBOARD_TOKEN is supplied."""
    if not DASHBOARD_TOKEN:
        return False
    supplied = request.query.get("token", "") or request.headers.get(
        "X-Dashboard-Token", ""
    )
    return bool(supplied) and hmac.compare_digest(supplied, DASHBOARD_TOKEN)


async def web_handler(request):
    if not DASHBOARD_TOKEN:
        return web.Response(
            text="Dashboard disabled: set the DASHBOARD_TOKEN env var.",
            status=503,
        )
    if not dashboard_authorized(request):
        return web.Response(
            text="Unauthorized: a valid dashboard token is required.",
            status=401,
        )
    total_u = len(tracked_users)
    active_users = total_u - len(blocked_users)
    reach_pct = int((active_users / max(1, total_u)) * 100) if total_u else 100
    j_today, j_yest, vip_cnt = get_growth_metrics()
    total_clicks = sum(click_stats.values())
    sup_c = click_stats.get("support", 0)
    vip_c = click_stats.get("vip_profile", 0)
    status_label = "MAINTENANCE" if maintenance_mode else "OPERATIONAL"
    status_color = "#f59e0b" if maintenance_mode else "#10b981"

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="refresh" content="15">
<title>PROBOT-X // ROYAL TELEMETRY</title>
<style>
  :root {{
    --bg: #05070d;
    --card: rgba(16, 22, 36, 0.78);
    --border: rgba(255, 255, 255, 0.08);
    --accent: #00f2fe;
    --gold: #fbbf24;
    --text: #f8fafc;
    --muted: #94a3b8;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: radial-gradient(circle at 15% 20%, #0f172a 0%, #05070d 75%);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    min-height: 100vh;
    display: flex;
    justify-content: center;
    align-items: center;
    padding: 24px;
  }}
  .shell {{
    width: 100%;
    max-width: 780px;
    background: var(--card);
    backdrop-filter: blur(20px);
    border: 1px solid var(--border);
    border-radius: 24px;
    padding: 32px;
    box-shadow: 0 25px 60px rgba(0, 0, 0, 0.65), 0 0 40px rgba(0, 242, 254, 0.06);
  }}
  .top {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    border-bottom: 1px solid var(--border);
    padding-bottom: 20px;
    margin-bottom: 24px;
    flex-wrap: wrap;
    gap: 12px;
  }}
  .brand {{ display: flex; align-items: center; gap: 12px; }}
  .brand-icon {{
    width: 44px; height: 44px; border-radius: 12px;
    background: linear-gradient(135deg, #00f2fe, #4facfe);
    display: flex; align-items: center; justify-content: center;
    font-size: 22px; box-shadow: 0 0 20px rgba(0, 242, 254, 0.35);
  }}
  h1 {{ font-size: 20px; font-weight: 700; letter-spacing: 0.5px; }}
  .sub {{ font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: 1.2px; }}
  .pill {{
    display: inline-flex; align-items: center; gap: 8px;
    background: rgba(16, 185, 129, 0.12);
    border: 1px solid {status_color}55;
    color: {status_color};
    padding: 6px 14px; border-radius: 999px; font-size: 12px; font-weight: 700;
    letter-spacing: 0.8px;
  }}
  .dot {{
    width: 8px; height: 8px; border-radius: 50%; background: {status_color};
    box-shadow: 0 0 10px {status_color};
  }}
  .grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(165px, 1fr));
    gap: 16px;
    margin-bottom: 24px;
  }}
  .kpi {{
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 18px;
  }}
  .kpi-label {{ font-size: 12px; color: var(--muted); margin-bottom: 8px; }}
  .kpi-val {{ font-size: 26px; font-weight: 800; color: #fff; }}
  .kpi-sub {{ font-size: 12px; color: var(--accent); margin-top: 4px; }}
  .bar-wrap {{
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 18px;
  }}
  .bar-head {{ display: flex; justify-content: space-between; font-size: 13px; margin-bottom: 10px; }}
  .progress {{
    width: 100%; height: 10px; background: rgba(255, 255, 255, 0.07);
    border-radius: 999px; overflow: hidden;
  }}
  .fill {{
    width: {reach_pct}%; height: 100%;
    background: linear-gradient(90deg, #00f2fe, #4facfe);
    border-radius: 999px;
  }}
  .footer {{
    margin-top: 22px; display: flex; justify-content: space-between;
    font-size: 12px; color: var(--muted); flex-wrap: wrap; gap: 8px;
  }}
  /* Button colour palette — same system as the Telegram buttons:
     emerald = primary/go, gold = VIP, red = danger, slate = neutral. */
  .actions {{
    display: flex; gap: 10px; flex-wrap: wrap; margin: 4px 0 20px;
  }}
  .btn {{
    display: inline-flex; align-items: center; gap: 8px;
    padding: 10px 18px; border-radius: 10px; border: 1px solid transparent;
    font-size: 13px; font-weight: 700; cursor: pointer; text-decoration: none;
    transition: background 120ms ease, transform 120ms ease, box-shadow 120ms ease;
  }}
  .btn:hover {{ transform: translateY(-1px); }}
  .btn:focus-visible {{ outline: 2px solid #fff; outline-offset: 2px; }}
  .btn-primary {{ background: #10b981; color: #04130d; }}
  .btn-primary:hover {{ background: #059669; box-shadow: 0 6px 18px rgba(16, 185, 129, 0.35); }}
  .btn-gold {{ background: #fbbf24; color: #231303; }}
  .btn-gold:hover {{ background: #d97706; box-shadow: 0 6px 18px rgba(251, 191, 36, 0.35); }}
  .btn-danger {{ background: #f43f5e; color: #ffffff; }}
  .btn-danger:hover {{ background: #e11d48; box-shadow: 0 6px 18px rgba(244, 63, 94, 0.35); }}
  .btn-neutral {{ background: #2a2e39; color: #f3f4f6; border-color: #3f4654; }}
  .btn-neutral:hover {{ background: #3f4654; }}
</style>
</head>
<body>
  <div class="shell">
    <div class="top">
      <div class="brand">
        <div class="brand-icon">👑</div>
        <div>
          <h1>PROBOT-X LUXURY TELEMETRY</h1>
          <div class="sub">@{bot_username_cache or 'VIP_BOT'} • Theme: {anim_style.upper()}</div>
        </div>
      </div>
      <div class="pill"><span class="dot"></span>{status_label}</div>
    </div>

    <div class="grid">
      <div class="kpi">
        <div class="kpi-label">TOTAL USERS</div>
        <div class="kpi-val">{total_u}</div>
        <div class="kpi-sub">+{j_today} joined today (Yest: +{j_yest})</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">ACTIVE REACHABLE</div>
        <div class="kpi-val">{active_users}</div>
        <div class="kpi-sub">{reach_pct}% delivery health</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">DIAMOND VIPs</div>
        <div class="kpi-val" style="color: var(--gold);">{vip_cnt}</div>
        <div class="kpi-sub">{len(ADMIN_IDS)} Active Admins</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">MODULE CLICKS</div>
        <div class="kpi-val">{total_clicks}</div>
        <div class="kpi-sub">🎧 {sup_c} support | 💎 {vip_c} VIP views</div>
      </div>
    </div>

    <div class="bar-wrap">
      <div class="bar-head">
        <span><strong>Database Reachability Index</strong> ({active_users} active / {len(blocked_users)} blocked)</span>
        <span><strong>{reach_pct}%</strong></span>
      </div>
      <div class="progress"><div class="fill"></div></div>
    </div>

    <div class="actions">
      <button class="btn btn-primary" onclick="location.reload()">⟳ Refresh</button>
      <a class="btn btn-gold" href="/verify">💎 Open Verify Panel</a>
      <a class="btn btn-neutral" href="/health">● Health JSON</a>
    </div>

    <div class="footer">
      <span>⏱ Live Server Uptime: <strong>{get_uptime()}</strong></span>
      <span>🔄 Auto-refreshes every 15s • JSON API: <code>/health</code></span>
    </div>
  </div>
</body>
</html>"""
    return web.Response(text=html, content_type="text/html")


async def health_json_handler(request):
    # Minimal on purpose: Render's health check needs a 200, nobody
    # needs user/admin/click counts from a public endpoint.
    return web.json_response({"status": "ok", "uptime": get_uptime()})


def validate_init_data(init_data: str, bot_token: str):
    """Validate Telegram WebApp initData (HMAC-SHA256, Bot API spec).

    Returns the parsed ``user`` dict on success, else None.
    """
    if not init_data or not bot_token:
        return None
    try:
        from urllib.parse import parse_qsl

        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = pairs.pop("hash", None)
        if not received_hash:
            return None
        auth_date = int(pairs.get("auth_date", "0"))
        if auth_date <= 0 or time.time() - auth_date > 86400:
            return None
        data_check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret = hashlib.sha256(bot_token.encode()).digest()
        expected = hmac.new(
            secret, data_check.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected, received_hash):
            return None
        user = json.loads(pairs.get("user", "{}"))
        if not isinstance(user, dict) or "id" not in user:
            return None
        return user
    except Exception:
        return None


VERIFY_PAGE_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Sigma_Bro — Verify UID</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>body{font-family:sans-serif;background:#0A0B0D;color:#F3F4F6;
margin:0;padding:24px}input{width:100%;padding:12px;margin:12px 0;
background:#0E1014;color:#F3F4F6;border:1px solid #2A2E39;border-radius:6px}
/* Button colour palette — same system as the Telegram buttons:
   emerald = primary/go, gold = VIP, red = danger, slate = neutral. */
.btn{display:block;width:100%;padding:12px;border:1px solid transparent;border-radius:6px;font-weight:700;cursor:pointer;transition:background 120ms ease,box-shadow 120ms ease}
.btn:hover{box-shadow:0 6px 18px rgba(0,0,0,.45)}
.btn:focus-visible{outline:2px solid #fff;outline-offset:2px}
.btn-primary{background:#10B981;color:#04130D}
.btn-primary:hover{background:#059669}
.btn-gold{background:#FBBF24;color:#231303}
.btn-gold:hover{background:#D97706}
.btn-danger{background:#F43F5E;color:#fff}
.btn-danger:hover{background:#E11D48}
.btn-neutral{background:#2A2E39;color:#F3F4F6;border-color:#3F4654;margin-top:8px}
.btn-neutral:hover{background:#3F4654}
#msg{margin-top:14px}</style></head>
<body><h2>Verify your UID</h2>
<p>Enter the UID from your registered account. It goes straight to the admins.</p>
<input id="uid" placeholder="Enter your UID" maxlength="20">
<button id="go" class="btn btn-primary">Submit UID</button><button id="clear" class="btn btn-neutral" type="button">Clear</button><div id="msg"></div>
<script>
const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
document.getElementById('go').onclick = async () => {
  const msg = document.getElementById('msg');
  if (!tg || !tg.initData) { msg.textContent = 'Please open this page from inside Telegram.'; return; }
  const uid = document.getElementById('uid').value.trim();
  msg.textContent = 'Submitting...';
  const r = await fetch('/api/submit-uid', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({uid: uid, initData: tg.initData})});
  const d = await r.json();
  msg.textContent = d.ok ? (d.status === 'already_submitted'
    ? 'Already submitted — an admin will check it.'
    : 'Submitted! An admin will check your UID shortly.')
    : ('Error: ' + (d.error || 'failed'));
document.getElementById('clear').onclick = () => {
  document.getElementById('uid').value = '';
  document.getElementById('msg').textContent = '';
};
</script></body></html>"""


async def verify_page_handler(request):
    return web.Response(text=VERIFY_PAGE_HTML, content_type="text/html")


async def submit_uid_handler(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response(
            {"ok": False, "error": "Invalid JSON."}, status=400
        )
    uid = str(payload.get("uid", "")).strip().upper()
    if not re.fullmatch(r"(?:UID-)?[A-Z0-9]{6,20}", uid):
        return web.json_response(
            {"ok": False, "error": "Invalid UID format."}, status=400
        )
    user = validate_init_data(str(payload.get("initData", "")), BOT_TOKEN)
    if user is None:
        return web.json_response(
            {"ok": False, "error": "Telegram validation failed."}, status=401
        )
    tg_id = int(user["id"])
    with get_connection() as conn:
        cur = conn.cursor()
        one_hour_ago = _utc_iso(datetime.now(timezone.utc) - timedelta(hours=1))
        cur.execute(
            "SELECT id FROM uid_submissions WHERE telegram_id=? AND uid=? "
            "AND status='pending' AND created_at > ?",
            (tg_id, uid, one_hour_ago),
        )
        if cur.fetchone():
            return web.json_response({"ok": True, "status": "already_submitted"})
        cur.execute(
            "INSERT INTO uid_submissions (telegram_id, uid, status, created_at) "
            "VALUES (?, ?, 'pending', ?)",
            (tg_id, uid, _utc_iso(datetime.now(timezone.utc))),
        )
    display = f"@{user['username']}" if user.get("username") else (
        user.get("first_name") or "User"
    )
    text = (
        f"{admin_header('🔑 NEW UID SUBMISSION', 'VERIFY PANEL')}\n\n"
        + admin_section(
            "👤 SUBMISSION",
            [
                f"From — [{display}](tg://user?id={tg_id})",
                f"🆔 `{tg_id}`",
                f"UID — `{uid}`",
            ],
        )
        + "\n\n👉 *Check this UID and reply to the user.*"
    )
    for admin_id in ADMIN_IDS:
        try:
            await send_premium(admin_id, text)
        except Exception:
            pass
    return web.json_response({"ok": True, "status": "submitted"})


async def start_web():
    app = web.Application()
    app.add_routes(
        [
            web.get("/", web_handler),
            web.get("/health", health_json_handler),
            web.get("/verify", verify_page_handler),
            web.post("/api/submit-uid", submit_uid_handler),
        ]
    )
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logger.info(f"Luxury Glassmorphism Web Telemetry Server running on port {PORT}")


# ------------------ DECORATORS & KEYBOARDS ------------------
def admin_only(func):
    @functools.wraps(func)
    async def wrapper(event):
        if event.sender_id not in ADMIN_IDS:
            await reply_premium(event, "🚫 `[Access Denied] Luxury Admin clearance required.`")
            return
        return await func(event)

    return wrapper


def get_admin_keyboard():
    return [
        [Button.text("📊 Stats", resize=True), Button.text("📈 Status", resize=True)],
        [Button.text("📣 Broadcast", resize=True), Button.text("✉️ Send Message", resize=True)],
        [Button.text("🎬 Set Sequence", resize=True), Button.text("🖼️ Menu & Banner", resize=True)],
        [Button.text("🔗 Force Join", resize=True), Button.text("💬 Auto-Replies", resize=True)],
        [Button.text("👑 Manage Admins", resize=True), Button.text("🔍 Find User", resize=True)],
        [Button.text("🎨 Anim Theme", resize=True), Button.text("🛠️ Maintenance", resize=True)],
        [Button.text("💾 Backup", resize=True), Button.text("🔄 Restore", resize=True)],
        [Button.text("👋 Toggle Welcome", resize=True), Button.text("🧹 Cleanup", resize=True)],
    ]


def get_admin_inline_hub():
    """Interactive Luxury Glass Command Center inline buttons.
    Grouped by section, in the same order as the section map in
    build_admin_home_text(): Analytics, Content, Support, System.
    Callback data unchanged — every button does exactly what it did."""
    return [
        # 📊 Analytics
        [
            ibtn("Live Analytics", data=b"adm_refresh_stats", style="primary", icon=PREMIUM_EMOJI["chart"]),
            ibtn("Broadcast Hub", data=b"adm_open_bc", style="success", icon=PREMIUM_EMOJI["megaphone"]),
        ],
        [
            ibtn("Button Analytics", data=b"adm_open_btn_analytics", icon=PREMIUM_EMOJI["chart"]),
        ],
        # 🎨 Content
        [
            ibtn("Theme Studio", data=b"adm_open_theme", icon=PREMIUM_EMOJI["palette"]),
            ibtn("Menu & Banner", data=b"adm_open_mb", icon=PREMIUM_EMOJI["frame"]),
        ],
        [
            ibtn("Manage Buttons", data=b"adm_open_cb", style="primary", icon=PREMIUM_EMOJI["label"]),
            ibtn("Create Button", data=b"adm_cb_create", style="success", icon=PREMIUM_EMOJI["plus"]),
        ],
        # 🎧 Support
        [
            ibtn("Tickets", data=b"adm_open_tickets", style="primary", icon=PREMIUM_EMOJI["chat"]),
            ibtn("Auto-Replies", data=b"adm_open_ar", icon=PREMIUM_EMOJI["chat"]),
        ],
        [
            ibtn("Force Join", data=b"adm_open_fj", icon=PREMIUM_EMOJI["link"]),
            ibtn("User Preview", data=b"adm_mb_preview", icon=PREMIUM_EMOJI["eye"]),
        ],
        # ⚙️ System
        [
            ibtn(
                f"Maintenance: {'ON' if maintenance_mode else 'OFF'}",
                data=b"adm_toggle_maint_inline",
                style="danger" if maintenance_mode else "success",
                icon=PREMIUM_EMOJI["tools"],
            ),
        ],
    ]


def build_admin_home_text() -> str:
    j_today, _, vip_cnt = get_growth_metrics()
    active_u = len(tracked_users) - len(blocked_users)
    return (
        f"{admin_header('👑 ROYAL VIP ADMIN CONSOLE', 'ZERO-SLASH EXECUTIVE CONTROL v4.0')}\n\n"
        + admin_section(
            "📡 LIVE",
            [
                f"Uptime — `{get_uptime()}`",
                f"Peers — `{len(tracked_users)}` (`{active_u}` active · `+{j_today}` today)",
                f"VIP Members — `{vip_cnt}`",
                f"FX Theme — `{anim_style.upper()}`",
                f"Force Channels — `{len(force_channels)} active`",
                f"Maintenance — `{'🔴 ACTIVE' if maintenance_mode else '🟢 NOMINAL'}`",
            ],
        )
        + "\n\n"
        + admin_section(
            "🧭 CONSOLE",
            [
                "📊 **Analytics** — Live Analytics · Broadcast Hub · Button Analytics",
                "🎨 **Content** — Theme · Menu & Banner · Buttons",
                "🎧 **Support** — Tickets · Auto-Replies · Force Join",
                "⚙️ **System** — Maintenance · User Preview",
            ],
        )
        + "\n\n👇 *Tap any module below, ya neeche wala command deck use karo:*"
    )


# ------------------ MULTI-CHANNEL FORCE JOIN CHECKER ------------------
async def get_unjoined_channels(uid: int) -> list[str]:
    if not force_channels or uid in ADMIN_IDS:
        return []
    missing = []
    for ch in force_channels:
        clean_ch = ch.lstrip("@")
        try:
            await client(GetParticipantRequest(channel=clean_ch, participant=uid))
        except UserNotParticipantError:
            missing.append(clean_ch)
        except Exception as e:
            # Fail closed: an unknown error (bot not admin in the
            # channel, bad config, ...) must not silently pass the gate.
            logger.warning(f"Force join check error (@{clean_ch}): {e}")
            missing.append(clean_ch)
    return missing


async def is_user_joined(uid: int) -> bool:
    missing = await get_unjoined_channels(uid)
    return len(missing) == 0


async def send_force_join_prompt(event):
    missing = await get_unjoined_channels(event.sender_id)
    if not missing:
        return

    btns = []
    status_lines = []
    for idx, ch in enumerate(force_channels, start=1):
        clean_ch = ch.lstrip("@")
        is_missing = clean_ch in missing
        mark = "🔴 Locked" if is_missing else "🟢 Cleared"
        status_lines.append(f"┃ `0{idx}.` **@{clean_ch}** ━ `{mark}`")
        if is_missing:
            btns.append(
                [
                    ubtn(
                        f"Join VIP Channel #{idx} (@{clean_ch})",
                        f"https://t.me/{clean_ch}",
                        style="success",
                        icon=PREMIUM_EMOJI["link"],
                    )
                ]
            )

    btns.append(
        [ibtn("Verify & Unlock VIP Access", data=b"usr_verify", style="success", icon=PREMIUM_EMOJI["check"])]
    )
    joined_count = len(force_channels) - len(missing)
    pct = int((joined_count / max(1, len(force_channels))) * 100)

    msg_text = (
        f"{ui_header('VIP SECURITY GATEWAY', 'MEMBERSHIP VERIFICATION REQUIRED')}\n\n"
        f"┏━━━ **🔐 CLEARANCEPROGRESS** ━━━┓\n"
        f"┃ `{make_bar(pct, style='gold')} {pct}%`\n"
        + "\n".join(status_lines)
        + "\n┗━━━━━━━━━━━━━━━━━━━━━━━━━━┛\n\n"
        "👉 *Join the official VIP channel(s) above, then tap **Verify & Unlock VIP Access** for instant delivery!*"
    )
    await reply_premium(event, msg_text, buttons=btns)


@client.on(events.CallbackQuery(pattern=b"^usr_verify$"))
async def user_verify_force_join(event):
    missing = await get_unjoined_channels(event.sender_id)
    if missing:
        return await event.answer(
            f"⚠️ Verification Failed! Please join the remaining {len(missing)} VIP channel(s) first.",
            alert=True,
        )
    await event.answer("✨ VIP Clearance Verified!")
    try:
        await event.delete()
    except Exception:
        pass
    await send_user_menu(event.sender_id)


# ------------------ ADMIN ALERTS (WITH 1-CLICK LUXURY BUTTONS) ------------------
async def notify_admins_new_user(user, referred_by: int = 0):
    first_name = user.first_name or ""
    last_name = user.last_name or ""
    full_name = f"{first_name} {last_name}".strip()

    safe_name = (
        full_name.replace("[", "")
        .replace("]", "")
        .replace("*", "")
        .replace("_", "")
        .replace("`", "")
    )
    if not safe_name.strip():
        safe_name = "Unknown User"

    linked_name = f"[{safe_name}](tg://user?id={user.id})"
    username_display = f"@{user.username}" if user.username else "❌ `No Handle`"
    ref_line = f"Referred By — `{referred_by}`" if referred_by else ""
    identity_rows = [
        f"Name — {linked_name}",
        f"Handle — {username_display}",
        # NOTE: the `🆔 `id`` line is load-bearing — an admin replying
        # to this card is routed back to the user by matching it.
        f"🆔 `{user.id}`",
    ]
    if ref_line:
        identity_rows.append(ref_line)
    identity_rows.append(f"Database Total — `{len(tracked_users)}` peers")

    text = (
        f"{admin_header('💎 NEW VIP PEER DETECTED', 'REAL-TIME ONBOARDING ALERT')}\n\n"
        + admin_section("👤 USER IDENTITY", identity_rows)
    )
    btns = [
        [
            ibtn("Quick DM", data=f"adm_quickdm_{user.id}".encode(), style="primary", icon=PREMIUM_EMOJI["mail"]),
            ibtn("Dossier", data=f"adm_dossier_{user.id}".encode(), icon=PREMIUM_EMOJI["search"]),
            ibtn("Ban", data=f"adm_quickban_{user.id}".encode(), style="danger", icon=PREMIUM_EMOJI["no_entry"]),
        ]
    ]
    for admin_id in ADMIN_IDS:
        try:
            await send_premium(admin_id, text, buttons=btns)
        except Exception:
            pass


# ------------------ WELCOME SYSTEM & KEYBOARD MENU ------------------
async def remove_welcome_cooldown(uid):
    await asyncio.sleep(30)
    recently_welcomed.discard(uid)


def build_user_menu_rows() -> list:
    """User-menu inline rows: admin-created custom message buttons
    first (creation order), then the permanent Contact Support
    message button. Contact Support is an inline MESSAGE button, not
    a reply-keyboard button — tapping it opens a support session."""
    rows = build_custom_button_rows()
    rows.append(
        [
            ibtn(
                "Contact Support",
                data=b"usr_support",
                style="primary",
                icon=PREMIUM_EMOJI["headphone"],
            )
        ]
    )
    return rows


async def send_user_menu(entity):
    # The old support button is REMOVED (2026-11-07) — the reply
    # keyboard is gone entirely. The menu is now INLINE message
    # buttons: one per admin-created custom button (callback
    # usr_btn_<id>), each showing its own stored message text when
    # tapped, PLUS a permanent Contact Support message button
    # (callback usr_support) that opens a support session. If no
    # custom button exists yet, the menu is just the prompt text +
    # Contact Support. VIP lives under /vip. Direct DM support still
    # works — users just message the bot and the seamless relay
    # forwards it to the admins.
    # Contact Support lives here now as a MESSAGE button (2026-11-07):
    # the old reply-keyboard button is gone; tapping it opens a
    # support session (usr_support) instead of sending a DM blindly.
    btns = build_user_menu_rows()
    try:
        safe_text = user_menu_text or "👇"
        if banner_config.get("msg_id") and banner_config.get("chat_id"):
            try:
                b_msg = await client.get_messages(
                    banner_config["chat_id"], ids=banner_config["msg_id"]
                )
                if b_msg and b_msg.media:
                    await client.send_file(
                        entity, b_msg.media, caption=safe_text, buttons=btns
                    )
                    return
            except Exception as banner_err:
                logger.warning(f"Banner load failed, falling back to text: {banner_err}")

        await client.send_message(entity, safe_text, buttons=btns, formatting_entities=premium_entities_for(safe_text))
    except Exception as e:
        logger.error(f"Menu error: {e}")


async def send_welcome_sequence(user, ref_id: int = 0):
    uid = user.id
    if uid in recently_welcomed or uid in banned_users:
        return
    recently_welcomed.add(uid)

    if getattr(user, "is_bot", False):
        asyncio.create_task(remove_welcome_cooldown(uid))
        return

    try:
        full_user = await client.get_input_entity(uid)
        if not isinstance(full_user, InputPeerUser):
            asyncio.create_task(remove_welcome_cooldown(uid))
            return
        access_hash = full_user.access_hash
    except Exception:
        asyncio.create_task(remove_welcome_cooldown(uid))
        return

    is_new_user = uid not in tracked_users
    tracked_users[uid] = access_hash

    valid_ref = 0
    if is_new_user and ref_id and ref_id != uid and ref_id in tracked_users:
        valid_ref = ref_id
        ref_meta = user_meta.setdefault(
            ref_id, {"referred_by": 0, "referrals": 0, "last_seen": "Unknown", "vip": 0, "tier": "none"}
        )
        ref_meta["referrals"] = ref_meta.get("referrals", 0) + 1
        if ref_meta["referrals"] >= 5:
            ref_meta["tier"] = "diamond"
            ref_meta["vip"] = 1
        save_user(ref_id, tracked_users[ref_id], blocked=(ref_id in blocked_users))
        try:
            await send_premium(
                ref_id,
                f"{ui_header('NEW REFERRAL REWARD', 'VIP INVITE ENGINE')}\n\n"
                f"🎉 **A new member joined via your personal invite link!**\n"
                f"🏆 **Total Invites:** `{ref_meta['referrals']}`\n"
                f"💎 **VIP Status:** `{user_tier_label(ref_meta) + ' UNLOCKED' if normalise_user_tier(ref_meta) != 'none' else str(ref_meta['referrals']) + '/5 Invites'}`",
            )
        except Exception:
            pass

    if uid not in user_meta:
        user_meta[uid] = {
            "referred_by": valid_ref,
            "referrals": 0,
            "last_seen": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "vip": 0,
            "tier": "none",
        }

    save_user(uid, access_hash, blocked=False)
    blocked_users.discard(uid)

    if is_new_user and uid not in ADMIN_IDS:
        asyncio.create_task(notify_admins_new_user(user, referred_by=valid_ref))

    if not welcome_enabled or uid in ADMIN_IDS:
        asyncio.create_task(remove_welcome_cooldown(uid))
        return

    for step in sorted(saved_messages.keys()):
        item = saved_messages[step]
        try:
            if item["type"] == "forward":
                try:
                    await client.get_messages(item["from_chat"], ids=item["msg_id"])
                except Exception:
                    continue
                await client.forward_messages(
                    full_user, item["msg_id"], item["from_chat"]
                )
            else:
                await send_premium(full_user, item["text"])
            await asyncio.sleep(0.5)
        except UserIsBlockedError:
            blocked_users.add(uid)
            save_user(uid, access_hash, blocked=True)
            return
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds)
        except Exception:
            continue

    asyncio.create_task(remove_welcome_cooldown(uid))


@client.on(events.ChatAction())
async def chat_action(event):
    if event.user_joined or event.user_added:
        user = await event.get_user()
        if user and user.id not in banned_users:
            await send_welcome_sequence(user)
            if user.id not in ADMIN_IDS:
                await send_user_menu(user)


@client.on(events.Raw(types=UpdateBotChatInviteRequester))
async def join_request(event):
    try:
        if event.user_id in banned_users:
            return
        user = await client.get_entity(event.user_id)
        await send_welcome_sequence(user)
        if event.user_id not in ADMIN_IDS:
            await send_user_menu(user)
    except Exception:
        pass


# ------------------ START COMMAND, REFERRAL & VIP PROFILE ------------------
@client.on(events.NewMessage(pattern=r"(?i)^(/start(?:\s+(.+))?|panel|menu|admin)$"))
async def start(event):
    if event.sender_id in banned_users:
        return await reply_premium(event, 
            "🚫 **Access Revoked:** Your account has been restricted from using this service."
        )

    raw_cmd = event.raw_text.strip()
    cmd_lower = raw_cmd.lower()
    if cmd_lower in ("panel", "menu", "admin") and event.sender_id not in ADMIN_IDS:
        return

    if maintenance_mode and event.sender_id not in ADMIN_IDS:
        return await reply_premium(event, 
            f"{ui_header('VIP SYSTEM UPGRADE', 'SCHEDULED MAINTENANCE')}\n\n"
            "⚡ Our core servers are currently undergoing a scheduled upgrade.\n"
            "⏳ *Please check back in a few minutes!*"
        )

    ref_id = 0
    arg_match = event.pattern_match.group(2)
    if arg_match and arg_match.startswith("ref_"):
        ref_str = arg_match.replace("ref_", "").strip()
        if ref_str.isdigit():
            ref_id = int(ref_str)

    user_chat_state[event.sender_id] = False
    admin_chat_state.pop(event.sender_id, None)

    if event.sender_id in blocked_users:
        blocked_users.discard(event.sender_id)
        access_hash = tracked_users.get(event.sender_id, 0)
        save_user(event.sender_id, access_hash, blocked=False)

    if event.sender_id in ADMIN_IDS:
        boot_frames = [
            (
                "**👑 EXECUTIVE AUTH**\n"
                "🔐 `Verifying Root Credentials...`\n"
                "`▰▰▰▰▱▱▱▱▱▱ 42%`",
                0.24,
            ),
            (
                "**👑 EXECUTIVE AUTH**\n"
                "✨ `Mounting Luxury Command Deck...`\n"
                "`▰▰▰▰▰▰▰▰▰▰ 100%`",
                0.24,
            ),
        ]
        boot_msg = await play_animation(event, boot_frames)
        try:
            await boot_msg.delete()
        except Exception:
            pass

        # Send reply keyboard + interactive inline glass dashboard
        await respond_premium(event, 
            "⌨️ *Executive Reply Keyboard Mounted.*", buttons=get_admin_keyboard()
        )
        await respond_premium(
            event, build_admin_home_text(), buttons=get_admin_inline_hub()
        )
    else:
        user = await event.get_sender()
        if user:
            await send_welcome_sequence(user, ref_id=ref_id)
            # The force-join gate used to live only behind the removed
            # Hack/Prediction buttons; enforce it here instead so the
            # configured channels still mean something.
            if force_channels and not await is_user_joined(event.sender_id):
                await send_force_join_prompt(event)
            else:
                await send_user_menu(user)


def build_vip_lounge_card(uid: int) -> tuple[str, list]:
    meta = user_meta.get(
        uid, {"referred_by": 0, "referrals": 0, "last_seen": "Today", "vip": 0, "tier": "none"}
    )
    refs = meta.get("referrals", 0)
    tier = normalise_user_tier(meta)
    is_vip = tier != "none"
    bot_uname = bot_username_cache or "bot"
    ref_link = f"https://t.me/{bot_uname}?start=ref_{uid}"
    pct = min(100, int((refs / 5) * 100))

    share_text = quote(
        "🔥 Join this VIP bot for member updates, support and VIP perks!"
    )
    share_url = f"https://t.me/share/url?url={quote(ref_link)}&text={share_text}"

    text = (
        f"{ui_header('ROYAL VIP LOUNGE', 'PERSONAL MEMBERSHIP CARD')}\n\n"
        f"┏━━━ **🪪 MEMBER CREDENTIALS** ━━━┓\n"
        f"┃ 🆔 **Account ID:** `{uid}`\n"
        f"┃ 🎖 **Tier Status:** `{user_tier_label(meta) if is_vip else '🔹 STANDARD MEMBER'}`\n"
        f"┃ 📅 **Joined On:** `{user_join_dates.get(uid, 'Today')}`\n"
        f"┃ 👥 **Direct Invites:** `{refs} / 5 Friends`\n"
        f"┃ 📊 **VIP Unlock:** `{make_bar(pct, style='gold')} {pct}%`\n"
        f"┗━━━━━━━━━━━━━━━━━━━━━━━━━━┛\n\n"
        f"🔗 **Your Exclusive Referral Link:**\n`{ref_link}`\n\n"
        f"🎁 *Invite 5 friends using the button below to unlock **👑 DIAMOND VIP** priority access & instant support!*"
    )
    btns = [
        [ubtn("Share Invite Link with Friends", share_url, style="primary", icon=PREMIUM_EMOJI["gift"])],
        [ibtn("Top VIP Leaderboard", data=b"usr_vip_leaderboard", style="primary", icon=PREMIUM_EMOJI["trophy"])],
    ]
    return text, btns


@client.on(events.NewMessage(pattern=r"(?i)^(/vip|/profile|/myid|/invite)$"))
async def user_vip_profile_cmd(event):
    uid = event.sender_id
    if uid in banned_users:
        return
    increment_click("vip_profile")
    text, btns = build_vip_lounge_card(uid)
    await reply_premium(event, text, buttons=btns)


@client.on(events.CallbackQuery(pattern=b"^usr_vip_leaderboard$"))
async def usr_vip_leaderboard_cb(event):
    await event.answer("🏆 Loading Top Inviters...")
    ranked = sorted(
        user_meta.items(), key=lambda x: x[1].get("referrals", 0), reverse=True
    )[:5]
    medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣"]
    lines = []
    for idx, (u_id, m_data) in enumerate(ranked):
        r_cnt = m_data.get("referrals", 0)
        if r_cnt > 0:
            masked = f"{str(u_id)[:4]}•••{str(u_id)[-2:]}"
            lines.append(
                f"┃ {medals[idx]} **User `{masked}`** — `{r_cnt} Invites` {'👑' if m_data.get('vip') else ''}"
            )
    board_body = (
        "\n".join(lines)
        if lines
        else "┃ *No referrals recorded yet. Be the #1 Top Inviter!*"
    )
    text = (
        f"{ui_header('VIP HALL OF FAME', 'TOP REFERRAL LEADERBOARD')}\n\n"
        f"┏━━━ **🏆 TOP 5 INVITERS** ━━━┓\n"
        f"{board_body}\n"
        f"┗━━━━━━━━━━━━━━━━━━━━━━━━━┛\n\n"
        f"💎 *Reach 5 invites to claim your automatic Crown!*"
    )
    btns = [[ibtn("Back to My VIP Card", data=b"usr_vip_back", icon=PREMIUM_EMOJI["left"])]]
    try:
        await edit_premium(event, text, buttons=btns)
    except Exception:
        pass


@client.on(events.CallbackQuery(pattern=b"^usr_vip_back$"))
async def usr_vip_back_cb(event):
    await event.answer()
    text, btns = build_vip_lounge_card(event.sender_id)
    try:
        await edit_premium(event, text, buttons=btns)
    except Exception:
        pass


# ------------------ USER KEYBOARD BUTTON HANDLERS & ANIMATIONS ------------------
@client.on(events.CallbackQuery(pattern=b"^usr_support$"))
async def user_support_cb(event):
    """Contact Support message button: open (or reuse) the user's
    support ticket and tell them its number — the seamless relay
    forwards their messages to the admins, and admin replies come
    back here."""
    if event.sender_id in banned_users:
        return await event.answer("🚫 Access Revoked.", alert=True)
    await event.answer()
    if not user_chat_state.get(event.sender_id):
        user_chat_state[event.sender_id] = True
        increment_click("support")
    ticket, is_new = create_ticket(event.sender_id)
    if is_new:
        ticket_line = f"🎫 **Ticket #{ticket['id']} khul gaya!**\n\n"
    else:
        ticket_line = (
            f"🎫 **Ticket #{ticket['id']} pehle se khula hai.**\n\n"
        )
    await respond_premium(
        event,
        f"{ui_header('SUPPORT', 'CONTACT ADMIN')}\n\n"
        f"{ticket_line}"
        "👉 *Apna message yahin bhejo — admin ko forward ho jayega, "
        "aur admin ka jawab yahin wapas aayega.*",
        buttons=[
            [
                ibtn(
                    "End Support",
                    data=b"usr_end_support",
                    style="danger",
                    icon=PREMIUM_EMOJI["lock"],
                )
            ]
        ],
    )


@client.on(events.CallbackQuery(pattern=b"^usr_end_support$"))
async def user_end_support_cb(event):
    ticket = get_open_ticket(event.sender_id)
    if ticket:
        close_ticket(ticket["id"])
    user_chat_state[event.sender_id] = False
    await event.answer("🔒 Support tunnel closed.")
    try:
        ticket_line = (
            f"\n🎫 **Ticket #{ticket['id']} band ho gaya.**\n"
            if ticket
            else ""
        )
        await edit_premium(
            event,
            f"{ui_header('SESSION TERMINATED', 'VIP CONCIERGE DESK')}\n\n"
            "🔒 **Your support chat session has been closed.**\n"
            f"{ticket_line}"
            "👉 *Just send a message here anytime to reconnect.*"
        )
    except Exception:
        pass


@client.on(events.CallbackQuery(pattern=rb"^usr_btn_(\d+)$"))
async def custom_button_tap(event):
    """A user tapped an admin-created custom MESSAGE button: show
    that button's stored message text to them. Callback buttons
    only — no URL, no web app, no forwarding anywhere."""
    if event.sender_id in banned_users:
        return await event.answer("🚫 Access Revoked.", alert=True)
    try:
        btn_id = int(event.pattern_match.group(1))
    except (ValueError, TypeError):
        return await event.answer("❌ Bad button.", alert=True)
    btn = custom_buttons.get(btn_id)
    if not btn:
        return await event.answer("❌ Ye button ab nahi hai.", alert=True)
    # Outside its active window, the button answers why instead of
    # showing its messages — and the tap does NOT count as a click.
    status, when = button_window_status(btn)
    if status == "expired":
        return await event.answer(
            f"⏰ Ye button expire ho gaya — {format_window_ist(when)} tak live tha.",
            alert=True,
        )
    if status == "future":
        return await event.answer(
            f"⏰ Ye button abhi live nahi hua — {format_window_ist(when)} se live hoga.",
            alert=True,
        )
    await event.answer()
    # One DB block for the whole tap: the total counter AND the
    # analytics event (button, user, time). Best-effort — a failed
    # count/record never breaks the tap; the sender name is only
    # used in the admin-only detail view.
    sender_name = ""
    _get_sender = getattr(event, "get_sender", None)
    if callable(_get_sender):
        try:
            _sender = await _get_sender()
            sender_name = getattr(_sender, "first_name", "") or ""
        except Exception:
            sender_name = ""
    record_button_click(btn_id, event.sender_id, sender_name)
    # Same rendering path as the creation preview, per message: the
    # button's stored entities (the admin's original premium emojis)
    # + the 261-map for plain Unicode emojis, originals winning on
    # overlap. Every message goes out in the order it was set; if one
    # fails mid-sequence, log it and keep going with the rest. A
    # message with stored media goes out as that media, with its text
    # as the caption — except voice notes and stickers, which take no
    # caption: the media goes first and the caption follows as its
    # own text message, so neither is ever dropped.
    for idx, msg in enumerate(get_button_messages(btn)):
        try:
            plain, entities = render_button_message(
                msg["text"], msg.get("entities") or []
            )
            media_file = media_to_input_file(msg.get("media"))
            media_kind = (msg.get("media") or {}).get("kind")
            if media_file is not None:
                if media_kind in _MEDIA_KINDS_WITHOUT_CAPTION:
                    await event.respond(file=media_file, formatting_entities=[])
                    if plain:
                        await event.respond(plain, formatting_entities=entities)
                elif plain:
                    await event.respond(plain, formatting_entities=entities, file=media_file)
                else:
                    await event.respond(file=media_file, formatting_entities=[])
            else:
                await event.respond(plain, formatting_entities=entities)
        except Exception as exc:
            logger.error(
                f"Custom button tap: button {btn_id} message "
                f"{idx + 1}/{len(get_button_messages(btn))} failed: {exc}"
            )


# =====================================================================
# 👑 ZERO-SLASH LUXURY ADMIN KEYBOARD & INLINE HUB HANDLERS
# =====================================================================


def build_stats_payload() -> tuple[str, list]:
    total_u = len(tracked_users)
    active_count = total_u - len(blocked_users)
    health_pct = int((active_count / max(1, total_u)) * 100) if total_u else 100
    j_today, j_yest, vip_cnt = get_growth_metrics()

    banner_status = "🟢 Active" if banner_config.get("msg_id") else "🔴 None"
    force_status = (
        f"🟢 {len(force_channels)} Ch" if force_channels else "🔴 OFF"
    )
    total_clicks = sum(click_stats.values())

    btns = [
        [ibtn("Refresh Live Telemetry", data=b"adm_refresh_stats", icon=PREMIUM_EMOJI["refresh"])],
        HOME_BACK_ROW,
    ]

    msg = (
        f"{admin_header('📊 EXECUTIVE ANALYTICS', 'REAL-TIME TELEMETRY & METRICS')}\n\n"
        + admin_section(
            "👥 AUDIENCE & HEALTH",
            [
                f"Uptime — `{get_uptime()}`",
                f"Total Peers — `{total_u}` (🟢 `{active_count}` active)",
                f"Health — `{make_bar(health_pct, style='gold')} {health_pct}%`",
                f"Growth — `+{j_today}` today · `+{j_yest}` yesterday",
                f"Diamond VIPs — `{vip_cnt}` · Admins — `{len(ADMIN_IDS)}`",
                f"Blocked — `{len(blocked_users)}` · Banned — `{len(banned_users)}`",
            ],
        )
        + "\n\n"
        + admin_section(
            f"🎯 MODULE ENGAGEMENT ({total_clicks})",
            [
                f"Support Desk — `{click_stats.get('support', 0)}` sessions",
                f"VIP Lounge — `{click_stats.get('vip_profile', 0)}` views",
            ],
        )
        + "\n\n"
        + admin_section(
            "⚙️ ENGINE CONFIG",
            [
                f"Welcome — `{'🟢 ON' if welcome_enabled else '🔴 OFF'}` (`{len(saved_messages)}` steps)",
                f"Theme — `{anim_style.upper()}`",
                f"Maint Mode — `{'🔴 ON' if maintenance_mode else '🟢 OFF'}`",
                f"Banner — `{banner_status}` · Force — `{force_status}`",
            ],
        )
    )
    return msg, btns


@client.on(events.NewMessage(pattern=r"^(?:📊 )?(/stats|Stats)$"))
@admin_only
async def stats_btn_handler(event):
    admin_chat_state.pop(event.sender_id, None)
    scan_frames = [
        ("📡 `[TELEMETRY] Querying SQLite Nodes & Click Metrics...`\n`▰▰▰▰▱▱▱▱▱▱ 40%`", 0.25),
        ("📊 `[TELEMETRY] Compiling Executive Report...`\n`▰▰▰▰▰▰▰▰▰▱ 92%`", 0.25),
    ]
    scan_msg = await play_animation(event, scan_frames)
    msg, btns = build_stats_payload()
    await edit_premium(scan_msg, msg, buttons=btns)


@client.on(events.NewMessage(pattern=r"^(?:📈 )?(/status|Status)$"))
@admin_only
async def status_btn_handler(event):
    admin_chat_state.pop(event.sender_id, None)
    t0 = time.perf_counter()
    diag_frames = [
        ("⚙️ `[DIAGNOSTICS] Pinging Telegram MTProto Data Centers...`", 0.24),
        ("🟢 `[DIAGNOSTICS] Measuring SQLite & Event Loop Latency...`", 0.24),
    ]
    diag_msg = await play_animation(event, diag_frames)
    ping_ms = (time.perf_counter() - t0) * 1000
    db_size_kb = (
        os.path.getsize(DB_PATH) / 1024 if os.path.exists(DB_PATH) else 0.0
    )

    step_rows = [
        f"**Step {s}:** `{d['type'].upper()}`"
        for s, d in sorted(saved_messages.items())
    ]
    status_text = (
        f"{admin_header('⚙️ SYSTEM DIAGNOSTICS', 'MTPROTO & DATABASE HEALTH')}\n\n"
        + admin_section(
            "⚡ CORE METRICS",
            [
                f"State — `{'🛠 MAINTENANCE' if maintenance_mode else 'OPTIMAL (100%)'}`",
                f"Loop Latency — `{ping_ms:.1f} ms`",
                f"SQLite Footprint — `{db_size_kb:.1f} KB`",
                f"Uptime — `{get_uptime()}`",
                f"Auto-Replies — `{len(auto_replies)}` rules",
                f"FX Engine — `{anim_style.upper()}`",
            ],
        )
        + "\n\n"
        + admin_section(
            "🔢 WELCOME PIPELINE",
            step_rows if step_rows else ["*No welcome steps configured*"],
        )
    )
    await edit_premium(diag_msg, status_text, buttons=[HOME_BACK_ROW])


def build_theme_studio_payload() -> tuple[str, list]:
    btns = [
        [
            ibtn(
                f"{'👑 ' if anim_style == 'royal_gold' else ''}Royal Gold (Luxury)",
                data=b"adm_theme_royal_gold",
                style="success" if anim_style == "royal_gold" else None,
                icon=PREMIUM_EMOJI["crown"],
            )
        ],
        [
            ibtn(
                f"{'✅ ' if anim_style == 'cyberpunk' else ''}Cyberpunk",
                data=b"adm_theme_cyberpunk",
                style="success" if anim_style == "cyberpunk" else None,
                icon=PREMIUM_EMOJI["robot"],
            ),
            ibtn(
                f"{'✅ ' if anim_style == 'matrix' else ''}Matrix Code",
                data=b"adm_theme_matrix",
                style="success" if anim_style == "matrix" else None,
                icon=PREMIUM_EMOJI["numbers"],
            ),
        ],
        [
            ibtn(
                f"{'✅ ' if anim_style == 'quantum' else ''}Quantum AI",
                data=b"adm_theme_quantum",
                style="success" if anim_style == "quantum" else None,
                icon=PREMIUM_EMOJI["sparkles"],
            ),
            ibtn(
                f"{'✅ ' if anim_style == 'stealth' else ''}Stealth (Instant)",
                data=b"adm_theme_stealth",
                style="success" if anim_style == "stealth" else None,
                icon=PREMIUM_EMOJI["ghost"],
            ),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('🎨 FX ANIMATION STUDIO', 'VISUAL MOTION PRESETS')}\n\n"
        f"**Active Motion Theme** — `{anim_style.upper()}`\n\n"
        "• **👑 Royal Gold** — framed luxury cards, `▰▱` gold progress bars.\n"
        "• **⚡ Cyberpunk** — high-tech terminal visuals & progress blocks.\n"
        "• **🟢 Matrix Code** — binary stream visuals.\n"
        "• **⚛️ Quantum AI** — entanglement FX.\n"
        "• **👻 Stealth** — zero delay, instant, no animation.\n\n"
        f"👇 *Select a preset to apply globally:*"
    )
    return text, btns


@client.on(events.NewMessage(pattern=r"^(?:🎨 )?Anim Theme$"))
@admin_only
async def anim_theme_menu_btn(event):
    admin_chat_state.pop(event.sender_id, None)
    text, btns = build_theme_studio_payload()
    await reply_premium(event, text, buttons=btns)


@client.on(events.NewMessage(pattern=r"^(?:🛠️ )?Maintenance$"))
@admin_only
async def maintenance_toggle_btn(event):
    global maintenance_mode
    admin_chat_state.pop(event.sender_id, None)
    maintenance_mode = not maintenance_mode
    set_setting("maintenance_mode", "1" if maintenance_mode else "0")
    status_str = (
        "🔴 ENABLED (Users Paused)" if maintenance_mode else "🟢 DISABLED (Bot Live)"
    )
    await reply_premium(event, 
        f"{admin_header('🛠️ MAINTENANCE GATE', 'SYSTEM ACCESS CONTROL')}\n\n"
        f"**Current Mode** — **{status_str}**",
        buttons=[HOME_BACK_ROW],
    )


@client.on(events.NewMessage(pattern=r"^(?:👋 )?(/togglewelcome|Toggle Welcome)$"))
@admin_only
async def toggle_welcome_btn(event):
    global welcome_enabled
    admin_chat_state.pop(event.sender_id, None)
    welcome_enabled = not welcome_enabled
    set_setting("welcome_enabled", "1" if welcome_enabled else "0")
    await reply_premium(event, 
        f"{admin_header('👋 WELCOME SEQUENCE', 'ONBOARDING')}\n\n"
        f"**Welcome Sequence Protocol** — `{'🟢 ENABLED' if welcome_enabled else '🔴 DISABLED'}`",
        buttons=[HOME_BACK_ROW],
    )


@client.on(events.NewMessage(pattern=r"^(?:🧹 )?(/cleanup|Cleanup)$"))
@admin_only
async def cleanup_btn(event):
    admin_chat_state.pop(event.sender_id, None)
    clean_frames = [
        ("🧹 `[VACUUM] Scanning database for dead/blocked accounts...`", 0.3),
        ("🗑️ `[PURGE] Wiping unreachable peers & optimizing SQLite...`", 0.3),
    ]
    c_msg = await play_animation(event, clean_frames)

    with get_connection() as conn:
        conn.execute("DELETE FROM users WHERE blocked=1")
    removed = len(blocked_users)
    for uid in list(blocked_users):
        tracked_users.pop(uid, None)
        user_meta.pop(uid, None)
        user_join_dates.pop(uid, None)
    blocked_users.clear()
    await edit_premium(c_msg, 
        f"{admin_header('🧹 DATABASE OPTIMIZED', 'SQLITE VACUUM COMPLETE')}\n\n"
        + admin_section(
            "🗑 PURGE REPORT",
            [
                f"Purged Dead Peers — `{removed}`",
                f"Active Clean Peers — `{len(tracked_users)}`",
            ],
        ),
        buttons=[HOME_BACK_ROW],
    )


@client.on(events.NewMessage(pattern=r"^(?:💾 )?(/backup|Backup)$"))
@admin_only
async def backup_btn(event):
    admin_chat_state.pop(event.sender_id, None)
    b_frames = [
        ("🔐 `[BACKUP] Serializing user hashes, referrals & settings...`", 0.28),
        ("📦 `[EXPORT] Compressing JSON archive & verifying integrity...`", 0.28),
    ]
    b_msg = await play_animation(event, b_frames)

    data = build_backup_data()
    file = "backup.json"
    with open(file, "w") as f:
        json.dump(data, f)
    try:
        await b_msg.delete()
    except Exception:
        pass
    try:
        await client.send_file(
            event.chat_id,
            file,
            caption=(
                f"📁 **PROBOT-X MASTER BACKUP**\n"
                f"Total Peers — `{len(tracked_users)}` · Uptime — `{get_uptime()}`"
            ),
        )
    except Exception as e:
        await reply_premium(event, f"❌ **Backup failed:** `{e}`")
    finally:
        if os.path.exists(file):
            os.remove(file)


# --- 🔍 FIND USER (VIP DOSSIER) ---
@client.on(events.NewMessage(pattern=r"^(?:🔍 )?Find User$"))
@admin_only
async def find_user_btn(event):
    admin_id = event.sender_id
    await reply_premium(event, 
        f"{admin_header('🔍 VIP USER INSPECTOR', 'DEEP DOSSIER LOOKUP')}\n\n"
        "👉 **Send the target user's Numeric Telegram UID below:**",
        buttons=CANCEL_BTN,
    )
    admin_chat_state[admin_id] = {"step": "inspect_user_id"}


# --- 1. INTERACTIVE BROADCAST MENU ---
# ------------------ TARGETED BROADCAST ------------------
# Advance (2026-11-07): the broadcast hub gains an audience picker
# before the payload is asked for. "all" stays the default; "vip"
# means any tier, "nonvip" means Standard members only.
BROADCAST_AUDIENCES = {
    "all": ("👥 All Users", "All users"),
    "vip": ("👑 VIPs Only", "VIPs only (any tier)"),
    "nonvip": ("🔹 Non-VIP", "Non-VIP (Standard)"),
    "silver": ("🥈 Silver", "Silver tier"),
    "gold": ("🥇 Gold", "Gold tier"),
    "diamond": ("👑 Diamond", "Diamond tier"),
}


def broadcast_targets(audience: str = "all") -> list[int]:
    """Reachable users for an audience. Blocked users are never
    targets. An unknown audience falls back to all."""
    if audience == "vip":
        return [
            uid
            for uid in tracked_users
            if uid not in blocked_users
            and normalise_user_tier(user_meta.get(uid, {})) != "none"
        ]
    if audience == "nonvip":
        return [
            uid
            for uid in tracked_users
            if uid not in blocked_users
            and normalise_user_tier(user_meta.get(uid, {})) == "none"
        ]
    if audience in ("silver", "gold", "diamond"):
        return [
            uid
            for uid in tracked_users
            if uid not in blocked_users
            and normalise_user_tier(user_meta.get(uid, {})) == audience
        ]
    return [uid for uid in tracked_users if uid not in blocked_users]


def build_broadcast_audience_payload() -> tuple[str, list]:
    """Audience picker shown after a broadcast mode is tapped —
    before the payload is asked for. The mode lives in
    admin_chat_state["mode"]; tapping an audience carries it on."""
    btns = []
    for key, (label, _) in BROADCAST_AUDIENCES.items():
        count = len(broadcast_targets(key))
        btns.append(
            [
                ibtn(
                    f"{label} ({count})",
                    data=f"adm_bc_aud_{key}".encode(),
                    style="success" if key == "all" else None,
                    icon=PREMIUM_EMOJI["megaphone"],
                )
            ]
        )
    btns.append(
        [ibtn("⬅ Back", data=b"adm_bc_hub", icon=PREMIUM_EMOJI["left"])]
    )
    btns.append(HOME_BACK_ROW)
    text = (
        f"{admin_header('👥 BROADCAST AUDIENCE', 'WHO GETS THIS?')}\n\n"
        "👉 **Kisko bhejna hai?** Audience chuno — phir message bhejdo.\n\n"
        "💡 *Default: All users. VIP = koi bhi tier; Non-VIP = Standard.*"
    )
    return text, btns


def build_broadcast_hub_payload() -> tuple[str, list]:
    active_targets = len(tracked_users) - len(blocked_users)
    btns = [
        [ibtn("Standard Broadcast (Live Radar)", data=b"adm_bc_normal", style="success", icon=PREMIUM_EMOJI["megaphone"])],
        [ibtn("Broadcast + Auto-Pin Message", data=b"adm_bc_pin", style="success", icon=PREMIUM_EMOJI["pin"])],
        [ibtn("Scheduled Timer Broadcast", data=b"adm_bc_sched", style="success", icon=PREMIUM_EMOJI["stopwatch"])],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('📣 VIP BROADCAST ENGINE', 'MASS TRANSMISSION SUITE v4.0')}\n\n"
        + admin_section(
            "📡 TARGET TELEMETRY",
            [
                f"Total Database — `{len(tracked_users)}` peers",
                f"Reachable Targets — `{active_targets}` peers",
                f"VIPs — `{len(broadcast_targets('vip'))}` · Non-VIP — `{len(broadcast_targets('nonvip'))}`",
                f"Silver — `{len(broadcast_targets('silver'))}` · Gold — `{len(broadcast_targets('gold'))}` · Diamond — `{len(broadcast_targets('diamond'))}`",
                "Radar Refresh Rate — `Every 3 Users`",
            ],
        )
        + "\n\n👇 *Select your transmission mode below:*"
    )
    return text, btns


@client.on(events.NewMessage(pattern=r"^(?:📣 )?Broadcast$"))
@admin_only
async def broadcast_menu_btn(event):
    admin_chat_state.pop(event.sender_id, None)
    text, btns = build_broadcast_hub_payload()
    await reply_premium(event, text, buttons=btns)


# --- 2. INTERACTIVE SEND DM ---
@client.on(events.NewMessage(pattern=r"^(?:✉️ )?Send Message$"))
@admin_only
async def send_dm_btn(event):
    admin_id = event.sender_id
    prompt = await reply_premium(event, 
        f"{admin_header('✉️ DIRECT VIP MESSAGING', '1-ON-1 DIRECT MESSAGE')}\n\n"
        "👉 **Type and send the target user's Numeric UID:**",
        buttons=CANCEL_BTN,
    )
    admin_chat_state[admin_id] = {
        "step": "waiting_for_id",
        "target_id": None,
        "prompt_id": prompt.id,
    }


# --- 3. INTERACTIVE WELCOME SEQUENCE MENU ---
@client.on(events.NewMessage(pattern=r"^(?:🎬 )?Set Sequence$"))
@admin_only
async def sequence_menu_btn(event):
    admin_chat_state.pop(event.sender_id, None)
    active_steps = (
        ", ".join(f"Step {s}" for s in sorted(saved_messages.keys())) or "None"
    )
    btns = [
        [
            ibtn("Step 1", data=b"adm_seq_set_1", style="success", icon=PREMIUM_EMOJI["numbers"]),
            ibtn("Step 2", data=b"adm_seq_set_2", style="success", icon=PREMIUM_EMOJI["numbers"]),
            ibtn("Step 3", data=b"adm_seq_set_3", style="success", icon=PREMIUM_EMOJI["numbers"]),
        ],
        [
            ibtn("Step 4", data=b"adm_seq_set_4", style="success", icon=PREMIUM_EMOJI["numbers"]),
            ibtn("Step 5", data=b"adm_seq_set_5", style="success", icon=PREMIUM_EMOJI["numbers"]),
        ],
        [
            ibtn("Del 1", data=b"adm_seq_del_1", style="danger", icon=PREMIUM_EMOJI["trash"]),
            ibtn("Del 2", data=b"adm_seq_del_2", style="danger", icon=PREMIUM_EMOJI["trash"]),
            ibtn("Del 3", data=b"adm_seq_del_3", style="danger", icon=PREMIUM_EMOJI["trash"]),
        ],
        [ibtn("Wipe ALL Welcome Steps", data=b"adm_seq_del_all", style="danger", icon=PREMIUM_EMOJI["broom"])],
        HOME_BACK_ROW,
    ]
    await reply_premium(event, 
        f"{admin_header('🎬 ONBOARDING PIPELINE', 'WELCOME SEQUENCE BUILDER')}\n\n"
        f"**Configured Steps** — `{active_steps}`\n\n"
        "👇 *Tap a slot below to assign or delete a welcome step:*",
        buttons=btns,
    )


# --- 4. INTERACTIVE MENU & BANNER CUSTOMIZER ---
def build_menu_banner_payload() -> tuple[str, list]:
    b_stat = "🟢 Active" if banner_config.get("msg_id") else "🔴 Not Set"
    anim_stat = f"🟢 {anim_style.upper()}" if animations_enabled else "🔴 OFF"
    btns = [
        [ibtn("Edit Menu Prompt Text", data=b"adm_mb_text", icon=PREMIUM_EMOJI["write"])],
        [
            ibtn("Upload Banner Media", data=b"adm_mb_setbanner", style="success", icon=PREMIUM_EMOJI["frame"]),
            ibtn("Remove Banner", data=b"adm_mb_delbanner", style="danger", icon=PREMIUM_EMOJI["trash"]),
        ],
        [ibtn("Change Support @Handle", data=b"adm_mb_support", icon=PREMIUM_EMOJI["chat"])],
        [
            ibtn(f"Switch Theme ({anim_style.upper() if animations_enabled else 'OFF'})", data=b"adm_open_theme", icon=PREMIUM_EMOJI["palette"]),
            ibtn("Preview Menu", data=b"adm_mb_preview", icon=PREMIUM_EMOJI["eye"]),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('🎨 BRANDING & FX STUDIO', 'MENU & BANNER CUSTOMIZER')}\n\n"
        + admin_section(
            "🎨 CURRENT BRANDING",
            [
                f"Prompt Text — `{user_menu_text}`",
                f"Media Banner — `{b_stat}`",
                f"Concierge ID — `{support_username}`",
                f"Motion FX — `{anim_stat}`",
            ],
        )
        + "\n\n👇 *Choose a branding element to customize:*"
    )
    return text, btns


@client.on(events.NewMessage(pattern=r"^(?:🖼️ )?Menu & Banner$"))
@admin_only
async def menu_banner_btn(event):
    admin_chat_state.pop(event.sender_id, None)
    text, btns = build_menu_banner_payload()
    await reply_premium(event, text, buttons=btns)


# --- 5. INTERACTIVE MULTI-FORCE JOIN MENU ---
def build_force_join_payload() -> tuple[str, list]:
    f_stat = (
        ", ".join(f"@{c}" for c in force_channels) if force_channels else "🔴 Disabled"
    )
    btns = [
        [
            ibtn("Configure Channel(s)", data=b"adm_fj_set", style="success", icon=PREMIUM_EMOJI["link"]),
            ibtn("Disable Gate", data=b"adm_fj_clear", style="danger", icon=PREMIUM_EMOJI["unlock"]),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('🔗 FORCE SUBSCRIBE GATE', 'MULTI-CHANNEL ACCESS CONTROL')}\n\n"
        f"**Active Channels ({len(force_channels)})** — `{f_stat}`\n\n"
        f"💡 *Supports 1 or multiple channels (comma-separated). Ensure the bot has Admin rights in each channel!*"
    )
    return text, btns


@client.on(events.NewMessage(pattern=r"^(?:🔗 )?Force Join$"))
@admin_only
async def force_join_menu_btn(event):
    admin_chat_state.pop(event.sender_id, None)
    text, btns = build_force_join_payload()
    await reply_premium(event, text, buttons=btns)


# --- 6. INTERACTIVE AUTO-REPLIES MENU ---
def build_auto_replies_payload() -> tuple[str, list]:
    btns = [
        [ibtn("Create Auto-Reply Rule", data=b"adm_ar_add", style="success", icon=PREMIUM_EMOJI["plus"])],
        [
            ibtn(f"View Rules ({len(auto_replies)})", data=b"adm_ar_list", icon=PREMIUM_EMOJI["page"]),
            ibtn("Delete Rule", data=b"adm_ar_del", style="danger", icon=PREMIUM_EMOJI["trash"]),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('💬 AI AUTO-RESPONDER', 'SMART KEYWORD INTERCEPTOR')}\n\n"
        f"**Active Trigger Rules** — `{len(auto_replies)}`\n\n"
        f"👇 *Manage instant automated support responses below:*"
    )
    return text, btns


@client.on(events.NewMessage(pattern=r"^(?:💬 )?Auto-Replies$"))
@admin_only
async def auto_replies_menu_btn(event):
    admin_chat_state.pop(event.sender_id, None)
    text, btns = build_auto_replies_payload()
    await reply_premium(event, text, buttons=btns)


# --- 7. INTERACTIVE ADMIN & SECURITY MENU ---
@client.on(events.NewMessage(pattern=r"^(?:👑 )?Manage Admins$"))
@admin_only
async def manage_admins_menu_btn(event):
    admin_chat_state.pop(event.sender_id, None)
    btns = [
        [
            ibtn("Promote Admin", data=b"adm_sec_addadmin", style="success", icon=PREMIUM_EMOJI["plus"]),
            ibtn("Revoke Admin", data=b"adm_sec_deladmin", style="danger", icon=PREMIUM_EMOJI["cross"]),
        ],
        [
            ibtn(
                f"Admin Roster ({len(ADMIN_IDS)})", data=b"adm_sec_listadmins",
                icon=PREMIUM_EMOJI["people"],
            )
        ],
        [
            ibtn("Ban User", data=b"adm_sec_ban", style="danger", icon=PREMIUM_EMOJI["no_entry"]),
            ibtn(
                f"Unban User ({len(banned_users)})", data=b"adm_sec_unban", style="success",
                icon=PREMIUM_EMOJI["check"],
            ),
        ],
        HOME_BACK_ROW,
    ]
    await reply_premium(event, 
        f"{admin_header('👑 SECURITY & CLEARANCE', 'ADMIN & BAN MANAGEMENT')}\n\n"
        f"**Authorized Admins** — `{len(ADMIN_IDS)}` · **Banned Peers** — `{len(banned_users)}`\n\n"
        "👇 *Select a security action below:*",
        buttons=btns,
    )


# --- 8. INTERACTIVE RESTORE MENU ---
@client.on(events.NewMessage(pattern=r"^(?:🔄 )?Restore$"))
@admin_only
async def restore_menu_btn(event):
    admin_chat_state.pop(event.sender_id, None)
    has_auto = os.path.exists("auto_backup.json")
    btns = [
        [ibtn("Upload Backup (.json) File", data=b"adm_res_upload", style="primary", icon=PREMIUM_EMOJI["inbox"])],
    ]
    if has_auto:
        btns.insert(
            0,
            [
                ibtn(
                    "Instant Restore (auto_backup.json)", data=b"adm_res_auto", style="success",
                    icon=PREMIUM_EMOJI["refresh"],
                )
            ],
        )
    btns.append(HOME_BACK_ROW)

    await reply_premium(event, 
        f"{admin_header('🔄 RECOVERY CENTER', 'DATABASE SNAPSHOT RESTORE')}\n\n"
        "👇 *Select a recovery source to restore your users & settings:*",
        buttons=btns,
    )


# =====================================================================
# 🎯 INLINE CALLBACK HANDLERS FOR ADMIN SUB-MENUS
# =====================================================================
def build_set_tier_payload(target_uid: int) -> tuple[str, list]:
    """Tier picker for a user's dossier: none / silver / gold /
    diamond, with the current tier marked."""
    current = normalise_user_tier(user_meta.get(target_uid, {}))
    btns = []
    for tier in VIP_TIERS:
        mark = "✅ " if tier == current else ""
        btns.append(
            [
                ibtn(
                    f"{mark}{VIP_TIER_LABELS[tier]}",
                    data=f"adm_settier_{target_uid}_{tier}".encode(),
                    style="primary" if tier == current else None,
                    icon=PREMIUM_EMOJI["diamond"],
                )
            ]
        )
    btns.append(
        [
            ibtn(
                "⬅ Back to Dossier",
                data=f"adm_dossier_{target_uid}".encode(),
                icon=PREMIUM_EMOJI["left"],
            )
        ]
    )
    btns.append(HOME_BACK_ROW)
    text = (
        f"{admin_header('🎖 SET VIP TIER', f'UID: {target_uid}')}\n\n"
        f"**Abhi ka Tier** — `{VIP_TIER_LABELS[current]}`\n\n"
        "👉 **Kaunsa tier set karna hai?**"
    )
    return text, btns


async def render_user_dossier(event, target_uid: int, is_edit: bool = True):
    in_db = target_uid in tracked_users
    is_blk = target_uid in blocked_users
    is_ban = target_uid in banned_users
    j_date = user_join_dates.get(target_uid, "Unknown")
    meta = user_meta.get(
        target_uid, {"referred_by": 0, "referrals": 0, "last_seen": "Unknown", "vip": 0, "tier": "none"}
    )
    tier = normalise_user_tier(meta)

    u_name = "Unknown"
    u_handle = "None"
    try:
        ent = await client.get_entity(target_uid)
        u_name = (
            f"{getattr(ent, 'first_name', '') or ''} {getattr(ent, 'last_name', '') or ''}".strip()
            or "User"
        )
        if getattr(ent, "username", None):
            u_handle = f"@{ent.username}"
    except Exception:
        pass

    status_badge = (
        "🚫 BANNED"
        if is_ban
        else (
            "🔴 BLOCKED BOT"
            if is_blk
            else ("🟢 ACTIVE PEER" if in_db else "⚪ NOT IN DB")
        )
    )
    dossier_btns = [
        [
            ibtn(
                "Send Direct Message", data=f"adm_quickdm_{target_uid}".encode(), style="primary", icon=PREMIUM_EMOJI["mail"]
            )
        ],
        [
            ibtn(
                "🎖 Set Tier",
                data=f"adm_settier_{target_uid}".encode(), style="primary", icon=PREMIUM_EMOJI["diamond"],
            ),
            ibtn(
                "Unban User" if is_ban else "Ban User",
                data=f"adm_secunbanid_{target_uid}".encode()
                if is_ban
                else f"adm_quickban_{target_uid}".encode(),
                style="success" if is_ban else "danger",
                icon=PREMIUM_EMOJI["check"] if is_ban else PREMIUM_EMOJI["no_entry"],
            ),
        ],
        HOME_BACK_ROW,
    ]
    text = (
        f"{admin_header('👤 VIP PEER DOSSIER', 'EXECUTIVE INTELLIGENCE CARD')}\n\n"
        + admin_section(
            "👤 IDENTITY RECORD",
            [
                f"Name — `{u_name}`",
                f"Handle — `{u_handle}`",
                f"UID — `{target_uid}`",
                f"Status — `{status_badge}`",
                f"Tier — `{user_tier_label(meta)}`",
                f"Invites — `{meta.get('referrals', 0)}` (Ref by: `{meta.get('referred_by', 0)}`)",
                f"Joined — `{j_date}`",
                f"Last Seen — `{meta.get('last_seen', 'Unknown')}`",
            ],
        )
    )
    if is_edit:
        await edit_premium(event, text, buttons=dossier_btns)
    else:
        await respond_premium(event, text, buttons=dossier_btns)


def _cb_state_messages(state: dict) -> list:
    """(text, entities, media) triples of the messages collected so
    far in a create-button flow — the "messages" list when present,
    else the legacy single text. A message counts with text OR media."""
    msgs = state.get("messages")
    if isinstance(msgs, list) and msgs:
        return [
            (
                m.get("text") or "",
                m.get("entities") or [],
                _clean_button_media(m.get("media")),
            )
            for m in msgs
            if isinstance(m, dict) and (m.get("text") or m.get("media"))
        ]
    return [
        (state.get("text") or "", state.get("text_entities") or [], None)
    ]


def _cb_more_prompt(state: dict) -> tuple[str, list]:
    """STEP 3/4: ask whether to add another message, or finish."""
    n = len(state.get("messages") or [])
    btns = [
        [
            ibtn("➕ Add another", data=b"adm_cb_add_more", style="success", icon=PREMIUM_EMOJI["plus"]),
            ibtn("✅ Bas, ho gaya", data=b"adm_cb_done_msgs", style="primary", icon=PREMIUM_EMOJI["check"]),
        ],
        CANCEL_BTN[0],
    ]
    text = (
        f"{admin_header('💬 MESSAGE TEXT LOCKED', 'STEP 3/4: AUR MESSAGE?')}\n\n"
        f"✅ **{n} message{'s' if n != 1 else ''} lock ho {'gaye' if n != 1 else 'gaya'}.**\n\n"
        "👉 **Aur message add karna hai?** — tap karne par saare messages ek ke baad ek aayenge:"
    )
    return text, btns


def _cb_style_buttons() -> list:
    """STEP 4/4 colour buttons (tap, or type the colour name)."""
    return [
        [
            ibtn("🔵 Blue", data=b"adm_cb_style_blue", style="primary"),
            ibtn("🟢 Green", data=b"adm_cb_style_green", style="success"),
        ],
        [
            ibtn("🔴 Red", data=b"adm_cb_style_red", style="danger"),
            ibtn("⚪ Grey", data=b"adm_cb_style_grey"),
        ],
        CANCEL_BTN[0],
    ]


@client.on(events.CallbackQuery(pattern=b"^adm_"))
async def admin_callback_router(event):
    global banner_config, force_channels, animations_enabled, anim_style, maintenance_mode, broadcast_cancel_flag
    if event.sender_id not in ADMIN_IDS:
        return await event.answer("❌ Access Denied!", alert=True)

    admin_id = event.sender_id
    data = event.data.decode("utf-8")

    if data == "adm_bc_stop":
        broadcast_cancel_flag = True
        await event.answer("🛑 Aborting broadcast...", alert=True)
        return

    if data == "adm_home":
        admin_chat_state.pop(admin_id, None)
        await event.answer("🏠 Console Home")
        try:
            await edit_premium(
                event, build_admin_home_text(), buttons=get_admin_inline_hub()
            )
        except Exception:
            await respond_premium(
                event, build_admin_home_text(), buttons=get_admin_inline_hub()
            )
        return

    if data == "adm_cancel":
        admin_chat_state.pop(admin_id, None)
        await event.answer("Dismissed")
        try:
            await event.delete()
        except Exception:
            try:
                await edit_premium(event, "🚫 **Operation Dismissed.**")
            except Exception:
                pass
        return

    if data == "adm_open_bc":
        await event.answer()
        text, btns = build_broadcast_hub_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_theme":
        await event.answer()
        text, btns = build_theme_studio_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_mb":
        await event.answer()
        text, btns = build_menu_banner_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_fj":
        await event.answer()
        text, btns = build_force_join_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_open_ar":
        await event.answer()
        text, btns = build_auto_replies_payload()
        await edit_premium(event, text, buttons=btns)
        return

    # --- Custom message buttons: manage / create / delete ---
    if data == "adm_open_cb":
        await event.answer()
        text, ents, btns = build_custom_buttons_payload()
        await event.edit(text, formatting_entities=ents, buttons=btns)
        return

    if data.startswith("adm_cb_detail_"):
        try:
            target_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad button.", alert=True)
        payload = build_custom_button_detail_payload(target_id)
        if payload is None:
            return await event.answer("❌ Ye button ab nahi hai.", alert=True)
        await event.answer()
        text, ents, btns = payload
        await event.edit(text, formatting_entities=ents, buttons=btns)
        return

    if data.startswith("adm_cb_sched_"):
        try:
            target_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad button.", alert=True)
        if target_id not in custom_buttons:
            return await event.answer("❌ Ye button ab nahi hai.", alert=True)
        await event.answer()
        admin_chat_state[admin_id] = {
            "step": "cb_step_schedule",
            "btn_id": target_id,
        }
        btn = custom_buttons[target_id]
        current = button_window_line(btn) or "Always live (koi window nahi)"
        await edit_premium(event,
            f"{admin_header('📅 BUTTON SCHEDULE', f'#{target_id} · ' + btn['name'])}\n\n"
            f"**Abhi:** {current}\n\n"
            "👉 **Window bhejo — `FROM | UNTIL` (IST), jaise:**\n"
            "`2026-11-08 18:00 | 2026-11-10 18:00`\n\n"
            "• Sirf date bhi chalegi (`2026-11-08` = us din 00:00 se, `2026-11-10` = us din 23:59 tak).\n"
            "• Ek side khaali rakh sakte ho (`2026-11-08 18:00 |` = us time se hamesha live).\n"
            "• Window hatane ke liye `clear` bhejo.",
            buttons=CANCEL_BTN,
        )
        return

    if data == "adm_cb_create":
        await event.answer()
        admin_chat_state[admin_id] = {"step": "cb_step_name"}
        await edit_premium(event,
            f"{admin_header('🔘 CREATE MESSAGE BUTTON', 'STEP 1/4: NAME')}\n\n"
            "👉 **Button ka naam bhejo (1–30 characters)** — yehi naam user ko button par dikhega:",
            buttons=CANCEL_BTN,
        )
        return

    if data == "adm_cb_add_more":
        state = admin_chat_state.get(admin_id)
        if state is None or state.get("step") != "cb_step_more":
            return await event.answer("❌ Pehle naam aur message text do.", alert=True)
        state["step"] = "cb_step_text_more"
        n = len(state.get("messages") or [])
        await event.answer()
        await edit_premium(event,
            f"{admin_header('💬 ADD MESSAGE', f'STEP 3/4: MESSAGE {n + 1}')}\n\n"
            f"👉 **Message {n + 1} bhejo (text ya koi media) — ye tap karne par {n + 1} number par dikhega:**",
            buttons=CANCEL_BTN,
        )
        return

    if data == "adm_cb_done_msgs":
        state = admin_chat_state.get(admin_id)
        if state is None or state.get("step") != "cb_step_more":
            return await event.answer("❌ Pehle naam aur message text do.", alert=True)
        state["step"] = "cb_step_style"
        await event.answer()
        await edit_premium(event,
            f"{admin_header('🎨 COLOUR CHUNO', 'STEP 4/4: COLOUR')}\n\n"
            "👉 **Button ka COLOUR chuno — neeche wale coloured button par tap karo, ya colour ka naam type karo (blue / green / red / grey):**",
            buttons=_cb_style_buttons(),
        )
        return

    if data.startswith("adm_cb_style_"):
        chosen = data.replace("adm_cb_style_", "")
        state = admin_chat_state.get(admin_id)
        if state is None or state.get("step") != "cb_step_style":
            return await event.answer("❌ Pehle naam aur message text do.", alert=True)
        if validate_button_colour(chosen) is None:
            return await event.answer("❌ Colour: blue, green, red ya grey.", alert=True)
        state["style"] = chosen
        state["step"] = "cb_confirm"
        await event.answer(f"Colour: {chosen}")
        preview_btns = [
            [
                ibtn("✅ Confirm & Create", data=b"adm_cb_confirm", style="success", icon=PREMIUM_EMOJI["check"]),
                ibtn("❌ Cancel", data=b"adm_cb_cancel", style="danger", icon=PREMIUM_EMOJI["cross"]),
            ]
        ]
        # Preview on the SAME rendering path as the tap, so what the
        # admin sees here is exactly what users will get — all messages.
        preview_text, preview_ents = preview_custom_button_multi(
            state["name"], chosen, _cb_state_messages(state)
        )
        await event.edit(preview_text, formatting_entities=preview_ents, buttons=preview_btns)
        return

    if data == "adm_cb_confirm":
        state = admin_chat_state.get(admin_id)
        if state is None or state.get("step") != "cb_confirm":
            return await event.answer("❌ Koi button create nahi ho raha.", alert=True)
        admin_chat_state.pop(admin_id, None)
        msgs = _cb_state_messages(state)
        try:
            btn_id = create_custom_button(
                state["name"],
                msgs[0][0],
                state.get("style", "blue"),
                admin_id,
                entities=msgs[0][1],
                icon=state.get("name_icon"),
                messages=msgs,
                name_entities=state.get("name_entities"),
            )
        except ValueError as e:
            await event.answer(str(e), alert=True)
            text, ents, btns = build_custom_buttons_payload()
            await event.edit(text, formatting_entities=ents, buttons=btns)
            return
        await event.answer("✅ Button created!", alert=True)
        text, payload_ents, btns = build_custom_buttons_payload()
        # Echo the name with the admin's OWN premium emoji, same as
        # BUTTON NAME LOCKED — not the map's version of it. The
        # payload's own entities (every button's name + preview)
        # are shifted in after the header.
        done_plain, done_ents = render_premium_with_name(
            f"✅ **Button ban gaya!** `#{btn_id}` **{state['name']}** (`{state.get('style', 'blue')}`) • {len(msgs)} message{'s' if len(msgs) != 1 else ''}\n\n",
            state["name"],
            state.get("name_entities"),
        )
        shift = _utf16_len(done_plain)
        done_ents_all = list(done_ents) + _shift_entity_objects(payload_ents, shift)
        await event.edit(done_plain + text, formatting_entities=done_ents_all, buttons=btns)
        return

    if data == "adm_cb_cancel":
        admin_chat_state.pop(admin_id, None)
        await event.answer("Cancelled")
        text, ents, btns = build_custom_buttons_payload()
        await event.edit(text, formatting_entities=ents, buttons=btns)
        return

    if data.startswith("adm_cb_del_"):
        try:
            target_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        btn = custom_buttons.get(target_id)
        if not btn:
            return await event.answer("❌ Ye button ab nahi hai.", alert=True)
        await event.answer()
        confirm_btns = [
            [
                ibtn("🗑 Yes, Delete", data=f"adm_cb_delok_{target_id}".encode(), style="danger", icon=PREMIUM_EMOJI["trash"]),
                ibtn("Cancel", data=b"adm_open_cb", icon=PREMIUM_EMOJI["cross"]),
            ]
        ]
        # The name + message preview render with the button's OWN
        # stored premium emojis, not their plain alt characters.
        # A video-only first message has no text — show its media tag.
        _first = get_button_messages(btn)[0]
        _del_preview = _first["text"][:120]
        if not _del_preview and _first.get("media") is not None:
            _del_preview = _media_tag(_first["media"])
        del_plain, del_ents = render_text_with_button_entities(
            f"{admin_header('🗑 DELETE BUTTON?', 'CONFIRM')}\n\n"
            f"**Button** — `{btn['name']}`\n"
            f"💬 _{_del_preview}_",
            btn,
            preview=_del_preview,
        )
        await event.edit(del_plain, formatting_entities=del_ents, buttons=confirm_btns)
        return

    if data.startswith("adm_cb_delok_"):
        try:
            target_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        gone = custom_buttons.get(target_id)
        name = gone.get("name", str(target_id)) if gone else str(target_id)
        gone_name_ents = gone.get("name_entities") if gone else None
        if delete_custom_button(target_id):
            await event.answer("🗑 Button deleted!", alert=True)
        else:
            await event.answer("❌ Ye button ab nahi hai.", alert=True)
        text, payload_ents, btns = build_custom_buttons_payload()
        head_plain, head_ents = render_premium_with_name(
            f"🗑 **Button delete ho gaya:** `{name}`\n\n",
            name,
            gone_name_ents,
        )
        shift = _utf16_len(head_plain)
        head_ents_all = list(head_ents) + _shift_entity_objects(payload_ents, shift)
        await event.edit(head_plain + text, formatting_entities=head_ents_all, buttons=btns)
        return

    if data == "adm_toggle_maint_inline":
        maintenance_mode = not maintenance_mode
        set_setting("maintenance_mode", "1" if maintenance_mode else "0")
        await event.answer(
            f"🔴 Maintenance: {'ON' if maintenance_mode else 'OFF'}", alert=True
        )
        try:
            await edit_premium(
                event, build_admin_home_text(), buttons=get_admin_inline_hub()
            )
        except Exception:
            pass
        return

    if data == "adm_refresh_stats":
        await event.answer("⚡ Refreshing live telemetry...")
        msg, btns = build_stats_payload()
        try:
            await edit_premium(event, msg, buttons=btns)
        except Exception:
            pass
        return

    if data == "adm_open_btn_analytics":
        await event.answer()
        text, btns = build_button_analytics_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_btn_analytics_"):
        try:
            btn_id = int(data.replace("adm_btn_analytics_", ""))
        except ValueError:
            return await event.answer("❌ Bad button.", alert=True)
        await event.answer()
        text, btns = build_button_click_detail_payload(btn_id)
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_theme_"):
        chosen = data.replace("adm_theme_", "")
        if chosen in ("royal_gold", "cyberpunk", "matrix", "quantum", "stealth"):
            anim_style = chosen
            animations_enabled = chosen != "stealth"
            set_setting("anim_style", anim_style)
            set_setting("animations_enabled", "1" if animations_enabled else "0")
            await event.answer(f"🎬 Theme set to {anim_style.upper()}!", alert=True)
            text, btns = build_theme_studio_payload()
            try:
                await edit_premium(event, text, buttons=btns)
            except Exception:
                pass
        return

    if data == "adm_mb_toggle_anim":
        animations_enabled = not animations_enabled
        set_setting("animations_enabled", "1" if animations_enabled else "0")
        anim_stat = "🟢 ON" if animations_enabled else "🔴 OFF"
        await event.answer(f"🎬 Animations: {anim_stat}", alert=True)
        text, btns = build_menu_banner_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_dossier_"):
        try:
            target_uid = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        await event.answer("Opening VIP Dossier...")
        await render_user_dossier(event, target_uid, is_edit=False)
        return

    if data.startswith("adm_settier_"):
        # adm_settier_<uid> -> tier picker; adm_settier_<uid>_<tier>
        # -> set that tier and re-render the dossier.
        parts = data.split("_")
        try:
            target_uid = int(parts[2])
        except (ValueError, IndexError):
            return await event.answer("❌ Bad callback data.", alert=True)
        if len(parts) == 3:
            await event.answer()
            text, btns = build_set_tier_payload(target_uid)
            await edit_premium(event, text, buttons=btns)
            return
        tier = parts[3] if len(parts) > 3 else ""
        if tier not in VIP_TIERS:
            return await event.answer("❌ Bad tier.", alert=True)
        set_user_tier(target_uid, tier)
        await event.answer(
            f"🎖 Tier set: {VIP_TIER_LABELS[tier]}!", alert=True
        )
        await render_user_dossier(event, target_uid, is_edit=True)
        return

    if data.startswith("adm_togglevip_"):
        # Legacy toggle (old dossier keyboards in flight): diamond
        # on / off. Kept working; the dossier now shows Set Tier.
        try:
            target_uid = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        meta = user_meta.get(target_uid, {})
        new_tier = "none" if normalise_user_tier(meta) == "diamond" else "diamond"
        set_user_tier(target_uid, new_tier)
        await event.answer(
            f"💎 VIP {'Granted' if new_tier == 'diamond' else 'Revoked'}!", alert=True
        )
        await render_user_dossier(event, target_uid, is_edit=True)
        return

    # --- Support tickets: list / detail / close / reopen ---
    if data == "adm_open_tickets":
        await event.answer()
        text, btns = build_tickets_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_ticket_"):
        try:
            ticket_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad ticket.", alert=True)
        await event.answer()
        text, btns = build_ticket_detail_payload(ticket_id)
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_close_ticket_"):
        try:
            ticket_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad ticket.", alert=True)
        ticket = close_ticket(ticket_id)
        if not ticket:
            return await event.answer("❌ Ticket nahi mila.", alert=True)
        user_chat_state[ticket["user_id"]] = False
        try:
            await send_premium(
                ticket["user_id"],
                f"🎫 **Ticket #{ticket['id']} band ho gaya.**\n\n"
                "👉 *Naya message bhejoge to naya ticket khul jayega.*",
            )
        except Exception:
            pass
        await event.answer(f"🎫 Ticket #{ticket['id']} closed.")
        text, btns = build_ticket_detail_payload(ticket_id)
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_reopen_ticket_"):
        try:
            ticket_id = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad ticket.", alert=True)
        ticket = reopen_ticket(ticket_id)
        if not ticket:
            return await event.answer("❌ Ticket nahi mila.", alert=True)
        user_chat_state[ticket["user_id"]] = True
        try:
            await send_premium(
                ticket["user_id"],
                f"🎫 **Ticket #{ticket['id']} phir se khul gaya.**\n\n"
                "👉 *Apna message yahin bhejo.*",
            )
        except Exception:
            pass
        await event.answer(f"🎫 Ticket #{ticket['id']} reopened.")
        text, btns = build_ticket_detail_payload(ticket_id)
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_quickdm_"):
        try:
            target_uid = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        await event.answer()
        prompt = await respond_premium(event, 
            f"{admin_header('✉️ DIRECT VIP DISPATCH', f'TARGET UID: {target_uid}')}\n\n"
            f"✍️ **Send your Message, Photo, Video, or Voice Note below:**",
            buttons=CANCEL_BTN,
        )
        admin_chat_state[admin_id] = {
            "step": "waiting_for_msg",
            "target_id": target_uid,
            "prompt_id": prompt.id,
        }
        return

    if data.startswith("adm_quickban_"):
        try:
            target_uid = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        if target_uid in ADMIN_IDS:
            return await event.answer("❌ Cannot ban an Admin!", alert=True)
        banned_users.add(target_uid)
        with get_connection() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO banned (user_id) VALUES (?)", (target_uid,)
            )
        await event.answer(f"🚫 User {target_uid} Banned!", alert=True)
        await respond_premium(event, 
            f"🚫 **User `{target_uid}` has been permanently BANNED.**",
            buttons=[HOME_BACK_ROW],
        )
        return

    if data == "adm_wipemsg":
        key = (event.chat_id, event.message_id)
        if key in admin_msg_map:
            target_msgs = admin_msg_map[key]
            for adm_id_item, msg_id_item in target_msgs:
                try:
                    await client.delete_messages(adm_id_item, [msg_id_item])
                except Exception:
                    pass
                admin_msg_map.pop((adm_id_item, msg_id_item), None)
            await event.answer("✅ Wiped from all Admin panels!")
        else:
            try:
                await event.delete()
            except Exception:
                pass
            await event.answer("🗑 Message deleted!")
        return

    if data == "adm_bc_hub":
        await event.answer()
        text, btns = build_broadcast_hub_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data in ("adm_bc_normal", "adm_bc_pin", "adm_bc_sched"):
        # Mode tap -> audience picker first; the payload comes
        # after the audience is chosen (step "broadcast_audience").
        mode = {
            "adm_bc_normal": "normal",
            "adm_bc_pin": "pin",
            "adm_bc_sched": "sched",
        }[data]
        await event.answer()
        admin_chat_state[admin_id] = {"step": "broadcast_audience", "mode": mode}
        text, btns = build_broadcast_audience_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data.startswith("adm_bc_aud_"):
        # Audience picked: carry the mode + audience on. Scheduled
        # broadcasts go to the timer step next; the others go
        # straight to the payload prompt.
        audience = data.split("_")[-1]
        if audience not in BROADCAST_AUDIENCES:
            audience = "all"
        state = admin_chat_state.get(admin_id, {})
        mode = state.get("mode", "normal")
        if mode not in ("normal", "pin", "sched"):
            mode = "normal"
        count = len(broadcast_targets(audience))
        aud_label = BROADCAST_AUDIENCES[audience][0]
        await event.answer()
        if mode == "sched":
            admin_chat_state[admin_id] = {
                "step": "broadcast_sched_time",
                "audience": audience,
            }
            await edit_premium(event,
                f"{admin_header('⏱ SCHEDULED BROADCAST', 'STEP 1/2: COUNTDOWN TIMER')}\n\n"
                f"👥 **Audience:** `{aud_label} — {count} users`\n\n"
                "👉 **Enter the delay in minutes before firing (e.g., `10`, `30`, `60`):**",
                buttons=CANCEL_BTN,
            )
            return
        should_pin = mode == "pin"
        mode_str = "📌 Broadcast + Auto-Pin" if should_pin else "📨 Standard Broadcast"
        await edit_premium(event,
            f"{admin_header('📣 ' + mode_str.upper(), 'READY FOR PAYLOAD')}\n\n"
            f"👥 **Audience:** `{aud_label} — {count} users`\n\n"
            f"👉 **Send or forward the Message, Photo, Video, or Post to transmit to `{count}` users:**",
            buttons=CANCEL_BTN,
        )
        admin_chat_state[admin_id] = {
            "step": "broadcast_send",
            "pin": should_pin,
            "delay_min": 0,
            "audience": audience,
        }
        return

    if data.startswith("adm_seq_set_"):
        step_num = int(data.split("_")[-1])
        await event.answer()
        await edit_premium(event, 
            f"{admin_header(f'🎬 WELCOME STEP {step_num}', 'ONBOARDING CONFIGURATOR')}\n\n"
            f"👉 **Send the Text, Photo, Video, or Forwarded Post for Step {step_num}:**",
            buttons=CANCEL_BTN,
        )
        admin_chat_state[admin_id] = {"step": "set_seq_step", "seq_step": step_num}
        return

    if data.startswith("adm_seq_del_"):
        target = data.split("_")[-1]
        if target == "all":
            saved_messages.clear()
            with get_connection() as conn:
                conn.execute("DELETE FROM messages")
            await event.answer("🗑 All sequence steps cleared!", alert=True)
            await edit_premium(event, 
                "🗑 **All Welcome Sequence steps have been wiped!**",
                buttons=[HOME_BACK_ROW],
            )
        else:
            step_num = int(target)
            saved_messages.pop(step_num, None)
            with get_connection() as conn:
                conn.execute("DELETE FROM messages WHERE step=?", (step_num,))
            await event.answer(f"🗑 Step {step_num} deleted!", alert=True)
            await edit_premium(event, 
                f"🗑 **Welcome Sequence Step {step_num} removed!**",
                buttons=[HOME_BACK_ROW],
            )
        return

    if data == "adm_mb_text":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('✍️ EDIT MENU PROMPT', 'USER KEYBOARD CAPTION')}\n\n"
            f"📌 **Current Text:**\n{user_menu_text}\n"
            f"{ui_divider()}\n"
            "👉 **Send the new Menu Text (send `👇` for default minimal style):**",
            buttons=CANCEL_BTN,
        )
        admin_chat_state[admin_id] = {"step": "set_menu_text"}
        return

    if data == "adm_mb_setbanner":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('🖼️ UPLOAD VIP BANNER', 'MENU MEDIA HEADER')}\n\n"
            "👉 **Send any Photo, Video, or GIF to display above the user keyboard menu:**",
            buttons=CANCEL_BTN,
        )
        admin_chat_state[admin_id] = {"step": "set_banner_media"}
        return

    if data == "adm_mb_delbanner":
        banner_config = {"msg_id": 0, "chat_id": 0}
        set_setting("banner_config", json.dumps(banner_config))
        await event.answer("🗑 Banner Removed!", alert=True)
        text, btns = build_menu_banner_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_mb_support":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('🎧 CONCIERGE HANDLE', 'SUPPORT CONTACT CONFIG')}\n\n"
            f"📌 **Current Handle:** `{support_username}`\n\n"
            "👉 **Send the new `@username` for user support inquiries:**",
            buttons=CANCEL_BTN,
        )
        admin_chat_state[admin_id] = {"step": "set_support_id"}
        return

    if data == "adm_mb_preview":
        await event.answer("👁 Generating live user menu preview...")
        await send_user_menu(admin_id)
        await respond_premium(event, 
            "💡 *Tip: Type `panel` or `/start` anytime to restore your Executive Admin Keyboard.*",
            buttons=[HOME_BACK_ROW],
        )
        return

    if data == "adm_fj_set":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('🔗 CONFIGURE FORCE JOIN', 'CHANNEL GATEWAY SETUP')}\n\n"
            "👉 **Send your channel `@username` or `https://t.me/...` link:**\n"
            "💡 *For multiple channels, separate with commas (e.g. `@vip_ch1, @vip_ch2`)*\n\n"
            "⚠️ *Ensure the bot is promoted to Admin in each channel first!*",
            buttons=CANCEL_BTN,
        )
        admin_chat_state[admin_id] = {"step": "set_force_ch"}
        return

    if data == "adm_fj_clear":
        force_channels = []
        set_setting("force_channel", "")
        await event.answer("🔓 Force Join Disabled!", alert=True)
        text, btns = build_force_join_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_ar_add":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('💬 NEW AUTO-REPLY RULE', 'STEP 1/2: TRIGGER KEYWORD')}\n\n"
            "👉 **Send the trigger keyword (e.g., `price`, `help`, `vip`):**",
            buttons=CANCEL_BTN,
        )
        admin_chat_state[admin_id] = {"step": "ar_step_keyword"}
        return

    if data == "adm_ar_list":
        await event.answer()
        if not auto_replies:
            return await edit_premium(event, 
                "📭 **No Auto-Reply rules configured yet.**",
                buttons=[HOME_BACK_ROW],
            )
        msg = f"{admin_header('💬 ACTIVE AUTO-REPLIES', f'{len(auto_replies)} RULES LOADED')}\n\n"
        for kw, resp in auto_replies.items():
            short_resp = resp[:35] + "..." if len(resp) > 35 else resp
            msg += f"🔹 `{kw}` ➔ {short_resp}\n"
        await edit_premium(event, msg, buttons=[HOME_BACK_ROW])
        return

    if data == "adm_ar_del":
        await event.answer()
        if not auto_replies:
            return await edit_premium(event, 
                "📭 **No Auto-Reply rules to delete.**", buttons=[HOME_BACK_ROW]
            )
        kw_btns = []
        for kw in list(auto_replies.keys())[:15]:
            kw_btns.append(
                [ibtn(f"Delete '{kw}'", data=f"adm_ardelkw_{kw}".encode(), style="danger", icon=PREMIUM_EMOJI["trash"])]
            )
        kw_btns.append(HOME_BACK_ROW)
        await edit_premium(event, 
            f"{admin_header('🗑 DELETE AUTO-REPLY', 'TAP RULE TO REMOVE')}\n\n"
            "👇 *Tap any keyword below to delete it immediately:*",
            buttons=kw_btns,
        )
        return

    if data.startswith("adm_ardelkw_"):
        kw = data.replace("adm_ardelkw_", "", 1)
        auto_replies.pop(kw, None)
        with get_connection() as conn:
            conn.execute("DELETE FROM auto_replies WHERE keyword=?", (kw,))
        await event.answer(f"🗑 Deleted: {kw}", alert=True)
        text, btns = build_auto_replies_payload()
        await edit_premium(event, text, buttons=btns)
        return

    if data == "adm_sec_addadmin":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('👑 PROMOTE NEW ADMIN', 'GRANT EXECUTIVE ACCESS')}\n\n"
            "👉 **Send the Numeric Telegram UID of the new Admin:**",
            buttons=CANCEL_BTN,
        )
        admin_chat_state[admin_id] = {"step": "sec_add_admin"}
        return

    if data == "adm_sec_deladmin":
        await event.answer()
        sub_admins = [a for a in ADMIN_IDS if a not in ROOT_ADMINS]
        if not sub_admins:
            return await edit_premium(event, 
                "⚠️ **No Sub-Admins found (Root Admins cannot be removed).**",
                buttons=[HOME_BACK_ROW],
            )
        adm_btns = [
            [ibtn(f"Revoke Admin {aid}", data=f"adm_secdelid_{aid}".encode(), style="danger", icon=PREMIUM_EMOJI["cross"])]
            for aid in sub_admins
        ]
        adm_btns.append(HOME_BACK_ROW)
        await edit_premium(event, 
            f"{admin_header('👑 REVOKE ADMIN', 'SELECT SUB-ADMIN')}\n\n"
            "👇 *Tap an Admin ID below to revoke their privileges:*",
            buttons=adm_btns,
        )
        return

    if data.startswith("adm_secdelid_"):
        try:
            target_aid = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        if target_aid in ROOT_ADMINS:
            return await event.answer("❌ Cannot remove Root Admin!", alert=True)
        if target_aid in ADMIN_IDS:
            ADMIN_IDS.remove(target_aid)
        with get_connection() as conn:
            conn.execute("DELETE FROM admins WHERE user_id=?", (target_aid,))
        await event.answer("🗑 Admin Removed!", alert=True)
        await edit_premium(event, 
            f"🗑 **Admin `{target_aid}` privileges revoked!**",
            buttons=[HOME_BACK_ROW],
        )
        return

    if data == "adm_sec_listadmins":
        await event.answer()
        msg = f"{admin_header('👑 EXECUTIVE ROSTER', 'AUTHORIZED ADMINISTRATORS')}\n\n"
        for aid in ADMIN_IDS:
            role = "👑 **Root Admin**" if aid in ROOT_ADMINS else "🔹 **Sub Admin**"
            msg += f"• {role} — `{aid}`\n"
        await edit_premium(event, msg, buttons=[HOME_BACK_ROW])
        return

    if data == "adm_sec_ban":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('🚫 BLACKLIST USER', 'SECURITY RESTRICTION')}\n\n"
            "👉 **Send the Numeric UID of the user to Ban:**",
            buttons=CANCEL_BTN,
        )
        admin_chat_state[admin_id] = {"step": "sec_ban_user"}
        return

    if data == "adm_sec_unban":
        await event.answer()
        if not banned_users:
            return await edit_premium(event, 
                "✅ **Blacklist is currently empty.**", buttons=[HOME_BACK_ROW]
            )
        ub_btns = [
            [ibtn(f"Unban {uid}", data=f"adm_secunbanid_{uid}".encode(), style="success", icon=PREMIUM_EMOJI["check"])]
            for uid in list(banned_users)[:15]
        ]
        ub_btns.append(HOME_BACK_ROW)
        await edit_premium(event, 
            f"{admin_header('✅ UNBAN USER', 'RESTORE ACCESS')}\n\n"
            "👇 *Tap a User ID below to unban immediately (or type UID):*",
            buttons=ub_btns,
        )
        admin_chat_state[admin_id] = {"step": "sec_unban_user"}
        return

    if data.startswith("adm_secunbanid_"):
        try:
            target_uid = int(data.split("_")[-1])
        except ValueError:
            return await event.answer("❌ Bad callback data.", alert=True)
        banned_users.discard(target_uid)
        with get_connection() as conn:
            conn.execute("DELETE FROM banned WHERE user_id=?", (target_uid,))
        admin_chat_state.pop(admin_id, None)
        await event.answer(f"✅ Unbanned {target_uid}!", alert=True)
        await edit_premium(event, 
            f"✅ **User `{target_uid}` has been restored!**",
            buttons=[HOME_BACK_ROW],
        )
        return

    if data == "adm_res_auto":
        await event.answer("Restoring from auto_backup.json...")
        try:
            with open("auto_backup.json", "r") as f:
                bdata = json.load(f)
            restore_from_dict(bdata)
            await edit_premium(event, 
                f"{admin_header('✅ RESTORE COMPLETE', 'AUTO-BACKUP LOADED')}\n\n"
                f"✅ **Successfully restored `{len(tracked_users)}` peers!**",
                buttons=[HOME_BACK_ROW],
            )
        except Exception as e:
            await edit_premium(event, 
                f"❌ **Auto-Restore Failed:** `{e}`", buttons=[HOME_BACK_ROW]
            )
        return

    if data == "adm_res_upload":
        await event.answer()
        await edit_premium(event, 
            f"{admin_header('📥 UPLOAD SNAPSHOT', 'JSON DATABASE RESTORE')}\n\n"
            "👉 **Upload and send your `.json` backup file below:**",
            buttons=CANCEL_BTN,
        )
        admin_chat_state[admin_id] = {"step": "restore_upload_json"}
        return


# =====================================================================
# 🚀 BROADCAST ENGINE 4.0 (LUXURY TELEMETRY + EVERY 3 USERS + SCHEDULER)
# =====================================================================
async def execute_broadcast(
    event,
    should_pin: bool,
    manual_text: str = None,
    reply_msg_obj=None,
    delay_minutes: int = 0,
    audience: str = "all",
):
    global broadcast_cancel_flag
    if not tracked_users:
        return await reply_premium(event, "❌ No tracked users in database.")

    # Audience filter (default "all"): only the matched, reachable
    # users are ever sent to. An empty audience is reported, not
    # launched with zero targets.
    targets = broadcast_targets(audience)
    aud_label = BROADCAST_AUDIENCES.get(audience, BROADCAST_AUDIENCES["all"])[0]
    if not targets:
        return await reply_premium(
            event,
            f"❌ Is audience ({aud_label}) me koi reachable user nahi hai.",
        )

    broadcast_cancel_flag = False
    if delay_minutes > 0:
        sched_msg = await reply_premium(event, 
            f"{admin_header('⏱ BROADCAST QUEUED', 'TIMER COUNTDOWN ACTIVE')}\n\n"
            + admin_section(
                "⏳ SCHEDULE",
                [
                    f"Scheduled Launch — `In {delay_minutes} minutes`",
                    f"Audience — `{aud_label}`",
                    f"Target Audience — `{len(targets)}` peers",
                ],
            )
            + "\n\n💡 *Transmission will initiate automatically when countdown completes.*"
        )
        await asyncio.sleep(delay_minutes * 60)
        try:
            await sched_msg.delete()
        except Exception:
            pass

    total_targets = len(targets)
    stop_btn = [[ibtn("Abort Transmission", data=b"adm_bc_stop", style="danger", icon=PREMIUM_EMOJI["stop"])]]

    launch_frames = [
        (
            "**📡 BROADCAST ENGINE**\n"
            "⚡ `Locking peer database & warming threads...`\n"
            "`▰▰▰▰▱▱▱▱▱▱ 40%`",
            0.26,
        ),
        (
            "**📡 BROADCAST ENGINE**\n"
            f"🚀 `Igniting transmission to {total_targets} peers...`\n"
            "`▰▰▰▰▰▰▰▰▰▰ 100%`",
            0.26,
        ),
    ]
    status_msg = await play_animation(event, launch_frames)

    success = fail = skip = 0
    processed = 0
    bc_start_time = time.time()
    spin_idx = 0

    for uid in targets:
        if broadcast_cancel_flag:
            break

        old_hash = tracked_users.get(uid, 0)
        processed += 1
        if uid in blocked_users:
            skip += 1
        else:
            try:
                peer = await client.get_input_entity(uid)
                if reply_msg_obj:
                    sent = await client.forward_messages(
                        peer, reply_msg_obj.id, reply_msg_obj.chat_id
                    )
                elif manual_text is not None:
                    sent = await send_premium(peer, manual_text)
                elif event.fwd_from:
                    sent = await client.forward_messages(peer, event.id, event.chat_id)
                else:
                    sent = await send_premium(
                        peer, event.text or "", file=event.media
                    )

                if should_pin and sent:
                    try:
                        msg_to_pin = sent[0].id if isinstance(sent, list) else sent.id
                        await client.pin_message(peer, msg_to_pin, notify=True)
                    except Exception:
                        pass

                success += 1
                await asyncio.sleep(0.25)
            except FloodWaitError as e:
                await asyncio.sleep(e.seconds)
            except UserIsBlockedError:
                blocked_users.add(uid)
                save_user(uid, old_hash, blocked=True)
                fail += 1
            except Exception:
                fail += 1

        # 🔥 UPDATE EVERY 3 USERS (OR FINAL USER)
        if processed % 3 == 0 or processed == total_targets:
            pct = int((processed / total_targets) * 100)
            bar = make_bar(pct, style="gold")
            spinner = SPINNER_FRAMES[spin_idx % len(SPINNER_FRAMES)]
            spin_idx += 1

            elapsed = max(time.time() - bc_start_time, 0.1)
            speed = processed / elapsed
            remaining_users = total_targets - processed
            eta_str = format_eta(remaining_users / speed) if speed > 0 else "..."

            try:
                await edit_premium(status_msg, 
                    f"**{spinner} LIVE TRANSMISSION**\n"
                    f"`{bar} {pct}%`\n"
                    f"{ADMIN_RULE}\n\n"
                    + admin_section(
                        "📊 TELEMETRY STREAM",
                        [
                            f"Processed — `{processed} / {total_targets}`",
                            f"Delivered — `{success}`",
                            f"Failed/Blocked — `{fail}`",
                            f"Skipped — `{skip}`",
                            f"Velocity — `{speed:.1f} peers/s` · ETA — `{eta_str}`",
                        ],
                    ),
                    buttons=stop_btn,
                )
            except Exception:
                pass

    total_time = format_eta(time.time() - bc_start_time)
    header_title = (
        "🛑 TRANSMISSION ABORTED"
        if broadcast_cancel_flag
        else "✅ TRANSMISSION COMPLETE"
    )
    await edit_premium(status_msg, 
        f"{admin_header(header_title, 'BROADCAST SUMMARY REPORT')}\n\n"
        + admin_section(
            "📈 FINAL METRICS",
            [
                f"Audience — `{aud_label}`",
                f"Matched — `{total_targets}`",
                f"Processed — `{processed} / {total_targets}`",
                f"Delivered — `{success}`",
                f"Failed/Blocked — `{fail}`",
                f"Skipped — `{skip}`",
                f"Elapsed Time — `{total_time}`",
                f"Auto-Pinned — `{'Yes' if should_pin else 'No'}`",
            ],
        ),
        buttons=[HOME_BACK_ROW],
    )


# =====================================================================
# 🧠 MASTER INTERACTIVE STATE PROCESSOR (HANDLES ALL ADMIN INPUTS)
# =====================================================================
@client.on(
    events.NewMessage(
        func=lambda e: e.is_private
        and e.sender_id in ADMIN_IDS
        and e.sender_id in admin_chat_state
    )
)
async def handle_admin_chat_state(event):
    global user_menu_text, banner_config, support_username, force_channels
    admin_id = event.sender_id
    raw_txt = (event.raw_text or "").strip()

    if raw_txt.lower() in ADMIN_KB_LABELS or raw_txt.startswith("/"):
        return

    state = admin_chat_state.get(admin_id)
    if state is None:
        return
    step = state.get("step")

    # 0. Inspect User ID
    if step == "inspect_user_id":
        if not raw_txt.lstrip("-").isdigit():
            return await reply_premium(event, 
                "❌ **Invalid UID!** Please send a numeric Telegram ID:",
                buttons=CANCEL_BTN,
            )
        target_uid = int(raw_txt)
        admin_chat_state.pop(admin_id, None)
        scan_msg = await play_animation(
            event,
            [("🔍 `[DOSSIER] Querying peer profile & database records...`", 0.28)],
        )
        await render_user_dossier(scan_msg, target_uid, is_edit=True)

    # 1. Direct Message: Waiting for UID
    elif step == "waiting_for_id":
        if raw_txt.lstrip("-").isdigit():
            target_id = int(raw_txt)
            state["target_id"] = target_id
            state["step"] = "waiting_for_msg"
            await respond_premium(event, 
                f"{admin_header('🎯 TARGET LOCKED', f'UID: {target_id}')}\n\n"
                f"✍️ **Now send the Message, Photo, or Video to deliver:**",
                buttons=CANCEL_BTN,
            )
        else:
            await reply_premium(event, 
                "❌ **Invalid UID!** Please send a numeric ID:", buttons=CANCEL_BTN
            )

    # 2. Direct Message: Waiting for Message Content
    elif step == "waiting_for_msg":
        target_id = state["target_id"]
        admin_chat_state.pop(admin_id, None)
        try:
            access_hash = tracked_users.get(target_id, 0)
            peer = InputPeerUser(target_id, access_hash) if access_hash else target_id
            if event.text:
                await send_premium(peer, event.text, file=event.media)
            elif event.media:
                await send_premium(peer, file=event.media)
            user_chat_state[target_id] = True
            await respond_premium(event, 
                f"✅ **VIP Dispatch successfully delivered to `{target_id}`!**",
                buttons=[HOME_BACK_ROW],
            )
        except UserIsBlockedError:
            blocked_users.add(target_id)
            save_user(target_id, tracked_users.get(target_id, 0), blocked=True)
            await respond_premium(event, 
                "❌ **Delivery Failed:** User has blocked the bot.",
                buttons=[HOME_BACK_ROW],
            )
        except Exception as e:
            await respond_premium(event, 
                f"❌ **Delivery Failed:** `{e}`", buttons=[HOME_BACK_ROW]
            )

    # 3A. Scheduled Broadcast Step 1 (Minutes)
    elif step == "broadcast_sched_time":
        if not raw_txt.isdigit() or int(raw_txt) <= 0:
            return await reply_premium(event, 
                "❌ **Invalid Time!** Enter positive minutes (e.g. `15`):",
                buttons=CANCEL_BTN,
            )
        mins = int(raw_txt)
        state["delay_min"] = mins
        state["pin"] = False
        state["step"] = "broadcast_send"
        await reply_premium(event, 
            f"{admin_header('⏱ TIMER LOCKED', f'{mins} MINUTES DELAY')}\n\n"
            f"👉 **Now send the Message, Photo, or Video to broadcast in `{mins}m`:**",
            buttons=CANCEL_BTN,
        )

    # 3B. Broadcast Execution
    elif step == "broadcast_send":
        should_pin = state.get("pin", False)
        delay_min = state.get("delay_min", 0)
        audience = state.get("audience", "all")
        admin_chat_state.pop(admin_id, None)
        asyncio.create_task(
            execute_broadcast(
                event, should_pin, delay_minutes=delay_min, audience=audience
            )
        )

    # 4. Set Welcome Sequence Step
    elif step == "set_seq_step":
        seq_step = state["seq_step"]
        admin_chat_state.pop(admin_id, None)
        if event.media or event.fwd_from:
            data = {"type": "forward", "msg_id": event.id, "from_chat": event.chat_id}
        else:
            data = {"type": "text", "text": raw_txt}
        saved_messages[seq_step] = data
        save_message_step(seq_step, data)
        await reply_premium(event, 
            f"✅ **Welcome Pipeline Step {seq_step} Saved!**",
            buttons=[HOME_BACK_ROW],
        )

    # 5. Edit User Menu Text
    elif step == "set_menu_text":
        if not raw_txt:
            return await reply_premium(event, 
                "❌ Prompt text cannot be empty! Try again:", buttons=CANCEL_BTN
            )
        admin_chat_state.pop(admin_id, None)
        user_menu_text = raw_txt
        set_setting("user_menu_text", user_menu_text)
        await reply_premium(event, 
            f"✅ **User Menu Prompt Updated!**\n\nPreview:\n{user_menu_text}",
            buttons=[HOME_BACK_ROW],
        )

    # 6. Set Menu Banner Media
    elif step == "set_banner_media":
        if not event.media:
            return await reply_premium(event, 
                "❌ **Error:** Please send a Photo, Video, or GIF!",
                buttons=CANCEL_BTN,
            )
        admin_chat_state.pop(admin_id, None)
        banner_config = {"msg_id": event.id, "chat_id": event.chat_id}
        set_setting("banner_config", json.dumps(banner_config))
        await reply_premium(event, 
            "🖼️ **VIP Menu Banner Media Updated Successfully!**",
            buttons=[HOME_BACK_ROW],
        )

    # 7. Set Support Username
    elif step == "set_support_id":
        if not raw_txt:
            return await reply_premium(event, 
                "❌ Send a valid `@username`:", buttons=CANCEL_BTN
            )
        admin_chat_state.pop(admin_id, None)
        support_username = raw_txt if raw_txt.startswith("@") else f"@{raw_txt}"
        set_setting("support_username", support_username)
        await reply_premium(event, 
            f"✅ **Concierge Handle Updated:** `{support_username}`",
            buttons=[HOME_BACK_ROW],
        )

    # 8. Set Force Join Channel(s)
    elif step == "set_force_ch":
        if not raw_txt:
            return await reply_premium(event, 
                "❌ Send channel `@username`:", buttons=CANCEL_BTN
            )
        admin_chat_state.pop(admin_id, None)
        parsed_channels = []
        for part in raw_txt.split(","):
            ch = part.strip()
            if "t.me/" in ch:
                ch = ch.split("t.me/")[-1].split("/")[0]
            ch = ch.lstrip("@").strip()
            if ch and ch not in parsed_channels:
                parsed_channels.append(ch)
        force_channels = parsed_channels
        set_setting("force_channel", json.dumps(force_channels))
        ch_display = ", ".join(f"@{c}" for c in force_channels)
        await reply_premium(event, 
            f"🔒 **Force Subscribe Gate Enabled for:** `{ch_display}`",
            buttons=[HOME_BACK_ROW],
        )

    # 9. Auto-Reply Step 1 (Keyword)
    elif step == "ar_step_keyword":
        if not raw_txt:
            return await reply_premium(event, 
                "❌ Send a trigger keyword:", buttons=CANCEL_BTN
            )
        kw = raw_txt.lower()
        state["keyword"] = kw
        state["step"] = "ar_step_response"
        await reply_premium(event, 
            f"{admin_header('🔑 KEYWORD LOCKED', f'TRIGGER: {kw}')}\n\n"
            f"👉 **Step 2/2: Now send the automated response text for `{kw}`:**",
            buttons=CANCEL_BTN,
        )

    # 10. Auto-Reply Step 2 (Response)
    elif step == "ar_step_response":
        if not raw_txt:
            return await reply_premium(event, 
                "❌ Response text cannot be empty!", buttons=CANCEL_BTN
            )
        kw = state["keyword"]
        admin_chat_state.pop(admin_id, None)
        auto_replies[kw] = raw_txt
        with get_connection() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO auto_replies (keyword, response) VALUES (?, ?)",
                (kw, raw_txt),
            )
        await reply_premium(event, 
            f"✅ **Auto-Reply Rule Saved!**\n🔑 `{kw}` ➔ {raw_txt}",
            buttons=[HOME_BACK_ROW],
        )

    # 11. Security: Add Admin
    elif step == "sec_add_admin":
        if not raw_txt.isdigit():
            return await reply_premium(event, 
                "❌ Send a numeric Telegram UID:", buttons=CANCEL_BTN
            )
        new_aid = int(raw_txt)
        admin_chat_state.pop(admin_id, None)
        if new_aid not in ADMIN_IDS:
            ADMIN_IDS.append(new_aid)
            with get_connection() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (new_aid,)
                )
        await reply_premium(event, 
            f"👑 **New Admin Promoted:** `{new_aid}`", buttons=[HOME_BACK_ROW]
        )

    # 12. Security: Ban User
    elif step == "sec_ban_user":
        if not raw_txt.isdigit():
            return await reply_premium(event, 
                "❌ Send a numeric Telegram UID:", buttons=CANCEL_BTN
            )
        b_uid = int(raw_txt)
        admin_chat_state.pop(admin_id, None)
        if b_uid in ADMIN_IDS:
            return await reply_premium(event, "❌ Cannot ban an Admin!")
        banned_users.add(b_uid)
        with get_connection() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO banned (user_id) VALUES (?)", (b_uid,)
            )
        await reply_premium(event, 
            f"🚫 **User `{b_uid}` has been BANNED!**", buttons=[HOME_BACK_ROW]
        )

    # 13. Security: Unban User
    elif step == "sec_unban_user":
        if not raw_txt.isdigit():
            return await reply_premium(event, 
                "❌ Send a numeric Telegram UID:", buttons=CANCEL_BTN
            )
        ub_uid = int(raw_txt)
        admin_chat_state.pop(admin_id, None)
        banned_users.discard(ub_uid)
        with get_connection() as conn:
            conn.execute("DELETE FROM banned WHERE user_id=?", (ub_uid,))
        await reply_premium(event, 
            f"✅ **User `{ub_uid}` has been UNBANNED!**", buttons=[HOME_BACK_ROW]
        )

    # CB-1. Custom Button: Name (1–30 chars, unique)
    elif step == "cb_step_name":
        if not raw_txt or len(raw_txt) > 30:
            return await reply_premium(event, 
                "❌ Button name 1–30 characters ka hona chahiye. Dobara bhejo:",
                buttons=CANCEL_BTN,
            )
        if any(b["name"].lower() == raw_txt.lower() for b in custom_buttons.values()):
            return await reply_premium(event, 
                f"❌ Button `{raw_txt}` pehle se hai — koi aur naam do:",
                buttons=CANCEL_BTN,
            )
        state["name"] = raw_txt
        # The button's icon is the admin's OWN premium emoji from the
        # name (first custom-emoji entity); None = default label icon.
        # Keep the full entity list too: BUTTON NAME LOCKED echoes the
        # name, and render_premium alone would render a 🌟 (or any
        # emoji not in the map) as plain Unicode, and a mapped 👑 as
        # our pack instead of the admin's own pack.
        state["name_entities"] = extract_entities_for_text(event, raw_txt)
        state["name_icon"] = button_icon_from_entities(state["name_entities"])
        state["step"] = "cb_step_text"
        locked_plain, locked_ents = render_premium_with_name(
            f"{admin_header('🔘 BUTTON NAME LOCKED', f'NAME: {raw_txt}')}\n\n"
            "👉 **Step 2/4: Ab wo MESSAGE bhejo jo user ko button tap karne par dikhega — text, photo, video, file, audio, voice note, sticker ya GIF (caption ke saath bhi chalega):**",
            raw_txt,
            state["name_entities"],
        )
        await event.reply(locked_plain, formatting_entities=locked_ents, buttons=CANCEL_BTN)

    # CB-2. Custom Button: Message text (shown when tapped)
    elif step == "cb_step_text":
        # A media-only message has NO raw_text — it is still a valid
        # button message (2026-11-07 video bug: the old code rejected
        # it here and the flow stalled). Text, any media, or media + caption.
        media = extract_media_reference(event)
        if len(raw_txt) > 4000:
            return await reply_premium(event,
                "❌ Message text 4000 characters se zyada nahi ho sakta. Dobara bhejo:",
                buttons=CANCEL_BTN,
            )
        if not raw_txt and media is None:
            return await reply_premium(event,
                "❌ Message khaali nahi ho sakta — text bhejo ya koi media (photo/video/file/audio/voice/sticker/GIF). Dobara bhejo:",
                buttons=CANCEL_BTN,
            )
        # Capture the admin's ORIGINAL premium emojis (entities) NOW —
        # storing only the text would lose their document IDs forever.
        if raw_txt:
            state["text"], state["text_entities"] = prepare_button_text(
                raw_txt, extract_entities_for_text(event, raw_txt)
            )
        else:
            state["text"], state["text_entities"] = "", []
        state["messages"] = [
            {
                "text": state["text"],
                "entities": state["text_entities"],
                "media": media,
            }
        ]
        state["step"] = "cb_step_more"
        more_text, more_btns = _cb_more_prompt(state)
        await reply_premium(event, more_text, buttons=more_btns)

    # CB-2b. Custom Button: an extra message for the same button.
    elif step == "cb_step_text_more":
        media = extract_media_reference(event)
        if len(raw_txt) > 4000:
            return await reply_premium(event,
                "❌ Message text 4000 characters se zyada nahi ho sakta. Dobara bhejo:",
                buttons=CANCEL_BTN,
            )
        if not raw_txt and media is None:
            return await reply_premium(event,
                "❌ Message khaali nahi ho sakta — text bhejo ya koi media (photo/video/file/audio/voice/sticker/GIF). Dobara bhejo:",
                buttons=CANCEL_BTN,
            )
        if raw_txt:
            ptext, pents = prepare_button_text(
                raw_txt, extract_entities_for_text(event, raw_txt)
            )
        else:
            ptext, pents = "", []
        state.setdefault("messages", []).append(
            {"text": ptext, "entities": pents, "media": media}
        )
        state["step"] = "cb_step_more"
        more_text, more_btns = _cb_more_prompt(state)
        await reply_premium(event, more_text, buttons=more_btns)

    # CB-3. Custom Button: Colour typed as text (tap is the main way)
    elif step == "cb_step_style":
        colour = validate_button_colour(raw_txt)
        if colour is None:
            return await reply_premium(event,
                "❌ Colour sirf ye ho sakta hai: blue, green, red, grey — ya neeche wale coloured button par tap karo:",
                buttons=CANCEL_BTN,
            )
        state["style"] = colour
        state["step"] = "cb_confirm"
        preview_btns = [
            [
                ibtn("✅ Confirm & Create", data=b"adm_cb_confirm", style="success", icon=PREMIUM_EMOJI["check"]),
                ibtn("❌ Cancel", data=b"adm_cb_cancel", style="danger", icon=PREMIUM_EMOJI["cross"]),
            ]
        ]
        preview_text, preview_ents = preview_custom_button_multi(
            state["name"], colour, _cb_state_messages(state)
        )
        await event.reply(preview_text, formatting_entities=preview_ents, buttons=preview_btns)

    # CB-4. Custom Button: Schedule window (live-from / live-until, IST).
    elif step == "cb_step_schedule":
        btn_id = state.get("btn_id")
        if btn_id not in custom_buttons:
            admin_chat_state.pop(admin_id, None)
            return await reply_premium(event,
                "❌ Ye button ab nahi hai.", buttons=[HOME_BACK_ROW]
            )
        if raw_txt.strip().lower() == "clear":
            set_button_window(btn_id, None, None)
            admin_chat_state.pop(admin_id, None)
            payload = build_custom_button_detail_payload(btn_id)
            text, ents, btns = payload
            return await event.reply(text, formatting_entities=ents, buttons=btns)
        try:
            live_from, live_until = parse_button_window(raw_txt)
        except ValueError as e:
            return await reply_premium(event, str(e), buttons=CANCEL_BTN)
        set_button_window(btn_id, live_from, live_until)
        admin_chat_state.pop(admin_id, None)
        payload = build_custom_button_detail_payload(btn_id)
        text, ents, btns = payload
        await event.reply(text, formatting_entities=ents, buttons=btns)

    # 14. Restore via JSON Upload
    elif step == "restore_upload_json":
        if not event.file or not (event.file.name or "").endswith(".json"):
            return await reply_premium(event, 
                "❌ Please upload a valid `.json` backup file:", buttons=CANCEL_BTN
            )
        admin_chat_state.pop(admin_id, None)
        path = await client.download_media(event.media)
        try:
            with open(path, "r") as f:
                bdata = json.load(f)
            extra_adm = restore_from_dict(bdata)
            await reply_premium(event, 
                f"✅ **Restore Complete!** Loaded `{len(tracked_users)}` peers and `{extra_adm}` sub-admins.",
                buttons=[HOME_BACK_ROW],
            )
        except Exception as e:
            await reply_premium(event, 
                f"❌ **Restore Failed:** `{e}`", buttons=[HOME_BACK_ROW]
            )
        finally:
            if os.path.exists(path):
                os.remove(path)

    raise events.StopPropagation


# =====================================================================
# 🛠 LEGACY SLASH COMMANDS (BACKWARD COMPATIBILITY)
# =====================================================================
@client.on(events.NewMessage(pattern=r"^/cancel$"))
@admin_only
async def cancel_state_cmd(event):
    admin_chat_state.pop(event.sender_id, None)
    await reply_premium(event, "🚫 `[Notice] Operation cancelled successfully.`")


@client.on(events.NewMessage(pattern=r"^/del$"))
@admin_only
async def global_delete_cmd(event):
    if not event.is_reply:
        return await reply_premium(event, 
            "❌ `[Error] Please reply to the user's message with /del to wipe it.`"
        )
    replied = await event.get_reply_message()
    key = (event.chat_id, replied.id)
    if key in admin_msg_map:
        target_msgs = admin_msg_map[key]
        for adm_id, msg_id in target_msgs:
            try:
                await client.delete_messages(adm_id, [msg_id])
            except Exception:
                pass
            admin_msg_map.pop((adm_id, msg_id), None)
        del_confirm = await respond_premium(event, 
            "✅ `[sys] Message wiped globally from all Admin panels.`"
        )
        try:
            await event.delete()
        except Exception:
            pass
        await asyncio.sleep(3)
        try:
            await del_confirm.delete()
        except Exception:
            pass
    else:
        warn = await reply_premium(event, 
            "⚠️ `[Notice] Cannot wipe. Message not found in active global registry.`"
        )
        await asyncio.sleep(3)
        try:
            await warn.delete()
        except Exception:
            pass


@client.on(events.NewMessage(pattern=r"^/send\s+(\d+)(?:\s+(.+))?"))
@admin_only
async def send_dm_manual(event):
    target_uid = int(event.pattern_match.group(1))
    text_msg = event.pattern_match.group(2)
    try:
        _hash = tracked_users.get(target_uid, 0)
        peer = InputPeerUser(target_uid, _hash) if _hash else target_uid
        if event.is_reply:
            reply_msg = await event.get_reply_message()
            await send_premium(
                peer, text_msg or reply_msg.text or "", file=reply_msg.media
            )
        elif text_msg:
            await send_premium(peer, text_msg.strip())
        user_chat_state[target_uid] = True
        await reply_premium(event, f"✅ **Message successfully delivered to `{target_uid}`!**")
    except UserIsBlockedError:
        blocked_users.add(target_uid)
        save_user(target_uid, tracked_users.get(target_uid, 0), blocked=True)
        await reply_premium(event, "❌ `[Error] Delivery Failed: User blocked the bot.`")
    except Exception:
        await reply_premium(event, "❌ `[Error] Delivery Failed:` System issue ya invalid ID.")


@client.on(events.NewMessage(pattern=r"^/broadcast(_pin)?(?:\s+(.+))?"))
@admin_only
async def broadcast_slash(event):
    should_pin = bool(event.pattern_match.group(1))
    text = (
        event.raw_text.replace("/broadcast_pin", "", 1)
        .replace("/broadcast", "", 1)
        .strip()
    )
    if not text and not event.is_reply:
        return await reply_premium(event, 
            "❌ Message text dein ya kisi message par reply karein."
        )
    reply_msg = await event.get_reply_message() if event.is_reply else None
    await execute_broadcast(
        event,
        should_pin,
        manual_text=text if not reply_msg else None,
        reply_msg_obj=reply_msg,
    )


@client.on(events.NewMessage(pattern=r"^/setmsg(\d+)(?:\s+(.+))?"))
@admin_only
async def setmsg_slash(event):
    step = int(event.pattern_match.group(1))
    extra = event.pattern_match.group(2)
    if event.is_reply:
        reply_msg = await event.get_reply_message()
        data = {"type": "forward", "msg_id": reply_msg.id, "from_chat": event.chat_id}
    elif extra is not None:
        data = {"type": "text", "text": extra.strip()}
    else:
        if step in saved_messages:
            del saved_messages[step]
            with get_connection() as conn:
                conn.execute("DELETE FROM messages WHERE step=?", (step,))
            return await reply_premium(event, f"🗑 Sequence step {step} hata diya gaya hai.")
        return await reply_premium(event, 
            "❌ Text provide karein ya kisi message par reply karein."
        )
    saved_messages[step] = data
    save_message_step(step, data)
    await reply_premium(event, f"✅ Sequence Step {step} save ho gaya hai.")


@client.on(events.NewMessage(pattern=r"^/addadmin\s+(\d+)"))
@admin_only
async def add_admin_slash(event):
    new_admin_id = int(event.pattern_match.group(1))
    if new_admin_id in ADMIN_IDS:
        return await reply_premium(event, f"⚠️ User `{new_admin_id}` pehle se hi admin hai.")
    ADMIN_IDS.append(new_admin_id)
    with get_connection() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (new_admin_id,)
        )
    await reply_premium(event, f"✅ Naya admin add ho gaya hai: `{new_admin_id}`")


@client.on(events.NewMessage(pattern=r"^/deladmin\s+(\d+)"))
@admin_only
async def del_admin_slash(event):
    target_admin_id = int(event.pattern_match.group(1))
    if target_admin_id in ROOT_ADMINS:
        return await reply_premium(event, "❌ Root Admin ko remove nahi kiya ja sakta.")
    if target_admin_id in ADMIN_IDS:
        ADMIN_IDS.remove(target_admin_id)
    with get_connection() as conn:
        conn.execute("DELETE FROM admins WHERE user_id=?", (target_admin_id,))
    await reply_premium(event, f"🗑 Admin privileges hata di gayi hain: `{target_admin_id}`")


@client.on(events.NewMessage(pattern=r"^/listadmins"))
@admin_only
async def list_admins_slash(event):
    msg = "👑 **CURRENT ADMINS:**\n➖➖➖➖➖➖➖➖➖➖➖➖\n"
    for aid in ADMIN_IDS:
        role = "⭐ (Root Admin)" if aid in ROOT_ADMINS else "🔹 (Sub Admin)"
        msg += f"{role} `{aid}`\n"
    await reply_premium(event, msg)


@client.on(events.NewMessage(pattern=r"^/setreply\s+(.+?)\s*\|\s*(.+)"))
@admin_only
async def set_auto_reply_slash(event):
    keyword = event.pattern_match.group(1).strip().lower()
    response = event.pattern_match.group(2).strip()
    auto_replies[keyword] = response
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO auto_replies (keyword, response) VALUES (?, ?)",
            (keyword, response),
        )
    await reply_premium(event, f"✅ **Auto-Reply Saved:** `{keyword}`")


@client.on(events.NewMessage(pattern=r"^/delreply\s+(.+)"))
@admin_only
async def del_auto_reply_slash(event):
    keyword = event.pattern_match.group(1).strip().lower()
    if keyword in auto_replies:
        del auto_replies[keyword]
        with get_connection() as conn:
            conn.execute("DELETE FROM auto_replies WHERE keyword=?", (keyword,))
        await reply_premium(event, f"🗑 Auto-reply deleted: `{keyword}`")
    else:
        await reply_premium(event, "⚠️ Keyword nahi mila.")


@client.on(events.NewMessage(pattern=r"^/listreplies$"))
@admin_only
async def list_auto_replies_slash(event):
    if not auto_replies:
        return await reply_premium(event, "📭 Abhi koi auto-replies set nahi hain.")
    msg = "🤖 **ACTIVE AUTO-REPLIES:**\n➖➖➖➖➖➖➖➖➖➖➖➖\n"
    for kw, resp in auto_replies.items():
        msg += f"🔹 `{kw}` ➡ {resp[:25]}\n"
    await reply_premium(event, msg)


@client.on(events.NewMessage(pattern=r"^/createbutton(?:\s+(.+))?$"))
@admin_only
async def create_button_slash(event):
    arg = event.pattern_match.group(1)
    if not arg:
        return await reply_premium(event,
            "❌ Format: `/createbutton <name> | <message text>` — optional `| blue|green|red|grey` at the end, "
            "aur zyada messages ke liye `| <message 2> | <message 3>`."
        )
    try:
        name, texts, style = parse_createbutton_args(arg)
        # Preserve the admin's premium emojis: the command message's
        # entities are in raw_text coordinates — rebase them into the
        # name / text parts of the arg, then prepare each message.
        raw = event.raw_text or ""
        arg_start_utf16 = _utf16_len(raw[: event.pattern_match.start(1)])
        arg_entities = shift_entities(
            extract_message_entities(event), -arg_start_utf16, _utf16_len(arg)
        )
        starts = pipe_part_starts(arg)
        name_entities = shift_entities(
            arg_entities, -_utf16_len(arg[: starts[0]]), _utf16_len(name)
        )
        prepared = []
        for i, text in enumerate(texts):
            part_entities = shift_entities(
                arg_entities,
                -_utf16_len(arg[: starts[1 + i]]),
                _utf16_len(text),
            )
            prepared.append(prepare_button_text(text, part_entities))
        btn_id = create_custom_button(
            name,
            prepared[0][0],
            style,
            event.sender_id,
            entities=prepared[0][1],
            icon=button_icon_from_entities(name_entities),
            messages=prepared,
            name_entities=name_entities,
        )
    except ValueError as e:
        return await reply_premium(event, str(e))
    # Echo the name with the admin's OWN premium emoji, same as
    # BUTTON NAME LOCKED — not the map's version of it.
    done_plain, done_ents = render_premium_with_name(
        f"✅ **Button ban gaya!** `#{btn_id}` **{name}** (`{style}`) — user ke menu me dikhega.",
        name,
        name_entities,
    )
    await event.reply(done_plain, formatting_entities=done_ents)


@client.on(events.NewMessage(pattern=r"^/tickets$"))
@admin_only
async def tickets_slash(event):
    text, btns = build_tickets_payload()
    await reply_premium(event, text, buttons=btns)


@client.on(events.NewMessage(pattern=r"^/listbuttons$"))
@admin_only
async def list_buttons_slash(event):
    if not custom_buttons:
        return await reply_premium(event, 
            "📭 Abhi koi custom button nahi hai. `/createbutton <name> | <message text>` se banao."
        )
    msg = "🔘 **CUSTOM MESSAGE BUTTONS:**\n➖➖➖➖➖➖➖➖➖➖➖➖\n"
    for btn in list_custom_buttons():
        preview = btn["text"].replace("\n", " ")[:40]
        n = len(get_button_messages(btn))
        msg += (
            f"`#{btn['id']}` **{btn['name']}** (`{btn['style']}`) • "
            f"{n} message{'s' if n != 1 else ''} — {preview}\n"
        )
    plain, entities = render_premium(msg)
    entities = _apply_stored_button_entities(plain, entities, list_custom_buttons())
    await event.reply(plain, formatting_entities=entities)


@client.on(events.NewMessage(pattern=r"^/delbutton\s+(.+)$"))
@admin_only
async def del_button_slash(event):
    ref = event.pattern_match.group(1).strip()
    btn_id = resolve_custom_button(ref)
    if btn_id is None:
        return await reply_premium(event, f"⚠️ Button nahi mila: `{ref}`")
    name = custom_buttons[btn_id]["name"]
    delete_custom_button(btn_id)
    await reply_premium(event, f"🗑 Button delete ho gaya: `{name}`")


@client.on(events.NewMessage(pattern=r"^/restore"))
@admin_only
async def restore_slash(event):
    if not event.is_reply:
        return await reply_premium(event, "❌ Please reply to a `.json` backup file.")
    rep = await event.get_reply_message()
    if not rep.file or not (rep.file.name or "").endswith(".json"):
        return await reply_premium(event, "❌ Invalid file format.")
    path = await client.download_media(rep.media)
    try:
        with open(path, "r") as f:
            data = json.load(f)
        extra_adm = restore_from_dict(data)
        await reply_premium(event, 
            f"✅ **Restore Successful:** Loaded `{len(tracked_users)}` users and `{extra_adm}` extra admins."
        )
    except Exception as e:
        await reply_premium(event, f"❌ Restore failed: {e}")
    finally:
        if os.path.exists(path):
            os.remove(path)


def restore_from_dict(data: dict):
    global tracked_users, blocked_users, banned_users, user_join_dates, user_meta, saved_messages
    global welcome_enabled, animations_enabled, maintenance_mode, anim_style, user_menu_text, support_username
    global force_channels, banner_config, click_stats, auto_replies, ADMIN_IDS, custom_buttons

    tracked_users = {int(k): int(v) for k, v in data.get("tracked", {}).items()}
    blocked_users = set(int(u) for u in data.get("blocked", []))
    banned_users = set(int(u) for u in data.get("banned", []))
    user_join_dates = {int(k): str(v) for k, v in data.get("join_dates", {}).items()}
    user_meta = {int(k): v for k, v in data.get("user_meta", {}).items()}
    # Old backups pre-date tiers: give every restored meta an
    # explicit tier (vip=1 -> diamond) so the in-memory shape is
    # uniform; normalise_user_tier would also cover it.
    for _m in user_meta.values():
        if isinstance(_m, dict):
            _m["tier"] = normalise_user_tier(_m)
            _m["vip"] = 1 if _m["tier"] == "diamond" else 0
    saved_messages = {int(k): v for k, v in data.get("messages", {}).items()}
    welcome_enabled = data.get("welcome", True)
    animations_enabled = data.get("animations_enabled", True)
    maintenance_mode = data.get("maintenance_mode", False)
    anim_style = data.get("anim_style", "royal_gold")
    user_menu_text = data.get("user_menu_text", user_menu_text)
    support_username = data.get("support_username", support_username)

    raw_fc = data.get("force_channel", "")
    if isinstance(raw_fc, list):
        force_channels = [str(c).lstrip("@") for c in raw_fc if c]
    elif isinstance(raw_fc, str) and raw_fc:
        try:
            parsed = json.loads(raw_fc)
            force_channels = (
                [str(c).lstrip("@") for c in parsed if c]
                if isinstance(parsed, list)
                else [raw_fc.lstrip("@")]
            )
        except Exception:
            force_channels = [
                c.strip().lstrip("@") for c in raw_fc.split(",") if c.strip()
            ]
    else:
        force_channels = []

    banner_config = data.get("banner_config", {"msg_id": 0, "chat_id": 0})
    click_stats.update(
        {k: v for k, v in data.get("click_stats", {}).items() if k in click_stats}
    )
    auto_replies = data.get("auto_replies", {})
    db_admins = data.get("db_admins", [])
    # Custom buttons: only touch them when the backup actually has
    # them — old backups (pre-2026-11-07) without the key must still
    # restore fine and must not wipe the live buttons.
    restored_buttons = data.get("custom_buttons")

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
        conn.execute("DELETE FROM users")
        conn.execute("DELETE FROM messages")
        conn.execute("DELETE FROM auto_replies")
        conn.execute("DELETE FROM admins")
        conn.execute("DELETE FROM banned")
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

        _user_rows = []
        for uid, hsh in tracked_users.items():
            jdate = user_join_dates.get(uid, datetime.now().strftime("%Y-%m-%d"))
            meta = user_meta.get(
                uid, {"referred_by": 0, "referrals": 0, "last_seen": jdate, "vip": 0}
            )
            _rtier = normalise_user_tier(meta)
            _user_rows.append(
                (
                    uid,
                    hsh,
                    int(uid in blocked_users),
                    jdate,
                    meta.get("referred_by", 0),
                    meta.get("referrals", 0),
                    meta.get("last_seen", jdate),
                    1 if _rtier == "diamond" else 0,
                    _rtier,
                )
            )
        _bulk_execute(
            conn,
            """INSERT OR REPLACE INTO users
               (user_id, access_hash, blocked, joined_date, referred_by, referrals, last_seen, vip, tier)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            _user_rows,
        )
        for uid in banned_users:
            conn.execute("INSERT OR IGNORE INTO banned (user_id) VALUES (?)", (uid,))
        for step, d in saved_messages.items():
            conn.execute(
                "INSERT OR REPLACE INTO messages (step, msg_type, text, msg_id, from_chat) VALUES (?,?,?,?,?)",
                (step, d.get("type"), d.get("text"), d.get("msg_id"), d.get("from_chat")),
            )
        for kw, resp in auto_replies.items():
            conn.execute(
                "INSERT OR REPLACE INTO auto_replies (keyword, response) VALUES (?,?)",
                (kw, resp),
            )
        if restored_buttons is not None:
            conn.execute("DELETE FROM custom_button_messages")
            conn.execute("DELETE FROM custom_buttons")
            custom_buttons.clear()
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
                    custom_buttons[cur.lastrowid] = {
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
                except Exception:
                    continue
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
        restored_tickets = data.get("support_tickets")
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
        restored_events = data.get("button_click_events")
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
        for admin_id in db_admins:
            conn.execute(
                "INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (admin_id,)
            )
            if admin_id not in ADMIN_IDS:
                ADMIN_IDS.append(admin_id)

    set_setting("welcome_enabled", "1" if welcome_enabled else "0")
    set_setting("animations_enabled", "1" if animations_enabled else "0")
    set_setting("maintenance_mode", "1" if maintenance_mode else "0")
    set_setting("anim_style", anim_style)
    set_setting("user_menu_text", user_menu_text)
    set_setting("support_username", support_username)
    set_setting("force_channel", json.dumps(force_channels))
    set_setting("banner_config", json.dumps(banner_config))
    set_setting("click_stats", json.dumps(click_stats))
    return len(db_admins)


# ------------------ TWO-WAY CHAT & AUTO-REPLY ------------------
@client.on(events.NewMessage(incoming=True, func=lambda e: e.is_private))
async def seamless_chat_handler(event):
    if event.sender_id in banned_users or event.sender_id in admin_chat_state:
        return

    text = event.raw_text.strip().lower() if event.raw_text else ""

    # Ignore admin commands & labels.
    if text.startswith("/") or text in ADMIN_KB_LABELS:
        return

    if event.sender_id not in ADMIN_IDS:
        if check_rate_limit(event.sender_id):
            return
        # --- USER TO ADMIN ---
        # No Contact Support button anymore: a user's first DM opens
        # the support session by itself, then the message is relayed.
        if not user_chat_state.get(event.sender_id):
            user_chat_state[event.sender_id] = True
            increment_click("support")
        if True:
            bot_auto_replied = False
            for kw, resp in auto_replies.items():
                if kw in text:
                    try:
                        await send_premium(event.sender_id, resp)
                        bot_auto_replied = True
                        break
                    except Exception:
                        pass

            # Support ticket: a first DM (or a DM after the last
            # ticket was closed) opens a NEW ticket; a DM inside an
            # open ticket reuses it. Every user message is stored.
            ticket, _ = create_ticket(event.sender_id)
            add_ticket_message(
                ticket["id"], "user", event.raw_text or "(media)"
            )

            user = await event.get_sender()
            name = user.first_name or "User"
            tier = normalise_user_tier(user_meta.get(event.sender_id, {}))

            caption = build_intercept_caption(
                name,
                event.sender_id,
                tier,
                bot_auto_replied,
                event.raw_text or "",
                ticket,
            )

            intercept_btns = [
                [
                    ibtn(
                        "Quick Reply",
                        data=f"adm_quickdm_{event.sender_id}".encode(), style="primary", icon=PREMIUM_EMOJI["mail"],
                    ),
                    ibtn(
                        "Dossier",
                        data=f"adm_dossier_{event.sender_id}".encode(),
                        icon=PREMIUM_EMOJI["search"],
                    ),
                ],
                [
                    ibtn("Wipe Global", data=b"adm_wipemsg", style="danger", icon=PREMIUM_EMOJI["broom"]),
                    ibtn(
                        "Ban", data=f"adm_quickban_{event.sender_id}".encode(), style="danger",
                        icon=PREMIUM_EMOJI["no_entry"],
                    ),
                ],
                [
                    ibtn(
                        f"Close Ticket #{ticket['id']}",
                        data=f"adm_close_ticket_{ticket['id']}".encode(),
                        style="danger",
                        icon=PREMIUM_EMOJI["lock"],
                    ),
                ],
            ]

            sent_admin_msgs = []
            for admin_id in ADMIN_IDS:
                try:
                    sent_msg = await send_premium(
                        admin_id, caption, file=event.media, buttons=intercept_btns
                    )
                    sent_admin_msgs.append((admin_id, sent_msg.id))
                except Exception:
                    pass

            if sent_admin_msgs:
                for adm_id, msg_id in sent_admin_msgs:
                    admin_msg_map[(adm_id, msg_id)] = sent_admin_msgs

            try:
                if not bot_auto_replied:
                    feedback_msg = await reply_premium(event, 
                        "📡 `Routing message to VIP Concierge...`"
                    )
                    await asyncio.sleep(0.4)
                    await edit_premium(feedback_msg, 
                        "✨ **Delivered to Executive Support!** *An admin will reply shortly.*"
                    )
                    await asyncio.sleep(2.5)
                    await feedback_msg.delete()
            except Exception:
                pass
    else:
        # --- ADMIN TO USER ---
        if event.is_reply:
            replied_msg = await event.get_reply_message()
            replied_text = replied_msg.raw_text or ""

            match = re.search(r"🆔 `(\d+)`", replied_text)
            if match:
                target_uid = int(match.group(1))
                try:
                    access_hash = tracked_users.get(target_uid, 0)
                    peer = (
                        InputPeerUser(target_uid, access_hash)
                        if access_hash
                        else target_uid
                    )

                    if event.raw_text:
                        await send_premium(
                            peer, event.raw_text, file=event.media
                        )
                    elif event.media:
                        await send_premium(peer, file=event.media)

                    # Store the admin reply on the user's ticket.
                    admin_ticket, _ = create_ticket(target_uid)
                    add_ticket_message(
                        admin_ticket["id"],
                        "admin",
                        event.raw_text or "(media)",
                    )

                    user_chat_state[target_uid] = True
                    admin_feedback = await reply_premium(event, "⚡ `Encrypting & dispatching...`")
                    await asyncio.sleep(0.3)
                    await admin_feedback.edit("✨ **Dispatched to User!**")
                    await asyncio.sleep(2)
                    try:
                        await admin_feedback.delete()
                    except Exception:
                        pass

                except UserIsBlockedError:
                    blocked_users.add(target_uid)
                    save_user(
                        target_uid, tracked_users.get(target_uid, 0), blocked=True
                    )
                    await reply_premium(event, 
                        "❌ `[Error] Transmission failed: User blocked the bot.`"
                    )
                except Exception as e:
                    await reply_premium(event, f"❌ **Error:** `{e}`")


# ------------------ AUTO BACKUP (EVERY 6 HOURS & SEND TO ADMINS) ------------------
async def daily_button_analytics_digest():
    """Once a day (~09:00 IST) send the admins yesterday's button
    digest. The sent day (IST date) is stored in settings, so a
    restart mid-day never double-sends, and a zero-tap day sends
    nothing but still marks the day done. Checks every 10 minutes."""
    while True:
        try:
            now_ist = datetime.now(IST)
            last_sent = get_setting("button_digest_last_sent", "")
            if should_send_button_digest(now_ist, last_sent):
                digest = build_button_analytics_digest()
                set_setting(
                    "button_digest_last_sent", now_ist.strftime("%Y-%m-%d")
                )
                if digest:
                    for admin_id in ADMIN_IDS:
                        try:
                            await send_premium(admin_id, digest)
                        except Exception:
                            pass
        except Exception as e:
            logger.error(f"Button digest error: {e}")
        await asyncio.sleep(600)


async def periodic_backup():
    while True:
        await asyncio.sleep(6 * 3600)
        try:
            db_admins = [a for a in ADMIN_IDS if a not in ROOT_ADMINS]
            data = build_backup_data()
            file = "auto_backup.json"
            with open(file, "w") as f:
                json.dump(data, f)

            caption = (
                f"📁 **PROBOT-X 6-HOUR AUTO SNAPSHOT**\n"
                f"👥 **Peers:** `{len(tracked_users)}` | 👑 **Admins:** `{len(ADMIN_IDS)}`"
            )
            for admin_id in ROOT_ADMINS:
                try:
                    await client.send_file(admin_id, file, caption=caption)
                except Exception as e:
                    logger.error(
                        f"Failed to send periodic backup to admin {admin_id}: {e}"
                    )
            if os.path.exists(file):
                os.remove(file)

            logger.info("Automatic 6-hour backup generated and sent to admins.")
        except Exception as e:
            logger.error(f"Periodic backup error: {e}")


# ------------------ MAIN ------------------
async def main():
    global bot_username_cache
    if (
        not BOT_TOKEN
        or API_ID == 0
        or not API_HASH
        or not ADMIN_IDS
        or ADMIN_IDS == [0]
    ):
        logger.error(
            "Missing config: set API_ID, API_HASH, BOT_TOKEN and ADMIN_IDS "
            "env vars (see .env.example) before starting."
        )
        raise SystemExit(1)
    await client.start(bot_token=BOT_TOKEN)
    me = await client.get_me()
    bot_username_cache = getattr(me, "username", "") or "bot"
    init_db()
    load_from_db()
    await start_web()
    asyncio.create_task(periodic_backup())
    asyncio.create_task(daily_button_analytics_digest())
    logger.info(
        f"ProBot-X v4.0 Luxury Edition (@{bot_username_cache}) is online..."
    )
    await client.run_until_disconnected()


if __name__ == "__main__":
    try:
        client.loop.run_until_complete(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped.")
    except Exception as e:
        logger.error(f"Fatal error: {e}")
