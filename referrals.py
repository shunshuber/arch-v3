"""Referral program: 10 invited users = 1 day of subscription.

A referral is counted once, when a new user arrives via /start ref_<uid>.
Self-referrals and repeat attributions are ignored. Every full block of 10
invites grants +1 day and is credited so it is never granted twice.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from config import settings
import state_store

log = logging.getLogger("referrals")

REFS_FILE: Path = settings.root / "refs.json"
REWARD_PER = 10
REWARD_DAYS = 1


def _empty() -> dict:
    return {"referrer": {}, "stats": {}}


def _load() -> dict:
    data = state_store.read_json(REFS_FILE, _empty, validator=lambda d: all(
        isinstance(d.get(k, {}), dict) for k in ("referrer", "stats")))
    data.setdefault("referrer", {})
    data.setdefault("stats", {})
    if not isinstance(data["referrer"], dict):
        data["referrer"] = {}
    if not isinstance(data["stats"], dict):
        data["stats"] = {}
    return data


def _save(data: dict) -> None:
    state_store.write_json(REFS_FILE, data)


def parse_ref(payload: str) -> int | None:
    text = (payload or "").strip()
    if not text.startswith("ref_"):
        return None
    raw = text[4:].strip()
    if not raw.isdigit():
        return None
    value = int(raw)
    return value if value > 0 else None


def bind(new_user_id: int, referrer_id: int) -> bool:
    """Record who invited new_user_id. Returns True on first attribution."""
    if not referrer_id or not new_user_id or new_user_id == referrer_id:
        return False
    data = _load()
    key = str(new_user_id)
    if key in data["referrer"]:
        return False
    data["referrer"][key] = int(referrer_id)
    stat = data["stats"].setdefault(str(referrer_id), {"count": 0, "credited": 0})
    stat["count"] = int(stat.get("count") or 0) + 1
    stat["updated"] = time.time()
    _save(data)
    log.info("referral: %s invited by %s (count=%s)", new_user_id, referrer_id, stat["count"])
    return True


def stats(user_id: int) -> dict:
    data = _load()
    stat = data["stats"].get(str(user_id)) or {}
    count = int(stat.get("count") or 0)
    credited = int(stat.get("credited") or 0)
    # self-heal odd values
    if credited < 0:
        credited = 0
    if credited > count:
        credited = (count // REWARD_PER) * REWARD_PER
    pending = (count - credited) // REWARD_PER
    left = REWARD_PER - ((count - credited) % REWARD_PER)
    if left == REWARD_PER and pending == 0:
        pass
    return {
        "count": count,
        "credited": credited,
        "pending_rewards": pending,
        "left_to_next": 0 if pending > 0 else left,
    }


def link(bot_username: str, user_id: int) -> str:
    name = (bot_username or "").lstrip("@")
    return f"https://t.me/{name}?start=ref_{user_id}"


def collect_rewards(user_id: int, activate) -> int:
    """Grant 1 day per full 10 uncredited invites. Returns days granted."""
    data = _load()
    stat = data["stats"].setdefault(str(user_id), {"count": 0, "credited": 0})
    count = int(stat.get("count") or 0)
    credited = int(stat.get("credited") or 0)
    if credited < 0:
        credited = 0
    if credited > count:
        credited = (count // REWARD_PER) * REWARD_PER
    due = (count - credited) // REWARD_PER
    if due <= 0:
        return 0
    days = due * REWARD_DAYS
    # One stable token per credited boundary makes retries and restoration of
    # an older refs.json snapshot harmless.
    for index in range(due):
        boundary = credited + (index + 1) * REWARD_PER
        activate(user_id, REWARD_DAYS, token=f"referral:{boundary}",
                 method="referral")
    stat["count"] = count
    stat["credited"] = credited + due * REWARD_PER
    stat["updated"] = time.time()
    data["stats"][str(user_id)] = stat
    _save(data)
    log.info("referral reward: uid=%s +%s day(s) for %s invites", user_id, days, count)
    return days
