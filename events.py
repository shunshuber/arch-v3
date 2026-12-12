"""Operator feed: everything the bot does lands in one private chat.

One recipient on purpose. The log channel is a room with other people in it and
the subscriber notices are product behaviour; this is the pager — purchases,
reports, watches, operator actions, restarts. The address comes from
settings.feed_chat: a numeric id or a public username resolved once at startup.
A username that cannot be resolved falls back to the first admin, so the feed
never goes silent.

Delivery is fire-and-forget: an event must not delay the handler that caused it,
and a broken feed must never break a payment.
"""
from __future__ import annotations

import asyncio
import logging
from html import escape

from config import settings
from lexicon import sanitize

log = logging.getLogger("events")

_api = None
_http = None
_chat = 0

METHOD_NAMES = {
    "cloudtips": "карта / СБП",
    "stars": "звёзды",
    "crypto": "криптовалюта",
    "grant": "выдача оператора",
    "migrate": "перенос из старого бота",
    "paid": "закрыто по сумме",
    "promo": "промокод",
}


def bind(api, http) -> None:
    global _api, _http
    _api = api
    _http = http


def chat_id() -> int:
    return _chat


async def resolve() -> int:
    """Turn settings.feed_chat into a numeric chat id once, at startup."""
    global _chat
    fallback = settings.admins[0] if settings.admins else 0
    raw = (settings.feed_chat or "").strip()
    if not raw:
        _chat = fallback
        return _chat
    if raw.lstrip("-").isdigit():
        _chat = int(raw)
        log.info("feed: chat %s", _chat)
        return _chat
    name = raw if raw.startswith("@") else "@" + raw
    try:
        result = await _api.call(_http, "getChat", chat_id=name)
        _chat = int(result["id"])
        log.info("feed: %s -> %s", name, _chat)
    except Exception as exc:
        _chat = fallback
        log.warning("feed: %s unresolved (%s), falling back to admin %s",
                    name, exc, _chat)
    return _chat


async def _deliver(body: str) -> None:
    if _api is None or _http is None or not _chat:
        return
    try:
        await _api.call(_http, "sendMessage", chat_id=_chat, text=body,
                        parse_mode="HTML", disable_web_page_preview=True)
    except Exception as exc:
        fallback = settings.admins[0] if settings.admins else 0
        if fallback and fallback != _chat:
            log.warning("feed send to %s failed (%s), trying admin %s",
                        _chat, exc, fallback)
            try:
                await _api.call(_http, "sendMessage", chat_id=fallback,
                                text=body, parse_mode="HTML",
                                disable_web_page_preview=True)
                return
            except Exception:
                pass
        log.warning("feed delivery failed: %s", exc)


def push(body: str) -> None:
    text = sanitize(body, limit=1024)
    if not text:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        log.info("feed dropped outside the loop: %s", text[:80])
        return
    loop.create_task(_deliver(text))


def _head(title: str) -> str:
    return f"<blockquote>⛄️ <b>{escape(title)}</b></blockquote>"


def _who(uid: int) -> str:
    return f"<code>{escape(str(uid))}</code>"


def new_user(uid: int, username: str = "") -> None:
    body = f"{_head('Новый пользователь')}\n\n<b>ID:</b> {_who(uid)}"
    if username:
        body += f"\n<b>Юзернейм:</b> @{escape(username)}"
    push(body)


def paid(uid: int, label: str, method: str, amount: float,
         currency: str) -> None:
    if currency == "XTR":
        money = f"{amount:g} ⭐"
    else:
        money = f"{amount:.2f} ₽"
    push(
        f"{_head('Оплата')}\n\n"
        f"<b>Кто:</b> {_who(uid)}\n"
        f"<b>Тариф:</b> {escape(label)}\n"
        f"<b>Сумма:</b> {money}\n"
        f"<b>Способ:</b> {escape(METHOD_NAMES.get(method, method))}"
    )


