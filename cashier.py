"""Telegram Stars till on a second bot.

Stars land on the balance of the bot that issued the invoice, and the Bot API
has no payee field. The way around it is an invoice link: createInvoiceLink on
the till token returns a URL owned by the till, and the shop posts that URL as a
button in its own chat. The buyer taps it, Telegram opens the payment sheet in
place, and the stars go to the till's balance - no second chat, no /start, no
deep link.

The till itself stays mute. Its only job is answering pre_checkout_query (an
unanswered query makes Telegram decline the charge) and consuming updates. The
shop bot settles: it reads getStarTransactions on the till token and grants the
plan for every fresh invoice_payment, deduplicated by transaction id.
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from aiohttp import ClientSession

import subs
import ui
import state_store
from botapi import BotAPI
from config import settings

log = logging.getLogger("cashier")

PENDING_FILE = settings.root / "stars_pending.json"   # legacy deep-link tokens
USED_FILE = settings.root / "stars_used.json"         # granted transaction ids
LINK_TTL = 300          # Telegram keeps the link longer; the cache is only ours
GRANT_POLL = 20
POLL_TIMEOUT = 25


def _read(path: Path) -> dict:
    return state_store.read_json(path)


def _write(path: Path, data: dict) -> None:
    state_store.write_json(path, data)


def _seen() -> set[str]:
    raw = _read(USED_FILE).get("ids") or []
    return {str(item) for item in raw if str(item)}


def _save_seen(ids: set[str]) -> None:
    _write(USED_FILE, {"ids": sorted(ids)})


class Till:
    """Second bot: invoice links out, transactions in, nothing said."""

    def __init__(self, token: str, shop_api: BotAPI) -> None:
        self.api = BotAPI(token) if token else None
        self.shop = shop_api
        self.username = ""
        self.http: ClientSession | None = None
        self._links: dict[tuple[int, str], tuple[str, float]] = {}

    async def start(self, http: ClientSession) -> bool:
        self.http = http
        if self.api is None:
            log.info("stars till: disabled, CASHIER_TOKEN is empty")
            return False
        try:
            me = await self.api.call(http, "getMe")
        except Exception as exc:
            log.error("stars till: getMe failed: %s", exc)
            self.api = None
            return False
        self.username = me["username"]
        log.info("stars till: @%s (id %s)", self.username, me["id"])
        return True

    async def invoice_url(self, user_id: int, key: str) -> str:
        """Payment link owned by the till, safe to show in the shop's chat."""
        pl = subs.plan(key)
        if self.api is None or pl is None:
            return ""
        hit = self._links.get((user_id, key))
        if hit and time.time() - hit[1] < LINK_TTL:
            return hit[0]
        price = subs.stars_price(key)
        try:
            result = await self.api.call(
                self.http, "createInvoiceLink",
                title=f"ARCH V3 — {pl['label']}"[:32],
                description=f"Доступ к ARCH V3: {pl['label']}.",
                payload=f"star:{key}:{user_id}",
                provider_token="",
                currency="XTR",
                prices=[{"label": pl["label"][:32], "amount": price}],
            )
        except Exception as exc:
            log.error("till link failed for %s/%s: %s", user_id, key, exc)
            return ""
        url = result if isinstance(result, str) else ""
        if url:
            self._links[(user_id, key)] = (url, time.time())
            log.info("till link: uid=%s plan=%s price=%s", user_id, key, price)
        return url

    async def poller(self) -> None:
        """Answer pre_checkout_query; swallow everything else without a word."""
        if self.api is None:
            return
        offset: int | None = None
        while True:
            try:
                params: dict = {"timeout": POLL_TIMEOUT,
                                "allowed_updates": ["message", "pre_checkout_query"]}
                if offset is not None:
                    params["offset"] = offset
                updates = await self.api.call(self.http, "getUpdates", **params)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("till poll failed: %s", exc)
                await asyncio.sleep(3)
                continue

            for update in updates:
                offset = update["update_id"] + 1
                query = update.get("pre_checkout_query")
                if not query:
                    continue
                try:
                    payload = str(query.get("invoice_payload") or "")
                    parts = payload.split(":")
                    key = parts[1] if len(parts) == 3 and parts[0] == "star" else ""
                    valid = (subs.plan(key) is not None
                             and parts[2].isdigit() and int(parts[2]) > 0
                             and query.get("currency") == "XTR"
                             and float(query.get("total_amount") or 0) >= subs.stars_price(key))
                    if not valid and payload.startswith("sub:"):
                        legacy = _read(PENDING_FILE).get(payload[4:]) or {}
                        key = str(legacy.get("plan") or "")
                        valid = (subs.plan(key) is not None and int(legacy.get("uid") or 0) > 0
                                 and query.get("currency") == "XTR"
                                 and float(query.get("total_amount") or 0) >= subs.stars_price(key))
                    answer = {"pre_checkout_query_id": query["id"], "ok": valid}
                    if not valid:
                        answer["error_message"] = "Счёт не прошёл проверку. Создайте новый счёт в магазине."
                    await self.api.call(self.http, "answerPreCheckoutQuery",
                                        **answer)
                except Exception as exc:
                    log.warning("till pre_checkout failed: %s", exc)

    async def grant_loop(self) -> None:
        if self.api is None:
            return
        await asyncio.sleep(5)
        while True:
            try:
                await self._grant_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("stars grant failed")
            await asyncio.sleep(GRANT_POLL)

    async def _grant_once(self) -> None:
        txs = []
        offset = 0
        pages = set()
        while True:
            data = await self.api.call(self.http, "getStarTransactions", limit=100, offset=offset)
            page = (data or {}).get("transactions") or []
            signature = tuple(str(tx.get("id") or "") for tx in page)
            if page and signature in pages:
                raise RuntimeError("Stars transaction pagination did not advance")
            pages.add(signature)
            txs.extend(page)
            if len(page) < 100:
                break
            offset += len(page)
        seen = _seen()
        for tx in txs:
            tid = str(tx.get("id") or "")
            src = tx.get("source") or {}
            if (not tid or tid in seen
                    or src.get("type") != "user"
                    or src.get("transaction_type") != "invoice_payment"):
                continue
            payload = str(src.get("invoice_payload") or "")
            uid = int((src.get("user") or {}).get("id") or 0)
            key = ""
            legacy_ref = ""
            if payload.startswith("star:"):
                parts = payload.split(":")
                if len(parts) != 3:
                    continue
                key = parts[1]
                try:
                    uid = int(parts[2])
                except ValueError:
                    continue
            elif payload.startswith("sub:"):
                # invoices issued before the link switch kept the old payload
                pending = _read(PENDING_FILE)
                legacy_ref = payload[4:]
                rec = pending.get(legacy_ref)
                if rec is None:
                    continue
                key = str(rec.get("plan") or "")
                uid = int(rec.get("uid") or 0)
            else:
                continue

            pl = subs.plan(key)
            if pl is None or uid <= 0:
                continue
            amount = float(tx.get("amount") or 0)
            if amount < subs.stars_price(key):
                log.error("stars transaction has insufficient amount; retained for review")
                continue
            subs.activate(uid, key, "stars", amount, "XTR", payment_id=tid)
            seen.add(tid)
            _save_seen(seen)
            if legacy_ref:
                pending = _read(PENDING_FILE)
                pending.pop(legacy_ref, None)
                _write(PENDING_FILE, pending)
            log.info("stars paid: uid=%s plan=%s amount=%s tx=%s",
                     uid, key, amount, tid)

            _, label = subs.status(uid)
            try:
                await self.shop.call(self.http, "sendMessage", chat_id=uid,
                                     text=ui.sub_paid_caption(pl["label"], label),
                                     parse_mode="HTML")
            except Exception as exc:
                log.warning("paid notice to %s failed: %s", uid, exc)
