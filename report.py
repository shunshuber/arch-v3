"""Session-backed reporting engine — internal Telegram, MTProto.

Every *.session file in sessions/ is a logged-in user account. The engine walks
the pool one account at a time: resolves the target, then sends
account.ReportPeer with the chosen reason. Sequential by design — parallel
reports from one address range are the first pattern Telegram's antispam
picks up, and a burned pool is worth less than a slow one.

Each account reports once per run. Repeat runs multiply the count.
"""
from __future__ import annotations

import logging
import re
from html import unescape
from pathlib import Path

import aiohttp
from pyrogram import Client
from pyrogram.errors import FloodWait
from pyrogram.raw import functions, types

import complaint

log = logging.getLogger("report")

REASON_LABELS: dict[str, str] = {
    "spam": "Реклама",
    "fake": "Обман",
    "violence": "Насилие",
    "drugs": "Наркотики",
    "porn": "Взрослый контент",
    "personal": "Персональные данные",
    "copyright": "Авторские права",
    "other": "Другое",
}

# Resolved lazily: reason classes move between layers, and a missing one must
# degrade to "other" instead of breaking the import.
_REASON_CLASSES: dict[str, str] = {
    "spam": "InputReportReasonSpam",
    "fake": "InputReportReasonFake",
    "violence": "InputReportReasonViolence",
    "drugs": "InputReportReasonIllegalDrugs",
    "porn": "InputReportReasonPornography",
    "personal": "InputReportReasonPersonalDetails",
    "copyright": "InputReportReasonCopyright",
    "other": "InputReportReasonOther",
}


def reason_for(key: str):
    cls = getattr(types, _REASON_CLASSES.get(key, "InputReportReasonOther"),
                  types.InputReportReasonOther)
    return cls()


def _report_peer_request():
    """Kurigram dropped the *Request suffix; older Pyrogram kept it."""
    for name in ("ReportPeer", "ReportPeerRequest"):
        cls = getattr(functions.account, name, None)
        if cls is not None:
            return cls
    raise AttributeError("account.reportPeer missing from this layer")


def _report_message_request():
    for name in ("Report", "ReportRequest"):
        cls = getattr(functions.messages, name, None)
        if cls is not None:
            return cls
    raise AttributeError("messages.report missing from this layer")


_SCHEME = re.compile(r"^(?:https?|tg)://", re.I)
_HOST = re.compile(r"^(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/", re.I)
_DOMAIN = re.compile(r"[?&]domain=([A-Za-z0-9_]+)", re.I)


def normalise(target: str) -> str:
    """One bare reference from any spelling a user is likely to paste.

    t.me, www.t.me, telegram.me, telegram.dog, bare names, @names, tg links,
    /s/ preview links and message links all collapse to the same form.
    """
    value = (target or "").strip()
    if value.lower().startswith("tg://resolve"):
        found = _DOMAIN.search(value)
        if found:
            value = found.group(1)
    value = _SCHEME.sub("", value)
    value = _HOST.sub("", value)
    value = value.split("?")[0].split("#")[0].strip().strip("/")
    value = value.lstrip("@")
    if value.lower().startswith("s/"):
        value = value[2:]
    return value.lower()


def message_reference(target: str) -> tuple[str, int] | None:
    """Return a Pyrogram peer reference and message id from a Telegram link."""
    value = normalise(target)
    parts = value.split("/")
    if len(parts) == 2 and parts[1].isdigit():
        return parts[0], int(parts[1])
    # Private/supergroup links use t.me/c/<internal-id>/<message-id>.
    if len(parts) == 3 and parts[0] == "c" and all(part.isdigit() for part in parts[1:]):
        return f"-100{parts[1]}", int(parts[2])
    return None

def kind_for_target(kind: str, target: str) -> str:
    """A link carrying a message id is a message report, whatever button was hit.

    resolve_peer() rejects "username/123" outright, so passing such a target to
    the peer-reporting API yields UsernameInvalid instead of doing any work.
    """
    if kind in ("message", "web", "au"):
        return kind
    # A user can paste a message link after choosing a broader target button.
    # Handle both public username/message links and private /c/... links here;
    # otherwise the peer-report path receives a message URL and fails later
    # with UsernameInvalid instead of using messages.report.
    if message_reference(target) is not None:
        return "message"
    return kind


