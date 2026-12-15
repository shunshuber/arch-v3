"""Read-only availability monitoring for registered Telegram objects.

A missing username or an access error never proves deletion. Notifications
require repeated explicit observations from sessions that previously saw the
object. The monitor never submits reports.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import time
from contextlib import asynccontextmanager
from enum import Enum
from pathlib import Path

from pyrogram.errors import ChannelPrivate, PeerIdInvalid

from report import SessionPool, kind_for_target, message_reference, normalise
import state_store

log = logging.getLogger("monitor")

CHECK_INTERVAL = 30
CHECK_TIMEOUT = 8.0
CONFIRM_SESSIONS = 3
CONFIRM_ROUNDS = 2
MAX_PROBE_SESSIONS = 6
MAX_NOTICES_PER_SWEEP = 5
CANARY_INTERVAL = 300
MONITOR_STATE_VERSION = "availability-v5"


class Verdict(str, Enum):
    ALIVE = "alive"
    GONE = "gone"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


def message_link(target: str) -> str:
    ref = message_reference(target)
    if ref is None:
        return ""
    chat, msg_id = ref
    if msg_id <= 0:
        return ""
    if chat.startswith("-100") and chat[4:].isdigit():
        return f"https://t.me/c/{chat[4:]}/{msg_id}"
    if chat.isalnum() or "_" in chat:
        return f"https://t.me/{chat}/{msg_id}"
    return ""


def message_of(entry: dict) -> tuple[str, int] | None:
    stored = entry.get("msg")
    if isinstance(stored, dict):
        try:
            chat = str(stored.get("chat") or "")
            msg_id = int(stored.get("id") or 0)
        except (TypeError, ValueError):
            return None
        if chat and msg_id > 0:
            return chat, msg_id
    ref = message_reference(str(entry.get("target") or ""))
    return ref if ref and ref[1] > 0 else None


def gone_title(entry: dict) -> str:
    if message_of(entry):
        return "Сообщение больше недоступно"
    return "Аккаунт удалён" if entry.get("kind") == "user" else "Объект больше недоступен"


def _strings(value) -> list[str]:
    return list(dict.fromkeys(x for x in value if isinstance(x, str) and x)) \
        if isinstance(value, list) else []


def _rounds(value) -> int:
    return value if type(value) is int and 0 <= value <= CONFIRM_ROUNDS else 0


def _peer_ref(value: str):
    return int(value) if value.lstrip("-").isdigit() else value


class TargetMonitor:
    def __init__(self, pool: SessionPool, path: Path, notify,
                 lock: asyncio.Lock, canary: str = "") -> None:
        self.pool = pool
        self.path = path
        self.notify = notify
        self.lock = lock
        self.canary = normalise(canary)
        self._stop = asyncio.Event()
        self._turn = 0
        self._canary_ok = not bool(self.canary)
        self._canary_checked_at = float("-inf")
        self.items = self._load()

    def _load(self) -> list[dict]:
        data = state_store.read_json(
            self.path, list, expected=list,
            validator=lambda v: all(isinstance(item, dict) for item in v),
        )
        version_path = self.path.with_name("monitor_state_version.json")
        version = state_store.read_json(
            version_path, dict, validator=lambda v: isinstance(v.get("version"), str),
        )
        migrate = version.get("version") != MONITOR_STATE_VERSION
        merged: dict[str, dict] = {}
        for original in data:
            item = dict(original)
            target = str(item.get("target") or "").strip()
            key = normalise(target)
            if not key:
                log.warning("skipping watch without target")
                continue
            item["target"] = target
            item["seen_by"] = _strings(item.get("seen_by"))
            subscribers = item.get("subscribers")
            if not isinstance(subscribers, list):
                subscribers = []
            item["subscribers"] = list(dict.fromkeys(
                x for x in [item.get("chat_id"), *subscribers]
                if type(x) is int and x != 0
            ))
            item["gone_rounds"] = 0 if migrate else _rounds(item.get("gone_rounds"))
            retry_at = item.get("notice_retry_at")
            if not isinstance(retry_at, (int, float)) or not 0 <= retry_at < 10**12:
                item.pop("notice_retry_at", None)
            if migrate:
                item["probe_status"] = Verdict.UNKNOWN.value
                item.pop("gone_by", None)
            else:
                item.setdefault("probe_status", Verdict.UNKNOWN.value)
            item.setdefault("link", message_link(target))
            if key in merged:
                existing = merged[key]
                existing["subscribers"] = list(dict.fromkeys(
                    existing["subscribers"] + item["subscribers"]))
                existing["seen_by"] = _strings(existing["seen_by"] + item["seen_by"])
                for field in ("msg", "owner", "owner_username", "link"):
                    if item.get(field) and not existing.get(field):
                        existing[field] = item[field]
            else:
                merged[key] = item
        items = list(merged.values())
        if items != data:
            self._write(items)
        if migrate:
            state_store.write_json(version_path, {"version": MONITOR_STATE_VERSION})
        return items

    def _write(self, items: list[dict]) -> None:
        state_store.write_json(self.path, items, expected=list,
                               validator=lambda v: all(isinstance(x, dict) for x in v))

    def _save(self) -> None:
        self._write(self.items)

    def _ordered_names(self, limit: int | None = None) -> list[str]:
        names = list(dict.fromkeys(self.pool.names()))
        if not names:
            return []
        start = self._turn % len(names)
        ordered = names[start:] + names[:start]
        return ordered[:limit] if limit is not None else ordered

    @asynccontextmanager
    async def _named_session(self, name: str):
        # The same SQLite session files are used by the report engine.
        async with self.lock:
            client = self.pool.client(name)
            try:
                authorized = await asyncio.wait_for(client.connect(), CHECK_TIMEOUT)
                if not authorized:
                    raise RuntimeError("monitor session is not authorized")
                yield client
            finally:
                if getattr(client, "is_connected", False):
                    try:
                        await asyncio.wait_for(client.disconnect(), CHECK_TIMEOUT)
                    except Exception:
                        log.warning("could not stop monitor session %s", name)

    @staticmethod
    def _owner_of(message):
        return (getattr(message, "from_user", None)
                or getattr(message, "sender_chat", None)
                or getattr(message, "chat", None))

    async def _resolve_for_watch(self, client, target: str, kind: str):
        if kind == "message":
            ref = message_reference(target)
            if not ref or ref[1] <= 0:
                return None
            chat, msg_id = ref
            peer = _peer_ref(chat)
            message = await client.get_messages(peer, msg_id)
            if not message or getattr(message, "empty", False):
                return None
            owner = self._owner_of(message)
            if owner is None:
                return None
            room = getattr(message, "chat", None)
            chat_id = getattr(room, "id", None)
            return owner, "message", {
                "chat": chat_id or chat, "id": msg_id,
                "username": getattr(room, "username", None) or "",
            }, message
        if kind in ("channel", "group"):
            owner = await client.get_chat(_peer_ref(normalise(target)))
            return (owner, "channel", None, None) if owner else None
        owner = await client.get_users(_peer_ref(normalise(target)))
        return (owner, "user", None, None) if owner else None

    async def watch(self, chat_id: int, target: str, kind: str) -> dict | None:
        kind = kind_for_target(kind, target)
        if kind not in ("message", "channel", "group", "user", "bot"):
            return None
        key = normalise(target)
        if not key:
            return None
        resolved = None
        name_seen = ""
        for name in self._ordered_names():
            try:
                async with self._named_session(name) as client:
                    resolved = await asyncio.wait_for(
                        self._resolve_for_watch(client, target, kind), CHECK_TIMEOUT)
            except Exception as exc:
                log.debug("watch resolution failed via %s: %s", name, type(exc).__name__)
                continue
            if resolved:
                name_seen = name
                break
        if not resolved:
            return None
        owner, owner_kind, msg_ref, message = resolved
        username = getattr(owner, "username", None)
        label = (f"@{username}" if username else
                 getattr(owner, "title", None) or getattr(owner, "first_name", None)
                 or str(owner.id))
        link = message_link(target) if kind == "message" else ""
        for entry in self.items:
            if normalise(str(entry.get("target") or "")) == key:
                if entry.get("owner") and entry["owner"] != owner.id:
                    log.warning("refusing to rebind a watch to a different owner")
                    return None
                subscribers = entry.setdefault("subscribers", [])
                if chat_id not in subscribers:
                    subscribers.append(chat_id)
                seen = entry.setdefault("seen_by", [])
                if name_seen not in seen:
                    seen.append(name_seen)
                entry.update(owner=owner.id, owner_username=username or "",
                             label=label, gone_rounds=0,
                             probe_status=Verdict.ALIVE.value)
                if msg_ref:
                    entry["msg"] = msg_ref
                entry.pop("notified_ids", None)
                entry.pop("notice_retry_at", None)
                entry.pop("notice_failures", None)
                self._save()
                return entry
        entry = {
            "chat_id": chat_id, "subscribers": [chat_id], "kind": owner_kind,
            "target": target, "owner": owner.id, "owner_username": username or "",
            "label": label, "seen_by": [name_seen], "gone_rounds": 0,
            "probe_status": Verdict.ALIVE.value,
        }
        if msg_ref:
            entry["msg"] = msg_ref
        if link:
            entry["link"] = link
        self.items.append(entry)
        self._save()
        return entry

    async def _probe_message(self, client, entry: dict, session_name: str,
                             chat: str, msg_id: int) -> Verdict:
        try:
            peer = _peer_ref(chat)
            room = None
            try:
                message = await client.get_messages(peer, msg_id)
            except PeerIdInvalid:
                stored = entry.get("msg")
                alias = stored.get("username") if isinstance(stored, dict) else None
                if not isinstance(peer, int) or not alias:
                    raise
                room = await client.get_chat(alias)
                if getattr(room, "id", None) != peer:
                    return Verdict.UNKNOWN
                message = await client.get_messages(alias, msg_id)
            if message is None:
                return Verdict.UNKNOWN
            if not getattr(message, "empty", False):
                return Verdict.ALIVE
            if session_name not in entry.get("seen_by", []):
                return Verdict.UNKNOWN
            # Empty messages are meaningful only when the chat remains accessible.
            if room is None:
                room = await client.get_chat(peer)
            if room is not None:
                return Verdict.GONE
        except ChannelPrivate:
            return (Verdict.UNAVAILABLE if session_name in entry.get("seen_by", [])
                    else Verdict.UNKNOWN)
        except Exception as exc:
            log.debug("message probe failed: %s", type(exc).__name__)
        return Verdict.UNKNOWN

    async def _probe_user(self, client, entry: dict, session_name: str) -> Verdict:
        owner = entry.get("owner")
        if not owner:
            return Verdict.UNKNOWN
        try:
            try:
                user = await client.get_users(owner)
            except PeerIdInvalid:
                alias = entry.get("owner_username")
                if not alias:
                    raise
                user = await client.get_users(alias)
            if user is None or getattr(user, "id", None) != owner:
                return Verdict.UNKNOWN
            if not getattr(user, "is_deleted", False):
                return Verdict.ALIVE
            if session_name in entry.get("seen_by", []):
                return Verdict.GONE
        except Exception as exc:
            log.debug("user probe failed: %s", type(exc).__name__)
        return Verdict.UNKNOWN

    async def _probe_channel(self, client, entry: dict, session_name: str) -> Verdict:
        owner = entry.get("owner")
        if not owner:
            return Verdict.UNKNOWN
        try:
            try:
                chat = await client.get_chat(owner)
            except PeerIdInvalid:
                alias = entry.get("owner_username")
                if not alias:
                    raise
                chat = await client.get_chat(alias)
            if chat is not None and getattr(chat, "id", None) == owner:
                return Verdict.ALIVE
        except ChannelPrivate:
            return (Verdict.UNAVAILABLE if session_name in entry.get("seen_by", [])
                    else Verdict.UNKNOWN)
        except Exception as exc:
            log.debug("chat probe failed: %s", type(exc).__name__)
        # Private chats and invalid peer IDs can also mean loss of access.
        return Verdict.UNKNOWN

    async def _probe(self, client, entry: dict, session_name: str) -> Verdict:
        ref = message_of(entry)
        if ref:
            return await self._probe_message(client, entry, session_name, *ref)
        if entry.get("kind") == "channel":
            return await self._probe_channel(client, entry, session_name)
        return await self._probe_user(client, entry, session_name)

    async def _safe_probe(self, client, entry: dict, session_name: str) -> Verdict:
        try:
            return await asyncio.wait_for(self._probe(client, entry, session_name), CHECK_TIMEOUT)
        except Exception as exc:
            log.debug("probe failed via %s: %s", session_name, type(exc).__name__)
            return Verdict.UNKNOWN

    async def _refresh_canary(self, *, force: bool = False) -> bool:
        if not self.canary:
            self._canary_ok = True
            return True
        now = time.monotonic()
        if not force and now - self._canary_checked_at < CANARY_INTERVAL:
            return self._canary_ok
        self._canary_checked_at = now
        self._canary_ok = False
        for name in self._ordered_names(MAX_PROBE_SESSIONS):
            try:
                async with self._named_session(name) as client:
                    user = await asyncio.wait_for(client.get_users(self.canary), CHECK_TIMEOUT)
                if user and not getattr(user, "is_deleted", False):
                    self._canary_ok = True
                    return True
            except Exception as exc:
                log.debug("canary failed via %s: %s", name, type(exc).__name__)
        log.warning("canary unavailable; suppressing notices")
        return False

    async def _sweep(self) -> None:
        if not self.items:
            return
        canary_ok = await self._refresh_canary()
        names = self._ordered_names(MAX_PROBE_SESSIONS)
        before = copy.deepcopy(self.items)
        if not names:
            for entry in self.items:
                entry["gone_rounds"] = 0
                entry["probe_status"] = Verdict.UNKNOWN.value
                entry.pop("gone_by", None)
            if self.items != before:
                self._save()
            return
        self._turn += 1
        snapshot = list(self.items)
        observations = {id(entry): [] for entry in snapshot}
        for name in names:
            try:
                async with self._named_session(name) as client:
                    for entry in snapshot:
                        if not any(item is entry for item in self.items):
                            continue
                        verdict = await self._safe_probe(client, entry, name)
                        observations[id(entry)].append((name, verdict))
            except Exception as exc:
                log.debug("session %s unavailable: %s", name, type(exc).__name__)

        candidates = []
        for entry in snapshot:
            if not any(item is entry for item in self.items):
                continue
            votes = observations[id(entry)]
            seen = set(entry.get("seen_by") or [])
            live = {name for name, verdict in votes if verdict is Verdict.ALIVE}
            gone = {name for name, verdict in votes
                    if verdict in (Verdict.GONE, Verdict.UNAVAILABLE) and name in seen}
            entry["seen_by"] = sorted(seen | live)
            if live:
                entry["gone_rounds"] = 0
                entry["probe_status"] = Verdict.ALIVE.value
                entry.pop("gone_by", None)
                entry.pop("notified_ids", None)
                entry.pop("notice_retry_at", None)
                entry.pop("notice_failures", None)
            elif canary_ok and len(gone) >= CONFIRM_SESSIONS:
                entry["gone_rounds"] = min(CONFIRM_ROUNDS, _rounds(entry.get("gone_rounds")) + 1)
                entry["probe_status"] = "suspect"
                entry["gone_by"] = sorted(gone)
                if entry["gone_rounds"] >= CONFIRM_ROUNDS:
                    candidates.append(entry)
            else:
                entry["gone_rounds"] = 0
                entry["probe_status"] = Verdict.UNKNOWN.value
                entry.pop("gone_by", None)

        # Persist observations before sending, including after a partial delivery.
        if self.items != before:
            self._save()
        ready = [entry for entry in candidates
                 if float(entry.get("notice_retry_at") or 0) <= time.time()]
        for entry in ready[:MAX_NOTICES_PER_SWEEP]:
            if not any(item is entry for item in self.items):
                continue
            try:
                await self.notify(entry)
            except Exception:
                log.exception("notice failed for %s; retaining watch", entry.get("label"))
                failures = entry.get("notice_failures", 0)
                failures = failures if type(failures) is int and 0 <= failures < 10 else 0
                entry["notice_failures"] = failures + 1
                entry["notice_retry_at"] = time.time() + min(3600, 30 * 2 ** failures)
                self._save()
                continue
            self.items[:] = [item for item in self.items if item is not entry]
            self._save()

    async def loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self._sweep()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("monitor sweep failed")
            try:
                await asyncio.wait_for(self._stop.wait(), CHECK_INTERVAL)
            except asyncio.TimeoutError:
                pass

    def stop(self) -> None:
        self._stop.set()
