"""Crypto payments via Lave Pay.

The processor is not named in user-facing text. Amounts are charged in USD
converted from RUB at the current exchange rate.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any

import aiohttp

import subs
import ui
from config import settings

log = logging.getLogger("lave")

BASE = "https://api.laveshka.io/merchant/v1"
PENDING_FILE = settings.root / "lave_pending.json"
TTL = 30 * 60
POLL = 15
DEAD = {"expired", "cancelled", "refunded"}
RATE_TTL = 600

_lock = asyncio.Lock()
_rate_cache: dict[str, Any] = {"ts": 0.0, "rub_per_usd": 0.0}


def enabled() -> bool:
    return bool(settings.lave_key)


def _headers() -> dict[str, str]:
    return {
        "X-Api-Key": settings.lave_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def _load() -> dict:
    try:
        data = json.loads(PENDING_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as exc:
        log.warning("lave_pending unreadable: %s", exc)
        return {}


def _save(data: dict) -> None:
    tmp = PENDING_FILE.with_name(PENDING_FILE.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, PENDING_FILE)


async def rub_per_usd(session: aiohttp.ClientSession) -> float:
    now = time.time()
    cached = float(_rate_cache.get("rub_per_usd") or 0)
    if cached > 0 and now - float(_rate_cache.get("ts") or 0) < RATE_TTL:
        return cached
    sources = [
        ("https://www.cbr-xml-daily.ru/daily_json.js", "cbr"),
        ("https://open.er-api.com/v6/latest/USD", "er"),
    ]
    for url, kind in sources:
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                payload = await resp.json(content_type=None)
            if kind == "cbr":
                rate = float((((payload or {}).get("Valute") or {}).get("USD") or {}).get("Value") or 0)
            else:
                rate = float((((payload or {}).get("rates") or {}).get("RUB")) or 0)
            if rate > 10:
                _rate_cache["rub_per_usd"] = rate
                _rate_cache["ts"] = now
                log.info("rate usd/rub: %s (%s)", rate, kind)
                return rate
        except Exception as exc:
            log.warning("rate fetch failed (%s): %s", kind, exc)
    if cached > 0:
        return cached
    return 100.0


async def usd_amount(session: aiohttp.ClientSession, key: str) -> float:
    rub = subs.rub_price(key)
    if not rub:
        return 0.0
    rate = await rub_per_usd(session)
    # round up to 2 decimals so we don't undercharge
    cents = int((rub / rate) * 100 + 0.9999)
    return round(cents / 100, 2)


async def _api(session: aiohttp.ClientSession, method: str, path: str, **kwargs):
    try:
        async with session.request(
            method, f"{BASE}{path}", headers=_headers(),
            timeout=aiohttp.ClientTimeout(total=20), **kwargs,
        ) as resp:
            payload = await resp.json(content_type=None)
            return resp.status, payload
    except Exception as exc:
        log.error("lave api %s %s failed: %s", method, path, exc)
        return 0, None


def _pick_url(data: dict) -> str:
    for key in ("pay_url", "payment_url", "invoice_url", "url", "link"):
        val = data.get(key)
        if isinstance(val, str) and val.startswith("http"):
            return val
    return ""


async def create_invoice(user_id: int, key: str, session: aiohttp.ClientSession) -> dict | None:
    pl = subs.plan(key)
    if pl is None or not enabled():
        return None
    amount = await usd_amount(session, key)
    if amount <= 0:
        return None

    now = time.time()
    pending = _load()
    for rec in pending.values():
        if (int(rec.get("uid") or 0) == user_id and rec.get("plan") == key
                and rec.get("url") and now - float(rec.get("ts") or 0) < TTL
                and str(rec.get("status") or "") == "active"):
            return {"url": rec["url"], "amount": amount, "label": pl["label"], "rub": subs.rub_price(key)}

    order_id = f"sub-{key}-{user_id}-{int(now)}"
    body = {
        "amount": f"{amount:.2f}",
        "currency": "USD",
        "description": f"Подписка {pl['label']}",
        "order_id": order_id,
        "ttl": TTL,
    }
    status, payload = await _api(session, "POST", "/invoices", json=body)
    data = ((payload or {}).get("data") or {}) if isinstance(payload, dict) else {}
    ok = isinstance(payload, dict) and payload.get("ok") is True
    inv_id = str(data.get("id") or "")
    url = _pick_url(data)
    if not ok or not inv_id or not url:
        log.error("lave create failed: status=%s payload=%s", status, str(payload)[:300])
        return None

    for old in [k for k, rec in pending.items() if now - float(rec.get("ts") or 0) > TTL * 6]:
        pending.pop(old, None)
    pending[inv_id] = {
        "uid": user_id, "plan": key, "amount_usd": amount, "amount_rub": subs.rub_price(key),
        "order_id": order_id, "url": url, "ts": now, "status": "active",
    }
    _save(pending)
    log.info("lave invoice: uid=%s plan=%s usd=%s rub=%s id=%s", user_id, key, amount, subs.rub_price(key), inv_id)
    return {"url": url, "amount": amount, "label": pl["label"], "rub": subs.rub_price(key)}


async def _status(inv_id: str, session: aiohttp.ClientSession) -> tuple[str, dict]:
    status, payload = await _api(session, "GET", f"/invoices/{inv_id}")
    data = ((payload or {}).get("data") or {}) if isinstance(payload, dict) else {}
    if not isinstance(payload, dict) or not payload.get("ok"):
        return "wait", {}
    state = str(data.get("status") or "").lower()
    if state == "paid":
        return "paid", data
    if state in DEAD:
        return "dead", data
    return "wait", data


async def _say(http: aiohttp.ClientSession, api, chat_id: int, text: str) -> None:
    try:
        await api.call(http, "sendMessage", chat_id=chat_id, text=text,
                       parse_mode="HTML", disable_web_page_preview=True)
    except Exception as exc:
        log.warning("lave notice to %s failed: %s", chat_id, exc)


def _settle(uid: int, rec: dict) -> None:
    key = str(rec.get("plan") or "")
    if subs.plan(key):
        subs.activate(uid, key, "crypto", float(rec.get("amount_rub") or 0), "RUB")


async def _paid(api, http: aiohttp.ClientSession, uid: int, rec: dict) -> None:
    if http is None:
        return
    pl = subs.plan(str(rec.get("plan") or ""))
    _, label = subs.status(uid)
    await _say(http, api, uid, ui.sub_paid_caption(pl["label"] if pl else "Подписка", label))


async def check_user(api, http: aiohttp.ClientSession, user_id: int) -> bool:
    if http is None or not enabled():
        return False
    async with _lock:
        pending = _load()
        now = time.time()
        changed = False
        paid = False
        for inv_id, rec in list(pending.items()):
            if int(rec.get("uid") or 0) != user_id:
                continue
            age = now - float(rec.get("ts") or 0)
            if age > TTL:
                pending.pop(inv_id, None)
                changed = True
                continue
            state, _ = await _status(inv_id, http)
            if state == "paid":
                pending.pop(inv_id, None)
                changed = True
                _settle(user_id, rec)
                paid = True
                await _paid(api, http, user_id, rec)
            elif state == "dead":
                pending.pop(inv_id, None)
                changed = True
        if changed:
            _save(pending)
        return paid


async def poll_once(api, http: aiohttp.ClientSession) -> None:
    if http is None or not enabled():
        return
    async with _lock:
        pending = _load()
        if not pending:
            return
        now = time.time()
        changed = False
        for inv_id, rec in list(pending.items()):
            age = now - float(rec.get("ts") or 0)
            if age > TTL:
                pending.pop(inv_id, None)
                changed = True
                continue
            state, _ = await _status(inv_id, http)
            if state == "paid":
                uid = int(rec.get("uid") or 0)
                pending.pop(inv_id, None)
                changed = True
                _settle(uid, rec)
                await _paid(api, http, uid, rec)
                log.info("lave paid: uid=%s plan=%s inv=%s", uid, rec.get("plan"), inv_id)
            elif state == "dead":
                pending.pop(inv_id, None)
                changed = True
        if changed:
            _save(pending)


async def loop(api, http: aiohttp.ClientSession) -> None:
    if not enabled():
        return
    log.info("lave poller: start, interval %ss", POLL)
    while True:
        await asyncio.sleep(POLL)
        try:
            await poll_once(api, http)
        except Exception:
            log.exception("lave poll iteration failed")
