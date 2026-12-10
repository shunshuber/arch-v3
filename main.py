"""ARCH V3 — bot entry point.

Ingress and egress are Bot API: long polling for updates, HTTPS for messages
(carries InlineKeyboardButton.style, and the MTProto update loop on this token
never surfaces updates). Pyrogram is used for what it is good at here — the
session pool that performs reports through the internal API.
"""
from __future__ import annotations

import asyncio
import io
import logging
import signal
import socket
import tarfile
from datetime import datetime
from html import escape
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout

import binding
import captcha
import gate as gating
import monitor as monitoring
import refs
import report
import ui
from botapi import BotAPI
from config import settings
from lexicon import sanitize, scan

log = logging.getLogger("arch")

api = BotAPI(settings.bot_token)
http: ClientSession | None = None
_lock: socket.socket | None = None

pool = report.SessionPool(settings.sessions_dir, settings.api_id, settings.api_hash)

# one session file must never be opened by the report engine and the monitor
# at the same time — SQLite inside the .session does not like two writers
session_lock = asyncio.Lock()

# membership gate for the community channel
access = gating.Gate(api, settings.admins)
log_access = gating.Gate(api, settings.admins, settings.log_channel_id)

# chat_id -> chosen category ("basic"/"premium"), only affects the screen caption
CATEGORY: dict[int, str] = {}
# chat_id -> target kind, set when a target button is pressed
WAITING: dict[int, str] = {}
# chat_id -> (kind, target), set when a link arrives and a reason is picked
QUEUED: dict[int, tuple[str, str]] = {}
# chat_id -> (kind, target, reason) waiting for the appeal text
READY: dict[int, tuple[str, str, str]] = {}
# chats that are currently expected to send that text
AWAIT_NOTE: set[int] = set()
# chat_id -> admin action awaiting an id or a broadcast text
AWAIT_ADMIN: dict[int, str] = {}
# user_id -> task watching a freshly issued invite
GATE_TASKS: dict[int, asyncio.Task] = {}
# the second, mandatory channel has its own invites and watchers
GATE2_TASKS: dict[int, asyncio.Task] = {}

INSTANCE_PORT = 50613
POLL_TIMEOUT = 30
GATE_POLL = 3
GATE_WINDOW = 120


def notice_link(entry: dict) -> str:
    """Stored link first; older entries still have the target to derive it from."""
    return entry.get("link") or monitoring.message_link(str(entry.get("target") or ""))


async def notify_gone(entry: dict) -> None:
    """Deleted targets go to the log channel, the operator and subscribers."""
    if http is None:
        return
    owner = entry.get("chat_id")
    subscribers = list(entry.get("subscribers") or ([owner] if owner else []))
    # one log-channel notice, one operator notice, one per subscriber — a set
    # keeps an admin who also requested the watch from getting a duplicate
    targets = ({settings.log_channel_id} | set(settings.admins)
               | set(subscribers))
    title = monitoring.gone_title(entry)
    for target in targets:
        initiator = None if target in subscribers else (owner or None)
        try:
            await api.call(http, "sendMessage", chat_id=target,
                           text=ui.monitor_gone(entry["label"], initiator,
                                                notice_link(entry), title),
                           parse_mode="HTML")
        except Exception:
            log.exception("deletion notice failed for %s", entry["label"])


watcher = monitoring.TargetMonitor(
    pool,
    settings.root / "monitors.json",
    notify_gone,
    session_lock,
)


def acquire_instance_lock() -> None:
    """A second copy would fight the first for getUpdates and win nothing."""
    global _lock
    guard = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        guard.bind(("127.0.0.1", INSTANCE_PORT))
    except OSError:
        raise SystemExit("another ARCH V3 instance is already polling this token")
    _lock = guard


async def permitted(user_id: int, *, refresh: bool = False) -> bool:
    if http is None:
        return True
    return await access.allowed(http, user_id, refresh=refresh)


