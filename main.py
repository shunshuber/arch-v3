"""ARCH V3 — bot entry point.

Ingress and egress are Bot API: long polling for updates, HTTPS for messages
(carries InlineKeyboardButton.style, and the MTProto update loop on this token
never surfaces updates). Pyrogram is used for what it is good at here — the
session pool that performs reports through the internal API.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import re
import signal
import socket
import tarfile
import tempfile
import time
from datetime import datetime
from html import escape
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout

import billing
import complaint
import backups
import binding
import captcha
import cashier
import gate as gating
import cooldowns
import events
import grants
import guard
import history
import target_analysis
import xrocket
import metrics
import monitor as monitoring
import notes
import promos
import proxies
import referrals
import report
import subs
import ui
import moderation
import users
import au_report
import web_report
from botapi import BotAPI
from config import settings
from lexicon import sanitize, scan

log = logging.getLogger("arch")

api = BotAPI(settings.bot_token)
till: cashier.Till | None = None
http: ClientSession | None = None
_lock: socket.socket | None = None

pool = report.SessionPool(settings.sessions_dir, settings.api_id, settings.api_hash)

PERMANENT_SESSION_ERRORS = {
    "AuthKeyDuplicated",
    "AuthKeyUnregistered",
    "SessionRevoked",
    "UserDeactivated",
    "UserDeactivatedBan",
}


def permanently_invalid_session(exc: BaseException) -> bool:
    """Only classify explicit Telegram auth/deactivation failures as dead.

    Timeouts, proxy failures and generic RPC errors are transient and must
    never destroy a usable session file.
    """
    names = {cls.__name__ for cls in type(exc).__mro__}
    if names & PERMANENT_SESSION_ERRORS:
        return True
    text = str(exc).upper()
    return any(marker in text for marker in (
        "AUTH_KEY_UNREGISTERED", "AUTH_KEY_DUPLICATED",
        "SESSION_REVOKED", "USER_DEACTIVATED", "USER_DEACTIVATED_BAN",
    ))


async def prune_invalid_sessions() -> list[str]:
    """Remove only sessions Telegram explicitly says are unusable.

    The marker prevents the Actions seed archive from restoring a deliberately
    pruned pool on the next disposable runner.
    """
    settings.sessions_dir.mkdir(parents=True, exist_ok=True)
    names = pool.names()
    removed: list[str] = []
    for name in names:
        client = pool.client(name)
        try:
            async with client:
                me = await client.get_me()
                if me is None:
                    log.warning("session %s returned no account; keeping it", name)
        except Exception as exc:
            if not permanently_invalid_session(exc):
                log.warning("session %s probe failed; keeping it: %s", name, exc)
                continue
            path = settings.sessions_dir / f"{name}.session"
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            removed.append(name)
            log.error("removed permanently invalid session %s: %s", name, exc)
    (settings.sessions_dir / ".seeded").touch(exist_ok=True)
    return removed

# one session file must never be opened by the report engine and the monitor
# at the same time — SQLite inside the .session does not like two writers
session_lock = asyncio.Lock()

# membership gate for the community channel
access = gating.Gate(api, settings.admins)
log_access = gating.Gate(api, settings.admins, settings.log_channel_id)

# chat_id -> target kind, set when a target button is pressed
WAITING: dict[int, str] = {}
# chat_id -> (kind, target), set when a link arrives and a reason is picked
QUEUED: dict[int, tuple[str, str]] = {}
# chat_id -> (kind, target, reason) waiting for the appeal text
READY: dict[int, tuple[str, str, str]] = {}
# chats that are currently expected to send that text
AWAIT_NOTE: set[int] = set()
# generated complaint text waiting for confirmation
GENERATED: dict[int, str] = {}
GENERATED_VARIANTS: dict[int, list[str]] = {}
GENERATED_LANGUAGE: dict[int, str] = {}
# chat_id -> payment method, set when the user is typing a custom term
AWAIT_DAYS: dict[int, str] = {}
# chats waiting for a promo code or a new template text
AWAIT_PROMO: set[int] = set()
AWAIT_TEMPLATE: set[int] = set()
# admin chat -> "days" | "discount" while the promo form is open
AWAIT_PROMO_NEW: dict[int, str] = {}
# chat_id -> admin action awaiting an id or a broadcast text
AWAIT_ADMIN: dict[int, tuple[int, str]] = {}

CASE_TAG_RE = re.compile(r"^ARCH-[0-9A-F]{8}$", re.IGNORECASE)
MAX_LOG_SCAN = 200
MAX_LOG_BYTES = 256 * 1024
# new_user_id -> referrer_id from /start payload
PENDING_REF: dict[int, int] = {}
# user_id -> task watching a freshly issued invite
GATE_TASKS: dict[int, asyncio.Task] = {}
# the second, mandatory channel has its own invites and watchers
GATE2_TASKS: dict[int, asyncio.Task] = {}
# Long report jobs must not run inside the getUpdates dispatcher.  One active
# job per user also closes the gap before the persistent cooldown is stamped.
ACTIVE_JOBS: dict[int, asyncio.Task] = {}

INSTANCE_PORT = 50613
POLL_TIMEOUT = 30
GATE_POLL = 3
GATE_WINDOW = 120


def notice_link(entry: dict) -> str:
    """Stored link first; older entries still have the target to derive it from."""
    return entry.get("link") or monitoring.message_link(str(entry.get("target") or ""))


async def notify_gone(entry: dict) -> None:
    """Deliver availability notices to each intended recipient."""
    if http is None:
        raise RuntimeError("Bot API is unavailable")
    owner = entry.get("chat_id")
    subscribers = list(entry.get("subscribers") or ([owner] if owner else []))
    # one log-channel notice, one operator notice, one per subscriber — a set
    # keeps an admin who also requested the watch from getting a duplicate
    targets = ({settings.monitor_log_channel_id} | set(settings.admins)
               | set(subscribers)) - {0, None}
    title = monitoring.gone_title(entry)
    delivered = set(entry.get("notified_ids") or [])
    for target in targets:
        if target in delivered:
            continue
        initiator = None if target in subscribers else (owner or None)
        try:
            await api.call(http, "sendMessage", chat_id=target,
                           text=ui.monitor_gone(entry["label"], initiator,
                                                notice_link(entry), title),
                           parse_mode="HTML")
            delivered.add(target)
            entry["notified_ids"] = sorted(delivered)
        except Exception:
            log.exception("deletion notice failed for %s", entry["label"])
    if targets - delivered:
        raise RuntimeError(f"deletion notice remains pending for {entry['label']}")
    events.watch_gone(entry["label"], notice_link(entry), title)


watcher = monitoring.TargetMonitor(
    pool,
    settings.root / "monitors.json",
    notify_gone,
    session_lock,
    settings.monitor_canary,
)


def acquire_instance_lock() -> None:
    """A second copy would fight the first for getUpdates and win nothing."""
    global _lock
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", INSTANCE_PORT))
    except OSError:
        raise SystemExit("another ARCH V3 instance is already polling this token")
    _lock = sock


async def permitted(user_id: int, *, refresh: bool = False) -> bool:
    if http is None:
        return True
    return await access.allowed(http, user_id, refresh=refresh)


async def member_of_log_channel(user_id: int, *, refresh: bool = False) -> bool:
    if not settings.log_channel_id:
        return True
    if http is None:
        return True
    return await log_access.allowed(http, user_id, refresh=refresh)


async def channels_allowed(user_id: int, *, refresh: bool = False) -> bool:
    """Both mandatory channels must be joined before the bot opens."""
    if not await permitted(user_id, refresh=refresh):
        return False
    return await member_of_log_channel(user_id, refresh=refresh)


async def paint(chat_id: int, message_id: int | None, caption: str, buttons) -> None:
    if http is None:
        return
    if message_id:
        try:
            await api.edit_menu(http, chat_id, message_id, settings.banner,
                                caption, buttons)
            return
        except Exception:
            log.info("screen edit failed for chat %s", chat_id)
    try:
        await api.send_menu(http, chat_id, settings.banner, caption, buttons)
    except Exception:
        log.exception("screen delivery failed for chat %s", chat_id)
        try:
            await api.call(http, "sendMessage", chat_id=chat_id,
                           text=caption, parse_mode="HTML")
        except Exception:
            pass


async def show_menu(chat_id: int, message_id: int | None = None) -> None:
    await paint(chat_id, message_id, ui.menu_caption(), ui.BUTTONS)


def paid_users() -> int:
    """Live subscription records — the paid audience, not everyone who wrote."""
    now = time.time()
    return sum(1 for rec in subs.load().values()
               if rec.get("forever") or float(rec.get("until") or 0) > now)


def admin_stats() -> dict:
    channels = (
        ("✅" if binding.channel_id() else "❌") + " / " +
        ("✅" if log_access.enabled() else "❌")
    )
    return {
        "users": users.count(),
        "granted": paid_users(),
        "watches": len(watcher.items),
        "sessions": pool.count(),
        "channels": channels,
    }


METHOD_LABELS: dict[str, str] = {
    "cloudtips": "Карта / СБП",
    "stars": "Звёзды",
    "crypto": "Крипта",
    "promo": "Промокод",
    "referral": "Рефералка",
    "grant": "Выдача",
    "migrate": "Перенос",
}


BADGE = "@archv3here"


def has_badge(user: dict) -> bool:
    """The mention lives in the profile name: usernames cannot carry '@'."""
    for field in ("first_name", "last_name", "username"):
        value = str(user.get(field) or "").lower().replace(" ", "")
        if BADGE in value or BADGE.lstrip("@") in value:
            return True
    return False


def badge_ok(user_id: int, user: dict) -> bool:
    return user_id in settings.admins or has_badge(user)


def promo_discount(user_id: int) -> str:
    percent, until = promos.discount_for(user_id)
    if percent <= 0:
        return ""
    return f"−{percent}% до {promos.fmt_until(until)}"


def admin_dashboard() -> dict:
    stats = metrics.summary(7)
    money_lines: list[str] = []
    for method, bucket in sorted(stats["money"].items(),
                                 key=lambda item: item[1]["rub"] + item[1]["stars"],
                                 reverse=True):
        parts = []
        if bucket["rub"]:
            parts.append(f"{bucket['rub']:.0f} ₽")
        if bucket["stars"]:
            parts.append(f"{bucket['stars']:g} ⭐")
        if not parts:
            continue
        money_lines.append(
            f"{escape(METHOD_LABELS.get(method, method))}: "
            f"{' + '.join(parts)} ({bucket['count']})")
    reason_lines = [
        f"{escape(report.REASON_LABELS.get(key, key))} — {count}"
        for key, count in stats["reasons"]
    ]
    return {
        "users": users.count(),
        "granted": paid_users(),
        "dau": stats["dau"],
        "active": stats["active"],
        "payers": stats["payers"],
        "conversion": stats["conversion"],
        "runs": stats["reports"]["runs"],
        "ok": stats["reports"]["ok"],
        "total": stats["reports"]["total"],
        "rate": stats["reports"]["rate"],
        "days": stats["days"],
        "money_lines": money_lines,
        "reason_lines": reason_lines,
    }


def promo_rows() -> list[dict]:
    rows = promos.list_codes()
    for row in rows:
        row["until_date"] = promos.fmt_until(row["until"]) if row["until"] else ""
    return rows


def normalize_case_tag(value: str) -> str | None:
    """Return a canonical case tag, rejecting anything that is not an id."""
    candidate = (value or "").strip().upper()
    return candidate if CASE_TAG_RE.fullmatch(candidate) else None


def search_case_log(case_tag: str) -> tuple[Path, str] | None:
    """Find one report log by its exact public case tag.

    The admin search only scans report files in the configured log directory;
    user input is never treated as a path or a regular expression.
    """
    tag = normalize_case_tag(case_tag)
    if not tag:
        return None
    try:
        candidates = sorted(
            (path for path in settings.logs_dir.glob("report_*.txt")
             if path.is_file()),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )[:MAX_LOG_SCAN]
    except (OSError, ValueError):
        log.exception("case log scan failed")
        return None

    marker = re.compile(rf"(?im)^Case ID:\s*{re.escape(tag)}\s*$")
    for path in candidates:
        try:
            if path.stat().st_size > MAX_LOG_BYTES:
                continue
            content = path.read_text(encoding="utf-8", errors="replace")
        except (OSError, UnicodeError):
            continue
        if marker.search(content):
            return path, content
    return None


async def show_admin(chat_id: int, message_id: int | None = None) -> None:
    await paint(chat_id, message_id, ui.admin_caption(admin_stats()),
                ui.ADMIN_BUTTONS)


async def show_admin_monitors(chat_id: int, message_id: int | None = None) -> None:
    entries = [
        (index, str(item.get("label") or item.get("target") or index))
        for index, item in enumerate(watcher.items[:30])
    ]
    await paint(chat_id, message_id,
                ui.admin_monitor_caption(len(watcher.items), len(entries)),
                ui.admin_monitor_buttons(entries))


async def show_gate(chat_id: int, message_id: int | None = None) -> None:
    if not access.enabled():
        await paint(chat_id, message_id, ui.maintenance_caption(), ())
        return
    if http is None:
        return
    main_link = await access.issue(http, chat_id)
    if not main_link:
        await paint(chat_id, message_id, ui.gate_unavailable(), ())
        return
    if not log_access.enabled():
        await access.revoke_later(http, main_link, gating.INVITE_TTL)
        await paint(chat_id, message_id, ui.gate_single_caption(),
                    ui.gate_single_buttons(main_link))
        return

    logs_link = await log_access.issue(http, chat_id)
    if not logs_link:
        if main_link:
            await access.revoke(http, main_link)
        await paint(chat_id, message_id, ui.gate_unavailable(), ())
        return
    await access.revoke_later(http, main_link, gating.INVITE_TTL)
    await log_access.revoke_later(http, logs_link, gating.INVITE_TTL)
    await paint(chat_id, message_id, ui.gate_caption(),
                ui.gate_buttons(main_link, logs_link))


async def show_gate2(chat_id: int, message_id: int | None = None) -> None:
    await paint(chat_id, message_id, ui.gate2_caption(), ui.GATE2_BUTTONS)


async def show_paywall(chat_id: int, user_id: int,
                       message_id: int | None = None) -> None:
    _, label = subs.status(user_id)
    await paint(chat_id, message_id,
                ui.sub_caption(label, paywall=True, discount=promo_discount(user_id)),
                ui.sub_method_buttons(billing.card_enabled(), xrocket.enabled(), paywall=True))


async def show_subscription(chat_id: int, user_id: int,
                            message_id: int | None = None) -> None:
    _, label = subs.status(user_id)
    await paint(chat_id, message_id,
                ui.sub_caption(label, discount=promo_discount(user_id)),
                ui.sub_method_buttons(billing.card_enabled(), xrocket.enabled()))


async def show_premium(chat_id: int, user_id: int,
                       message_id: int | None = None) -> None:
    """Three states: no base term, base without premium, premium live."""
    if not subs.active(user_id):
        await paint(chat_id, message_id, ui.premium_locked_caption(),
                    ui.PREMIUM_LOCKED_BUTTONS)
        return
    _, base_label = subs.status(user_id)
    _, premium_label = subs.premium_status(user_id)
    if subs.premium_active(user_id):
        await paint(chat_id, message_id, ui.premium_methods_caption(),
                    ui.PREMIUM_BUTTONS)
        return
    price = price_for("ct" if billing.card_enabled() else "crypto",
                      subs.PREMIUM_KEY, user_id)
    await paint(chat_id, message_id,
                ui.premium_offer_caption(base_label, premium_label, price),
                ui.PREMIUM_LOCKED_BUTTONS)


async def show_captcha(chat_id: int, user_id: int, message_id: int | None = None,
                       wrong: bool = False) -> None:
    a, b, options = captcha.issue(user_id)
    await paint(chat_id, message_id, ui.captcha_caption(a, b, wrong),
                ui.captcha_buttons(options))


# --------------------------------------------------------------------------
# payments
# --------------------------------------------------------------------------

def price_for(method: str, key: str, user_id: int) -> str:
    """Price string for one tariff in the unit the method bills in."""
    percent, _ = promos.discount_for(user_id)
    rub = promos.apply(percent, subs.rub_price(key))
    if method == "xtr":
        return f"{subs.stars_price(key)} ⭐"
    if method == "ct":
        # the card sum carries the user's kopecks, show it exactly
        return f"{billing.card_amount(user_id, key, rub):.2f} ₽"
    return f"{rub} ₽"


def plan_buttons(method: str, user_id: int):
    items = []
    for key in subs.ORDER:
        if key == subs.PREMIUM_KEY:
            # premium is a second term with its own screen; putting it into the
            # base plan list would sell it to users without a base subscription
            continue
        pl = subs.plan(key)
        items.append((key, pl["label"], price_for(method, key, user_id)))
    return ui.sub_plan_buttons(method, tuple(items))


async def start_payment(chat_id: int, user_id: int, method: str, key: str) -> str:
    """Put an invoice in front of the user; the answer key goes to the tap."""
    if http is None:
        return "sending_failed"
    pl = subs.plan(key)
    if pl is None:
        return "no_plan"
    if key == subs.PREMIUM_KEY and not subs.active(user_id):
        # premium on top of nothing unlocks nothing: sell the base term first
        return "need_base"
    log.info("payment: uid=%s method=%s plan=%s", user_id, method, key)
    percent, _ = promos.discount_for(user_id)
    if method == "xtr":
        if till is None:
            return "stars_down"
        url = await till.invoice_url(user_id, key)
        if not url:
            return "stars_down"
        await api.send_prompt(http, chat_id,
                              ui.stars_pay_caption(pl["label"],
                                                   subs.stars_price(key)),
                              ui.stars_pay_buttons(url, subs.stars_price(key)))
        return "stars_link"
    if method == "ct":
        if not billing.card_enabled():
            return "card_down"
        invoice = await billing.card_invoice(user_id, key,
                                             promos.apply(percent, subs.rub_price(key)))
        if not invoice:
            return "card_down"
        await api.send_prompt(http, chat_id,
                              ui.card_pay_caption(pl["label"], invoice["amount"]),
                              ui.card_pay_buttons(invoice["url"]))
        return "card_sent"
    if method == "crypto":
        if not xrocket.enabled():
            return "crypto_down"
        invoice = await xrocket.create_invoice(
            user_id, key, http, rub=promos.apply(percent, subs.rub_price(key)))
        if not invoice:
            return "crypto_down"
        await api.send_prompt(http, chat_id,
                              ui.crypto_pay_caption(pl["label"], invoice["amount"], invoice["rub"]),
                              ui.crypto_pay_buttons(invoice["url"]))
        return "crypto_sent"
    return "no_plan"


async def billing_callback(cb: dict, data: str, chat_id: int, user_id: int,
                           message_id: int | None, edit) -> None:
    if http is None:
        return

    if data == "sub:shop":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await show_subscription(chat_id, user_id, message_id)
        return

    if data == "sub:check":
        try:
            paid = await billing.card_check(api, http, user_id)
        except Exception:
            log.exception("payment check failed")
            paid = False
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                       text=ui.pay_answer("paid" if paid else "not_found"),
                       show_alert=not paid)
        if paid:
            await show_menu(chat_id, message_id)
        return

    if data == "sub:check_crypto":
        try:
            paid = await xrocket.check_user(api, http, user_id)
        except Exception:
            log.exception("crypto payment check failed")
            paid = False
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                       text=ui.pay_answer("paid" if paid else "not_found"),
                       show_alert=not paid)
        if paid:
            await show_menu(chat_id, message_id)
        return

    if data == "prem:shop":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        if not subs.active(user_id):
            await api.call(http, "sendMessage", chat_id=chat_id,
                           text=ui.pay_answer("need_base"), parse_mode="HTML")
            await show_premium(chat_id, user_id, message_id)
            return
        _, base_label = subs.status(user_id)
        _, premium_label = subs.premium_status(user_id)
        method = "ct" if billing.card_enabled() else ("crypto" if xrocket.enabled() else "xtr")
        await edit(
            ui.premium_offer_caption(base_label, premium_label,
                                     price_for(method, subs.PREMIUM_KEY, user_id)),
            ui.premium_method_buttons(billing.card_enabled(), xrocket.enabled()))
        return

    if data.startswith("prem:pm:"):
        method = data.rsplit(":", 1)[1]
        if method not in ui.SUB_METHOD_LABELS:
            return
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        if method == "nft":
            await edit(ui.nft_caption(), ui.nft_pay_buttons())
            return
        await edit(ui.premium_plan_caption(),
                   ui.premium_plan_buttons(
                       method, price_for(method, subs.PREMIUM_KEY, user_id)))
        return

    if data.startswith("prem:buy:"):
        method = data.rsplit(":", 1)[1]
        try:
            answer = await start_payment(chat_id, user_id, method, subs.PREMIUM_KEY)
        except Exception:
            log.exception("premium invoice failed: %s", method)
            answer = "sending_failed"
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                       text=ui.pay_answer(answer),
                       show_alert=answer not in ("invoice_sent", "card_sent",
                                                 "stars_link", "crypto_sent",
                                                 "nft_sent"))
        return

    if data.startswith("sub:pm:"):
        method = data.rsplit(":", 1)[1]
        if method not in ui.SUB_METHOD_LABELS:
            return
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        if method == "nft":
            # NFT has no fixed term: the contact settles it directly
            await edit(ui.nft_caption(), ui.nft_pay_buttons())
            return
        await edit(ui.sub_method_caption(method), plan_buttons(method, user_id))
        return

    if data.startswith("sub:buy:"):
        parts = data.split(":")
        if len(parts) != 4:
            return
        method, key = parts[2], parts[3]
        try:
            answer = await start_payment(chat_id, user_id, method, key)
        except Exception:
            log.exception("invoice failed: %s %s", method, key)
            answer = "sending_failed"
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                       text=ui.pay_answer(answer),
                       show_alert=answer not in ("invoice_sent", "card_sent",
                                                 "stars_link", "crypto_sent",
                                                  "nft_sent"))
        return

    if data.startswith("sub:days:"):
        method = data.rsplit(":", 1)[1]
        if method not in ui.SUB_METHOD_LABELS:
            return
        AWAIT_DAYS[chat_id] = method
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await edit(ui.sub_custom_caption(method),
                   ((("← Назад", f"sub:pm:{method}", None),),))
        return


async def days_received(chat_id: int, user_id: int, text: str) -> None:
    if http is None:
        return
    method = AWAIT_DAYS.get(chat_id, "xtr")
    count = text.strip()
    if not count.isdigit() or not 1 <= int(count) <= 90:
        await api.send_prompt(http, chat_id, ui.sub_custom_caption(method),
                              ((("← Назад", f"sub:pm:{method}", None),),))
        return
    AWAIT_DAYS.pop(chat_id, None)
    try:
        answer = await start_payment(chat_id, user_id, method, f"x{int(count)}")
    except Exception:
        log.exception("custom invoice failed")
        answer = "sending_failed"
    if answer not in ("invoice_sent", "card_sent", "stars_link", "crypto_sent"):
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.pay_answer(answer), parse_mode="HTML")


async def grant_command(chat_id: int, text: str) -> None:
    if http is None:
        return
    parts = text.split()
    if len(parts) != 3:
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.grant_usage(), parse_mode="HTML")
        return
    try:
        target = int(parts[1])
    except ValueError:
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.grant_usage(), parse_mode="HTML")
        return
    arg = parts[2].lower()
    if arg in ("forever", "навсегда", "бессрочно"):
        days = 0
    elif arg.isdigit() and int(arg) <= 3650:
        days = int(arg)
    else:
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.grant_usage(), parse_mode="HTML")
        return
    until = subs.extend(target, days)
    _, label = subs.status(target)
    log.info("grant: uid=%s days=%s until=%s", target, days, until)
    events.granted(chat_id, target, days, label)
    await api.call(http, "sendMessage", chat_id=chat_id,
                   text=ui.grant_caption(target, label), parse_mode="HTML")
    try:
        await api.call(http, "sendMessage", chat_id=target,
                       text=ui.sub_paid_caption(
                           "бессрочно" if days == 0 else f"{days} дн.", label),
                       parse_mode="HTML")
    except Exception as exc:
        log.info("grant notice to %s skipped: %s", target, exc)


async def revoke_command(chat_id: int, text: str) -> None:
    if http is None:
        return
    parts = text.split()
    if len(parts) != 2:
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.grant_usage(), parse_mode="HTML")
        return
    try:
        target = int(parts[1])
    except ValueError:
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.grant_usage(), parse_mode="HTML")
        return
    subs.revoke(target)
    events.revoked(chat_id, target)
    await api.call(http, "sendMessage", chat_id=chat_id,
                   text=ui.revoke_caption(target), parse_mode="HTML")


async def paid_command(chat_id: int, text: str) -> None:
    """Operator settles a card payment by its exact sum.

    The kopeck tail in the invoice amount belongs to one user id, so a payment
    that the status endpoint never confirmed can still be traced back and
    granted by hand: /paid 500.47.
    """
    if http is None:
        return
    parts = text.split()
    if len(parts) == 1:
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.paid_waiting(billing.waiting()), parse_mode="HTML")
        return
    raw = parts[1].replace(",", ".").replace("₽", "").strip()
    try:
        amount = round(float(raw), 2)
    except ValueError:
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.paid_usage(), parse_mode="HTML")
        return
    uid = await billing.settle_amount(api, http, amount)
    if uid:
        _, label = subs.status(uid)
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.paid_found(amount, uid, label), parse_mode="HTML")
    else:
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.paid_missing(amount), parse_mode="HTML")


# --------------------------------------------------------------------------
# session pool seeding: GitHub Actions runners are disposable, so the archive
# of *.session files arrives through the bot and leaves in the state cache
# --------------------------------------------------------------------------

def unpack_sessions(blob: bytes) -> int:
    settings.sessions_dir.mkdir(exist_ok=True)
    count = 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            name = Path(member.name).name
            if not name.endswith(".session"):
                continue
            source = tar.extractfile(member)
            if source is None:
                continue
            (settings.sessions_dir / name).write_bytes(source.read())
            count += 1
    return count


def pack_sessions() -> Path:
    settings.sessions_dir.mkdir(exist_ok=True)
    path = settings.root / "sessions_export.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        for file in sorted(settings.sessions_dir.glob("*.session")):
            tar.add(file, arcname=file.name)
    return path


async def accept_archive(chat_id: int, document: dict) -> None:
    if http is None:
        return
    try:
        blob = await api.download(http, document["file_id"])
        count = unpack_sessions(blob)
    except Exception as exc:
        log.exception("archive rejected")
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=f"⚠️ Архив не принят: {escape(str(exc))}",
                       parse_mode="HTML")
        return
    log.info("sessions loaded: %s, pool now %s", count, pool.count())
    await api.call(http, "sendMessage", chat_id=chat_id,
                   text=ui.sessions_loaded(count, pool.count()), parse_mode="HTML")


async def dump_sessions(chat_id: int) -> None:
    if http is None:
        return
    # a session archive never leaves the operator's own dialog
    if chat_id not in settings.admins:
        log.warning("session dump blocked for chat %s", chat_id)
        return
    try:
        path = pack_sessions()
        await api.send_document(http, chat_id, path, caption="📄 <b>Сессии</b>")
    except Exception:
        log.exception("session dump failed")


def pack_state() -> Path:
    """Export whitelisted runtime state; sessions have a separate /dump command."""
    return backups.pack_state(settings.root)


async def backup_state(chat_id: int) -> None:
    if http is None:
        return
    if chat_id not in settings.admins:
        log.warning("state backup blocked for chat %s", chat_id)
        return
    try:
        path = pack_state()
        try:
            await api.send_document(
                http, chat_id, path,
                caption="🗄 <b>Состояние</b> — распаковать в /data на томе")
        finally:
            path.unlink(missing_ok=True)
    except Exception:
        log.exception("state backup failed")


# --------------------------------------------------------------------------
# gate
# --------------------------------------------------------------------------

async def issue_invite(chat_id: int, user_id: int) -> None:
    if http is None:
        return
    link = await access.issue(http, user_id)
    if not link:
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.gate_unavailable(), parse_mode="HTML")
        return
    try:
        sent = await api.send_invite(http, chat_id, ui.gate_link(link), link)
    except Exception:
        log.exception("invite delivery failed for %s", user_id)
        await access.revoke(http, link)
        return
    await access.revoke_later(http, link, gating.INVITE_TTL)
    previous = GATE_TASKS.pop(user_id, None)
    if previous:
        previous.cancel()
    GATE_TASKS[user_id] = asyncio.create_task(
        watch_join(chat_id, user_id, sent["message_id"], link)
    )


async def watch_join(chat_id: int, user_id: int, message_id: int, link: str) -> None:
    """Poll membership while the link is alive; unlock the moment it lands."""
    try:
        for _ in range(GATE_WINDOW // GATE_POLL):
            await asyncio.sleep(GATE_POLL)
            if not await permitted(user_id, refresh=True):
                continue
            await access.revoke(http, link)
            try:
                await api.edit_text(http, chat_id, message_id, ui.gate_opened())
            except Exception:
                pass
            log.info("gate opened for %s", user_id)
            if not await member_of_log_channel(user_id, refresh=True):
                await show_gate2(chat_id)
                return
            if subs.active(user_id):
                await show_menu(chat_id)
            else:
                await show_paywall(chat_id, user_id)
            return
    except asyncio.CancelledError:
        raise
    finally:
        if GATE_TASKS.get(user_id) is asyncio.current_task():
            GATE_TASKS.pop(user_id, None)


async def issue_invite2(chat_id: int, user_id: int) -> None:
    """Same one-minute, single-use invite system, for the mandatory channel."""
    if http is None:
        return
    link = await log_access.issue(http, user_id)
    if not link:
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.gate_unavailable(), parse_mode="HTML")
        return
    try:
        sent = await api.send_invite(http, chat_id, ui.gate_link(link), link)
    except Exception:
        log.exception("second-channel invite delivery failed for %s", user_id)
        await log_access.revoke(http, link)
        return
    await log_access.revoke_later(http, link, gating.INVITE_TTL)
    previous = GATE2_TASKS.pop(user_id, None)
    if previous:
        previous.cancel()
    GATE2_TASKS[user_id] = asyncio.create_task(
        watch_join2(chat_id, user_id, sent["message_id"], link)
    )


async def watch_join2(chat_id: int, user_id: int, message_id: int, link: str) -> None:
    try:
        for _ in range(GATE_WINDOW // GATE_POLL):
            await asyncio.sleep(GATE_POLL)
            if not await member_of_log_channel(user_id, refresh=True):
                continue
            await log_access.revoke(http, link)
            try:
                await api.edit_text(http, chat_id, message_id, ui.gate_opened())
            except Exception:
                pass
            log.info("second channel joined by %s", user_id)
            if subs.active(user_id):
                await show_menu(chat_id)
            else:
                await show_paywall(chat_id, user_id)
            return
    except asyncio.CancelledError:
        raise
    finally:
        if GATE2_TASKS.get(user_id) is asyncio.current_task():
            GATE2_TASKS.pop(user_id, None)


async def issue_invites(chat_id: int, user_id: int) -> None:
    """Issue both mandatory channel links in one action."""
    if http is None:
        return
    if not log_access.enabled():
        await issue_invite(chat_id, user_id)
        return
    first = await access.issue(http, user_id)
    second = await log_access.issue(http, user_id)
    if not first or not second:
        if first:
            await access.revoke(http, first)
        if second:
            await log_access.revoke(http, second)
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.gate_unavailable(), parse_mode="HTML")
        return
    messages = []
    try:
        for link in (first, second):
            sent = await api.send_invite(http, chat_id, ui.gate_link(link), link)
            messages.append(sent["message_id"])
    except Exception:
        log.exception("mandatory invite delivery failed for %s", user_id)
        await access.revoke(http, first)
        await log_access.revoke(http, second)
        return
    await access.revoke_later(http, first, gating.INVITE_TTL)
    await log_access.revoke_later(http, second, gating.INVITE_TTL)
    previous = GATE_TASKS.pop(user_id, None)
    if previous:
        previous.cancel()
    previous = GATE2_TASKS.pop(user_id, None)
    if previous:
        previous.cancel()
    GATE_TASKS[user_id] = asyncio.create_task(
        watch_both_channels(chat_id, user_id, messages, first, second)
    )


async def watch_both_channels(
    chat_id: int, user_id: int, messages: list[int], first: str, second: str
) -> None:
    """Unlock only after both membership checks pass."""
    try:
        for _ in range(GATE_WINDOW // GATE_POLL):
            await asyncio.sleep(GATE_POLL)
            if not await channels_allowed(user_id, refresh=True):
                continue
            await access.revoke(http, first)
            await log_access.revoke(http, second)
            for message_id in messages:
                try:
                    await api.edit_text(http, chat_id, message_id, ui.gate_opened())
                except Exception:
                    pass
            if subs.active(user_id):
                await show_menu(chat_id)
            else:
                await show_paywall(chat_id, user_id)
            return
    except asyncio.CancelledError:
        raise
    finally:
        if GATE_TASKS.get(user_id) is asyncio.current_task():
            GATE_TASKS.pop(user_id, None)


# --------------------------------------------------------------------------
# admin console
# --------------------------------------------------------------------------

async def admin_log_search(chat_id: int, value: str) -> None:
    tag = normalize_case_tag(value)
    if not tag:
        caption = ui.admin_log_invalid_caption()
    else:
        match = search_case_log(tag)
        if match:
            path, content = match
            caption = ui.admin_log_found_caption(tag, path.name, content)
        else:
            caption = ui.admin_log_missing_caption(tag)
    await api.call(http, "sendMessage", chat_id=chat_id,
                   text=caption, parse_mode="HTML")


async def admin_input(chat_id: int, user_id: int, text: str) -> None:
    if http is None or user_id not in settings.admins or chat_id != user_id:
        return
    pending = AWAIT_ADMIN.get(chat_id)
    if not pending or pending[0] != user_id:
        return
    _, action = AWAIT_ADMIN.pop(chat_id)
    if action == "broadcast":
        message = sanitize(text, limit=3000)
        if not message:
            await api.call(http, "sendMessage", chat_id=chat_id,
                           text=ui.admin_done_caption("Текст пуст."),
                           parse_mode="HTML")
            return
        ids = users.all_ids()
        sent = failed = 0
        for uid in ids:
            try:
                await api.call(http, "sendMessage", chat_id=uid, text=message,
                               parse_mode="HTML")
                sent += 1
            except Exception:
                failed += 1
            await asyncio.sleep(0.05)
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.admin_done_caption(
                           f"Отправлено: {sent}. Не доставлено: {failed}."),
                       parse_mode="HTML")
        events.broadcast(chat_id, sent, failed)
        return

    if action == "log":
        await admin_log_search(chat_id, text)
        return

    value = (text or "").strip()
    uid = int(value) if value.lstrip("-").isdigit() else 0
    if not uid:
        AWAIT_ADMIN[chat_id] = (user_id, action)
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.admin_prompt_caption(action), parse_mode="HTML")
        return
    if action == "grant":
        subs.extend(uid, 0)
        _, label = subs.status(uid)
        events.granted(chat_id, uid, 0, label)
        notice, state = ui.sub_paid_caption("бессрочно", label), "Выдан доступ"
    else:
        subs.revoke(uid)
        events.revoked(chat_id, uid)
        notice, state = ui.access_revoked(), "Отозван доступ"
    try:
        await api.call(http, "sendMessage", chat_id=uid, text=notice,
                       parse_mode="HTML")
    except Exception:
        pass
    await api.call(http, "sendMessage", chat_id=chat_id,
                   text=ui.admin_done_caption(f"{state}: <code>{uid}</code>"),
                   parse_mode="HTML")


async def promo_received(chat_id: int, user_id: int, text: str,
                         user: dict | None = None) -> None:
    if http is None:
        return
    if not badge_ok(user_id, user or {}):
        # keep the capture: after fixing the name they can resend the code
        AWAIT_PROMO.add(chat_id)
        await api.send_prompt(http, chat_id, ui.promo_badge_caption(),
                              ui.PROMO_BADGE_BUTTONS)
        return
    AWAIT_PROMO.discard(chat_id)
    result = promos.activate(user_id, text)
    status = str(result.get("status") or "not_found")
    if status == "days":
        _, label = subs.status(user_id)
        events.promo(user_id, str(result.get("code") or ""), status,
                     int(result["days"]))
        await api.send_prompt(http, chat_id,
                              ui.promo_days_caption(int(result["days"]), label),
                              ui.PROMO_BUTTONS)
        return
    if status == "discount":
        percent, until = promos.discount_for(user_id)
        events.promo(user_id, str(result.get("code") or ""), status, percent)
        await api.send_prompt(
            http, chat_id,
            ui.promo_discount_caption(percent, promos.fmt_until(until)),
            ui.PROMO_BUTTONS)
        return
    await api.send_prompt(http, chat_id, ui.promo_error(status), ui.PROMO_BUTTONS)


async def promo_command(chat_id: int, text: str) -> None:
    if http is None:
        return
    AWAIT_PROMO_NEW.pop(chat_id, None)
    parts = text.split()
    action = parts[1].lower() if len(parts) > 1 else ""
    note = ""
    if action == "add" and len(parts) >= 4:
        spec = promos.parse_spec(parts[3])
        limit = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
        raw_until = parts[5] if len(parts) > 5 else ""
        until = promos.parse_until(raw_until)
        if raw_until not in ("", "-", "0") and not until:
            note = "Дата не распознана. Формат: 31.12.2026."
        elif spec and promos.create(parts[2], spec[0], spec[1], limit, until):
            note = f"Код {promos.normalize(parts[2])} создан."
        else:
            note = "Не получилось: код занят или параметры неверные."
    elif action == "del" and len(parts) == 3:
        note = "Код удалён." if promos.delete(parts[2]) else "Такого кода нет."
    elif action not in ("", "list") and len(parts) == 2:
        await promo_received(chat_id, chat_id, parts[1], {})
        return
    elif action not in ("", "list"):
        note = "Неизвестное действие."
    await api.send_prompt(http, chat_id,
                          ui.promos_admin_caption(promo_rows(), note),
                          ui.PROMO_ADMIN_BUTTONS)


async def promo_new_input(chat_id: int, text: str) -> None:
    if http is None:
        return
    kind = AWAIT_PROMO_NEW.get(chat_id) or ""
    if kind not in ("days", "discount"):
        return
    parts = text.split()
    note = ""
    if len(parts) < 2:
        note = "Нужно: КОД и значение."
    else:
        code, spec_raw = parts[0], parts[1]
        if kind == "discount" and spec_raw.isdigit():
            spec_raw += "%"
        spec = promos.parse_spec(spec_raw)
        limit = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        raw_until = parts[3] if len(parts) > 3 else ""
        until = promos.parse_until(raw_until)
        if spec is None:
            note = ("Нужны дни: 1–365." if kind == "days"
                    else "Нужен процент: 5–90.")
        elif spec[0] != kind:
            note = ("Это форма дней — нужен срок в днях." if kind == "days"
                    else "Это форма скидки — нужен процент.")
        elif raw_until not in ("", "-", "0") and not until:
            note = "Дата не распознана. Формат: 31.12.2026."
        elif promos.create(code, spec[0], spec[1], limit, until):
            AWAIT_PROMO_NEW.pop(chat_id, None)
            rows = promo_rows()
            row = next((item for item in rows
                        if item["code"] == promos.normalize(code)), None)
            if row:
                value = (f"−{row['percent']}%" if row["type"] == "discount"
                         else f"+{row['days']} дн.")
                total = row["limit"] or "∞"
                term = (f"до {row['until_date']}" if row["until_date"]
                        else "бессрочно")
                note = (f"Код {row['code']} создан: {value}, "
                        f"лимит {total}, {term}.")
            else:
                note = f"Код {promos.normalize(code)} создан."
            await api.send_prompt(http, chat_id,
                                  ui.promos_admin_caption(rows, note),
                                  ui.PROMO_ADMIN_BUTTONS)
            return
        else:
            note = "Код занят или параметры неверные."
    await api.send_prompt(http, chat_id, ui.promo_new_caption(kind, note),
                          ui.PROMO_NEW_BUTTONS)


async def template_received(chat_id: int, user_id: int, text: str) -> None:
    if http is None:
        return
    if text.startswith("/"):
        AWAIT_TEMPLATE.add(chat_id)
        await api.send_prompt(http, chat_id, ui.template_prompt(),
                              ((("← К шаблонам", "menu:notes", None),),))
        return
    AWAIT_TEMPLATE.discard(chat_id)
    ok, reason = notes.add(user_id, text)
    caption = (ui.template_saved(len(notes.items(user_id))) if ok
               else ui.template_error(reason))
    await api.send_prompt(http, chat_id, caption,
                          ((("📝 К шаблонам", "menu:notes", None),),))


# --------------------------------------------------------------------------
# updates
# --------------------------------------------------------------------------

async def handle_message(msg: dict) -> None:
    if http is None:
        return
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    author = msg.get("from") or {}
    user_id = author.get("id") or chat_id
    text = (msg.get("text") or msg.get("caption") or "").strip()
    if text.split(maxsplit=1)[:1] == ["/audit"]:
        if (chat.get("type") == "private" and chat_id == author.get("id")
                and user_id in settings.admins):
            await moderation.command(text, user_id, api, http, settings, pool, session_lock)
        return
    log.info("rx message %s in %s: %r", msg["message_id"], chat_id, text[:80])
    if chat_id != user_id:
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.private_only_caption(), parse_mode="HTML")
        return
    admin_commands = ("/admin", "/grant", "/revoke", "/paid", "/promo",
                      "/allow", "/unallow", "/allowlist", "/dump", "/backup",
                      "/log", "/logsearch")
    if (user_id in settings.admins and chat_id != user_id
            and (msg.get("document") or text.startswith(admin_commands))):
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text="Административные операции доступны в личном диалоге с ботом.")
        return

    # an invoice paid inside the shop dialog still has to be settled here
    payment = msg.get("successful_payment")
    if payment:
        await billing.stars_paid(api, http, msg, payment)
        return

    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        if len(parts) == 2:
            ref = referrals.parse_ref(parts[1])
            if ref and ref != user_id:
                PENDING_REF[user_id] = ref

    if user_id not in settings.admins and not captcha.is_verified(user_id):
        await show_captcha(chat_id, user_id)
        return

    fresh = user_id not in users.all_ids()
    users.touch(user_id)
    metrics.touch(user_id)
    if fresh:
        await apply_referral(user_id)

    if not await channels_allowed(user_id):
        await show_gate(chat_id)
        return

    if user_id in settings.admins and msg.get("document"):
        if chat_id != user_id:
            return
        await accept_archive(chat_id, msg["document"])
        return

    if user_id in settings.admins and text.startswith("/dump"):
        if chat_id != user_id:
            return
        await dump_sessions(chat_id)
        return

    if user_id in settings.admins and text.startswith("/backup"):
        if chat_id != user_id:
            return
        await backup_state(chat_id)
        return

    if user_id in settings.admins:
        command, _, argument = text.partition(" ")
        if command.lower() in ("/log", "/logsearch"):
            if chat_id != user_id:
                return
            AWAIT_ADMIN.pop(chat_id, None)
            if argument.strip():
                await admin_log_search(chat_id, argument)
            else:
                AWAIT_ADMIN[chat_id] = (user_id, "log")
                await api.call(http, "sendMessage", chat_id=chat_id,
                               text=ui.admin_prompt_caption("log"),
                               parse_mode="HTML")
            return

    if user_id in settings.admins and text.startswith("/admin"):
        await show_admin(chat_id)
        return

    if user_id in settings.admins and text.startswith("/grant"):
        await grant_command(chat_id, text)
        return

    if user_id in settings.admins and text.startswith("/revoke"):
        await revoke_command(chat_id, text)
        return

    if user_id in settings.admins and text.startswith("/paid"):
        await paid_command(chat_id, text)
        return

    if user_id in settings.admins and text.startswith("/promo"):
        await promo_command(chat_id, text)
        return

    if user_id in settings.admins and text.startswith("/allowlist"):
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.allow_list(guard.load()), parse_mode="HTML")
        return

    if user_id in settings.admins and text.startswith("/allow"):
        parts = text.split(maxsplit=1)
        if len(parts) != 2:
            await api.call(http, "sendMessage", chat_id=chat_id,
                           text=ui.allow_usage(), parse_mode="HTML")
            return
        added = guard.add(parts[1])
        events.allow_changed(user_id, guard.normalize(parts[1]), added)
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.allow_added(guard.normalize(parts[1]), added),
                       parse_mode="HTML")
        return

    if user_id in settings.admins and text.startswith("/unallow"):
        parts = text.split(maxsplit=1)
        if len(parts) != 2:
            await api.call(http, "sendMessage", chat_id=chat_id,
                           text=ui.allow_usage(), parse_mode="HTML")
            return
        removed = guard.remove(parts[1])
        events.allow_changed(user_id, guard.normalize(parts[1]), not removed)
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.allow_removed(guard.normalize(parts[1]), removed),
                       parse_mode="HTML")
        return

    if chat_id in AWAIT_PROMO_NEW:
        if user_id in settings.admins:
            await promo_new_input(chat_id, text)
        else:
            AWAIT_PROMO_NEW.pop(chat_id, None)
        return

    if chat_id in AWAIT_ADMIN:
        await admin_input(chat_id, user_id, text)
        return

    if chat_id in AWAIT_DAYS:
        await days_received(chat_id, user_id, text)
        return

    if chat_id in AWAIT_PROMO:
        await promo_received(chat_id, user_id, text, author)
        return

    if text.startswith("/promo"):
        parts = text.split(maxsplit=1)
        if len(parts) == 2:
            await promo_received(chat_id, user_id, parts[1], author)
        elif not badge_ok(user_id, author):
            await api.send_prompt(http, chat_id, ui.promo_badge_caption(),
                                  ui.PROMO_BADGE_BUTTONS)
        else:
            AWAIT_PROMO.add(chat_id)
            await api.send_prompt(http, chat_id, ui.promo_caption(),
                                  ui.PROMO_BUTTONS)
        return

    if chat_id in AWAIT_TEMPLATE:
        await template_received(chat_id, user_id, text)
        return

    # a forwarded channel post carries the channel id — second way to bind
    origin = msg.get("forward_origin") or {}
    forward = msg.get("forward_from_chat") or (
        origin.get("chat") if origin.get("type") == "channel" else {}) or {}
    if (user_id in settings.admins and forward.get("type") == "channel"
            and chat_id == user_id
            and forward["id"] != settings.log_channel_id
            and binding.channel_id() is None
            and chat_id not in WAITING):
        await bind_channel(forward["id"], forward.get("title") or str(forward["id"]))
        return

    if text.startswith("/start"):
        WAITING.pop(chat_id, None)
        QUEUED.pop(chat_id, None)
        READY.pop(chat_id, None)
        AWAIT_NOTE.discard(chat_id)
        GENERATED.pop(chat_id, None)
        GENERATED_VARIANTS.pop(chat_id, None)
        GENERATED_LANGUAGE.pop(chat_id, None)
        GENERATED_VARIANTS.pop(chat_id, None)
        GENERATED_LANGUAGE.pop(chat_id, None)
        AWAIT_PROMO.discard(chat_id)
        AWAIT_TEMPLATE.discard(chat_id)
        AWAIT_PROMO_NEW.pop(chat_id, None)
        try:
            await api.send_menu(http, chat_id, settings.banner,
                                ui.menu_caption(), ui.BUTTONS)
        except Exception:
            log.exception("menu delivery failed for chat %s", chat_id)
            await api.call(http, "sendMessage",
                           chat_id=chat_id, text=ui.menu_caption(), parse_mode="HTML")
        return

    # report flow requires an active subscription; menu/profile/subscription stay open
    if not subs.active(user_id):
        if chat_id in AWAIT_DAYS:
            await days_received(chat_id, user_id, text)
            return
        WAITING.pop(chat_id, None)
        QUEUED.pop(chat_id, None)
        READY.pop(chat_id, None)
        AWAIT_NOTE.discard(chat_id)
        GENERATED.pop(chat_id, None)
        GENERATED_VARIANTS.pop(chat_id, None)
        GENERATED_LANGUAGE.pop(chat_id, None)
        GENERATED_VARIANTS.pop(chat_id, None)
        GENERATED_LANGUAGE.pop(chat_id, None)
        await show_paywall(chat_id, user_id)
        return

    if chat_id in AWAIT_NOTE:
        entry = READY.pop(chat_id, None)
        AWAIT_NOTE.discard(chat_id)
        if entry is None:
            return
        if not text or text.startswith("/"):
            READY[chat_id] = entry
            AWAIT_NOTE.add(chat_id)
            await api.send_prompt(http, chat_id, ui.note_prompt(),
                                  ui.note_buttons(notes.items(user_id)))
            return
        kind, target, reason = entry
        await start_job(chat_id, target, kind, reason,
                        sanitize(text, limit=4000))
        return

    kind = WAITING.pop(chat_id, None)
    if kind is None:
        return

    imported = forwarded_target(msg)
    if imported is not None:
        imported_kind, imported_target = imported
        await queue_target_preview(chat_id, user_id, imported_kind,
                                   imported_target)
        return

    if not text or text.startswith("/"):
        WAITING[chat_id] = kind
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.target_prompt(kind), parse_mode="HTML")
        return

    await queue_target_preview(chat_id, user_id, kind, text)


async def bind_channel(chat_id: int, title: str) -> None:
    """Bind once, retire the static link, tell the operator."""
    if http is None:
        return
    # Protect a freshly bound channel immediately, not only after the next
    # process restart when guard.seed() runs.
    guard.add(str(chat_id))
    binding.bind(chat_id, title)
    log.info("channel bound: %s (%s)", title, chat_id)
    events.channel_bound(chat_id, title)
    try:
        await access.retire_legacy(http)
    except Exception:
        log.exception("legacy invite cleanup failed")
    for admin in settings.admins:
        try:
            await api.call(http, "sendMessage", chat_id=admin,
                           text=ui.channel_bound(title, chat_id), parse_mode="HTML")
        except Exception:
            log.exception("binding notice failed for %s", admin)


async def apply_referral(new_user_id: int) -> None:
    ref = PENDING_REF.pop(new_user_id, None)
    if not ref:
        return
    if not referrals.bind(new_user_id, ref):
        return
    days = referrals.collect_rewards(
        ref,
        lambda uid, d, token, method="referral":
            subs.extend_once(uid, d, token, method=method),
    )
    if days:
        log.info("referral reward applied: ref=%s new=%s days=%s", ref, new_user_id, days)
        if http is not None:
            try:
                await api.call(http, "sendMessage", chat_id=ref,
                               text=ui.referral_reward_caption(days, referrals.stats(ref)["count"]),
                               parse_mode="HTML")
            except Exception:
                log.debug("referral reward notice failed for %s", ref)


async def handle_channel_post(post: dict) -> None:
    """Bots receive channel posts only from channels they administer, so the
    first one is proof of admin rights and carries the id the gate needs."""
    if http is None:
        return
    chat = post.get("chat") or {}
    chat_id = chat.get("id")
    if not chat_id or chat_id == settings.log_channel_id:
        return
    title = chat.get("title") or str(chat_id)
    # A channel post does not identify the configured owner. Only an owner
    # forwarding a channel post in a private dialog may create the binding.
    log.info("channel post in %s (%s); binding unchanged", title, chat_id)


async def start_monitor(chat_id: int, target: str, kind: str) -> None:
    if http is None:
        return
    # web reports are external form submissions, not Telegram objects to watch
    if kind == "web":
        return
    try:
        entry = await watcher.watch(chat_id, target, kind)
    except Exception:
        log.exception("monitor registration failed for %s", target)
        return
    if entry is None:
        return
    try:
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.monitor_started(entry["label"],
                                               notice_link(entry)),
                       parse_mode="HTML")
    except Exception:
        log.exception("monitor notice failed for chat %s", chat_id)
    events.watch_started(chat_id, entry["label"])


def _channel_target(chat: dict, message_id: object = None) -> str:
    username = str(chat.get("username") or "").strip().lstrip("@")
    try:
        msg_id = int(message_id)
    except (TypeError, ValueError):
        msg_id = 0
    if username:
        return f"https://t.me/{username}/{msg_id}" if msg_id else f"@{username}"
    try:
        chat_id = int(chat.get("id"))
    except (TypeError, ValueError):
        return ""
    if msg_id:
        internal = str(chat_id)[4:] if str(chat_id).startswith("-100") else str(abs(chat_id))
        return f"https://t.me/c/{internal}/{msg_id}"
    return str(chat_id)


def forwarded_target(msg: dict) -> tuple[str, str] | None:
    """Extract a reportable target from old and new Bot API forward fields."""
    origin = msg.get("forward_origin") or {}
    origin_type = origin.get("type")
    if origin_type == "channel" or msg.get("forward_from_chat"):
        chat = origin.get("chat") if origin_type == "channel" else msg.get("forward_from_chat")
        if isinstance(chat, dict):
            target = _channel_target(
                chat,
                origin.get("message_id") or msg.get("forward_from_message_id"),
            )
            if target:
                return ("message" if "/" in target else "channel", target)

    sender = None
    if origin_type == "user":
        sender = origin.get("sender_user")
    if not isinstance(sender, dict):
        sender = msg.get("forward_from")
    if isinstance(sender, dict):
        username = str(sender.get("username") or "").strip().lstrip("@")
        if username:
            target = f"@{username}"
        elif sender.get("id") is not None:
            target = str(sender["id"])
        else:
            target = ""
        if target:
            return ("bot" if sender.get("is_bot") else "user", target)
    return None


async def queue_target_preview(chat_id: int, user_id: int, kind: str,
                               target: str) -> None:
    target = (target or "").strip()
    if guard.protected(target):
        log.info("target blocked by allowlist: %s", target)
        await paint(chat_id, None, ui.protected_caption(), ui.TARGET_BUTTONS)
        return

    resolved_kind = report.kind_for_target(kind, target)
    probe = await api.call(http, "sendMessage", chat_id=chat_id,
                           text="Проверяю цель…", parse_mode="HTML")
    try:
        async with session_lock:
            preview = await asyncio.wait_for(
                report.preview_target(pool, resolved_kind, target), timeout=8.0,
            )
    except asyncio.TimeoutError:
        preview = {"target": target, "kind": resolved_kind,
                   "status": "unavailable", "title": "—", "owner": "—"}
    except Exception:
        log.exception("target preview failed for %s", target)
        preview = {"target": target, "kind": resolved_kind,
                   "status": "unavailable", "title": "—", "owner": "—"}
    if user_id in settings.admins:
        try:
            await api.call(http, "editMessageText", chat_id=chat_id,
                           message_id=probe["message_id"],
                           text="Проверка цели завершена. Анализирую метаданные…",
                           parse_mode="HTML")
            preview["ai"] = await asyncio.wait_for(
                target_analysis.analyze(preview), timeout=18.0,
            )
        except Exception:
            log.exception("admin target analysis failed for %s", target)
            preview["ai"] = None

    try:
        await api.call(http, "deleteMessage", chat_id=chat_id,
                       message_id=probe["message_id"])
    except Exception:
        pass

    preview["kind_label"] = ui.TARGET_LABELS.get(resolved_kind, resolved_kind)
    external = resolved_kind in ("web", "au")
    valid = bool(target) and (external or preview.get("status") == "ok")
    if valid:
        QUEUED[chat_id] = (resolved_kind, target)
        buttons = ui.PREVIEW_BUTTONS
    else:
        QUEUED.pop(chat_id, None)
        buttons = ui.PREVIEW_RETRY_BUTTONS
    await api.send_menu(http, chat_id, settings.banner,
                        ui.target_preview_caption(preview), buttons)


async def run_job(chat_id: int, target: str, kind: str, reason: str,
                  note: str = "") -> None:
    if http is None:
        return
    try:
        await _run_job(chat_id, target, kind, reason, note)
    except Exception:
        log.exception("job failed: chat=%s kind=%s target=%r", chat_id, kind, target)
        try:
            await api.call(http, "sendMessage", chat_id=chat_id,
                           text="⚠️ Ошибка при выполнении. Попробуйте позже.", parse_mode="HTML")
        except Exception:
            pass


async def start_job(chat_id: int, target: str, kind: str, reason: str,
                    note: str = "") -> bool:
    """Launch a report without blocking Bot API update dispatch."""
    current = ACTIVE_JOBS.get(chat_id)
    if current is not None and not current.done():
        if http is not None:
            await api.call(http, "sendMessage", chat_id=chat_id,
                           text="⏳ У вас уже выполняется операция.",
                           parse_mode="HTML")
        return False

    async def worker() -> None:
        try:
            await run_job(chat_id, target, kind, reason, note)
        finally:
            if ACTIVE_JOBS.get(chat_id) is asyncio.current_task():
                ACTIVE_JOBS.pop(chat_id, None)

    ACTIVE_JOBS[chat_id] = asyncio.create_task(
        worker(), name=f"report-{chat_id}"
    )
    return True


async def _run_job(chat_id: int, target: str, kind: str, reason: str,
                   note: str = "") -> None:
    if kind in ("web", "au"):
        await external_report_notice(chat_id, kind, reason)
        return
    if kind != "web":
        kind = report.kind_for_target(kind, target)

    # second check: a stored queue entry or a replayed callback cannot slip past
    if guard.protected(target):
        log.info("job blocked by allowlist: %s", target)
        await paint(chat_id, None, ui.protected_caption(), ui.TARGET_BUTTONS)
        return

    if kind in ui.PREMIUM_KINDS and not subs.premium_active(chat_id):
        log.info("job blocked by premium gate: %s", kind)
        await paint(chat_id, None, ui.premium_locked_caption(),
                    ui.PREMIUM_LOCKED_BUTTONS)
        return

    use_cooldown = chat_id not in settings.admins
    if use_cooldown:
        wait = cooldowns.left(chat_id, kind, target)
        if wait > 0:
            await api.call(http, "sendMessage", chat_id=chat_id,
                           text=ui.cooldown_caption(kind, wait),
                           parse_mode="HTML")
            return

    is_web = kind in ("web", "au")
    total = (au_report.DEFAULT_ATTEMPTS if kind == "au"
             else web_report.DEFAULT_ATTEMPTS if is_web else pool.count())
    if not is_web and total == 0:
        log.warning("report skipped for chat %s: empty session pool", chat_id)
        events.report_failed(chat_id, target, "no live sessions")
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text="\u26a0\ufe0f \u041e\u0431\u0440\u0430\u0431\u043e\u0442\u043a\u0430 \u0432\u0440\u0435\u043c\u0435\u043d\u043d\u043e \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430.", parse_mode="HTML")
        return

    reason_label = (ui.AU_LABELS.get(reason) if kind == "au"
                    else report.REASON_LABELS.get(reason, reason))
    events.report_started(chat_id, target, ui.TARGET_LABELS.get(kind, kind),
                          reason_label)
    case_id = history.new_case_id()

    # a fresh bot-owned message: editing the user's own message is not allowed
    status = await api.call(http, "sendMessage", chat_id=chat_id,
                            text=ui.sending_caption(0, 0, total), parse_mode="HTML")
    status_id = status["message_id"]

    async def edit(caption: str) -> None:
        try:
            await api.call(http, "editMessageText", chat_id=chat_id,
                           message_id=status_id, text=caption, parse_mode="HTML")
        except Exception:
            pass

    state = {
        "done": 0,
        "total": total,
        "ok": 0,
        "failed": 0,
        "started": time.monotonic(),
    }
    cooldown_started = False

    async def animate() -> None:
        frame = 0
        while not state.get("finished"):
            await edit(ui.sending_caption(
                frame, state["done"], state["total"], state["ok"],
                state["failed"], time.monotonic() - state["started"],
            ))
            frame += 1
            await asyncio.sleep(1.0)

    async def on_step(done: int, count: int, step_result: dict) -> None:
        nonlocal cooldown_started
        if use_cooldown and not cooldown_started:
            cooldowns.hit(chat_id, kind, target)
            cooldown_started = True
        state["done"] = done
        if count:
            state["total"] = count
        if "failed" in step_result or "total" in step_result:
            # report.run reports cumulative counters; web/AU report one attempt
            state["ok"] = max(0, int(step_result.get("ok") or 0))
            state["failed"] = max(0, int(step_result.get("failed") or 0))
        elif step_result.get("ok"):
            state["ok"] += 1
        else:
            state["failed"] += 1

    anim = asyncio.create_task(animate())
    try:
        if kind == "au":
            result = await au_report.run(target, reason, note,
                                         attempts=total, on_step=on_step)
        elif is_web:
            result = await web_report.run(target, reason, note, attempts=total, on_step=on_step)
        else:
            async with session_lock:
                result = await report.run(pool, target, kind, reason, note, on_step)
            await start_monitor(chat_id, target, kind)
    finally:
        state["finished"] = True
        anim.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await anim

    label = (ui.AU_LABELS.get(reason) if kind == "au"
             else report.REASON_LABELS.get(reason, "\u0414\u0440\u0443\u0433\u043e\u0435"))
    await edit(ui.summary_text(result, label, case_id))

    try:
        path = write_log(target, kind, reason, result,
                         detailed=chat_id in settings.admins,
                         case_id=case_id)
        await api.send_document(http, chat_id, path,
                                caption=f"\U0001f4cb <b>Отчёт {case_id}</b>")
    except Exception:
        log.exception("log delivery failed for chat %s", chat_id)

    try:
        history.add(chat_id, target, kind, reason, note, result, case_id)
    except Exception:
        log.exception("history write failed for chat %s", chat_id)

    metrics.report(reason, result["ok"], result["failed"], result["total"])
    events.report_done(chat_id, target, result["ok"], result["failed"],
                       result["total"])


async def external_report_notice(chat_id: int, kind: str, reason: str = "") -> None:
    """Direct external complaints to the official form without submitting data."""
    url = (au_report.STREAMS.get(reason, au_report.BASE)
           if kind == "au" else web_report.SUPPORT_URL)
    if http is not None:
        await api.call(
            http, "sendMessage", chat_id=chat_id, parse_mode="HTML",
            text=f'Откройте <a href="{escape(url, quote=True)}">официальную форму</a> '
                 "и укажите достоверные данные. Автоматическая отправка отключена.",
        )


def write_log(target: str, kind: str, reason: str, result: dict,
              detailed: bool = False, case_id: str = "") -> Path:
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    lines = [
        "ARCH V3 — отчёт об обработке",
        f"Case ID: {case_id}" if case_id else "",
        f"Время: {datetime.now():%d.%m.%Y %H:%M:%S}",
        f"Объект: {ui.TARGET_LABELS.get(kind, kind)}",
        f"Цель: {target}",
        f"Причина: {report.REASON_LABELS.get(reason, ui.AU_LABELS.get(reason, reason))}",
        "",
        f"Сессий: {result['total']}",
        f"Успешно: {result['ok']}",
        f"Без результата: {result['failed']}",
        "",
        "Детали:",
    ]
    for index, entry in enumerate(result.get("entries", []), 1):
        # account ids stay with the operator; a client sees only a slot number
        name = entry["name"] if detailed else f"Сессия {index}"
        mark = "ok" if entry["ok"] else f"ошибка: {entry['error']}"
        lines.append(f"{name}  {mark}")

    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=settings.logs_dir,
        prefix=f"report_{stamp}_", suffix=".txt", delete=False,
    ) as stream:
        path = Path(stream.name)
        stream.write("\n".join(line for line in lines if line) + "\n")
    return path


async def captcha_callback(cb: dict, chat_id: int, user_id: int,
                           message_id: int | None, data: str) -> None:
    if http is None:
        return
    if captcha.blocked(user_id):
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                       text="Слишком много попыток. Подождите минуту.",
                       show_alert=True)
        return
    if not captcha.verify(user_id, data[4:]):
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                       text="Неверно.")
        await show_captcha(chat_id, user_id, message_id, wrong=True)
        return
    captcha.mark(user_id)
    await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                   text="Готово.")
    if await channels_allowed(user_id):
        fresh = user_id not in users.all_ids()
        users.touch(user_id)
        metrics.touch(user_id)
        if fresh:
            events.new_user(user_id,
                            str((cb.get("from") or {}).get("username") or ""))
            await apply_referral(user_id)
        if subs.active(user_id):
            await show_menu(chat_id, message_id)
        else:
            await show_paywall(chat_id, user_id, message_id)
    else:
        await show_gate(chat_id, message_id)


async def handle_callback(cb: dict) -> None:
    if http is None:
        return
    data = cb.get("data") or ""
    user_id = cb["from"]["id"]
    log.info("rx callback %r from %s", data, user_id)
    if scan(data):
        log.warning("flagged callback data from %s", user_id)

    message = cb.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    message_id = message.get("message_id")

    if chat_id is not None and chat_id != user_id:
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                       text="Откройте личный диалог с ботом.", show_alert=True)
        return

    async def edit(caption: str, buttons) -> None:
        if not chat_id:
            return
        try:
            await api.edit_menu(http, chat_id, message_id, settings.banner, caption, buttons)
        except Exception:
            log.exception("screen edit failed for chat %s", chat_id)
            await api.send_menu(http, chat_id, settings.banner, caption, buttons)

    if data.startswith("cpt:"):
        await captcha_callback(cb, chat_id, user_id, message_id, data)
        return

    if user_id not in settings.admins and not captcha.is_verified(user_id):
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await show_captcha(chat_id, user_id, message_id)
        return
    metrics.touch(user_id)

    if user_id in settings.admins and data.startswith(
            ("admin:", "adm:", "promo:new:")):
        if chat_id != user_id:
            await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                           text="Откройте личный диалог с ботом.", show_alert=True)
            return
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        if data in ("admin:menu", "admin:stats"):
            AWAIT_PROMO_NEW.pop(chat_id, None)
            await edit(ui.admin_caption(admin_stats()), ui.ADMIN_BUTTONS)
        elif data == "admin:audit":
            await edit(moderation.HELP, ((("← В панель", "admin:menu", None),),))
        elif data == "admin:dash":
            await edit(ui.admin_dash_caption(admin_dashboard()), ui.DASH_BUTTONS)
        elif data == "admin:proxies":
            await edit(ui.admin_proxies_caption(proxies.status()), ui.PROXY_BUTTONS)
        elif data == "adm:refresh":
            await api.call(http, "sendMessage", chat_id=chat_id,
                           text="⏳ Обновляю пул прокси…", parse_mode="HTML")

            async def refresh_pool() -> None:
                try:
                    await proxies.refresh()
                    await edit(ui.admin_proxies_caption(proxies.status()),
                               ui.PROXY_BUTTONS)
                except Exception:
                    log.exception("proxy refresh failed")

            # scraping and probing can take a minute: updates must keep flowing
            asyncio.create_task(refresh_pool())
        elif data == "admin:promos":
            AWAIT_PROMO_NEW.pop(chat_id, None)
            await edit(ui.promos_admin_caption(promo_rows()),
                       ui.PROMO_ADMIN_BUTTONS)
        elif data.startswith("promo:new:"):
            kind = data.rsplit(":", 1)[1]
            if kind not in ("days", "discount"):
                kind = "days"
            AWAIT_PROMO_NEW[chat_id] = kind
            await edit(ui.promo_new_caption(kind), ui.PROMO_NEW_BUTTONS)
        elif data == "admin:monitors":
            await show_admin_monitors(chat_id, message_id)
        elif data in ("admin:grant", "admin:revoke", "admin:broadcast", "admin:log"):
            action = data.split(":", 1)[1]
            AWAIT_ADMIN[chat_id] = (user_id, action)
            await api.call(http, "sendMessage", chat_id=chat_id,
                           text=ui.admin_prompt_caption(action), parse_mode="HTML")
        elif data.startswith("adm:del:"):
            try:
                index = int(data.rsplit(":", 1)[1])
            except ValueError:
                index = -1
            if 0 <= index < len(watcher.items):
                watcher.items.pop(index)
                watcher._save()
            await show_admin_monitors(chat_id, message_id)
        elif data == "adm:delall":
            watcher.items.clear()
            watcher._save()
            await edit(ui.admin_caption(admin_stats()), ui.ADMIN_BUTTONS)
        return

    # the gate's own buttons must work before membership is confirmed
    if data in ("gate:join", "logate:join", "gates:join"):
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await issue_invites(chat_id, user_id)
        return

    if data in ("gate:check", "logate:check", "gates:check"):
        ok = await channels_allowed(user_id, refresh=True)
        await api.call(
            http, "answerCallbackQuery", callback_query_id=cb["id"],
            text="Оба канала подтверждены." if ok else "Нужна подписка на оба канала.",
        )
        if ok:
            if subs.active(user_id):
                await show_menu(chat_id, message_id)
            else:
                await show_paywall(chat_id, user_id, message_id)
        else:
            await show_gate(chat_id, message_id)
        return

    if not await channels_allowed(user_id):
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await show_gate(chat_id, message_id)
        return

    # payment screens stay reachable until the subscription is live
    if data.startswith(("sub:", "prem:")):
        await billing_callback(cb, data, chat_id, user_id, message_id, edit)
        return

    if data == "menu:home":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        AWAIT_PROMO.discard(chat_id)
        AWAIT_TEMPLATE.discard(chat_id)
        AWAIT_PROMO_NEW.pop(chat_id, None)
        await edit(ui.menu_caption(), ui.BUTTONS)
        return

    if data == "menu:profile":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        AWAIT_PROMO.discard(chat_id)
        AWAIT_TEMPLATE.discard(chat_id)
        channels = (
            ("✅" if await permitted(user_id) else "❌") + " / " +
            ("✅" if await member_of_log_channel(user_id) else "❌")
        )
        _, label = subs.status(user_id)
        history_stats = history.stats(user_id)
        await edit(ui.profile_caption(user_id, label, channels,
                                      promo_discount(user_id),
                                      history_stats["count"],
                                      history_stats["rate"]),
                   ui.PROFILE_BUTTONS)
        return

    if data == "menu:promo":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        AWAIT_TEMPLATE.discard(chat_id)
        if not badge_ok(user_id, cb.get("from") or {}):
            await edit(ui.promo_badge_caption(), ui.PROMO_BADGE_BUTTONS)
            return
        AWAIT_PROMO.add(chat_id)
        await edit(ui.promo_caption(), ui.PROMO_BUTTONS)
        return

    if data == "promo:recheck":
        try:
            profile = await api.call(http, "getChat", chat_id=user_id)
        except Exception:
            profile = {}
        if badge_ok(user_id, profile if isinstance(profile, dict) else {}):
            await api.call(http, "answerCallbackQuery",
                           callback_query_id=cb["id"])
            AWAIT_PROMO.add(chat_id)
            await edit(ui.promo_caption(), ui.PROMO_BUTTONS)
        else:
            await api.call(http, "answerCallbackQuery",
                           callback_query_id=cb["id"],
                           text="В имени профиля пока нет @ArchV3Here",
                           show_alert=True)
        return

    if data == "menu:notes":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        AWAIT_PROMO.discard(chat_id)
        AWAIT_TEMPLATE.discard(chat_id)
        items = notes.items(user_id)
        await edit(ui.notes_caption(items), ui.notes_buttons(items))
        return

    if data == "note:add":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        AWAIT_TEMPLATE.add(chat_id)
        await edit(ui.template_prompt(),
                   ((("← К шаблонам", "menu:notes", None),),))
        return

    if data.startswith("note:del:"):
        try:
            index = int(data.rsplit(":", 1)[1])
        except ValueError:
            index = -1
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        notes.remove(user_id, index)
        items = notes.items(user_id)
        await edit(ui.notes_caption(items), ui.notes_buttons(items))
        return

    if data == "menu:ref":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        try:
            days = referrals.collect_rewards(
                user_id,
                lambda uid, d, token, method="referral":
                    subs.extend_once(uid, d, token, method=method),
            )
            if days and http is not None:
                try:
                    await api.call(http, "sendMessage", chat_id=user_id,
                                   text=ui.referral_reward_caption(days, referrals.stats(user_id)["count"]),
                                   parse_mode="HTML")
                except Exception:
                    pass
            st = referrals.stats(user_id)
            link = referrals.link(BOT_USERNAME or "bot", user_id)
            await edit(ui.referral_caption(link, st["count"], st["left_to_next"]), ui.REF_BUTTONS)
        except Exception:
            log.exception("ref handler failed for %s", user_id)
            try:
                await api.call(http, "sendMessage", chat_id=chat_id,
                               text="Не удалось открыть рефералку. Попробуйте ещё раз.")
            except Exception:
                pass
        return

    if data == "menu:subscription":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await show_subscription(chat_id, user_id, message_id)
        return

    # history is available from the profile even before a subscription exists
    if data == "menu:history":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        entries = history.items(user_id)
        await edit(ui.history_caption(entries), ui.history_buttons(entries))
        return

    if data == "hist:clear":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        history.clear(user_id)
        await edit(ui.history_caption([]), ui.history_buttons([]))
        return

    # report actions require an active subscription
    if not subs.active(user_id):
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await show_paywall(chat_id, user_id, message_id)
        return

    if data.startswith("hist:repeat:"):
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        entry = history.get(user_id, data.rsplit(":", 1)[-1])
        if entry is None:
            entries = history.items(user_id)
            await edit(ui.history_caption(entries), ui.history_buttons(entries))
            return
        await start_job(chat_id, entry["target"], entry["kind"],
                        entry.get("reason", ""), entry.get("note", ""))
        return

    if data == "preview:confirm":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        entry = QUEUED.get(chat_id)
        if entry is None:
            await edit(ui.target_caption(), ui.TARGET_BUTTONS)
            return
        kind, _target = entry
        if kind in ("web", "au"):
            QUEUED.pop(chat_id, None)
            await external_report_notice(chat_id, kind)
        else:
            await edit(ui.reason_caption(), ui.REASON_BUTTONS)
        return

    if data == "preview:change":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        entry = QUEUED.pop(chat_id, None)
        if entry is None:
            await edit(ui.target_caption(), ui.TARGET_BUTTONS)
            return
        WAITING[chat_id] = entry[0]
        await edit(ui.target_prompt(entry[0]),
                   ((("← Назад", "menu:targets", None),),))
        return

    if data == "menu:start":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await edit(ui.categories_caption(), ui.CATEGORY_BUTTONS)
        return

    if data == "menu:home":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await edit(ui.menu_caption(), ui.BUTTONS)
        return

    if data == "cat:basic":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await edit(ui.target_caption(), ui.TARGET_BUTTONS)
        return

    if data == "cat:premium":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await show_premium(chat_id, user_id, message_id)
        return

    if data == "menu:targets":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        QUEUED.pop(chat_id, None)
        READY.pop(chat_id, None)
        AWAIT_NOTE.discard(chat_id)
        GENERATED.pop(chat_id, None)
        await edit(ui.target_caption(), ui.TARGET_BUTTONS)
        return

    if data.startswith("note:t:"):
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        try:
            index = int(data.rsplit(":", 1)[1])
        except ValueError:
            index = -1
        items = notes.items(user_id)
        entry = READY.pop(chat_id, None)
        AWAIT_NOTE.discard(chat_id)
        GENERATED.pop(chat_id, None)
        if entry is None or not 0 <= index < len(items):
            await edit(ui.target_caption(), ui.TARGET_BUTTONS)
            return
        kind, target, reason = entry
        await start_job(chat_id, target, kind, reason,
                        sanitize(notes.render(items[index]["text"], target),
                                 limit=4000))
        return

    if data == "note:gen":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        if READY.get(chat_id) is None:
            await edit(ui.target_caption(), ui.TARGET_BUTTONS)
            return
        await edit(ui.language_caption(), ui.LANGUAGE_BUTTONS)
        return

    if data.startswith("note:lang:"):
        language = data.rsplit(":", 1)[-1]
        if language not in ("ru", "en"):
            language = "en"
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                       text="Генерирую три варианта...")
        entry = READY.get(chat_id)
        if entry is None:
            await edit(ui.target_caption(), ui.TARGET_BUTTONS)
            return
        kind, target, reason = entry
        wait_msg = await api.call(http, "sendMessage", chat_id=chat_id,
                                  text="⏳ Генерирую текст жалобы...", parse_mode="HTML")
        GENERATED.pop(chat_id, None)
        error = "Не удалось получить текст сообщения."
        generated: list[str] = []
        try:
            async with session_lock:
                generated = await report.generate_note(
                    pool, target, kind, reason, language=language, variants=3
                )
        except complaint.DraftError as exc:
            error = str(exc)
        except Exception as exc:
            log.warning("Draft preview failed: %s", type(exc).__name__)
            error = "Внутренняя ошибка предпросмотра."
        try:
            await api.call(http, "deleteMessage", chat_id=chat_id,
                           message_id=wait_msg["message_id"])
        except Exception:
            pass
        if READY.get(chat_id) is not entry:
            return
        if not generated:
            AWAIT_NOTE.add(chat_id)
            await api.send_prompt(http, chat_id,
                                  ui.note_prompt(),
                                  ui.note_buttons(notes.items(user_id)))
            await api.call(http, "sendMessage", chat_id=chat_id,
                           text=sanitize(f"{error} Ничего не отправлено.", limit=300))
            return
        GENERATED_VARIANTS[chat_id] = generated
        GENERATED_LANGUAGE[chat_id] = language
        GENERATED[chat_id] = generated[0]
        AWAIT_NOTE.discard(chat_id)
        await edit(ui.generated_note_caption(generated[0], 1, len(generated), language),
                   ui.GENERATED_NOTE_BUTTONS)
        return

    if data.startswith("note:v:"):
        try:
            index = int(data.rsplit(":", 1)[-1])
        except ValueError:
            index = -1
        variants = GENERATED_VARIANTS.get(chat_id) or []
        if not 0 <= index < len(variants):
            await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                           text="Вариант больше недоступен.", show_alert=True)
            return
        GENERATED[chat_id] = variants[index]
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await edit(ui.generated_note_caption(
            variants[index], index + 1, len(variants),
            GENERATED_LANGUAGE.get(chat_id, "en")), ui.GENERATED_NOTE_BUTTONS)
        return

    if data == "note:send":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        entry = READY.pop(chat_id, None)
        generated = GENERATED.pop(chat_id, "")
        GENERATED_VARIANTS.pop(chat_id, None)
        GENERATED_LANGUAGE.pop(chat_id, None)
        AWAIT_NOTE.discard(chat_id)
        if entry is None or not generated:
            await edit(ui.target_caption(), ui.TARGET_BUTTONS)
            return
        kind, target, reason = entry
        await start_job(chat_id, target, kind, reason, generated)
        return

    if data in ("note:back", "note:edit"):
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        current = GENERATED.get(chat_id, "")
        GENERATED.pop(chat_id, None)
        GENERATED_VARIANTS.pop(chat_id, None)
        GENERATED_LANGUAGE.pop(chat_id, None)
        entry = READY.get(chat_id)
        if entry is None:
            await edit(ui.target_caption(), ui.TARGET_BUTTONS)
            return
        AWAIT_NOTE.add(chat_id)
        prompt = (f"✏️ Отправьте отредактированный текст:\n\n"
                  f"<blockquote>{escape(current)}</blockquote>"
                  if current else ui.note_prompt())
        await api.send_prompt(http, chat_id, sanitize(prompt, limit=3500),
                              ui.note_buttons(notes.items(user_id)))
        return

    if data == "note:skip":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        AWAIT_NOTE.discard(chat_id)
        GENERATED.pop(chat_id, None)
        GENERATED_VARIANTS.pop(chat_id, None)
        GENERATED_LANGUAGE.pop(chat_id, None)
        entry = READY.pop(chat_id, None)
        if entry is None:
            return
        kind, target, reason = entry
        await start_job(chat_id, target, kind, reason)
        return

    if data.startswith("rep:"):
        kind = data[4:]
        if kind not in ui.TARGET_LABELS:
            return
        if kind in ui.PREMIUM_KINDS and not subs.premium_active(user_id):
            await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                           text=ui.pay_answer("need_premium"), show_alert=True)
            await edit(ui.premium_locked_caption(), ui.PREMIUM_LOCKED_BUTTONS)
            return
        if kind in ("web", "au"):
            await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
            back = (("← Назад", "cat:premium", None),)
            if kind == "web":
                await edit("<blockquote>🌐 <b>Web</b></blockquote>\n\n"
                           "Заполните обращение на сайте Telegram.",
                           ((("Telegram Support", web_report.SUPPORT_URL, None),), back))
            else:
                await edit(ui.au_types_caption(), (*ui.AU_BUTTONS[:-1], back))
            return
        if chat_id not in settings.admins:
            wait = cooldowns.left(chat_id, kind)
            if wait > 0:
                await api.call(http, "answerCallbackQuery",
                               callback_query_id=cb["id"],
                               text=f"Метод на перезарядке: {wait} сек.",
                               show_alert=True)
                return
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        QUEUED.pop(chat_id, None)
        READY.pop(chat_id, None)
        AWAIT_NOTE.discard(chat_id)
        GENERATED.pop(chat_id, None)
        WAITING[chat_id] = kind
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.target_prompt(kind), parse_mode="HTML")
        return

    if data.startswith("why:"):
        reason = data[4:]
        if reason not in report.REASON_LABELS:
            return
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        entry = QUEUED.pop(chat_id, None)
        if entry is None:
            await edit(ui.target_caption(), ui.TARGET_BUTTONS)
            return
        kind, target = entry
        READY[chat_id] = (kind, target, reason)
        AWAIT_NOTE.add(chat_id)
        GENERATED.pop(chat_id, None)
        await api.send_prompt(http, chat_id, ui.note_prompt(),
                              ui.note_buttons(notes.items(user_id)))
        return

    if data.startswith("au:"):
        code = data[3:]
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        if code not in au_report.STREAMS or not subs.premium_active(user_id):
            await show_premium(chat_id, user_id, message_id)
            return
        await edit(f"<blockquote>🇦🇺 <b>{escape(ui.AU_LABELS[code])}</b></blockquote>\n\n"
                   "Заполните обращение на сайте eSafety.",
                   ((("Открыть eSafety", au_report.STREAMS[code], None),),
                    (("← Назад", "rep:au", None),)))
        return

    await api.call(
        http,
        "answerCallbackQuery",
        callback_query_id=cb["id"],
        text=ui.stub_answer(data),
        show_alert=True,
    )


async def poll_loop() -> None:
    offset: int | None = None
    while True:
        try:
            params: dict = {
                "timeout": POLL_TIMEOUT,
                "allowed_updates": ["message", "callback_query", "channel_post"],
            }
            if offset is not None:
                params["offset"] = offset
            updates = await api.call(http, "getUpdates", **params)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("poll failed: %s", exc)
            await asyncio.sleep(3)
            continue

        for update in updates:
            offset = update["update_id"] + 1
            try:
                if "message" in update:
                    await handle_message(update["message"])
                elif "callback_query" in update:
                    await handle_callback(update["callback_query"])
                elif "channel_post" in update:
                    await handle_channel_post(update["channel_post"])
            except Exception:
                log.exception("update %s failed", update.get("update_id"))


async def _shutdown_after(stop: asyncio.Event, seconds: int) -> None:
    await asyncio.sleep(seconds)
    log.info("run deadline reached (%ss), shutting down", seconds)
    stop.set()


async def main() -> None:
    global http, till

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    if not settings.banner.exists():
        raise SystemExit(f"banner missing: {settings.banner}")
    settings.root.mkdir(parents=True, exist_ok=True)
    settings.sessions_dir.mkdir(exist_ok=True)
    settings.logs_dir.mkdir(exist_ok=True)

    acquire_instance_lock()
    removed_sessions = await prune_invalid_sessions()
    if removed_sessions:
        log.warning("removed %d invalid session(s); pool now %d",
                    len(removed_sessions), pool.count())
    http = ClientSession(timeout=ClientTimeout(total=POLL_TIMEOUT + 30))

    global BOT_USERNAME
    me = await api.call(http, "getMe")
    BOT_USERNAME = str(me.get("username") or "")
    events.bind(api, http)
    await events.resolve()
    users.migrate()
    subs.migrate_forever()
    grants.apply()
    guard.seed(me["username"], me["id"], settings.admins, binding.channel_id())
    log.info("online as @%s (id %s), sessions: %s, channel: %s, logs: %s, paid: %s",
             me["username"], me["id"], pool.count(),
             binding.channel_id() or "not bound", settings.log_channel_id,
             paid_users())
    events.online(users.count(), pool.count(), len(watcher.items),
                  binding.channel_id() and "привязан" or "не привязан")

    if binding.channel_id():
        try:
            await access.retire_legacy(http)
        except Exception:
            log.exception("legacy invite cleanup failed")

    # Stars are billed by the second bot, so the balance lands on its account;
    # it also answers the pre-checkout queries. This process only settles.
    till = cashier.Till(settings.cashier_token, api)
    await till.start(http)
    till_pre = asyncio.create_task(till.poller())
    till_grant = asyncio.create_task(till.grant_loop())

    # stars are invoiced by the till; its pre-checkout answers arrive there,
    # so nothing here has to poll the second token beyond the shared session
    poller = asyncio.create_task(poll_loop())
    billing_task = asyncio.create_task(billing.cloudtips_loop(api, http))
    crypto_task = asyncio.create_task(xrocket.loop(api, http))
    watch_task = asyncio.create_task(watcher.loop())
    stop = asyncio.Event()

    if settings.run_deadline > 0:
        asyncio.create_task(_shutdown_after(stop, settings.run_deadline))
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    except (NotImplementedError, RuntimeError):
        pass

    try:
        await stop.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        for task in GATE_TASKS.values():
            task.cancel()
        for task in GATE2_TASKS.values():
            task.cancel()
        active_jobs = list(ACTIVE_JOBS.values())
        for task in active_jobs:
            task.cancel()
        poller.cancel()
        billing_task.cancel()
        crypto_task.cancel()
        till_pre.cancel()
        till_grant.cancel()
        watcher.stop()
        watch_task.cancel()
        watcher._save()
        if active_jobs:
            await asyncio.gather(*active_jobs, return_exceptions=True)
        await http.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
