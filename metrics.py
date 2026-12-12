"""Usage metrics for the operator dashboard.

One bucket per local day, pruned to a month. Active users are the unique ids
that reached the menu; reports are counted when a run finishes. Money is read
from the payment ledger so it is never double-counted here.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import date, datetime, timedelta

from config import settings
import subs

log = logging.getLogger("metrics")

FILE = settings.root / "metrics.json"
KEEP_DAYS = 30


def _today() -> str:
    return date.today().isoformat()


def _empty() -> dict:
    return {"days": {}}


# the file is read on every update, so it is parsed once and kept in memory
_state: dict | None = None


def _load() -> dict:
    global _state
    if _state is not None:
        return _state
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = _empty()
    except Exception as exc:
        log.warning("metrics.json unreadable: %s", exc)
        data = _empty()
    if not isinstance(data, dict) or not isinstance(data.get("days"), dict):
        data = _empty()
    _state = data
    return data


def _save(data: dict) -> None:
    global _state
    _state = data
    cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    for key in [key for key in data["days"] if key < cutoff]:
        data["days"].pop(key, None)
    tmp = FILE.with_name(FILE.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, FILE)


def _bucket(data: dict) -> dict:
    bucket = data["days"].setdefault(_today(), {})
    bucket.setdefault("active", [])
    bucket.setdefault("reasons", {})
    bucket.setdefault("reports", 0)
    bucket.setdefault("ok", 0)
    bucket.setdefault("total", 0)
    return bucket


def touch(user_id: int) -> None:
    """Count one unique active user for today; no-op on repeat visits."""
    data = _load()
    bucket = _bucket(data)
    ids = bucket["active"]
    if not isinstance(ids, list):
        ids = []
        bucket["active"] = ids
    key = str(user_id)
    if key in ids:
        return
    ids.append(key)
    _save(data)


def report(reason: str, ok: int, failed: int, total: int) -> None:
    data = _load()
    bucket = _bucket(data)
    bucket["reports"] = int(bucket.get("reports") or 0) + 1
    bucket["ok"] = int(bucket.get("ok") or 0) + max(0, int(ok))
    bucket["total"] = int(bucket.get("total") or 0) + max(0, int(total))
    reasons = bucket.get("reasons")
    if not isinstance(reasons, dict):
        reasons = {}
        bucket["reasons"] = reasons
    reasons[str(reason)] = int(reasons.get(str(reason)) or 0) + 1
    _save(data)


def _window(days: int) -> list[str]:
    today = date.today()
    return [(today - timedelta(days=offset)).isoformat()
            for offset in range(max(1, days))]


def _ledger_rows(start: float):
    try:
        with open(subs.LEDGER_FILE, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if not isinstance(row, dict):
                    continue
                try:
                    ts = float(row.get("ts") or 0)
                except (TypeError, ValueError):
                    continue
                if ts < start:
                    continue
                yield row
    except FileNotFoundError:
        return


def summary(days: int = 7) -> dict:
    data = _load()
    keys = _window(days)
    active: set[str] = set()
    runs = ok = total = 0
    reasons: dict[str, int] = {}
    for key in keys:
        bucket = data["days"].get(key) or {}
        for uid in bucket.get("active") or []:
            active.add(str(uid))
        runs += int(bucket.get("reports") or 0)
        ok += int(bucket.get("ok") or 0)
        total += int(bucket.get("total") or 0)
        for reason, count in (bucket.get("reasons") or {}).items():
            reasons[str(reason)] = reasons.get(str(reason), 0) + int(count)

    today_bucket = data["days"].get(_today()) or {}
    dau = len(today_bucket.get("active") or [])

    start = datetime.now().timestamp() - days * 86400
    payers: set[str] = set()
    money: dict[str, dict] = {}
    payments = 0
    for row in _ledger_rows(start):
        amount = float(row.get("amount") or 0)
        if amount <= 0:
            continue
        method = str(row.get("method") or "other")
        bucket = money.setdefault(method, {"count": 0, "rub": 0.0, "stars": 0})
        bucket["count"] += 1
        if str(row.get("currency") or "") == "XTR":
            bucket["stars"] += amount
        else:
            bucket["rub"] += amount
        payers.add(str(row.get("uid") or 0))
        payments += 1

    top = sorted(reasons.items(), key=lambda item: item[1], reverse=True)[:5]
    return {
        "days": days,
        "dau": dau,
        "active": len(active),
        "payers": len(payers),
        "payments": payments,
        "conversion": (len(payers) / len(active) * 100) if active else 0.0,
        "reports": {
            "runs": runs,
            "ok": ok,
            "total": total,
            "rate": (ok / total * 100) if total else 0.0,
        },
        "reasons": top,
        "money": money,
    }