async def member_of_log_channel(user_id: int, *, refresh: bool = False) -> bool:
    if http is None:
        return True
    return await log_access.allowed(http, user_id, refresh=refresh)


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


def admin_stats() -> dict:
    channels = (
        ("✅" if binding.channel_id() else "❌") + " / " +
        ("✅" if log_access.enabled() else "❌")
    )
    return {
        "users": refs.total_users(),
        "granted": len(refs.load().get("granted") or {}),
        "watches": len(watcher.items),
        "sessions": pool.count(),
        "channels": channels,
    }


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
    if access.enabled():
        await paint(chat_id, message_id, ui.gate_caption(), ui.GATE_BUTTONS)
    else:
        # nothing to check against yet — no menu, no invite, just a hold
        await paint(chat_id, message_id, ui.maintenance_caption(), ())


async def show_gate2(chat_id: int, message_id: int | None = None) -> None:
    await paint(chat_id, message_id, ui.gate2_caption(), ui.GATE2_BUTTONS)


async def show_ref(chat_id: int, user_id: int,
                   message_id: int | None = None) -> None:
    link = refs.link(user_id)
    await paint(chat_id, message_id, ui.ref_caption(refs.count(user_id), link),
                ui.ref_buttons(link))


async def accept_referral(text: str, invitee: int) -> None:
    """A /start with a ref code stages the invite, silently for the guest."""
    parts = text.split(maxsplit=1)
    if len(parts) != 2 or not parts[1].startswith("ref_"):
        return
    refs.stage(refs.owner(parts[1][4:].strip()), invitee)


async def settle_referral(invitee: int) -> None:
    """Called only after captcha and channel membership are confirmed."""
    result = refs.claim(invitee)
    if result is None:
        return
    owner, count, fresh = result
    log.info("referral settled: %s invited %s -> %s/2", invitee, owner, count)
    if fresh:
        try:
            await api.call(http, "sendMessage", chat_id=owner,
                           text=ui.ref_ready(), parse_mode="HTML")
        except Exception as exc:
            log.warning("referral notice to %s failed: %s", owner, exc)


async def show_captcha(chat_id: int, user_id: int, message_id: int | None = None,
                       wrong: bool = False) -> None:
    a, b, options = captcha.issue(user_id)
    await paint(chat_id, message_id, ui.captcha_caption(a, b, wrong),
                ui.captcha_buttons(options))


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
            await settle_referral(user_id)
            if refs.active(user_id):
                await show_menu(chat_id)
            else:
                await show_ref(chat_id, user_id)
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
            await settle_referral(user_id)
            if refs.active(user_id):
                await show_menu(chat_id)
            else:
                await show_ref(chat_id, user_id)
            return
    except asyncio.CancelledError:
        raise
    finally:
        if GATE2_TASKS.get(user_id) is asyncio.current_task():
            GATE2_TASKS.pop(user_id, None)


# --------------------------------------------------------------------------
# admin console
# --------------------------------------------------------------------------

async def admin_input(chat_id: int, text: str) -> None:
    if http is None:
        return
    action = AWAIT_ADMIN.pop(chat_id, None)
    if not action:
        return
    if action == "broadcast":
        message = sanitize(text, limit=3000)
        if not message:
            await api.call(http, "sendMessage", chat_id=chat_id,
                           text=ui.admin_done_caption("Текст пуст."),
                           parse_mode="HTML")
            return
        ids = [int(value) for value in (refs.load().get("codes") or {})
               if str(value).isdigit()]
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
        return

    value = (text or "").strip()
    uid = int(value) if value.lstrip("-").isdigit() else 0
    if not uid:
        AWAIT_ADMIN[chat_id] = action
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.admin_prompt_caption(action), parse_mode="HTML")
        return
    if action == "grant":
        refs.grant(uid)
        notice, state = ui.ref_ready(), "Выдан доступ"
    else:
        refs.revoke(uid)
        notice, state = ui.access_revoked(), "Отозван доступ"
    try:
        await api.call(http, "sendMessage", chat_id=uid, text=notice,
                       parse_mode="HTML")
    except Exception:
        pass
    await api.call(http, "sendMessage", chat_id=chat_id,
                   text=ui.admin_done_caption(f"{state}: <code>{uid}</code>"),
                   parse_mode="HTML")


