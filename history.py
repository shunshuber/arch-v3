"""Per-user operation history.

Only the latest entries are kept for each user. The store is intentionally
small and transactional so it survives disposable runners and can be copied
with the rest of the bot state.
"""
from __future__ import annotations

import time
import uuid

import state_store
from config import settings

FILE = settings.root / "history.json"
MAX_PER_USER = 30


def _empty() -> dict:
    return {"users": {}}


def _valid(data: dict) -> bool:
    users = data.get("users")
    if not isinstance(users, dict):
        return False
    for user_id, entries in users.items():
        if not str(user_id).lstrip("-").isdigit() or not isinstance(entries, list):
            return False
        if len(entries) > MAX_PER_USER:
            return False
        if not all(isinstance(entry, dict) for entry in entries):
            return False
    return True


def _load() -> dict:
    data = state_store.read_json(FILE, _empty, validator=_valid)
    data.setdefault("users", {})
    return data


def _save(data: dict) -> None:
    state_store.write_json(FILE, data, validator=_valid)


def new_case_id() -> str:
    """Return the public identifier shown to the user for one operation."""
    return f"ARCH-{uuid.uuid4().hex[:8].upper()}"


def add(
    user_id: int,
    target: str,
    kind: str,
    reason: str,
    note: str,
    result: dict,
    case_id: str | None = None,
) -> dict:
    """Store a completed operation and return the stored entry."""
    data = _load()
    key = str(int(user_id))
    entry = {
        "id": str(case_id or new_case_id())[:24],
        "ts": round(time.time(), 3),
        "target": str(target or "")[:500],
        "kind": str(kind or "")[:32],
        "reason": str(reason or "")[:32],
        "note": str(note or "")[:900],
        "ok": max(0, int(result.get("ok") or 0)),
        "failed": max(0, int(result.get("failed") or 0)),
        "total": max(0, int(result.get("total") or 0)),
        "elapsed": round(float(result.get("elapsed") or 0), 1),
    }
    entries = data["users"].setdefault(key, [])
    entries.insert(0, entry)
    data["users"][key] = entries[:MAX_PER_USER]
    _save(data)
    return entry


def items(user_id: int, limit: int = 10) -> list[dict]:
    entries = _load()["users"].get(str(int(user_id))) or []
    return list(entries[:max(0, min(limit, MAX_PER_USER))])


def get(user_id: int, entry_id: str) -> dict | None:
    needle = str(entry_id or "")[:32]
    return next((entry for entry in items(user_id, MAX_PER_USER)
                 if entry.get("id") == needle), None)


def clear(user_id: int) -> None:
    data = _load()
    data["users"].pop(str(int(user_id)), None)
    _save(data)


def stats(user_id: int) -> dict:
    entries = items(user_id, MAX_PER_USER)
    total = sum(int(entry.get("total") or 0) for entry in entries)
    ok = sum(int(entry.get("ok") or 0) for entry in entries)
    return {
        "count": len(entries),
        "ok": ok,
        "total": total,
        "rate": (ok / total * 100) if total else 0.0,
    }