def granted(actor: int, uid: int, days: int, label: str = "") -> None:
    term = "бессрочно" if days <= 0 else f"{days} дн."
    body = (f"{_head('Выдан доступ')}\n\n"
            f"<b>Кто выдал:</b> {_who(actor)}\n"
            f"<b>Кому:</b> {_who(uid)}\n"
            f"<b>Срок:</b> {escape(term)}")
    if label:
        body += f"\n<b>Статус:</b> {escape(label)}"
    push(body)


def revoked(actor: int, uid: int) -> None:
    push(f"{_head('Доступ отозван')}\n\n"
         f"<b>Кто:</b> {_who(actor)}\n"
         f"<b>У кого:</b> {_who(uid)}")


def promo(uid: int, code: str, kind: str, value: int) -> None:
    effect = f"скидка −{value}%" if kind == "discount" else f"+{value} дн."
    push(f"{_head('Промокод')}\n\n"
         f"<b>Кто:</b> {_who(uid)}\n"
         f"<b>Код:</b> <code>{escape(code)}</code>\n"
         f"<b>Начислено:</b> {escape(effect)}")


def migrated(count: int) -> None:
    push(f"{_head('Перенос подписок')}\n\n"
         f"Бессрочных из старого бота: <b>{count}</b>.")


def report_started(uid: int, target: str, kind: str, reason: str) -> None:
    push(f"{_head('Репорт')}\n\n"
         f"<b>Кто:</b> {_who(uid)}\n"
         f"<b>Объект:</b> {escape(kind)}\n"
         f"<b>Цель:</b> <code>{escape(target)}</code>\n"
         f"<b>Причина:</b> {escape(reason)}\n"
         f"<b>Статус:</b> запущен")


def report_done(uid: int, target: str, ok: int, failed: int,
                total: int) -> None:
    push(f"{_head('Репорт завершён')}\n\n"
         f"<b>Кто:</b> {_who(uid)}\n"
         f"<b>Цель:</b> <code>{escape(target)}</code>\n"
         f"<b>Успешно:</b> {ok} · <b>Без результата:</b> {failed} "
         f"· <b>Всего:</b> {total}")


def report_failed(uid: int, target: str, why: str) -> None:
    push(f"{_head('Репорт не пошёл')}\n\n"
         f"<b>Кто:</b> {_who(uid)}\n"
         f"<b>Цель:</b> <code>{escape(target)}</code>\n"
         f"<b>Причина:</b> {escape(why)}")


def watch_started(uid: int, label: str) -> None:
    push(f"{_head('Наблюдение')}\n\n"
         f"<b>Кто:</b> {_who(uid)}\n"
         f"<b>Цель:</b> {escape(label)}\n"
         f"<b>Статус:</b> под наблюдением")


def watch_gone(label: str, link: str = "") -> None:
    target = (f'<a href="{escape(link, quote=True)}">{escape(label)}</a>'
              if link else escape(label))
    push(f"{_head('Цель удалена')}\n\n<b>Объект:</b> {target}")


def allow_changed(actor: int, value: str, added: bool) -> None:
    push(f"{_head('Список защиты')}\n\n"
         f"<b>Кто:</b> {_who(actor)}\n"
         f"<b>Запись:</b> <code>{escape(value)}</code>\n"
         f"<b>Действие:</b> {'добавлена' if added else 'снята'}")


def broadcast(actor: int, sent: int, failed: int) -> None:
    push(f"{_head('Рассылка')}\n\n"
         f"<b>Кто:</b> {_who(actor)}\n"
         f"<b>Доставлено:</b> {sent} · <b>Не дошло:</b> {failed}")


def channel_bound(chat_id: int, title: str) -> None:
    push(f"{_head('Канал привязан')}\n\n"
         f"<b>Канал:</b> {escape(title)} · <code>{chat_id}</code>")


def online(users: int, sessions: int, watches: int, channel: str) -> None:
    push(f"{_head('Бот запущен')}\n\n"
         f"<b>Пользователей:</b> {users}\n"
         f"<b>Сессий:</b> {sessions}\n"
         f"<b>Наблюдений:</b> {watches}\n"
         f"<b>Канал:</b> {escape(channel)}")
