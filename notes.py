"""Per-user appeal templates.

A template is a text the user saves once and reuses at the note step instead of
typing the same paragraph every run. {target} is replaced with the current
target at send time. Templates are private to their owner and capped so the
keyboard stays readable.
"""
from __future__ import annotations

import logging
import re
import time

from config import settings
import state_store

log = logging.getLogger("notes")

FILE = settings.root / "notes.json"

MAX_ITEMS = 10
MAX_LEN = 900
MIN_LEN = 3


def _load() -> dict:
    data = state_store.read_json(FILE, lambda: {"users": {}},
                                 validator=lambda d: isinstance(d.get("users", {}), dict))
    users = data.get("users") if isinstance(data, dict) else None
    return {"users": users} if isinstance(users, dict) else {"users": {}}


def _save(data: dict) -> None:
    state_store.write_json(FILE, data)


def _title(text: str) -> str:
    line = (text.strip().splitlines() or [""])[0]
    line = re.sub(r"\s+", " ", line).strip()
    return (line[:28] + "…") if len(line) > 28 else (line or "Шаблон")


def items(user_id: int) -> list[dict]:
    bucket = _load()["users"].get(str(user_id))
    if not isinstance(bucket, list):
        return []
    return [item for item in bucket if isinstance(item, dict) and item.get("text")]


def add(user_id: int, text: str) -> tuple[bool, str]:
    """(ok, reason) — reason is a stable key the UI can map."""
    value = (text or "").strip()
    if len(value) < MIN_LEN:
        return False, "empty"
    if len(value) > MAX_LEN:
        value = value[:MAX_LEN]
    data = _load()
    bucket = data["users"].setdefault(str(user_id), [])
    if not isinstance(bucket, list):
        bucket = []
        data["users"][str(user_id)] = bucket
    if len(bucket) >= MAX_ITEMS:
        return False, "full"
    bucket.append({"title": _title(value), "text": value,
                   "ts": round(time.time(), 3)})
    _save(data)
    log.info("template saved: uid=%s total=%s", user_id, len(bucket))
    return True, "saved"


def remove(user_id: int, index: int) -> bool:
    data = _load()
    bucket = data["users"].get(str(user_id))
    if not isinstance(bucket, list) or not 0 <= index < len(bucket):
        return False
    bucket.pop(index)
    if bucket:
        data["users"][str(user_id)] = bucket
    else:
        data["users"].pop(str(user_id), None)
    _save(data)
    log.info("template removed: uid=%s index=%s", user_id, index)
    return True


def render(text: str, target: str) -> str:
    value = (text or "").strip()
    if "{target}" in value:
        value = value.replace("{target}", target)
    return value[:MAX_LEN]