# --------------------------------------------------------------------------
# updates
# --------------------------------------------------------------------------

async def handle_message(msg: dict) -> None:
    if http is None:
        return
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    user_id = (msg.get("from") or {}).get("id") or chat_id
    text = (msg.get("text") or msg.get("caption") or "").strip()
    log.info("rx message %s in %s: %r", msg["message_id"], chat_id, text[:80])

    # an invite link must be credited before the guest hits the captcha
    if text.startswith("/start"):
        await accept_referral(text, user_id)

    if user_id not in settings.admins and not captcha.is_verified(user_id):
        await show_captcha(chat_id, user_id)
        return

    if not await permitted(user_id):
        await show_gate(chat_id)
        return

    if not await member_of_log_channel(user_id):
        await show_gate2(chat_id)
        return

    # a staged invite counts only now: captcha and both channels are cleared
    await settle_referral(user_id)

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

    if user_id in settings.admins and text.startswith("/admin"):
        await show_admin(chat_id)
        return

    if chat_id in AWAIT_ADMIN:
        await admin_input(chat_id, text)
        return

    # a forwarded channel post carries the channel id — second way to bind
    forward = msg.get("forward_from_chat") or {}
    if (user_id in settings.admins and forward.get("type") == "channel"
            and forward["id"] != settings.log_channel_id
            and binding.channel_id() is None):
        await bind_channel(forward["id"], forward.get("title") or str(forward["id"]))
        return

    # the gate covers using the bot; operator tooling stays reachable so the
    # admin can still bind the channel and seed sessions before inviting two
    if not refs.active(user_id):
        await show_ref(chat_id, user_id)
        return

    if text.startswith("/start"):
        WAITING.pop(chat_id, None)
        QUEUED.pop(chat_id, None)
        READY.pop(chat_id, None)
        AWAIT_NOTE.discard(chat_id)
        CATEGORY.pop(chat_id, None)
        try:
            await api.send_menu(http, chat_id, settings.banner,
                                ui.menu_caption(), ui.BUTTONS)
        except Exception:
            log.exception("menu delivery failed for chat %s", chat_id)
            await api.call(http, "sendMessage",
                           chat_id=chat_id, text=ui.menu_caption(), parse_mode="HTML")
        return

    if chat_id in AWAIT_NOTE:
        entry = READY.pop(chat_id, None)
        AWAIT_NOTE.discard(chat_id)
        if entry is None:
            return
        if not text or text.startswith("/"):
            READY[chat_id] = entry
            AWAIT_NOTE.add(chat_id)
            await api.send_prompt(http, chat_id, ui.note_prompt(), ui.NOTE_BUTTONS)
            return
        kind, target, reason = entry
        await run_job(chat_id, target, kind, reason, sanitize(text, limit=4000))
        return

    kind = WAITING.pop(chat_id, None)
    if kind is None:
        return

    if not text or text.startswith("/"):
        WAITING[chat_id] = kind
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text=ui.target_prompt(kind), parse_mode="HTML")
        return

    QUEUED[chat_id] = (report.kind_for_target(kind, text), text)
    await api.send_menu(http, chat_id, settings.banner,
                        ui.reason_caption(), ui.REASON_BUTTONS)


async def bind_channel(chat_id: int, title: str) -> None:
    """Bind once, retire the static link, tell the operator."""
    if http is None:
        return
    binding.bind(chat_id, title)
    log.info("channel bound: %s (%s)", title, chat_id)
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
    if binding.channel_id() is None:
        await bind_channel(chat_id, title)
    else:
        log.info("channel post in %s (%s)", title, chat_id)


