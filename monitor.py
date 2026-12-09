"""Post-report monitoring: watch the reported target until it disappears.

A message target is resolved to its owner (sender or channel), every other
kind is watched as-is. The check runs one session at a time, under the same
lock as reporting, so a session file is never opened by two clients at once.
Two consecutive "gone" answers are required before the notice goes out —
a single failed lookup (flood, network, cache miss) must not raise a false
alarm.
"""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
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

from report import SessionPool, kind_for_target, normalise

log = logging.getLogger("monitor")

CHECK_INTERVAL = 300
GONE_ERRORS = (
    UsernameNotOccupied,
    UsernameInvalid,
    PeerIdInvalid,
    ChannelInvalid,
    ChannelPrivate,
)


def message_link(target: str) -> str:
    """Canonical t.me link for a message target, "" when it cannot be built.

    Accepted: t.me/<name>/<id>, <name>/<id>, t.me/c/<internal>/<id> and
    -100<internal>/<id>. The link is what turns the notice's nickname into a
    clickable reference to the exact post.
    """
    parts = [part for part in normalise(target).split("/") if part]
    if len(parts) < 2 or not parts[-1].isdigit():
        return ""
    msg_id = parts[-1]
    chat_ref = "/".join(parts[:-1])
    if chat_ref.startswith("c/") and chat_ref[2:].isdigit():
        return f"https://t.me/c/{chat_ref[2:]}/{msg_id}"
    if chat_ref == "c":
        return ""      # t.me/c/<id> without a message id is not a message link
    if chat_ref.lstrip("-").isdigit():
        internal = chat_ref[4:] if chat_ref.startswith("-100") else chat_ref.lstrip("-")
        return f"https://t.me/c/{internal}/{msg_id}"
    return f"https://t.me/{chat_ref}/{msg_id}"


class TargetMonitor:
    def __init__(
        self,
        pool: SessionPool,
        path: Path,
        notify,
        lock: asyncio.Lock,
    ) -> None:
        self.pool = pool
        self.path = path
        self.notify = notify
        self.lock = lock
        self.items: list[dict] = self._load()
        self._stop = asyncio.Event()

    def _load(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            items = [item for item in data if isinstance(item, dict)]
        except Exception:
            log.warning("monitors file is unreadable, starting empty")
            return []
        # entries saved before the link feature have no "link" field. Recover
        # it from the stored target on startup, so an old watch still produces
        # a clickable nickname when the target disappears.
        changed = False
        for item in items:
            if not item.get("link"):
                recovered = message_link(str(item.get("target") or ""))
                if recovered:
                    item["link"] = recovered
                    changed = True
        # one target = one watch entry. Several users can subscribe to it, but
        # only one notice goes out when it disappears.
        merged: list[dict] = []
        by_target: dict[str, dict] = {}
        for item in items:
            key = normalise(str(item.get("target") or ""))
            existing = by_target.get(key) if key else None
            if existing is None:
                merged.append(item)
                if key:
                    by_target[key] = item
                continue
            subscribers = existing.setdefault("subscribers",
                                              [existing.get("chat_id")])
            for value in [item.get("chat_id")] + list(item.get("subscribers") or []):
                if value and value not in subscribers:
                    subscribers.append(value)
                    changed = True
            if item.get("link") and not existing.get("link"):
                existing["link"] = item["link"]
                changed = True
            existing["hits"] = max(int(existing.get("hits") or 0),
                                   int(item.get("hits") or 0))
            changed = True
        if len(merged) != len(items):
            changed = True
        if changed:
            self._write(merged)
        return merged

    def _write(self, items: list[dict]) -> None:
        try:
            self.path.write_text(
                json.dumps(items, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            log.exception("monitors file write failed")

    def _save(self) -> None:
        self._write(self.items)

    @asynccontextmanager
    async def _session(self):
        names = self.pool.names()
        if not names:
            yield None
            return
        client: Client = self.pool.client(names[0])
        await client.start()
        try:
            yield client
        finally:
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

    async def watch(self, chat_id: int, target: str, kind: str) -> dict | None:
        kind = kind_for_target(kind, target)
        link = message_link(target) if kind == "message" else ""
        if kind == "message" and not link:
            log.warning("message target without a link: %r", target)
        async with self._session() as client:
            if client is None:
                return None

            if kind == "message":
                chat_ref, _, msg_id = normalise(target).partition("/")
                if not msg_id.isdigit():
                    return None
                message = await client.get_messages(chat_ref, int(msg_id))
                owner, owner_kind = self._owner_of(message) if message else (None, None)
                if owner is None:
                    return None
            elif kind in ("channel", "group"):
                owner, owner_kind = await client.get_chat(normalise(target)), "channel"
            else:
                owner, owner_kind = await client.get_users(normalise(target)), "user"

        username = getattr(owner, "username", None)
        label = (
            f"@{username}"
            if username
            else (
                getattr(owner, "title", None)
                or getattr(owner, "first_name", None)
                or str(owner.id)
            )
        )
        ref = username or owner.id

        key = normalise(target)
        for existing in self.items:
            if (key and normalise(str(existing.get("target") or "")) == key):
                subscribers = existing.setdefault("subscribers",
                                                  [existing.get("chat_id")])
                if chat_id not in subscribers:
                    subscribers.append(chat_id)
                if link and not existing.get("link"):
                    existing["link"] = link
                self._save()
                log.info("monitoring %s: subscriber %s added", label, chat_id)
                return existing

        entry = {
            "chat_id": chat_id,
            "subscribers": [chat_id],
            "kind": owner_kind,
            "target": target,
            "owner": ref,
            "label": label,
            "hits": 0,
        }
        if link:
            entry["link"] = link
        self.items.append(entry)
        self._save()
        log.info("monitoring %s for chat %s", label, chat_id)
        return entry

    async def _gone(self, client: Client, entry: dict) -> bool:
        try:
            if entry["kind"] == "channel":
                await client.get_chat(entry["owner"])
                return False
            user = await client.get_users(entry["owner"])
            return bool(getattr(user, "is_deleted", False))
        except GONE_ERRORS:
            return True
        except Exception as exc:
            log.debug("check skipped for %s: %s", entry["label"], exc)
            return False

    async def _sweep(self) -> None:
        if not self.items:
            return
        async with self.lock:
            if not self.items:
                return
            async with self._session() as client:
                if client is None:
                    return
                changed = False
                for entry in list(self.items):
                    if await self._gone(client, entry):
                        entry["hits"] = entry.get("hits", 0) + 1
                        changed = True
                        if entry["hits"] >= 2:
                            try:
                                await self.notify(entry)
                            except Exception:
                                log.exception("notice failed for %s", entry["label"])
                            self.items.remove(entry)
                            log.info("target gone: %s", entry["label"])
                    elif entry.get("hits"):
                        entry["hits"] = 0
                        changed = True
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
