"""Crypto payments via xRocket Pay.

The processor is not named in user-facing text. Prices live in RUB, the invoice
is denominated in USDT at the current USD/RUB rate and is paid from the xRocket
bot. State is polled; no webhook endpoint is exposed by the runner.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

import aiohttp

import subs
import ui
import state_store
from config import settings

log = logging.getLogger("xrocket")

BASE = "https://pay.api.xrocket.exchange"
PENDING_FILE = settings.root / "xrocket_pending.json"
TTL = 30 * 60
POLL = 15
DEAD = {"expired", "cancelled"}
PAID = {"paid"}
CURRENCY = "USDT"
RATE_TTL = 600

_lock = asyncio.Lock()
_rate_cache: dict[str, Any] = {"ts": 0.0, "rub_per_usd": 0.0}


def enabled() -> bool:
    return bool(settings.xrocket_key)


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.xrocket_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def _load() -> dict:
    return state_store.read_json(PENDING_FILE, validator=state_store.records)


def _save(data: dict) -> None:
    state_store.write_json(PENDING_FILE, data, validator=state_store.records)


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


async def usd_amount(session: aiohttp.ClientSession, key: str,
                     rub: int | None = None) -> float:
    rub = subs.rub_price(key) if rub is None else int(rub)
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
            try:
                payload = await resp.json(content_type=None)
            except Exception:
                payload = None
            return resp.status, payload
    except Exception as exc:
        log.error("xrocket api %s %s failed: %s", method, path, exc)
        return 0, None


def _pick_url(data: dict) -> str:
    links = data.get("links") or {}
    if isinstance(links, dict):
        for key in ("telegramBotLink", "telegramMiniAppLink", "webLink"):
            val = links.get(key)
            if isinstance(val, str) and val.startswith("http"):
                return val
    for key in ("url", "pay_url", "link"):
        val = data.get(key)
        if isinstance(val, str) and val.startswith("http"):
            return val
    return ""


async def create_invoice(user_id: int, key: str, session: aiohttp.ClientSession,
                         rub: int | None = None) -> dict | None:
    async with _lock:
        return await _create_invoice(user_id, key, session, rub)


async def _create_invoice(user_id: int, key: str, session: aiohttp.ClientSession,
                          rub: int | None = None) -> dict | None:
    pl = subs.plan(key)
    if pl is None or not enabled():
        return None
    base_rub = subs.rub_price(key) if rub is None else int(rub)
    amount = await usd_amount(session, key, base_rub)
    if amount <= 0:
        return None

    now = time.time()
    pending = _load()
    for rec in pending.values():
        if (int(rec.get("uid") or 0) == user_id and rec.get("plan") == key
                and rec.get("url") and now - float(rec.get("ts") or 0) < TTL
                and str(rec.get("status") or "") == "active"
                and abs(float(rec.get("amount_usd") or 0) - amount) < 0.005):
            return {"url": rec["url"], "amount": amount,
                    "label": pl["label"], "rub": base_rub}

    client_id = f"sub-{key}-{user_id}-{uuid.uuid4().hex}"
    body = {
        "priceAmount": f"{amount:.2f}",
        "priceCurrency": CURRENCY,
        "description": f"\u041f\u043e\u0434\u043f\u0438\u0441\u043a\u0430 {pl['label']}",
        "clientInvoiceId": client_id,
        "expiresIn": TTL * 1000,
        "numPayments": 1,
    }
    status, payload = await _api(session, "POST", "/api/v1/invoices", json=body)
    data = payload if isinstance(payload, dict) else {}
    inv_id = str(data.get("id") or "")
    url = _pick_url(data)
    if not (200 <= status < 300) or not inv_id or not url:
        log.error("xrocket create failed: status=%s payload=%s", status, str(payload)[:300])
        return None

    pending[client_id] = {
        "uid": user_id, "plan": key, "amount_usd": amount,
        "amount_rub": base_rub, "invoice_id": inv_id,
        "client_id": client_id, "url": url, "ts": now, "status": "active",
    }
    _save(pending)
    log.info("xrocket invoice: uid=%s plan=%s usdt=%s rub=%s id=%s",
             user_id, key, amount, base_rub, inv_id)
    return {"url": url, "amount": amount, "label": pl["label"], "rub": base_rub}


async def _status(rec: dict, session: aiohttp.ClientSession) -> tuple[str, dict]:
    inv_id = str(rec.get("invoice_id") or "")
    params: dict[str, str] = {}
    if inv_id:
        params["invoiceId"] = inv_id
    else:
        params["clientInvoiceId"] = str(rec.get("client_id") or "")
    status, payload = await _api(session, "GET", "/api/v1/invoice", params=params)
    if not isinstance(payload, dict) or not 200 <= status < 300:
        return "wait", {}
    state = str(payload.get("status") or "").lower()
    if state in PAID:
        return "paid", payload
    if state in DEAD:
        return "dead", payload
    return "wait", payload


async def _say(http: aiohttp.ClientSession, api, chat_id: int, text: str) -> None:
    try:
        await api.call(http, "sendMessage", chat_id=chat_id, text=text,
                       parse_mode="HTML", disable_web_page_preview=True)
    except Exception as exc:
        log.warning("xrocket notice to %s failed: %s", chat_id, exc)


def _settle(uid: int, rec: dict) -> None:
    key = str(rec.get("plan") or "")
    payment_id = str(rec.get("invoice_id") or rec.get("client_id") or "")
    if not subs.plan(key) or not payment_id:
        raise ValueError("invoice has no valid plan or payment identifier")
    subs.activate(uid, key, "crypto", float(rec.get("amount_rub") or 0), "RUB",
                  payment_id=payment_id)


async def _paid(api, http: aiohttp.ClientSession, uid: int, rec: dict) -> None:
    if http is None:
        return
    pl = subs.plan(str(rec.get("plan") or ""))
    _, label = subs.status(uid)
    await _say(http, api, uid, ui.sub_paid_caption(pl["label"] if pl else "\u041f\u043e\u0434\u043f\u0438\u0441\u043a\u0430", label))


async def check_user(api, http: aiohttp.ClientSession, user_id: int) -> bool:
    if http is None or not enabled():
        return False
    async with _lock:
        pending = _load()
        changed = False
        paid = False
        for rec_id, rec in list(pending.items()):
            if int(rec.get("uid") or 0) != user_id:
                continue
            state, _ = await _status(rec, http)
            if state == "paid":
                _settle(user_id, rec)
                pending.pop(rec_id, None)
                changed = True
                _save(pending)
                paid = True
                await _paid(api, http, user_id, rec)
            elif state == "dead":
                pending.pop(rec_id, None)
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
        changed = False
        for rec_id, rec in list(pending.items()):
            state, _ = await _status(rec, http)
            if state == "paid":
                uid = int(rec.get("uid") or 0)
                _settle(uid, rec)
                pending.pop(rec_id, None)
                changed = True
                _save(pending)
                await _paid(api, http, uid, rec)
                log.info("xrocket paid: uid=%s plan=%s inv=%s", uid, rec.get("plan"), rec.get("invoice_id"))
            elif state == "dead":
                pending.pop(rec_id, None)
                changed = True
        if changed:
            _save(pending)


async def loop(api, http: aiohttp.ClientSession) -> None:
    if not enabled():
        return
    log.info("xrocket poller: start, interval %ss", POLL)
    while True:
        await asyncio.sleep(POLL)
        try:
            await poll_once(api, http)
        except Exception:
            log.exception("xrocket poll iteration failed")