async def start_monitor(chat_id: int, target: str, kind: str) -> None:
    if http is None:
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


async def run_job(chat_id: int, target: str, kind: str, reason: str,
                  note: str = "") -> None:
    if http is None:
        return
    kind = report.kind_for_target(kind, target)

    total = pool.count()
    if total == 0:
        log.warning("report skipped for chat %s: empty session pool", chat_id)
        await api.call(http, "sendMessage", chat_id=chat_id,
                       text="⚠️ Обработка временно недоступна.", parse_mode="HTML")
        return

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

    state = {"done": 0, "finished": False}

    async def animate() -> None:
        frame = 0
        while not state["finished"]:
            await edit(ui.sending_caption(frame, state["done"], total))
            frame += 1
            await asyncio.sleep(1.2)

    async def on_step(done: int, count: int, _result: dict) -> None:
        state["done"] = done

    anim = asyncio.create_task(animate())
    try:
        async with session_lock:
            result = await report.run(pool, target, kind, reason, note, on_step)
            await start_monitor(chat_id, target, kind)
    finally:
        state["finished"] = True
        anim.cancel()

    label = report.REASON_LABELS.get(reason, "Другое")
    await edit(ui.summary_text(result, label))

    try:
        path = write_log(target, kind, reason, result,
                         detailed=chat_id in settings.admins)
        await api.send_document(http, chat_id, path, caption="📄 <b>Отчёт</b>")
    except Exception:
        log.exception("log delivery failed for chat %s", chat_id)


