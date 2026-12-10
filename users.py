"""Audience registry: who has ever cleared the captcha.

The referral ledger that used to live next to this file is gone — access is
sold now — but the operator still needs the list of people the bot can reach
for a broadcast. So this keeps the ids and nothing else: no codes, no counters,
no access rights, which is the point of dropping the referral flow.

Written through a temp file like every other store, because the runner dies
without warning and a truncated file would silently empty the audience.
"""
from __future__ import annotations

import json
import logging
import os
import time

from config import settings

log = logging.getLogger("users")

FILE = settings.root / "users.json"
LEGACY = settings.root / "refs.json"


def load() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as exc:
        log.warning("users.json unreadable: %s", exc)
        return {}


def _save(data: dict) -> None:
    tmp = FILE.with_name(FILE.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, FILE)


def migrate() -> int:
    """Take the old referral audience over once, without any access rights.

    Nothing in the old file survives except the ids: whoever was granted free
    access by invitations loses it, and the operator's paid records start from
    an empty subscription store.
    """
    if FILE.exists() or not LEGACY.exists():
        return 0
    try:
        legacy = json.loads(LEGACY.read_text(encoding="utf-8"))
    except Exception as exc:
        log.warning("refs.json unreadable: %s", exc)
        return 0
    ids: set[str] = set()
    for field in ("codes", "invited", "granted", "pending"):
        bucket = legacy.get(field) or {}
        ids |= {str(key) for key in bucket if str(key).lstrip("-").isdigit()}
    _save({"users": {uid: 0 for uid in sorted(ids)}})
    log.info("users: migrated %s ids from refs.json", len(ids))
    return len(ids)


def touch(user_id: int) -> None:
    data = load()
    bucket = data.setdefault("users", {})
    key = str(user_id)
    if key in bucket:
        return
    bucket[key] = round(time.time(), 3)
    _save(data)


def all_ids() -> list[int]:
    return sorted(int(key) for key in (load().get("users") or {})
                  if str(key).lstrip("-").isdigit())


def count() -> int:
    return len(load().get("users") or {})