class SessionPool:
    def __init__(self, directory: Path, api_id: int, api_hash: str) -> None:
        self.directory = directory
        self._api_id = api_id
        self._api_hash = api_hash

    def names(self) -> list[str]:
        if not self.directory.exists():
            return []
        return sorted(path.stem for path in self.directory.glob("*.session"))

    def count(self) -> int:
        return len(self.names())

    def client(self, name: str) -> Client:
        return Client(
            name,
            api_id=self._api_id,
            api_hash=self._api_hash,
            workdir=str(self.directory),
            no_updates=True,
            sleep_threshold=0,
        )


def _preview_label(value) -> str:
    username = getattr(value, "username", None)
    if username:
        return f"@{username}"
    return (getattr(value, "title", None)
            or getattr(value, "first_name", None)
            or getattr(value, "last_name", None)
            or str(getattr(value, "id", "")))


async def preview_target(pool: SessionPool, kind: str, target: str) -> dict:
    """Resolve one target for the confirmation screen without reporting it."""
    resolved_kind = kind_for_target(kind, target)
    preview = {
        "target": str(target or "")[:500],
        "kind": resolved_kind,
        "status": "syntax",
        "title": normalise(target),
        "owner": "—",
        "content": "",
        "created_at": None,
        "last_active": None,
        "views": None,
        "forwards": None,
        "members_count": None,
        "is_bot": False,
        "entity_id": None,
    }
    if resolved_kind in ("web", "au"):
        return preview
    names = pool.names()
    if not names:
        return preview

    try:
        async with pool.client(names[0]) as client:
            if resolved_kind == "message":
                reference = message_reference(target)
                if reference is None:
                    preview["status"] = "missing"
                    return preview
                chat_ref, msg_id = reference
                message = await client.get_messages(chat_ref, msg_id)
                if message is None or getattr(message, "empty", False):
                    preview["status"] = "missing"
                    return preview
                chat = getattr(message, "chat", None)
                owner = (getattr(message, "from_user", None)
                         or getattr(message, "sender_chat", None))
                preview["title"] = _preview_label(chat) if chat else chat_ref
                preview["owner"] = _preview_label(owner) if owner else "—"
                preview["content"] = (getattr(message, "text", None)
                                      or getattr(message, "caption", None)
                                      or "")[:4000]
                preview["created_at"] = getattr(message, "date", None)
                preview["views"] = getattr(message, "views", None)
                preview["forwards"] = getattr(message, "forwards", None)
                preview["entity_id"] = getattr(chat, "id", None) if chat else None
            elif resolved_kind in ("channel", "group"):
                chat = await client.get_chat(normalise(target))
                preview["title"] = _preview_label(chat)
                preview["owner"] = _preview_label(chat)
                preview["created_at"] = getattr(chat, "date", None)
                preview["members_count"] = getattr(chat, "members_count", None)
                preview["entity_id"] = getattr(chat, "id", None)
            else:
                user = await client.get_users(normalise(target))
                preview["title"] = _preview_label(user)
                preview["owner"] = _preview_label(user)
                preview["created_at"] = getattr(user, "date", None)
                preview["last_active"] = getattr(user, "last_online_date", None)
                preview["is_bot"] = bool(getattr(user, "is_bot", False))
                preview["entity_id"] = getattr(user, "id", None)
        preview["status"] = "ok"
    except Exception as exc:
        log.info("target preview failed for %r: %s", target, type(exc).__name__)
        preview["status"] = "unavailable"
    return preview


# messages.report works in two/three steps. With an empty option the server
# returns a menu of MessageReportOption objects; option is an opaque token from
# that menu, not a literal reason name. A made-up token gives OPTION_INVALID.
_REASON_EXACT: dict[str, tuple[str, ...]] = {
    "spam": ("spam", "спам"),
    "fake": ("scam or fraud", "мошенничество", "обман"),
    "violence": ("violence", "насилие"),
    "drugs": ("illegal goods and services", "незаконные товары и услуги", "наркотики"),
    "porn": ("illegal adult content", "порнография", "взрослый контент"),
    "personal": ("personal data", "персональные данные"),
    "copyright": ("copyright", "авторское право"),
    "other": ("other", "другое"),
}

