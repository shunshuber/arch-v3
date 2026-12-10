"""Payments: Telegram Stars and RU cards/SBP through Cloudtips.

Stars are invoiced by the shop bot itself — the balance that receives them is
the issuer's, and the payment returns as successful_payment with the buyer in
the payload. Cards go through Cloudtips: the API returns a universal SBP link,
and the invoice is confirmed by polling its status or by the kopeck tail in the
sum the payer sent.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid

import aiohttp

import subs
import ui
from config import settings

log = logging.getLogger("billing")

PENDING_FILE = settings.root / "ct_pending.json"
CT_API = "https://api.cloudtips.ru/api"
CT_TTL = 20 * 60          # an unpaid link stops being checked after 20 min
CT_POLL = 10
CT_DEAD = {"fail", "failed", "expired", "canceled", "cancelled"}

# the button check and the poller must not settle the same invoice twice
_lock = asyncio.Lock()


def card_enabled() -> bool:
    return bool(settings.cloudtips_layout)


def kopeck_tail(user_id: int) -> int:
    """10..99 kopecks derived from the id — the payer's signature in the sum."""
    return 10 + abs(int(user_id)) % 90


def card_amount(user_id: int, key: str) -> float:
    """Plan price with the user's kopeck tail: no two payers send the same sum."""
    base = subs.rub_price(key)
    return round(base + kopeck_tail(user_id) / 100, 2) if base else 0.0


def _headers() -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "Origin": "https://pay.cloudtips.ru",
        "Referer": f"https://pay.cloudtips.ru/p/{settings.cloudtips_layout}",
        "User-Agent": ("Mozilla/5.0 (Linux; Android 13; Pixel 7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/124.0.0.0 Mobile Safari/537.36"),
    }


