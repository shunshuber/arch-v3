"""Paid access: plans, records, activation.

Nothing in the bot works without a live record here, so the store is re-read on
every check and written through a temp file: a truncated subs.json would lock
every paying user out at once.
"""
from __future__ import annotations

import json
import logging
import math
import os
import time
from datetime import datetime

from config import settings
import events
import state_store

log = logging.getLogger("subs")

SUBS_FILE = settings.root / "subs.json"
LEDGER_FILE = settings.root / "payments.jsonl"
FOREVER_FILE = settings.root / "forever.json"

# plans: fixed RUB prices; crypto is converted from RUB at current rate
PLANS: dict[str, dict] = {
    "d1":      {"label": "1 день",    "days": 1,  "rub": 50,  "usd": 0.50},
    "d7":      {"label": "7 дней",    "days": 7,  "rub": 200, "usd": 2.00},
    "d30":     {"label": "30 дней",   "days": 30, "rub": 500, "usd": 5.00},
    "d90":     {"label": "90 дней",   "days": 90, "rub": 900, "usd": 9.00},
    "premium": {"label": "Премиум",   "days": 30, "rub": 400, "usd": 4.00},
    "forever": {"label": "Навсегда",  "days": 0,  "rub": 700, "usd": 7.00, "forever": True},
}
ORDER: tuple[str, ...] = ("d1", "d7", "d30", "d90", "premium", "forever")

# premium is sold as a second, independent term: it lives beside the base
# record so that buying it can never move the access date of the bot itself
PREMIUM_KEY = "premium"

STAR_PER_USD = 100      # stars per dollar
RUB_PER_USD = 100       # fallback anchor

_ANCHORS = ((1, PLANS["d1"]["usd"]), (7, PLANS["d7"]["usd"]),
            (30, PLANS["d30"]["usd"]), (90, PLANS["d90"]["usd"]))


def custom_plan(days: int) -> dict:
    """Any term 1..90: linear between the four tariffs, up to five cents."""
    days = max(1, min(90, days))
    price = _ANCHORS[-1][1]
    for (d0, p0), (d1, p1) in zip(_ANCHORS, _ANCHORS[1:]):
        if days <= d1:
            price = p1 if days == d1 else p0 + (p1 - p0) * (days - d0) / (d1 - d0)
            break
    price = math.floor(price * 20) / 20
    return {"label": f"{days} дн.", "days": days, "usd": price}


def plan(key: str) -> dict | None:
    """Resolve d1..d90 and xN custom keys to one plan record."""
    if key in PLANS:
        return PLANS[key]
    if key.startswith("x") and key[1:].isdigit():
        days = int(key[1:])
        if 1 <= days <= 90:
            return custom_plan(days)
    return None


def stars_price(key: str) -> int:
    pl = plan(key)
    return int(math.ceil(pl["usd"] * STAR_PER_USD)) if pl else 0


def rub_price(key: str) -> int:
    pl = plan(key)
    if not pl:
        return 0
    if "rub" in pl:
        return int(pl["rub"])
    return int(round(pl["usd"] * RUB_PER_USD))


def _valid(data: dict) -> bool:
    if not state_store.records(data):
        return False
    for rec in data.values():
        try:
            if any(not math.isfinite(float(rec.get(k) or 0))
                   for k in ("until", "premium_until", "updated")):
                return False
        except (TypeError, ValueError):
            return False
        receipts = rec.get("_payments", {})
        if not isinstance(receipts, dict) or not state_store.records(receipts):
            return False
        awards = rec.get("_awards", [])
        if not isinstance(awards, list) or not all(
                isinstance(item, str) and item for item in awards):
            return False
    return True


def load() -> dict:
    return state_store.read_json(SUBS_FILE, validator=_valid)


def _save(data: dict) -> None:
    state_store.write_json(SUBS_FILE, data, validator=_valid)