_REASON_HINTS: dict[str, tuple[str, ...]] = {
    "spam": ("спам", "реклам", "spam", "advert"),
    "fake": ("обман", "мошен", "fraud", "scam"),
    "violence": ("насили", "violence"),
    # specific first: sub-menu has "Drugs" next to "Other goods and services"
    "drugs": ("наркот", "drug", "незаконн", "товары и услуги", "goods and services"),
    "porn": ("порнограф", "взросл", "adult content", "porn", "18+"),
    "personal": ("персональн", "личн", "personal", "privacy"),
    "copyright": ("авторск", "copyright"),
    "other": ("другое", "other"),
}

# Telegram appends meta entries that are not moderation reasons
_MENU_SKIP = ("report by report id", "по id", "report id")


def _pick_option(result, reason_key: str) -> bytes | None:
    """Match the server's localized menu against our reason, never its meta entries."""
    options = [item for item in (getattr(result, "options", None) or [])
               if not any(skip in (item.text or "").lower() for skip in _MENU_SKIP)]
    if not options:
        return None

    def find(hints, exact: bool):
        for hint in hints:
            for item in options:
                text = (item.text or "").lower()
                matched = text == hint if exact else hint in text
                if matched:
                    return item.option
        return None

    chosen = find(_REASON_EXACT.get(reason_key, ()), True)
    if chosen is None:
        chosen = find(_REASON_HINTS.get(reason_key, ()), False)
    if chosen is None:
        # A catch-all is safer than picking a wrong specific reason. If the
        # server changed its labels and even the catch-all is unavailable,
        # fail closed instead of silently filing the wrong category.
        chosen = find(_REASON_EXACT["other"] + ("i don't like it", "мне не нравится"), True)
    return chosen


async def _report_message(client, request, peer, msg_id: int, reason_key: str,
                          note: str) -> None:
    """Walk the server's reason menu until it accepts the report.

    The flow is: empty option -> ChooseOption menu -> pick -> (sub-menu -> pick)
    -> AddComment -> send comment. Some categories open a second menu; the loop
    follows them instead of assuming a fixed depth.
    """
    args = {"peer": peer, "id": [msg_id]}
    result = await client.invoke(request(**args, option=b"", message=""))
    seen: set[bytes] = set()

    for _ in range(6):
        if isinstance(result, types.ReportResultReported):
            return

        if isinstance(result, types.ReportResultAddComment):
            comment = (note or "").strip() or REASON_NOTES.get(reason_key, "Нарушение правил платформы.")
            final = await client.invoke(request(**args, option=result.option, message=comment))
            if not isinstance(final, types.ReportResultReported):
                raise ValueError("сервер не подтвердил отправку обращения")
            return

        if isinstance(result, types.ReportResultChooseOption):
            chosen = _pick_option(result, reason_key)
            if chosen is None or chosen in seen:
                raise ValueError("сервер не прислал подходящую причину")
            seen.add(chosen)
            result = await client.invoke(request(**args, option=chosen, message=""))
            continue

        raise ValueError(f"неизвестный ответ сервера: {type(result).__name__}")

    raise ValueError("сервер не завершил приём обращения")

# a specific comment carries more weight in moderation than an empty one
REASON_NOTES: dict[str, str] = {
    "spam": "Массовая рассылка рекламы без согласия получателей.",
    "fake": "Аккаунт выдаёт себя за другого человека или организацию.",
    "violence": "Публикация материалов, призывающих к насилию.",
    "drugs": "Распространение запрещённых веществ.",
    "porn": "Материалы для взрослых в открытом доступе.",
    "personal": "Публикация личных данных без согласия.",
    "copyright": "Использование чужого контента без разрешения.",
    "other": "Нарушение правил платформы.",
}


async def _fetch_message_text(pool: SessionPool, target: str) -> str:
    """Read the target message once so the complaint can match its content."""
    reference = message_reference(target)
    if reference is None:
        return ""
    chat_ref, message_id = reference
    names = pool.names()
    for name in names[:3]:
        client = pool.client(name)
        try:
            async with client:
                msg = await client.get_messages(chat_ref, message_id)
        except Exception as exc:
            log.warning("message fetch via %s failed: %s", name, exc)
            continue
        if isinstance(msg, list):
            msg = msg[0] if msg else None
        if not msg or getattr(msg, "empty", False):
            continue
        text = (getattr(msg, "text", None) or getattr(msg, "caption", None) or "").strip()
        parts = []
        if text:
            parts.append(text)
        media = getattr(msg, "media", None)
        if media and not text:
            parts.append(f"media:{type(media).__name__}")
        if getattr(msg, "service", None):
            parts.append(f"service:{type(msg.service).__name__}")
        return "\n".join(parts)[:3000]
    public_text = await _fetch_public_message_text(target)
    if public_text:
        return public_text
    return ""


