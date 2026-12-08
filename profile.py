"""One-shot profile setup: name, descriptions, command list.

The token arrived attached to a placeholder name, which is a fingerprint on its
own. Everything written here goes through lexicon.sanitize() first.
"""
from __future__ import annotations

import asyncio

from aiohttp import ClientSession

from botapi import BotAPI
from config import settings
from lexicon import sanitize

NAME = "ARCH V3"
SHORT = "Приём и обработка обращений."
DESCRIPTION = (
    "Официальный сервис приёма обращений.\n"
    "Меню, профиль и управление подпиской доступны после запуска."
)
COMMANDS = [{"command": "start", "description": "Главное меню"}]


async def main() -> None:
    api = BotAPI(settings.bot_token)
    async with ClientSession() as session:
        await api.call(session, "setMyName", name=sanitize(NAME, limit=64))
        await api.call(session, "setMyShortDescription",
                       short_description=sanitize(SHORT, limit=120))
        await api.call(session, "setMyDescription",
                       description=sanitize(DESCRIPTION, limit=512))
        await api.call(session, "setMyCommands", commands=COMMANDS)
        me = await api.call(session, "getMe")
    print(f"profile updated: {me['first_name']} @{me['username']}")


if __name__ == "__main__":
    asyncio.run(main())
