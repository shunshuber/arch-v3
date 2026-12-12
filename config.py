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

# where monitoring notices land when ADMIN_IDS is empty
DEFAULT_ADMIN = 8661362112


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
    run_deadline: int
    cloudtips_layout: str
    cashier_token: str
    feed_chat: str
    xrocket_key: str


def _load() -> Settings:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN is empty — fill .env")

    admins: list[int] = []
    for chunk in os.getenv("ADMIN_IDS", "").replace(" ", "").split(","):
        if chunk.lstrip("-").isdigit():
            admins.append(int(chunk))
    if not admins:
        admins = [DEFAULT_ADMIN]

    try:
        deadline = int(os.getenv("RUN_DEADLINE", "0") or 0)
    except ValueError:
        deadline = 0

    try:
        log_channel = int(os.getenv("LOG_CHAT_ID", "-1004458766049") or "-1004458766049")
    except ValueError:
        log_channel = -1004458766049

    # A persistent volume (Railway) keeps sessions, billing and access state in
    # one place. On Actions DATA_DIR is unset and everything stays in the repo
    # directory as before.
    data_dir = Path(os.getenv("DATA_DIR", "").strip() or str(BASE_DIR))
    data_dir = data_dir.expanduser().resolve()

    return Settings(
        bot_token=token,
        api_id=int(os.getenv("TG_API_ID", "6")),
        api_hash=os.getenv("TG_API_HASH", "eb06d4abfb49dc3eeb1aeb98ae0f581e"),
        admins=tuple(admins),
        banner=BASE_DIR / "assets" / "banner.png",
        sessions_dir=data_dir / "sessions",
        logs_dir=data_dir / "logs",
        root=data_dir,
        channel_link=os.getenv("CHANNEL_LINK", "https://t.me/+XKoOdo2v3igyNTli").strip(),
        log_channel_id=log_channel,
        run_deadline=deadline,
        cloudtips_layout=os.getenv("CLOUDTIPS_LAYOUT", "a5139821").strip(),
        cashier_token=os.getenv("CASHIER_TOKEN", "").strip(),
        # the event pager: numeric id or public username, resolved at startup
        feed_chat=os.getenv("LOG_FEED", "").strip() or "@ru_reports",
        xrocket_key=os.getenv("XROCKET_API_KEY", "").strip(),
    )


settings = _load()
