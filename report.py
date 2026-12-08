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
from pathlib import Path

from pyrogram import Client
from pyrogram.errors import FloodWait
from pyrogram.raw import functions, types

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


def normalise(target: str) -> str:
    value = target.strip()
    for prefix in ("https://", "http://", "tg://"):
        if value.startswith(prefix):
            value = value[len(prefix):]
    for host in ("t.me/", "telegram.me/", "telegram.dog/"):
        if value.startswith(host):
            value = value[len(host):]
    value = value.split("?")[0].split("#")[0].strip().strip("/")
    if value.startswith("@"):
        value = value[1:]
    return value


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


# messages.report takes a raw option string; the set is narrower than reportPeer's
_MESSAGE_OPTIONS: dict[str, bytes] = {
    "spam": b"spam",
    "fake": b"fake",
    "violence": b"violence",
    "porn": b"porn",
    "copyright": b"copyright",
}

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
    peer_ref = normalise(target)
    raw_note = (note or "").strip()
    # several variants separated by a --- line are rotated one per session, so a
    # run does not look like the same paragraph pasted from nine accounts
    variants = [chunk.strip()[:900] for chunk in re.split(r"\n\s*-{3,}\s*\n", raw_note)
                if chunk.strip()]
    default_note = REASON_NOTES[reason_key]
    reason = reason_for(reason_key)
    option = _MESSAGE_OPTIONS.get(reason_key, b"other")
    report_peer = _report_peer_request()
    report_message = _report_message_request()

    for index, name in enumerate(names, 1):
        client = pool.client(name)
        session_note = variants[(index - 1) % len(variants)] if variants else default_note
        try:
            async with client:
                # raw calls take InputPeer, not the high-level User/Chat objects
                if kind == "message":
                    chat_ref, _, msg_id = peer_ref.partition("/")
                    if not msg_id.isdigit():
                        raise ValueError("ссылка на сообщение без номера")
                    peer = await client.resolve_peer(chat_ref)
                    await client.invoke(
                        report_message(
                            peer=peer,
                            id=[int(msg_id)],
                            option=option,
                            message=session_note,
                        )
                    )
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
            result["errors"].append(f"{name}: {type(exc).__name__}")
            result["entries"].append({"name": name, "ok": False,
                                      "error": type(exc).__name__})
            log.warning("session %s failed: %s", name, exc)

        if on_step is not None:
            await on_step(index, len(names), result)

    return result
