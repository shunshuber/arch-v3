"""Create one user session for the report pool.

    python session_login.py acc1

Prompts for phone, login code and the 2FA password if the account has one.
Writes sessions/acc1.session and prints the account identity.
"""
from __future__ import annotations

import asyncio
import sys

from pyrogram import Client

from config import settings


async def main(name: str) -> None:
    settings.sessions_dir.mkdir(exist_ok=True)
    client = Client(
        name,
        api_id=settings.api_id,
        api_hash=settings.api_hash,
        workdir=str(settings.sessions_dir),
        no_updates=True,
    )
    async with client:
        me = await client.get_me()
    print(f"{name}: id={me.id} @{me.username or '—'} {me.first_name or ''}".strip())


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "acc1"))