def _load_pending() -> dict:
    try:
        data = json.loads(PENDING_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as exc:
        log.warning("ct_pending unreadable: %s", exc)
        return {}


def _save_pending(data: dict) -> None:
    tmp = PENDING_FILE.with_name(PENDING_FILE.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, PENDING_FILE)


async def _say(http: aiohttp.ClientSession, api, chat_id: int, text: str) -> None:
    try:
        await api.call(http, "sendMessage", chat_id=chat_id, text=text,
                       parse_mode="HTML", disable_web_page_preview=True)
    except Exception as exc:
        log.warning("payment notice to %s failed: %s", chat_id, exc)


# --------------------------------------------------------------------------
# Telegram Stars
# --------------------------------------------------------------------------

async def pre_checkout(api, http: aiohttp.ClientSession, query: dict) -> None:
    """Approve within Telegram's ten-second window; the amount is fixed already."""
    try:
        await api.call(http, "answerPreCheckoutQuery",
                       pre_checkout_query_id=query["id"], ok=True)
    except Exception as exc:
        log.warning("pre_checkout answer failed: %s", exc)


async def stars_link(api, http: aiohttp.ClientSession, user_id: int,
                     key: str) -> str:
    """Invoice link issued by the shop bot itself.

    Invoices for stars are created by the bot whose balance should receive
    them, and the payload carries the buyer: the settlement path is the same
    successful_payment this bot already parses.
    """
    pl = subs.plan(key)
    if pl is None:
        return ""
    try:
        result = await api.call(
            http, "createInvoiceLink",
            title=f"ARCH V3 — {pl['label']}"[:32],
            description=f"Доступ к ARCH V3: {pl['label']}.",
            payload=f"sub:{key}:{user_id}",
            provider_token="",
            currency="XTR",
            prices=[{"label": pl["label"][:32], "amount": subs.stars_price(key)}],
        )
    except Exception as exc:
        log.error("stars link failed for %s/%s: %s", user_id, key, exc)
        return ""
    url = result if isinstance(result, str) else ""
    if url:
        log.info("stars link: uid=%s plan=%s price=%s", user_id, key,
                 subs.stars_price(key))
    return url


async def stars_paid(api, http: aiohttp.ClientSession, msg: dict,
                     payment: dict) -> None:
    chat_id = (msg.get("chat") or {}).get("id")
    payload = payment.get("invoice_payload") or ""
    parts = payload.split(":")
    uid, key = 0, ""
    if len(parts) >= 3 and parts[0] == "sub":
        key = parts[1]
        try:
            uid = int(parts[2])
        except ValueError:
            uid = 0
    pl = subs.plan(key) if key else None
    amount = float(payment.get("total_amount") or 0)
    if pl is None or not uid:
        log.warning("stars payload broken: %r", payload)
        await _say(http, api, chat_id, ui.sub_paid_broken())
        return
    subs.activate(uid, key, "stars", amount, "XTR")
    log.info("stars paid: uid=%s plan=%s amount=%s charge=%s", uid, key, amount,
             payment.get("telegram_payment_charge_id"))
    _, label = subs.status(uid)
    await _say(http, api, chat_id, ui.sub_paid_caption(pl["label"], label))


# --------------------------------------------------------------------------
# RU cards / SBP via Cloudtips
# --------------------------------------------------------------------------

async def _card_create(amount: float):
    """Server-side SBP invoice -> (transaction id, identifier, link)."""
    body = {
        "amount": round(amount, 2),
        "cardholderName": "string",
        "currency": "RUB",
        "feeFromPayer": False,
        "layoutId": settings.cloudtips_layout,
        "saveCard": False,
        "device": {"type": "MobileWeb", "webview": False,
                   "os": "Android", "browser": "Chrome"},
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{CT_API}/payment/sbp", json=body,
                headers={**_headers(), "X-Request-ID": str(uuid.uuid4())},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as response:
                payload = await response.json(content_type=None)
                data = (payload or {}).get("data") or {}
                if (response.status == 200 and payload.get("succeed")
                        and data.get("transactionId") and data.get("universalLinkUrl")):
                    return (int(data["transactionId"]),
                            str(data.get("identifier") or ""),
                            data["universalLinkUrl"])
                log.error("ct create %s: %s", response.status, str(payload)[:200])
    except Exception as exc:
        log.error("ct create failed: %s", exc)
    return None, None, None


async def _card_status(sid: str) -> str:
    """'success' | 'dead' | 'wait' — a hung check just means wait."""
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"{CT_API}/payment/sbp/status", params={"id": str(sid)},
                headers={**_headers(), "X-Request-ID": str(uuid.uuid4())},
                timeout=aiohttp.ClientTimeout(total=8),
            ) as response:
                payload = await response.json(content_type=None)
                if response.status != 200 or not (payload or {}).get("succeed"):
                    return "wait"
                state = str(((payload or {}).get("data") or {}).get("status", "")).lower()
                if state in CT_DEAD:
                    return "dead"
                if state in ("success", "paid", "completed", "done"):
                    return "success"
                return "wait"
    except Exception as exc:
        log.debug("ct status: %s", exc)
    return "wait"


async def card_invoice(user_id: int, key: str) -> dict | None:
    pl = subs.plan(key)
    if pl is None:
        return None
    amount = card_amount(user_id, key)
    if not amount:
        return None
    now = time.time()
    pending = _load_pending()
    # a live invoice for the same user and plan is handed back as-is: minting a
    # second one with the same kopeck tail would make the sum ambiguous
    for rec in pending.values():
        if (int(rec.get("uid") or 0) == user_id and rec.get("plan") == key
                and rec.get("url") and now - float(rec.get("ts") or 0) < CT_TTL
                and abs(float(rec.get("amount") or 0) - amount) < 0.005):
            return {"url": rec["url"], "amount": amount, "label": pl["label"]}
    txn, sid, url = await _card_create(amount)
    if not url:
        return None
    # keyed by invoice, not by user: an old link stays payable, and its
    # payment must still be found instead of overwritten by a newer one
    ref = sid or f"txn{txn}"
    for old in [k for k, rec in pending.items()
                if now - float(rec.get("ts") or 0) > CT_TTL]:
        pending.pop(old, None)
    pending[ref] = {"uid": user_id, "plan": key, "amount": amount,
                    "txn": txn, "sid": sid, "url": url, "ts": now}
    _save_pending(pending)
    log.info("card invoice: uid=%s plan=%s amount=%s ref=%s", user_id, key, amount, ref)
    return {"url": url, "amount": amount, "label": pl["label"]}


def waiting(api_ts: float | None = None) -> list[dict]:
    """Unpaid card invoices, newest first — for the operator's /paid screen."""
    now = api_ts or time.time()
    rows = []
    for rec in _load_pending().values():
        age = now - float(rec.get("ts") or 0)
        if age > CT_TTL:
            continue
        rows.append({"uid": int(rec.get("uid") or 0),
                     "plan": str(rec.get("plan") or ""),
                     "amount": float(rec.get("amount") or 0),
                     "age": int(age)})
    return sorted(rows, key=lambda row: row["age"])


def find_by_amount(amount: float) -> tuple[str, dict] | None:
    """Resolve a payment by its exact sum: the kopeck tail names the payer.

    Only a live, unique match counts — an expired invoice or two open records
    with the same kopecks mean the sum says nothing, and guessing would grant
    the subscription to the wrong person.
    """
    if not amount:
        return None
    now = time.time()
    hits = [(ref, rec) for ref, rec in _load_pending().items()
            if now - float(rec.get("ts") or 0) <= CT_TTL
            and abs(float(rec.get("amount") or 0) - float(amount)) < 0.005]
    if len(hits) > 1:
        log.warning("card amount %s matches %s open invoices — settle by id",
                    amount, len(hits))
        return None
    return hits[0] if hits else None


async def settle_amount(api, http: aiohttp.ClientSession,
                        amount: float) -> int | None:
    """Activate the user whose kopeck tail matches the money that arrived."""
    async with _lock:
        found = find_by_amount(amount)
        if found is None:
            return None
        ref, rec = found
        pending = _load_pending()
        pending.pop(ref, None)
        _save_pending(pending)
    uid = int(rec.get("uid") or 0)
    if not uid:
        return None
    log.info("card payment matched by sum %s: uid=%s plan=%s", amount, uid,
             rec.get("plan"))
    await _paid(api, http, uid, rec)
    return uid


def _settle(uid: int, rec: dict) -> None:
    key = str(rec.get("plan") or "")
    if subs.plan(key):
        subs.activate(uid, key, "cloudtips", float(rec.get("amount") or 0), "RUB")


async def _paid(api, http: aiohttp.ClientSession, uid: int, rec: dict) -> None:
    _settle(uid, rec)
    _, label = subs.status(uid)
    pl = subs.plan(str(rec.get("plan") or ""))
    if pl:
        await _say(http, api, uid, ui.sub_paid_caption(pl["label"], label))


async def card_check(api, http: aiohttp.ClientSession, user_id: int) -> bool:
    """Immediate status check behind the 'I paid' button."""
    async with _lock:
        pending = _load_pending()
        changed = False
        paid = False
        for ref, rec in list(pending.items()):
            if int(rec.get("uid") or 0) != user_id:
                continue
            sid = str(rec.get("sid") or rec.get("txn") or "")
            state = await _card_status(sid) if sid else "wait"
            if state == "success":
                pending.pop(ref, None)
                changed = True
                if not paid:
                    await _paid(api, http, user_id, rec)
                    paid = True
            elif state == "dead" or time.time() - float(rec.get("ts") or 0) > CT_TTL:
                pending.pop(ref, None)
                changed = True
        if changed:
            _save_pending(pending)
        return paid


async def _poll_once(api, http: aiohttp.ClientSession) -> None:
    async with _lock:
        pending = _load_pending()
        if not pending:
            return
        changed = False
        for ref, rec in list(pending.items()):
            sid = str(rec.get("sid") or rec.get("txn") or "")
            age = time.time() - float(rec.get("ts") or 0)
            if not sid or age > CT_TTL:
                pending.pop(ref, None)
                changed = True
                continue
            state = await _card_status(sid)
            if state == "success":
                pending.pop(ref, None)
                changed = True
                uid = int(rec.get("uid") or 0)
                if uid:
                    await _paid(api, http, uid, rec)
            elif state == "dead":
                pending.pop(ref, None)
                changed = True
                uid = int(rec.get("uid") or 0)
                if uid:
                    await _say(http, api, uid, ui.card_closed())
        if changed:
            _save_pending(pending)


async def cloudtips_loop(api, http: aiohttp.ClientSession) -> None:
    log.info("card poller: start, interval %ss", CT_POLL)
    while True:
        try:
            await _poll_once(api, http)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("card poll failed")
        await asyncio.sleep(CT_POLL)
