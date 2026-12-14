"""Conservative target availability monitoring.

Telegram lookup failures are not deletion evidence. Every probe returns one
of three verdicts: alive, gone or unknown. A notification needs two consecutive
rounds in which three distinct sessions that previously saw the target alive
all agree it is gone. One live answer cancels the verdict.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from contextlib import asynccontextmanager
from enum import Enum
from pathlib import Path

from pyrogram import Client
from pyrogram.enums import ChatType
from pyrogram.errors import (
    ChannelInvalid,
    ChannelPrivate,
    PeerIdInvalid,
    UsernameInvalid,
    UsernameNotOccupied,
)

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
MONITOR_STATE_VERSION = "2026-12-14-conservative-monitor-v4"

ACCESS_ERRORS = (PeerIdInvalid, ChannelInvalid, ChannelPrivate)
MISSING_USERNAME_ERRORS = (UsernameNotOccupied, UsernameInvalid)
LOOKUP_ERRORS = ACCESS_ERRORS + MISSING_USERNAME_ERRORS


class Verdict(str, Enum):
    ALIVE = "alive"
    GONE = "gone"
    UNKNOWN = "unknown"


def message_link(target: str) -> str:
    """Return a canonical link for a public or private Telegram message."""
    parts = [part for part in normalise(target).split("/") if part]
    if len(parts) < 2 or not parts[-1].isdigit():
        return ""
    msg_id = parts[-1]
    chat_ref = "/".join(parts[:-1])
    if chat_ref.startswith("c/") and chat_ref[2:].isdigit():
        return f"https://t.me/c/{chat_ref[2:]}/{msg_id}"
    if chat_ref == "c":
        return ""
    if chat_ref.lstrip("-").isdigit():
        internal = chat_ref[4:] if chat_ref.startswith("-100") else chat_ref.lstrip("-")
        return f"https://t.me/c/{internal}/{msg_id}"
    return f"https://t.me/{chat_ref}/{msg_id}"


def message_of(entry: dict) -> tuple[str, int] | None:
    """Return stored message coordinates, falling back to the original target."""
    stored = entry.get("msg")
    if isinstance(stored, dict):
        chat = str(stored.get("chat") or "")
        try:
            msg_id = int(stored.get("id"))
        except (TypeError, ValueError):
            msg_id = 0
        if chat and msg_id > 0:
            return chat, msg_id
    return message_reference(str(entry.get("target") or ""))


def gone_title(entry: dict) -> str:
    if message_of(entry) is not None:
        return "Сообщение удалено"
    return "Аккаунт удалён" if entry.get("kind") == "user" else "Канал удалён"


class TargetMonitor:
    def __init__(
        self,
        pool: SessionPool,
        path: Path,
        notify,
        lock: asyncio.Lock,
        canary: str = "",
    ) -> None:
        self.pool = pool
        self.path = path
        self.notify = notify
        self.lock = lock
        self.canary = normalise(canary)
        self.items: list[dict] = self._load()
        self._stop = asyncio.Event()
        self._turn = 0
        self._canary_ok = not bool(self.canary)
        self._canary_checked_at = 0.0

    def _load(self) -> list[dict]:
        data = state_store.read_json(
            self.path,
            list,
            expected=list,
            validator=lambda value: all(isinstance(item, dict) for item in value),
        )
        version_path = self.path.with_name("monitor_state_version.json")
        version = state_store.read_json(
            version_path,
            dict,
            expected=dict,
            validator=lambda value: isinstance(value.get("version"), str),
        )
        if version.get("version") != MONITOR_STATE_VERSION:
            if data:
                log.warning("resetting %d watches from the old monitor", len(data))
            data = []
            self._write(data)
            state_store.write_json(
                version_path,
                {"version": MONITOR_STATE_VERSION},
                expected=dict,
                validator=lambda value: isinstance(value.get("version"), str),
            )

        merged: list[dict] = []
        by_target: dict[str, dict] = {}
        changed = False
        for item in data:
            item.setdefault("seen_by", [])
            item.setdefault("gone_rounds", 0)
            item.setdefault("probe_status", Verdict.UNKNOWN.value)
            if not item.get("link"):
                recovered = message_link(str(item.get("target") or ""))
                if recovered:
                    item["link"] = recovered
                    changed = True
            key = normalise(str(item.get("target") or ""))
            existing = by_target.get(key) if key else None
            if existing is None:
                merged.append(item)
                if key:
                    by_target[key] = item
                continue
            subscribers = existing.setdefault("subscribers", [existing.get("chat_id")])
            for value in [item.get("chat_id"), *list(item.get("subscribers") or [])]:
                if value and value not in subscribers:
                    subscribers.append(value)
            seen_by = existing.setdefault("seen_by", [])
            for name in item.get("seen_by") or []:
                if name not in seen_by:
                    seen_by.append(name)
            for field in ("link", "msg", "owner", "owner_username"):
                if item.get(field) and not existing.get(field):
                    existing[field] = item[field]
            changed = True
        if changed or len(merged) != len(data):
            self._write(merged)
        return merged

    def _write(self, items: list[dict]) -> None:
        state_store.write_json(
            self.path,
            items,
            expected=list,
            validator=lambda value: all(isinstance(item, dict) for item in value),
        )

    def _save(self) -> None:
        self._write(self.items)

    def _ordered_names(self, limit: int | None = None) -> list[str]:
        names = self.pool.names()
        if not names:
            return []
        start = self._turn % len(names)
        ordered = names[start:] + names[:start]
        return ordered[:limit] if limit else ordered

    @asynccontextmanager
    async def _named_session(self, name: str):
        client: Client = self.pool.client(name)
        started = False
        try:
            await client.start()
            started = True
            yield client
        finally:
            if started:
                with contextlib.suppress(Exception):
                    await client.stop()

    @staticmethod
    def _owner_of(message) -> tuple[object, str] | tuple[None, None]:
        owner = message.from_user or message.sender_chat or message.chat
        if owner is None:
            return None, None
        if getattr(owner, "type", None) in (
            ChatType.CHANNEL,
            ChatType.SUPERGROUP,
            ChatType.GROUP,
        ):
            return owner, "channel"
        return owner, "user"

    async def _resolve_for_watch(self, client: Client, target: str, kind: str):
        if kind == "message":
            reference = message_reference(target)
            if reference is None:
                return None
            chat_ref, msg_id = reference
            message = await client.get_messages(chat_ref, msg_id)
            if message is None or getattr(message, "empty", False):
                return None
            owner, owner_kind = self._owner_of(message)
            if owner is None:
                return None
            return owner, owner_kind, {"chat": chat_ref, "id": msg_id}, message
        if kind in ("channel", "group"):
            owner = await client.get_chat(normalise(target))
            return owner, "channel", None, None
        owner = await client.get_users(normalise(target))
        return owner, "user", None, None

    async def watch(self, chat_id: int, target: str, kind: str) -> dict | None:
        kind = kind_for_target(kind, target)
        resolved = None
        session_name = ""
        for name in self._ordered_names():
            try:
                async with self._named_session(name) as client:
                    resolved = await asyncio.wait_for(
                        self._resolve_for_watch(client, target, kind),
                        timeout=CHECK_TIMEOUT,
                    )
            except Exception as exc:
                log.warning("watch registration skipped session %s: %s", name, exc)
                continue
            if resolved is not None:
                session_name = name
                break
        if resolved is None:
            return None

        owner, owner_kind, msg_ref, message = resolved
        username = getattr(owner, "username", None)
        label = f"@{username}" if username else (
            getattr(owner, "title", None)
            or getattr(owner, "first_name", None)
            or str(owner.id)
        )
        if msg_ref:
            title = getattr(getattr(message, "chat", None), "title", None)
            if title and title != label:
                label = f"{label} · {title}"

        link = message_link(target) if kind == "message" else ""
        key = normalise(target)
        for existing in self.items:
            if key and normalise(str(existing.get("target") or "")) == key:
                subscribers = existing.setdefault("subscribers", [existing.get("chat_id")])
                if chat_id not in subscribers:
                    subscribers.append(chat_id)
                seen_by = existing.setdefault("seen_by", [])
                if session_name and session_name not in seen_by:
                    seen_by.append(session_name)
                existing.update(
                    owner=owner.id,
                    owner_username=username or existing.get("owner_username", ""),
                    label=label,
                    gone_rounds=0,
                    probe_status=Verdict.ALIVE.value,
                )
                if link:
                    existing["link"] = link
                if msg_ref:
                    existing["msg"] = msg_ref
                self._save()
                return existing

        entry = {
            "chat_id": chat_id,
            "subscribers": [chat_id],
            "kind": owner_kind,
            "target": target,
            "owner": owner.id,
            "owner_username": username or "",
            "label": label,
            "seen_by": [session_name] if session_name else [],
            "gone_rounds": 0,
            "probe_status": Verdict.ALIVE.value,
        }
        if link:
            entry["link"] = link
        if msg_ref:
            entry["msg"] = msg_ref
        self.items.append(entry)
        self._save()
        log.info("monitoring %s for chat %s via %s", label, chat_id, session_name)
        return entry

    async def _probe_message(
        self, client: Client, entry: dict, session_name: str, chat: str, msg_id: int,
    ) -> Verdict:
        try:
            message = await client.get_messages(chat, msg_id)
        except LOOKUP_ERRORS:
            return Verdict.UNKNOWN
        except Exception as exc:
            log.debug("message probe failed for %s: %s", entry.get("label"), exc)
            return Verdict.UNKNOWN
        if message is not None and not getattr(message, "empty", False):
            return Verdict.ALIVE
        if session_name not in set(entry.get("seen_by") or []):
            return Verdict.UNKNOWN
        try:
            await client.get_chat(chat)
        except Exception:
            return Verdict.UNKNOWN
        return Verdict.GONE

    async def _probe_user(
        self, client: Client, entry: dict, session_name: str,
    ) -> Verdict:
        owner = entry.get("owner")
        fallback = str(entry.get("owner_username") or "").strip().lstrip("@")
        username_missing = False
        username_deleted = False
        if fallback:
            try:
                by_username = await client.get_users(fallback)
                if by_username is not None and not getattr(by_username, "is_deleted", False):
                    return Verdict.ALIVE
                username_deleted = bool(getattr(by_username, "is_deleted", False))
            except MISSING_USERNAME_ERRORS:
                username_missing = True
            except Exception:
                pass
        try:
            user = await client.get_users(owner)
        except Exception:
            return Verdict.UNKNOWN
        if user is not None and not getattr(user, "is_deleted", False):
            return Verdict.ALIVE
        if session_name not in set(entry.get("seen_by") or []):
            return Verdict.UNKNOWN
        if fallback and not (username_missing or username_deleted):
            return Verdict.UNKNOWN
        return Verdict.GONE

    async def _probe_channel(
        self, client: Client, entry: dict, session_name: str,
    ) -> Verdict:
        owner = entry.get("owner")
        fallback = str(entry.get("owner_username") or "").strip().lstrip("@")
        username_missing = False
        if fallback:
            try:
                entity = await client.get_chat(fallback)
                if entity is not None:
                    return Verdict.ALIVE
            except MISSING_USERNAME_ERRORS:
                username_missing = True
            except Exception:
                pass
        try:
            entity = await client.get_chat(owner)
            if entity is not None:
                return Verdict.ALIVE
        except ChannelPrivate:
            return Verdict.UNKNOWN
        except (PeerIdInvalid, ChannelInvalid, UsernameNotOccupied, UsernameInvalid):
            if session_name not in set(entry.get("seen_by") or []):
                return Verdict.UNKNOWN
            if fallback and not username_missing:
                return Verdict.UNKNOWN
            return Verdict.GONE
        except Exception:
            return Verdict.UNKNOWN
        return Verdict.UNKNOWN

    async def _probe(self, client: Client, entry: dict, session_name: str) -> Verdict:
        found = message_of(entry)
        if found is not None:
            return await self._probe_message(client, entry, session_name, *found)
        if entry.get("kind") == "channel":
            return await self._probe_channel(client, entry, session_name)
        return await self._probe_user(client, entry, session_name)

    async def _safe_probe(
        self, client: Client, entry: dict, session_name: str,
    ) -> Verdict:
        try:
            return await asyncio.wait_for(
                self._probe(client, entry, session_name),
                timeout=CHECK_TIMEOUT,
            )
        except asyncio.TimeoutError:
            log.debug("monitor probe timed out for %s via %s", entry.get("label"), session_name)
        except Exception as exc:
            log.debug("monitor probe failed for %s via %s: %s", entry.get("label"), session_name, exc)
        return Verdict.UNKNOWN

    async def _refresh_canary(self, *, force: bool = False) -> bool:
        if not self.canary:
            self._canary_ok = True
            return True
        now = time.monotonic()
        if not force and now - self._canary_checked_at < CANARY_INTERVAL:
            return self._canary_ok
        self._canary_checked_at = now
        for name in self._ordered_names():
            try:
                async with self._named_session(name) as client:
                    user = await asyncio.wait_for(
                        client.get_users(self.canary), timeout=CHECK_TIMEOUT,
                    )
                if user is not None and not getattr(user, "is_deleted", False):
                    log.info("monitor canary @%s is alive via %s", self.canary, name)
                    self._canary_ok = True
                    return True
            except Exception as exc:
                log.debug("monitor canary probe failed via %s: %s", name, exc)
        self._canary_ok = False
        log.error("monitor canary @%s is not confirmed alive; notices are disabled", self.canary)
        return False

    async def _sweep(self) -> None:
        async with self.lock:
            await self._refresh_canary()
            if not self.items:
                return
            names = self._ordered_names(MAX_PROBE_SESSIONS)
            if not names:
                return
            self._turn = (self._turn + 1) % len(names)
            observations: dict[int, list[tuple[str, Verdict]]] = {
                id(entry): [] for entry in self.items
            }
            pending = list(self.items)
            changed = False

            for name in names:
                try:
                    async with self._named_session(name) as client:
                        for entry in list(pending):
                            verdict = await self._safe_probe(client, entry, name)
                            observations[id(entry)].append((name, verdict))
                            if verdict is Verdict.ALIVE:
                                seen_by = entry.setdefault("seen_by", [])
                                if name not in seen_by:
                                    seen_by.append(name)
                                    changed = True
                                pending.remove(entry)
                except Exception as exc:
                    log.warning("monitor session %s unavailable: %s", name, exc)

            candidates: list[dict] = []
            for entry in list(self.items):
                verdicts = observations[id(entry)]
                if any(verdict is Verdict.ALIVE for _, verdict in verdicts):
                    if entry.get("gone_rounds") or entry.get("probe_status") != Verdict.ALIVE.value:
                        changed = True
                    entry["gone_rounds"] = 0
                    entry["probe_status"] = Verdict.ALIVE.value
                    continue
                gone_by = {name for name, verdict in verdicts if verdict is Verdict.GONE}
                if len(gone_by) >= CONFIRM_SESSIONS:
                    entry["gone_rounds"] = int(entry.get("gone_rounds") or 0) + 1
                    entry["probe_status"] = "suspect"
                    entry["gone_by"] = sorted(gone_by)
                    changed = True
                    if entry["gone_rounds"] >= CONFIRM_ROUNDS:
                        candidates.append(entry)
                else:
                    if entry.get("gone_rounds") or entry.get("probe_status") != Verdict.UNKNOWN.value:
                        changed = True
                    entry["gone_rounds"] = 0
                    entry["probe_status"] = Verdict.UNKNOWN.value
                    entry.pop("gone_by", None)

            if not self._canary_ok:
                for entry in candidates:
                    entry["gone_rounds"] = 1
                candidates = []
                changed = True

            notified = 0
            for entry in candidates:
                if notified >= MAX_NOTICES_PER_SWEEP:
                    entry["gone_rounds"] = 1
                    continue
                try:
                    await self.notify(entry)
                except Exception:
                    log.exception("monitor notice failed for %s; watch retained", entry.get("label"))
                    entry["gone_rounds"] = 1
                    changed = True
                    continue
                if entry in self.items:
                    self.items.remove(entry)
                notified += 1
                changed = True
                log.info("confirmed target gone: %s", entry.get("label"))

            if changed:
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
                await asyncio.wait_for(self._stop.wait(), timeout=CHECK_INTERVAL)
            except asyncio.TimeoutError:
                pass

    def stop(self) -> None:
        self._stop.set()
