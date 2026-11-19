"""Premium custom emojis, button styles and premium send helpers
(entity capture / preservation) (split from bot.py)."""

import core
from telethon import Button
from telethon.extensions import markdown as tg_markdown
from telethon.tl.types import MessageEntityBold
from telethon.tl.types import MessageEntityCode
from telethon.tl.types import MessageEntityCustomEmoji
from telethon.tl.types import MessageEntityItalic
from telethon.tl.types import MessageEntityPre
from telethon.tl.types import MessageEntitySpoiler
from telethon.tl.types import MessageEntityStrike
from telethon.tl.types import MessageEntityTextUrl
from telethon.tl.types import MessageEntityUnderline
import re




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



# Precompile each placeholder regex once instead of recompiling 261
# patterns on every outgoing message.
_PLACEHOLDER_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(re.escape(placeholder) + r"\uFE0F?"), name)
    for placeholder, name in PREMIUM_PLACEHOLDERS.items()
]


def premium_entities_for(text: str) -> list:
    """Build MessageEntityCustomEmoji entities for every Unicode
    placeholder in `text`. Offsets/lengths are UTF-16 code units.
    The placeholder (with an optional variation selector, e.g. ℹ️) stays
    in the text, so it is the visible fallback if the custom emoji
    cannot render. Unknown or empty document IDs are skipped."""
    entities = []
    for pattern, name in _PLACEHOLDER_PATTERNS:
        doc_id = PREMIUM_EMOJI.get(name)
        if not doc_id:
            continue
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
    return await core.client.send_message(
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
