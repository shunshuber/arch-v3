"""Check every session in sessions/ without sending anything.

    python check_sessions.py

Prints one line per account: name, id, username, and why it failed if it did.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import report
from config import settings

OUT = Path("sessions_check.txt")


async def probe(pool: report.SessionPool, name: str) -> str:
    client = pool.client(name)
    try:
        async with client:
            me = await client.get_me()
        username = f"@{me.username}" if me.username else "—"
        return f"{name}\tok\tid={me.id}\t{username}\t{me.first_name or ''}"
    except Exception as exc:
        return f"{name}\tfail\t{type(exc).__name__}\t{exc}"


async def main() -> None:
    pool = report.SessionPool(settings.sessions_dir, settings.api_id, settings.api_hash)
    names = pool.names()
    lines = [f"total {len(names)}"]
    for name in names:
        line = await probe(pool, name)
        print(line)
        lines.append(line)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