def write_log(target: str, kind: str, reason: str, result: dict,
              detailed: bool = False) -> Path:
    settings.logs_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = settings.logs_dir / f"report_{stamp}.txt"

    lines = [
        "ARCH V3 — отчёт об обработке",
        f"Время: {datetime.now():%d.%m.%Y %H:%M:%S}",
        f"Объект: {ui.TARGET_LABELS.get(kind, kind)}",
        f"Цель: {target}",
        f"Причина: {report.REASON_LABELS.get(reason, reason)}",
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

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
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
    if await permitted(user_id):
        if not await member_of_log_channel(user_id):
            await show_gate2(chat_id, message_id)
            return
        await settle_referral(user_id)
        if refs.active(user_id):
            await show_menu(chat_id, message_id)
        else:
            await show_ref(chat_id, user_id, message_id)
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

    if user_id in settings.admins and data.startswith(("admin:", "adm:")):
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        if data in ("admin:menu", "admin:stats"):
            await edit(ui.admin_caption(admin_stats()), ui.ADMIN_BUTTONS)
        elif data == "admin:monitors":
            await show_admin_monitors(chat_id, message_id)
        elif data in ("admin:grant", "admin:revoke", "admin:broadcast"):
            action = data.split(":", 1)[1]
            AWAIT_ADMIN[chat_id] = action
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
    if data == "gate:join":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await issue_invite(chat_id, user_id)
        return

    if data == "gate:check":
        ok = await permitted(user_id, refresh=True)
        await api.call(
            http, "answerCallbackQuery", callback_query_id=cb["id"],
            text="Доступ открыт." if ok else "Подписка пока не найдена.",
        )
        if ok:
            if not await member_of_log_channel(user_id, refresh=True):
                await show_gate2(chat_id, message_id)
                return
            await settle_referral(user_id)
            if refs.active(user_id):
                await show_menu(chat_id, message_id)
            else:
                await show_ref(chat_id, user_id, message_id)
        else:
            await show_gate(chat_id, message_id)
        return

    if data == "logate:join":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await issue_invite2(chat_id, user_id)
        return

    if data == "logate:check":
        ok = await member_of_log_channel(user_id, refresh=True)
        await api.call(
            http, "answerCallbackQuery", callback_query_id=cb["id"],
            text="Доступ открыт." if ok else "Подписка пока не найдена.",
        )
        if ok:
            await settle_referral(user_id)
            if refs.active(user_id):
                await show_menu(chat_id, message_id)
            else:
                await show_ref(chat_id, user_id, message_id)
        else:
            await show_gate2(chat_id, message_id)
        return

    if not await member_of_log_channel(user_id):
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await show_gate2(chat_id, message_id)
        return

    if data == "ref:check":
        count = refs.count(user_id)
        ready = refs.active(user_id)
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"],
                       text=ui.ref_answer(count, ready))
        if ready:
            await show_menu(chat_id, message_id)
        else:
            await show_ref(chat_id, user_id, message_id)
        return

    if data == "menu:profile":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        username = str(cb["from"].get("username") or "")
        channels = (
            ("✅" if await permitted(user_id) else "❌") + " / " +
            ("✅" if await member_of_log_channel(user_id) else "❌")
        )
        await edit(ui.profile_caption(user_id, username, refs.count(user_id),
                                      refs.active(user_id), channels,
                                      refs.link(user_id)), ui.PROFILE_BUTTONS)
        return

    if not refs.active(user_id):
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await show_ref(chat_id, user_id, message_id)
        return

    if data == "menu:start":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await edit(ui.category_caption(), ui.CATEGORY_BUTTONS)
        return

    if data == "menu:home":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        await edit(ui.menu_caption(), ui.BUTTONS)
        return

    if data == "cat:basic":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        CATEGORY[chat_id] = "basic"
        await edit(ui.target_caption(), ui.TARGET_BUTTONS)
        return

    if data == "cat:premium":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        CATEGORY[chat_id] = "premium"
        await edit(ui.premium_caption(), ui.TARGET_BUTTONS)
        return

    if data == "menu:targets":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        QUEUED.pop(chat_id, None)
        READY.pop(chat_id, None)
        AWAIT_NOTE.discard(chat_id)
        caption = (ui.premium_caption() if CATEGORY.get(chat_id) == "premium"
                   else ui.target_caption())
        await edit(caption, ui.TARGET_BUTTONS)
        return

    if data == "note:skip":
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        AWAIT_NOTE.discard(chat_id)
        entry = READY.pop(chat_id, None)
        if entry is None:
            return
        kind, target, reason = entry
        await run_job(chat_id, target, kind, reason)
        return

    if data.startswith("rep:"):
        kind = data[4:]
        if kind not in ui.TARGET_LABELS:
            return
        await api.call(http, "answerCallbackQuery", callback_query_id=cb["id"])
        QUEUED.pop(chat_id, None)
        READY.pop(chat_id, None)
        AWAIT_NOTE.discard(chat_id)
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
        await api.send_prompt(http, chat_id, ui.note_prompt(), ui.NOTE_BUTTONS)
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
    global http

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    if not settings.banner.exists():
        raise SystemExit(f"banner missing: {settings.banner}")
    settings.sessions_dir.mkdir(exist_ok=True)
    settings.logs_dir.mkdir(exist_ok=True)

    acquire_instance_lock()
    http = ClientSession(timeout=ClientTimeout(total=POLL_TIMEOUT + 30))

    me = await api.call(http, "getMe")
    refs.bind_username(me["username"])
    refs.purge()
    granted = len(refs.load().get("granted") or {})
    log.info("online as @%s (id %s), sessions: %s, channel: %s, logs: %s, refs: %s granted",
             me["username"], me["id"], pool.count(),
             binding.channel_id() or "not bound", settings.log_channel_id, granted)

    if binding.channel_id():
        try:
            await access.retire_legacy(http)
        except Exception:
            log.exception("legacy invite cleanup failed")

    poller = asyncio.create_task(poll_loop())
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
        poller.cancel()
        watcher.stop()
        watch_task.cancel()
        watcher._save()
        await http.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
