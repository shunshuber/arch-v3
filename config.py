"""ARCH V3 — runtime settings.

Bot accounts authenticate with the token alone; api_id/api_hash are required by
Pyrogram's client layer but never validated for bots. Defaults below are the
public Telegram Desktop pair, override them in .env if you have your own.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

@dataclass(frozen=True, slots=True)
class Settings:
    bot_token: str
    api_id: int
    api_hash: str
    admins: tuple[int, ...]
    banner: Path
    sessions_dir: Path
    logs_dir: Path
    root: Path
    channel_link: str
    log_channel_id: int
    monitor_log_channel_id: int
    monitor_canary: str
    run_deadline: int
    cloudtips_layout: str
    cashier_token: str
    feed_chat: str
    xrocket_key: str
    groq_key: str


def _load() -> Settings:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN is empty — fill .env")

    admins: list[int] = []
    for chunk in os.getenv("ADMIN_IDS", "").split(","):
        chunk = chunk.strip()
        if chunk:
            if not chunk.isdigit() or int(chunk) <= 0:
                raise SystemExit("ADMIN_IDS must contain positive user ids separated by commas")
            admins.append(int(chunk))
    if not admins:
        raise SystemExit("ADMIN_IDS is empty — explicitly configure the bot owner")

    try:
        deadline = int(os.getenv("RUN_DEADLINE", "0") or 0)
    except ValueError:
        deadline = 0

    try:
        log_channel = int(os.getenv("LOG_CHAT_ID", "0") or "0")
    except ValueError:
        raise SystemExit("LOG_CHAT_ID must be a numeric chat id or empty")
    if log_channel > 0:
        raise SystemExit("LOG_CHAT_ID must be a negative channel/group id or empty")

    try:
        monitor_log_channel = int(os.getenv("MONITOR_LOG_CHAT_ID", "0") or "0")
    except ValueError:
        raise SystemExit("MONITOR_LOG_CHAT_ID must be a numeric chat id or empty")
    if monitor_log_channel > 0:
        raise SystemExit(
            "MONITOR_LOG_CHAT_ID must be a negative channel/group id or empty"
        )

    # A persistent volume (Railway) keeps sessions, billing and access state in
    # one place. On Actions DATA_DIR is unset and everything stays in the repo
    # directory as before.
    data_dir = Path(os.getenv("DATA_DIR", "").strip() or str(BASE_DIR))
    data_dir = data_dir.expanduser().resolve()

    return Settings(
        bot_token=token,
        api_id=int(os.getenv("TG_API_ID", "6")),
        api_hash=os.getenv("TG_API_HASH", "eb06d4abfb49dc3eeb1aeb98ae0f581e"),
        admins=tuple(dict.fromkeys(admins)),
        banner=BASE_DIR / "assets" / "banner.png",
        sessions_dir=data_dir / "sessions",
        logs_dir=data_dir / "logs",
        root=data_dir,
        channel_link=os.getenv("CHANNEL_LINK", "").strip(),
        log_channel_id=log_channel,
        monitor_log_channel_id=monitor_log_channel,
        monitor_canary=os.getenv("MONITOR_CANARY", "").strip(),
        run_deadline=deadline,
        cloudtips_layout=os.getenv("CLOUDTIPS_LAYOUT", "").strip(),
        cashier_token=os.getenv("CASHIER_TOKEN", "").strip(),
        # the event pager: numeric id or public username, resolved at startup
        feed_chat=os.getenv("LOG_FEED", "").strip(),
        xrocket_key=os.getenv("XROCKET_API_KEY", "").strip(),
        groq_key=os.getenv("GROQ_API_KEY", "").strip(),
    )


settings = _load()
