"""Post-report monitoring: watch the reported target until it disappears.

A message target is resolved to its owner (sender or channel), every other
kind is watched as-is. The check runs one session at a time, under the same
lock as reporting, so a session file is never opened by two clients at once.
Two consecutive "gone" answers are required before the notice goes out —
a single failed lookup (flood, network, cache miss) must not raise a false
alarm.

A missing *message* is checked as a message, never as its author's account:
a deleted account does not delete the posts it left behind, and an account
that one session cannot resolve is not a deleted account. Anything that looks
like a permissions problem (banned from the chat, peer not cached) is read as
"cannot see", not "does not exist". The final answer before a notice is
confirmed by a second account from the pool.
"""
from __future__ import annotations

import asyncio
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

from report import SessionPool, kind_for_target, message_reference, normalise
import state_store

log = logging.getLogger("monitor")

CHECK_INTERVAL = 1
CHECK_TIMEOUT = 0.8
CONFIRM_SESSIONS = 3
# Increment when a deployment must invalidate all watches created by an older
# monitor implementation. New watches created after that deployment are kept.
MONITOR_STATE_VERSION = "2026-12-14-reset-all-watches-v3"
GONE_ERRORS = (
    UsernameNotOccupied,
    UsernameInvalid,
    PeerIdInvalid,
    ChannelInvalid,
    ChannelPrivate,
)
# errors that mean this account cannot reach the peer, not that it is deleted
ACCESS_ERRORS = (PeerIdInvalid, ChannelInvalid, ChannelPrivate)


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


