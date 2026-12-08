"""Light captcha: one tap, no typing.

A fresh addition problem with four answer buttons. Cheap for a person, and a
script that only knows how to press start cannot get past it. Verified ids live
in verified.json so a runner restart does not re-ask everyone.
"""
from __future__ import annotations

import json
import logging
import random
import time

from config import settings

log = logging.getLogger("captcha")

PATH = settings.root / "verified.json"
TTL = 300
MAX_TRIES = 3
COOLDOWN = 60
LIMIT = 20000

_verified: dict[int, float] | None = None
_pending: dict[int, dict] = {}
_tries: dict[int, int] = {}
_blocked: dict[int, float] = {}


def _load() -> dict[int, float]:
    global _verified
    if _verified is not None:
        return _verified
    _verified = {}
    if PATH.exists():
        try:
            raw = json.loads(PATH.read_text(encoding="utf-8"))
            _verified = {int(k): float(v) for k, v in raw.items()}
        except Exception:
            log.warning("verified.json is unreadable, starting empty")
    return _verified


def _save() -> None:
    data = _load()
    if len(data) > LIMIT:
        newest = sorted(data.items(), key=lambda item: item[1], reverse=True)[:LIMIT]
        data = dict(newest)
        _verified.clear()
        _verified.update(data)
    try:
        PATH.write_text(
            json.dumps({str(k): v for k, v in data.items()}),
            encoding="utf-8",
        )
    except Exception:
        log.exception("verified.json write failed")


def is_verified(user_id: int) -> bool:
    return user_id in _load()


def mark(user_id: int) -> None:
    _load()[user_id] = time.time()
    _tries.pop(user_id, None)
    _save()
    log.info("captcha passed by %s", user_id)


def blocked(user_id: int) -> bool:
    return _blocked.get(user_id, 0) > time.time()


def issue(user_id: int) -> tuple[int, int, tuple[int, ...]]:
    a = random.randint(2, 9)
    b = random.randint(2, 9)
    answer = a + b
    options = {answer}
    while len(options) < 4:
        candidate = answer + random.choice((-3, -2, -1, 1, 2, 3))
        if candidate > 0:
            options.add(candidate)
    values = list(options)
    random.shuffle(values)
    _pending[user_id] = {"answer": answer, "until": time.time() + TTL}
    return a, b, tuple(values)


def verify(user_id: int, raw: str) -> bool:
    entry = _pending.pop(user_id, None)
    if entry is None or entry["until"] < time.time():
        return False
    try:
        value = int(raw)
    except ValueError:
        return False
    if value == entry["answer"]:
        return True
    count = _tries.get(user_id, 0) + 1
    if count >= MAX_TRIES:
        _blocked[user_id] = time.time() + COOLDOWN
        _tries.pop(user_id, None)
        log.info("captcha cooldown for %s", user_id)
    else:
        _tries[user_id] = count
    return False
