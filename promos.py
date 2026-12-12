"""Promo codes: free days or a percent off RUB invoices.

The operator mints codes (/promo add ...), users redeem one from the profile
screen or with /promo CODE. A code is consumed once per user.

Day codes credit the term immediately. Discount codes sit on the user until
their window ends and are applied when a card or crypto invoice is built;
Stars are invoiced by the till bot at list price and are not discounted.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta

from config import settings
import subs

log = logging.getLogger("promos")

FILE = settings.root / "promos.json"

MAX_PERCENT = 90
MIN_PERCENT = 5
MAX_DAYS = 365
DEFAULT_DISCOUNT_DAYS = 14

_CODE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{1,23}$")


def normalize(raw: str) -> str:
    """Codes live in one alphabet: uppercase, no spaces."""
    value = (raw or "").strip().upper()
    value = re.sub(r"\s+", "", value)
    return value if _CODE.match(value) else ""


def _empty() -> dict:
    return {"codes": {}, "activations": {}, "discounts": {}}


def _load() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _empty()
    except Exception as exc:
        log.warning("promos.json unreadable: %s", exc)
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    for key in ("codes", "activations", "discounts"):
        if not isinstance(data.get(key), dict):
            data[key] = {}
    return data


def _save(data: dict) -> None:
    tmp = FILE.with_name(FILE.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, FILE)


def parse_spec(value: str) -> tuple[str, int] | None:
    """'10%' -> discount 10, '7' or '7d' -> 7 days."""
    raw = (value or "").strip().lower()
    if not raw:
        return None
    if raw.endswith("%"):
        digits = raw[:-1]
        if not digits.isdigit():
            return None
        percent = int(digits)
        if MIN_PERCENT <= percent <= MAX_PERCENT:
            return "discount", percent
        return None
    if raw.endswith("d"):
        raw = raw[:-1]
    if not raw.isdigit():
        return None
    days = int(raw)
    if 1 <= days <= MAX_DAYS:
        return "days", days
    return None


def parse_until(value: str) -> float:
    """Empty/'-'/'0' is no expiry; otherwise end of that local day."""
    raw = (value or "").strip()
    if raw in ("", "-", "0"):
        return 0.0
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            day = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return datetime(day.year, day.month, day.day, 23, 59, 59).timestamp()
    return 0.0


def fmt_until(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d.%m.%Y") if ts else "бессрочно"


def list_codes() -> list[dict]:
    now = time.time()
    rows = []
    for code, rec in (_load().get("codes") or {}).items():
        if not isinstance(rec, dict):
            continue
        rows.append({
            "code": code,
            "type": str(rec.get("type") or "days"),
            "value": int(rec.get("value") or 0),
            "days": int(rec.get("days") or 0),
            "percent": int(rec.get("percent") or 0),
            "limit": int(rec.get("limit") or 0),
            "used": int(rec.get("used") or 0),
            "until": float(rec.get("until") or 0),
            "expired": bool(float(rec.get("until") or 0)) and now > float(rec.get("until") or 0),
        })
    return sorted(rows, key=lambda row: row["code"])


def create(code: str, kind: str, value: int, limit: int = 0,
           until: float = 0.0) -> bool:
    """Add a code. Existing names are never overwritten — delete first."""
    code = normalize(code)
    if not code:
        return False
    if kind == "discount" and not (MIN_PERCENT <= value <= MAX_PERCENT):
        return False
    if kind == "days" and not (1 <= value <= MAX_DAYS):
        return False
    data = _load()
    if code in data["codes"]:
        return False
    now = time.time()
    if kind == "discount" and not until:
        until = now + DEFAULT_DISCOUNT_DAYS * 86400
    rec = {
        "type": kind,
        "value": int(value),
        "limit": max(0, int(limit)),
        "used": 0,
        "until": float(until or 0),
        "created": now,
    }
    if kind == "days":
        rec["days"] = int(value)
    else:
        rec["percent"] = int(value)
    data["codes"][code] = rec
    _save(data)
    log.info("promo created: %s %s %s limit=%s until=%s",
             code, kind, value, limit, fmt_until(until))
    return True


def delete(code: str) -> bool:
    code = normalize(code)
    data = _load()
    if data["codes"].pop(code, None) is None:
        return False
    _save(data)
    log.info("promo deleted: %s", code)
    return True


def discount_for(user_id: int) -> tuple[int, float]:
    """(percent, until) of a live personal discount, or (0, 0)."""
    data = _load()
    rec = (data.get("discounts") or {}).get(str(user_id))
    if not isinstance(rec, dict):
        return 0, 0.0
    percent = int(rec.get("percent") or 0)
    until = float(rec.get("until") or 0)
    if percent <= 0 or (until and time.time() > until):
        return 0, 0.0
    return percent, until


def apply(percent: int, rub: int) -> int:
    if percent <= 0 or rub <= 0:
        return rub
    return max(1, int(round(rub * (100 - percent) / 100)))


def activate(user_id: int, raw: str) -> dict:
    """Redeem a code. Returns {status, ...} and never raises on bad input."""
    code = normalize(raw)
    if not code:
        return {"status": "not_found"}
    data = _load()
    rec = data["codes"].get(code)
    if not isinstance(rec, dict):
        return {"status": "not_found"}
    now = time.time()
    until = float(rec.get("until") or 0)
    if until and now > until:
        return {"status": "expired", "until": until}
    limit = int(rec.get("limit") or 0)
    used = int(rec.get("used") or 0)
    if limit and used >= limit:
        return {"status": "exhausted"}
    per_user = data["activations"].setdefault(str(user_id), {})
    if code in per_user:
        return {"status": "used"}

    kind = str(rec.get("type") or "days")
    if kind == "discount":
        percent = int(rec.get("percent") or rec.get("value") or 0)
        if percent <= 0:
            return {"status": "not_found"}
        current = data["discounts"].get(str(user_id)) or {}
        current_percent = int(current.get("percent") or 0)
        current_until = float(current.get("until") or 0)
        # a weaker or shorter code must not cut an existing discount down
        if not (current_percent >= percent and (not current_until or current_until > now)):
            data["discounts"][str(user_id)] = {
                "percent": percent, "until": until, "code": code,
            }
        result = {"status": "discount", "percent": percent, "until": until,
                  "code": code}
    else:
        days = int(rec.get("days") or rec.get("value") or 0)
        if days <= 0:
            return {"status": "not_found"}
        state, _ = subs.status(user_id)
        if state == "forever":
            # extend() would clear the forever flag: a stray day code must not
            # turn a lifetime account into a dated one
            return {"status": "forever"}
        subs.extend(user_id, days, method="promo")
        result = {"status": "days", "days": days, "code": code}

    per_user[code] = now
    rec["used"] = used + 1
    data["codes"][code] = rec
    _save(data)
    log.info("promo used: uid=%s code=%s %s", user_id, code, result["status"])
    return result
