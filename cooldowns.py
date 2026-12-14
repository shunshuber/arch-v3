"""Per-user method cooldowns.

A method is the report kind the operator picked (user/bot/channel/group/message).
One use locks that method for the user for CD seconds; other methods stay open.
State lives in a json file so it survives a workflow restart.
"""
from __future__ import annotations

import time
from pathlib import Path

from config import settings
import state_store

COOLDOWN_FILE: Path = settings.root / "method_cooldown.json"
CD_SECONDS = 500


def _load() -> dict:
    return state_store.read_json(
        COOLDOWN_FILE,
        validator=lambda data: all(isinstance(value, dict)
                                   for value in data.values()),
    )


def _save(data: dict) -> None:
    state_store.write_json(
        COOLDOWN_FILE,
        data,
        validator=lambda value: all(isinstance(item, dict)
                                    for item in value.values()),
    )


def left(user_id: int, method: str) -> int:
    """Seconds still left on this method for this user, 0 when free."""
    data = _load()
    ts = (data.get(str(user_id)) or {}).get(method)
    try:
        ts = float(ts)
    except (TypeError, ValueError):
        return 0
    remain = int(CD_SECONDS - (time.time() - ts))
    return remain if remain > 0 else 0


def hit(user_id: int, method: str) -> None:
    """Stamp the use; call only after the launch is accepted."""
    data = _load()
    bucket = data.setdefault(str(user_id), {})
    bucket[method] = time.time()
    # drop dead stamps so the file does not grow forever
    cutoff = time.time() - CD_SECONDS
    for uid, methods in list(data.items()):
        if not isinstance(methods, dict):
            data.pop(uid, None)
            continue
        stale = [m for m, ts in methods.items()
                 if not isinstance(ts, (int, float)) or ts < cutoff]
        for m in stale:
            methods.pop(m, None)
        if not methods:
            data.pop(uid, None)
    _save(data)
