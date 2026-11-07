"""Telethon client (split from bot.py). Created lazily, no network at import."""

import config
from telethon import TelegramClient
from telethon.sessions import StringSession




# ------------------ CLIENT ------------------
client = TelegramClient(
    StringSession(config.SESSION_STRING) if config.SESSION_STRING else "bot_session",
    config.API_ID,
    config.API_HASH,
)