def message_of(entry: dict) -> tuple[str, int] | None:
    """Coordinates of the watched post: stored ones, else parsed from target."""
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
    """What exactly is gone — a post, an account or a channel."""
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
    ) -> None:
        self.pool = pool
        self.path = path
        self.notify = notify
        self.lock = lock
        self.items: list[dict] = self._load()
        self._stop = asyncio.Event()
        # rotates the account used for checks, so one session that cannot reach
        # a chat does not make every sweep lie the same way
        self._turn = 0
        self._sweep_count = 0

    def _load(self) -> list[dict]:
        data = state_store.read_json(
            self.path,
            list,
            expected=list,
            validator=lambda value: all(isinstance(item, dict)
                                        for item in value),
        )
        version_path = self.path.with_name("monitor_state_version.json")
        version = state_store.read_json(
            version_path,
            dict,
            expected=dict,
            validator=lambda value: isinstance(value.get("version"), str),
        )
        if version.get("version") != MONITOR_STATE_VERSION:
            # The old monitor already emitted false deletion notices. Do not
            # carry those watches into the fixed implementation; registrations
            # received after this boot are written with the new version.
            if data:
                log.warning("resetting %d stale monitor entries", len(data))
            data = []
            state_store.write_json(
                self.path,
                data,
                expected=list,
                validator=lambda value: all(isinstance(item, dict)
                                            for item in value),
            )
            state_store.write_json(
                version_path,
                {"version": MONITOR_STATE_VERSION},
                expected=dict,
                validator=lambda value: isinstance(value.get("version"), str),
            )
        items = list(data)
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
            if item.get("msg") and not existing.get("msg"):
                existing["msg"] = item["msg"]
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
        state_store.write_json(
            self.path,
            items,
            expected=list,
            validator=lambda value: all(isinstance(item, dict)
                                        for item in value),
        )

    def _save(self) -> None:
        self._write(self.items)

    @asynccontextmanager
    async def _session(self, offset: int = 0):
        names = self.pool.names()
        if not names:
            yield None
            return
        name = names[(self._turn + offset) % len(names)]
        client: Client = self.pool.client(name)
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
        msg_ref: dict | None = None
        message = None
        async with self._session() as client:
            if client is None:
                return None

            if kind == "message":
                reference = message_reference(target)
                if reference is None:
                    return None
                chat_ref, msg_id = reference
                message = await client.get_messages(chat_ref, msg_id)
                owner, owner_kind = self._owner_of(message) if message else (None, None)
                if owner is None:
                    return None
                # the reported object is the post, not the account that wrote it
                msg_ref = {"chat": chat_ref, "id": msg_id}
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
        if msg_ref:
            # a post inside a group belongs to both: name the author and the chat
            title = getattr(getattr(message, "chat", None), "title", None)
            if title and title != label:
                label = f"{label} · {title}"
        # A username can disappear on rename or deletion.  Monitoring must use
        # the stable numeric peer id and keep the username only as a label.
        ref = owner.id

        key = normalise(target)
        for existing in self.items:
            if (key and normalise(str(existing.get("target") or "")) == key):
                subscribers = existing.setdefault("subscribers",
                                                  [existing.get("chat_id")])
                if chat_id not in subscribers:
                    subscribers.append(chat_id)
                if link and not existing.get("link"):
                    existing["link"] = link
                if msg_ref and not existing.get("msg"):
                    existing["msg"] = msg_ref
                if getattr(owner, "id", None) is not None:
                    existing["owner"] = owner.id
                if username:
                    existing["owner_username"] = username
                self._save()
                log.info("monitoring %s: subscriber %s added", label, chat_id)
                return existing

        entry = {
            "chat_id": chat_id,
            "subscribers": [chat_id],
            "kind": owner_kind,
            "target": target,
            "owner": ref,
            "owner_username": username or "",
            "label": label,
            "hits": 0,
        }
        if link:
            entry["link"] = link
        if msg_ref:
            entry["msg"] = msg_ref
        self.items.append(entry)
        self._save()
        log.info("monitoring %s for chat %s", label, chat_id)
        return entry

    @staticmethod
    def _message_of(entry: dict) -> tuple[str, int] | None:
        """Coordinates of the watched post: stored ones, else parsed from target."""
        return message_of(entry)

    async def _message_gone(self, client: Client, entry: dict,
                            chat: str, msg_id: int) -> bool:
        try:
            message = await client.get_messages(chat, msg_id)
        except ACCESS_ERRORS:
            # the account cannot read the chat - nothing is proven by that
            log.debug("message check blocked for %s", entry.get("label"))
            return False
        except (UsernameNotOccupied, UsernameInvalid):
            # username renamed/unresolvable is not proof the post was deleted
            log.debug("message check unresolved for %s", entry.get("label"))
            return False
        except Exception as exc:
            log.debug("message check skipped for %s: %s", entry.get("label"), exc)
            return False
        # the post is still there: whatever happened to its author, the target lives
        if message is None:
            return True
        # Pyrogram can return an empty message object for deleted messages
        if getattr(message, "empty", False):
            return True
        return False

    async def _owner_gone(self, client: Client, entry: dict) -> bool:
        fallback = str(entry.get("owner_username") or "").strip().lstrip("@")
        if entry.get("kind") == "channel":
            try:
                entity = await client.get_chat(entry["owner"])
                if not str(entry.get("owner") or "").lstrip("-").isdigit() \
                        and getattr(entity, "id", None) is not None:
                    entry["owner_username"] = str(entry["owner"]).lstrip("@")
                    entry["owner"] = entity.id
                    self._save()
                return False
            except ACCESS_ERRORS:
                # Another session may not have the numeric peer cached yet.
                # Resolve the remembered username; a missing username agrees
                # with a deletion found by the session that owns the cache.
                if not fallback:
                    return False
                try:
                    await client.get_chat(fallback)
                    return False
                except (UsernameNotOccupied, UsernameInvalid):
                    return True
                except Exception:
                    return False
            except (UsernameNotOccupied, UsernameInvalid):
                # rename/unresolve is ambiguous; do not spam deletion notices
                log.debug("chat check unresolved for %s", entry.get("label"))
                return False
            except Exception as exc:
                log.debug("chat check skipped for %s: %s", entry.get("label"), exc)
                return False
        try:
            user = await client.get_users(entry["owner"])
        except ACCESS_ERRORS:
            if not fallback:
                return False
            try:
                await client.get_users(fallback)
                return False
            except (UsernameNotOccupied, UsernameInvalid):
                return True
            except Exception:
                return False
        except (UsernameNotOccupied, UsernameInvalid):
            # unresolved username is not proof of deletion
            log.debug("user check unresolved for %s", entry.get("label"))
            return False
        except Exception as exc:
            log.debug("user check skipped for %s: %s", entry.get("label"), exc)
            return False
        if (not str(entry.get("owner") or "").lstrip("-").isdigit()
                and getattr(user, "id", None) is not None):
            entry["owner_username"] = str(entry["owner"]).lstrip("@")
            entry["owner"] = user.id
            self._save()
        if not getattr(user, "is_deleted", False):
            return False
        # A stale numeric peer can be marked deleted in one session while the
        # account is still resolvable by its username. Never emit a deletion
        # notice until both stable identity lookups agree.
        if not fallback:
            return True
        try:
            by_username = await client.get_users(fallback)
        except (UsernameNotOccupied, UsernameInvalid, *ACCESS_ERRORS):
            return False
        except Exception as exc:
            log.debug("deleted-user confirmation skipped for %s: %s",
                      entry.get("label"), exc)
            return False
        if getattr(by_username, "id", None) != getattr(user, "id", None):
            # The username was reused or resolved to a different peer.
            return False
        return bool(getattr(by_username, "is_deleted", False))

    async def _gone(self, client: Client, entry: dict) -> bool:
        found = self._message_of(entry)
        if found is not None:
            return await self._message_gone(client, entry, *found)
        return await self._owner_gone(client, entry)

    async def _safe_gone(self, client: Client, entry: dict) -> bool:
        try:
            return await asyncio.wait_for(
                self._gone(client, entry), timeout=CHECK_TIMEOUT,
            )
        except asyncio.TimeoutError:
            log.debug("monitor check timed out for %s", entry.get("label"))
            return False

    async def _sweep(self) -> None:
        if not self.items:
            return
        async with self.lock:
            if not self.items:
                return
            names = self.pool.names()
            self._sweep_count += 1
            if self._sweep_count % 30 == 0:
                self._turn += 1
            changed = False
            suspects: list[dict] = []
            async with self._session() as client:
                if client is None:
                    return
                for entry in list(self.items):
                    if await self._safe_gone(client, entry):
                        entry["hits"] = int(entry.get("hits") or 0) + 1
                        changed = True
                        if entry["hits"] >= 2:
                            suspects.append(entry)
                    elif entry.get("hits"):
                        entry["hits"] = 0
                        changed = True
            # A restricted/dead session can consistently return a false
            # deletion. Require three distinct session files to agree before
            # any notice; with fewer sessions, fail closed and keep watching.
            if suspects and len(names) >= CONFIRM_SESSIONS:
                confirmed: list[dict] = []
                async with self._session(offset=1) as second:
                    if second is not None:
                        for entry in suspects:
                            if await self._safe_gone(second, entry):
                                confirmed.append(entry)
                            else:
                                entry["hits"] = 0
                                changed = True
                suspects = confirmed
                confirmed = []
                if suspects:
                    async with self._session(offset=2) as third:
                        if third is not None:
                            for entry in suspects:
                                if await self._safe_gone(third, entry):
                                    confirmed.append(entry)
                                else:
                                    entry["hits"] = 0
                                    changed = True
                suspects = confirmed
            elif suspects:
                # no three-session quorum available: do not send notices
                for entry in suspects:
                    entry["hits"] = 0
                    changed = True
                suspects = []

            # safety cap: never spam a burst of notices in one sweep
            notified = 0
            for entry in suspects:
                if entry.get("hits", 0) < 2:
                    continue
                if notified >= 5:
                    # keep remaining suspects for next sweep instead of bursting
                    entry["hits"] = 1
                    changed = True
                    continue
                try:
                    await self.notify(entry)
                except Exception:
                    log.exception("notice failed for %s", entry["label"])
                if entry in self.items:
                    self.items.remove(entry)
                changed = True
                notified += 1
                log.info("target gone: %s", entry["label"])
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