async def _fetch_public_message_text(target: str) -> str:
    """Fallback for public posts when an MTProto session cannot read them."""
    value = normalise(target)
    parts = value.split("/")
    if len(parts) != 2 or not parts[1].isdigit() or parts[0] == "c":
        return ""
    url = f"https://t.me/{value}"
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers={"User-Agent": "Mozilla/5.0"}) as response:
                if response.status != 200:
                    return ""
                html = await response.text(errors="ignore")
    except Exception as exc:
        log.warning("public message fetch failed: %s", exc)
        return ""

    match = re.search(
        r'<div class="tgme_widget_message_text[^>]*>(.*?)</div>',
        html,
        re.I | re.S,
    )
    if not match:
        match = re.search(
            r'<meta[^>]+(?:property|name)="(?:og:description|description)"'
            r'[^>]+content="([^"]*)"',
            html,
            re.I | re.S,
        )
    if not match:
        return ""
    text = re.sub(r"<[^>]+>", " ", match.group(1))
    return re.sub(r"\s+", " ", unescape(text)).strip()[:3000]


async def generate_note(pool: SessionPool, target: str, kind: str,
                        reason_key: str, language: str = "en",
                        variants: int = 3) -> list[str]:
    """Generate a complaint text for the note step."""
    message_text = ""
    if kind_for_target(kind, target) == "message":
        message_text = await _fetch_message_text(pool, target)
        if not message_text:
            log.warning("message content unavailable; refusing to generate from template")
            return ""
    context = message_text or f"Target type: {kind_for_target(kind, target)}."
    return await complaint.generate_variants(
        context, reason=reason_key, language=language, count=variants
    )


async def run(
    pool: SessionPool,
    target: str,
    kind: str,
    reason_key: str,
    note: str = "",
    on_step=None,
) -> dict:
    """Send one report from every account in the pool.

    kind picks the API surface: "message" reports a specific post through
    messages.report, every other kind reports the peer itself through
    account.reportPeer. reason_key comes straight from the button the user
    pressed; unknown keys fall back to "other".
    """
    names = pool.names()
    result = {"total": len(names), "ok": 0, "failed": 0, "errors": [], "entries": []}
    if not names:
        return result

    if reason_key not in REASON_LABELS:
        reason_key = "other"
    kind = kind_for_target(kind, target)
    peer_ref = normalise(target)
    raw_note = (note or "").strip()

    # several variants separated by a --- line are rotated one per session, so a
    # run does not look like the same paragraph pasted from nine accounts
    variants = [chunk.strip()[:900] for chunk in re.split(r"\n\s*-{3,}\s*\n", raw_note)
                if chunk.strip()]
    default_note = REASON_NOTES[reason_key]
    reason = reason_for(reason_key)
    report_peer = _report_peer_request()
    report_message = _report_message_request()

    for index, name in enumerate(names, 1):
        client = pool.client(name)
        session_note = variants[(index - 1) % len(variants)] if variants else default_note
        try:
            async with client:
                # raw calls take InputPeer, not the high-level User/Chat objects
                if kind == "message":
                    reference = message_reference(target)
                    if reference is None:
                        raise ValueError("ссылка на сообщение без номера")
                    chat_ref, msg_id = reference
                    peer = await client.resolve_peer(chat_ref)
                    await _report_message(client, report_message, peer,
                                          msg_id, reason_key, session_note)
                else:
                    peer = await client.resolve_peer(peer_ref)
                    await client.invoke(
                        report_peer(
                            peer=peer,
                            reason=reason,
                            message=session_note,
                        )
                    )
            result["ok"] += 1
            result["entries"].append({"name": name, "ok": True, "error": ""})
        except FloodWait as exc:
            result["failed"] += 1
            result["errors"].append(f"{name}: пауза {exc.value}с")
            result["entries"].append({"name": name, "ok": False,
                                      "error": f"пауза {exc.value}с"})
        except Exception as exc:
            result["failed"] += 1
            detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            result["errors"].append(f"{name}: {detail}")
            result["entries"].append({"name": name, "ok": False, "error": detail[:160]})
            log.warning("session %s failed: %s", name, exc)

        if on_step is not None:
            await on_step(index, len(names), result)

    return result
