"""Verify that the deployed Telegram sessions can see a known live account."""
from __future__ import annotations

import asyncio
import sys

from config import settings
from report import SessionPool, normalise


async def check(target: str) -> None:
    username = normalise(target)
    pool = SessionPool(settings.sessions_dir, settings.api_id, settings.api_hash)
    names = pool.names()
    if not names:
        raise SystemExit("monitor canary failed: session pool is empty")
    errors: list[str] = []

    async def probe(name: str):
        async with pool.client(name) as client:
            return await client.get_users(username)

    for name in names:
        try:
            user = await asyncio.wait_for(probe(name), timeout=12.0)
            if user is not None and not getattr(user, "is_deleted", False):
                print(f"monitor canary @{username}: alive via {name}")
                return
            errors.append(f"{name}: deleted response")
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}")
    raise SystemExit(
        f"monitor canary @{username} was not confirmed alive; "
        + ", ".join(errors[:10])
    )


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else ""
    if not normalise(target):
        raise SystemExit("usage: python monitor_canary.py @username")
    asyncio.run(check(target))