def _ledger(uid: int, key: str, method: str, amount: float, currency: str,
            payment_id: str = "", ts: float | None = None) -> None:
    if payment_id and LEDGER_FILE.exists():
        for line in LEDGER_FILE.read_text(encoding="utf-8").splitlines():
            try:
                previous = json.loads(line)
            except ValueError:
                continue
            if isinstance(previous, dict) and previous.get("payment_id") == payment_id:
                return
    rec = {"ts": round(time.time(), 3), "uid": uid, "plan": key,
           "method": method, "amount": round(amount, 2), "currency": currency}
    if payment_id:
        rec.update(payment_id=payment_id, ts=ts or rec["ts"])
    try:
        LEDGER_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LEDGER_FILE.is_symlink():
            raise state_store.StateError("payment ledger must not be a symlink")
        separator = ""
        if LEDGER_FILE.exists() and LEDGER_FILE.stat().st_size:
            with open(LEDGER_FILE, "rb") as previous:
                previous.seek(-1, os.SEEK_END)
                if previous.read(1) != b"\n":
                    separator = "\n"
        with open(LEDGER_FILE, "a", encoding="utf-8") as fh:
            fh.write(separator + json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
    except Exception as exc:
        if payment_id:
            raise
        log.warning("ledger append failed: %s", exc)


def status(user_id: int) -> tuple[str, str]:
    """(state, human label). state: admin|forever|active|expired|none."""
    if user_id in settings.admins:
        return "admin", "без ограничений"
    rec = load().get(str(user_id)) or {}
    badge = " \U0001f48e" if _premium_left(rec) > 0 else ""
    if rec.get("forever"):
        return "forever", "бессрочно" + badge
    until = float(rec.get("until") or 0)
    if until > time.time():
        return "active", f"до {datetime.fromtimestamp(until):%d.%m.%Y %H:%M}" + badge
    if until:
        return "expired", "истекла" + badge
    return "none", "не активна"


def active(user_id: int) -> bool:
    return status(user_id)[0] in {"admin", "forever", "active"}


def _premium_left(rec: dict) -> float:
    try:
        return float(rec.get("premium_until") or 0) - time.time()
    except (TypeError, ValueError):
        return 0.0


def premium_until(user_id: int) -> float:
    return float((load().get(str(user_id)) or {}).get("premium_until") or 0)


def premium_status(user_id: int) -> tuple[str, str]:
    """(state, label). Premium never depends on the base term."""
    if user_id in settings.admins:
        return "admin", "без ограничений"
    until = premium_until(user_id)
    if until > time.time():
        return "active", f"до {datetime.fromtimestamp(until):%d.%m.%Y %H:%M}"
    if until:
        return "expired", "истекла"
    return "none", "не активна"


def premium_active(user_id: int) -> bool:
    if user_id in settings.admins:
        return True
    return premium_until(user_id) > time.time()


@state_store.transactional(lambda: SUBS_FILE)
def activate_premium(user_id: int, key: str, method: str, amount: float,
                     currency: str) -> float:
    """Extend the premium term only; base until/forever are left untouched."""
    data = load()
    rec = data.setdefault(str(user_id), {})
    now = time.time()
    base = max(float(rec.get("premium_until") or 0), now)
    rec["premium_until"] = base + int(PLANS[PREMIUM_KEY]["days"]) * 86400
    rec["premium_plan"] = key
    rec["updated"] = now
    _save(data)
    _ledger(user_id, key, method, amount, currency)
    events.paid(user_id, PLANS[PREMIUM_KEY]["label"], method, amount, currency)
    log.info("premium: uid=%s via %s until=%s", user_id, method,
             rec.get("premium_until"))
    return float(rec["premium_until"])


@state_store.transactional(lambda: SUBS_FILE)
def activate(user_id: int, key: str, method: str, amount: float,
             currency: str, *, payment_id: str = "") -> float:
    """Add the plan on top of whatever is left and log the payment."""
    pl = plan(key)
    if pl is None:
        raise ValueError(f"unknown plan {key!r}")
    if user_id <= 0 or not math.isfinite(amount) or amount < 0:
        raise ValueError("invalid payment recipient or amount")
    if key == PREMIUM_KEY and not payment_id:
        return activate_premium(user_id, key, method, amount, currency)
    data = load()
    receipt_key = f"{method}:{payment_id}" if payment_id else ""
    if receipt_key:
        for owner, record in data.items():
            old = (record.get("_payments") or {}).get(receipt_key)
            if old:
                if (owner != str(user_id) or old.get("plan") != key
                        or old.get("currency") != currency
                        or abs(float(old.get("amount", 0)) - amount) > 0.005):
                    raise ValueError("payment id already belongs to a different order")
                _ledger(user_id, key, method, amount, currency, receipt_key, old.get("ts"))
                return float(record.get("premium_until" if key == PREMIUM_KEY else "until") or 0)
    rec = data.setdefault(str(user_id), {})
    now = time.time()
    if key == PREMIUM_KEY:
        rec["premium_until"] = max(float(rec.get("premium_until") or 0), now) + int(pl["days"]) * 86400
        rec["premium_plan"] = key
    elif pl.get("forever") or int(pl.get("days") or 0) <= 0:
        rec["forever"] = True
        rec["until"] = float(rec.get("until") or 0)
    else:
        base = max(float(rec.get("until") or 0), now)
        rec["until"] = base + pl["days"] * 86400
    rec["plan"] = key
    rec["updated"] = now
    if receipt_key:
        rec.setdefault("_payments", {})[receipt_key] = {
            "plan": key, "method": method, "amount": amount, "currency": currency, "ts": now,
        }
    _save(data)
    _ledger(user_id, key, method, amount, currency, receipt_key, now)
    events.paid(user_id, pl["label"], method, amount, currency)
    log.info("subscription: uid=%s plan=%s via %s until=%s",
             user_id, key, method, rec.get("until"))
    return float(rec.get("premium_until" if key == PREMIUM_KEY else "until") or 0)


@state_store.transactional(lambda: SUBS_FILE)
def extend(user_id: int, days: int, method: str = "grant") -> float:
    """Manual extension from the operator; days=0 removes the limit."""
    data = load()
    rec = data.setdefault(str(user_id), {})
    now = time.time()
    if days <= 0:
        rec["forever"] = True
        rec["until"] = float(rec.get("until") or 0)
    else:
        rec["until"] = max(float(rec.get("until") or 0), now) + days * 86400
    rec["updated"] = now
    _save(data)
    _ledger(user_id, f"g{days}" if days > 0 else "forever", method, 0, "")
    return float(rec.get("until") or 0)


@state_store.transactional(lambda: SUBS_FILE)
def extend_once(user_id: int, days: int, token: str,
                method: str = "grant") -> tuple[float, bool]:
    """Apply one external award exactly once.

    Promo and referral state live in separate files.  Their store may fail
    after the entitlement was committed, so the subscription record carries
    the durable idempotency token used by a retry.
    """
    marker = str(token or "").strip()[:160]
    if not marker:
        raise ValueError("award token is required")
    data = load()
    rec = data.setdefault(str(user_id), {})
    awards = rec.get("_awards")
    if not isinstance(awards, list):
        awards = []
        rec["_awards"] = awards
    if marker in awards:
        return float(rec.get("until") or 0), False

    now = time.time()
    if days <= 0:
        rec["forever"] = True
        rec["until"] = float(rec.get("until") or 0)
    else:
        rec["until"] = max(float(rec.get("until") or 0), now) + days * 86400
    rec["updated"] = now
    awards.append(marker)
    _save(data)
    _ledger(user_id, f"g{days}" if days > 0 else "forever", method, 0, "")
    return float(rec.get("until") or 0), True


@state_store.transactional(lambda: SUBS_FILE)
def activate_once(user_id: int, key: str, method: str = "grant") -> bool:
    """Apply a plan from the checked-in grant list exactly once per user.

    A seed that ran once must not extend a term again on the next runner, so
    the record carries the tag. The forever flag is never cleared here: a
    lifetime grant outlives anything applied after it.
    """
    pl = plan(key)
    if pl is None:
        raise ValueError(f"unknown plan {key!r}")
    data = load()
    rec = data.setdefault(str(user_id), {})
    tag = f"{key}:{method}"
    seeds = rec.get("seeds")
    if not isinstance(seeds, list):
        seeds = []
        rec["seeds"] = seeds
    if tag in seeds:
        return False
    seeds.append(tag)
    now = time.time()
    if key == PREMIUM_KEY:
        rec["premium_until"] = max(float(rec.get("premium_until") or 0), now) \
            + int(pl["days"]) * 86400
        rec["premium_plan"] = key
        rec["updated"] = now
        _save(data)
        _ledger(user_id, key, method, 0, "")
        log.info("premium: uid=%s seeded", user_id)
        return True
    if pl.get("forever") or int(pl.get("days") or 0) <= 0:
        rec["forever"] = True
        rec["until"] = float(rec.get("until") or 0)
    else:
        base = max(float(rec.get("until") or 0), now)
        rec["until"] = base + pl["days"] * 86400
    rec["updated"] = now
    _save(data)
    _ledger(user_id, key, method, 0, "")
    log.info("subscription: uid=%s plan=%s seeded", user_id, key)
    return True


@state_store.transactional(lambda: SUBS_FILE)
def revoke(user_id: int) -> None:
    data = load()
    old = data.get(str(user_id))
    if old is not None:
        # Revoking access must not erase the history that prevents paid replay
        # or reapplication of startup seeds.
        data[str(user_id)] = {
            k: v for k, v in old.items()
            if k in ("_payments", "_awards", "seeds")
        }
        data[str(user_id)]["revoked_at"] = time.time()
        _save(data)
        log.info("subscription revoked for %s", user_id)


@state_store.transactional(lambda: SUBS_FILE)
def grant_forever(user_id: int, method: str = "migrate") -> bool:
    """Lifetime access; returns False when the record already has it."""
    data = load()
    rec = data.setdefault(str(user_id), {})
    if method == "migrate" and rec.get("revoked_at"):
        return False
    if rec.get("forever"):
        return False
    rec["forever"] = True
    rec["until"] = float(rec.get("until") or 0)
    rec["updated"] = time.time()
    _save(data)
    _ledger(user_id, "forever", method, 0, "")
    log.info("subscription: uid=%s forever via %s", user_id, method)
    return True


def migrate_forever() -> int:
    """Carry lifetime holders over from the old bot once, by an id list.

    Only records the old store marked forever come across: a dated term is a
    purchase with an end, not a lifetime grant. Already-granted ids are skipped,
    so the file can stay in the checkout and the run stays repeatable.
    """
    try:
        raw = json.loads(FOREVER_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return 0
    except Exception as exc:
        log.warning("forever.json unreadable: %s", exc)
        return 0
    entries = raw.get("users") if isinstance(raw, dict) else raw
    granted = 0
    for entry in entries or []:
        uid = entry.get("id") if isinstance(entry, dict) else entry
        try:
            uid = int(uid)
        except (TypeError, ValueError):
            continue
        if grant_forever(uid):
            granted += 1
    if granted:
        events.migrated(granted)
        log.info("forever: migrated %s lifetime holders from the old store", granted)
    return granted
