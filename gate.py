"""Subscription gate for the private channel.

Membership is asked of the Bot API (the bot is an administrator there), so no
MTProto session is spent on it. Invites are single-use and live for a minute:
the bot creates one per user, hands it out, and revokes it on a timer whether
the user joined or not — a leaked link is dead a minute later.
"""
from __future__ import annotations

import asyncio
import logging
import time

from aiohttp import ClientSession

import binding
from botapi import BotAPI

log = logging.getLogger("gate")

INVITE_TTL = 60
CACHE_TTL = 30
MEMBER_STATES = {"creator", "administrator", "member"}


class Gate:
    def __init__(
        self,
        api: BotAPI,
        admins: tuple[int, ...],
        fixed_chat_id: int | None = None,
    ) -> None:
        self.api = api
        self.admins = set(admins)
        self.fixed = None if fixed_chat_id is None else int(fixed_chat_id)
        self._cache: dict[int, tuple[float, bool]] = {}
        self._issued: dict[int, str] = {}
        self._legacy_retired = False

    def _chat_id(self) -> int | None:
        return (self.fixed or None) if self.fixed is not None else binding.channel_id()

    def enabled(self) -> bool:
        return self._chat_id() is not None

    async def _status(self, session: ClientSession, user_id: int) -> str:
        cid = self._chat_id()
        if cid is None:
            return "member"
        try:
            member = await self.api.call(
                session, "getChatMember", chat_id=cid, user_id=user_id
            )
        except RuntimeError as exc:
            if "participant" in str(exc).lower():
                return "left"
            raise
        return member.get("status", "left")

    async def allowed(
        self, session: ClientSession, user_id: int, *, refresh: bool = False
    ) -> bool:
        if user_id in self.admins:
            return True
        # unbound channel means the gate cannot verify anything: fail closed
        if not self.enabled():
            return False
        now = time.monotonic()
        cached = self._cache.get(user_id)
        if cached and not refresh and now - cached[0] < CACHE_TTL:
            return cached[1]
        try:
            status = await self._status(session, user_id)
        except Exception as exc:
            log.warning("membership check failed for %s: %s", user_id, exc)
            return bool(cached and not refresh and now - cached[0] < CACHE_TTL and cached[1])
        ok = status in MEMBER_STATES
        self._cache[user_id] = (now, ok)
        return ok

    async def issue(self, session: ClientSession, user_id: int) -> str | None:
        cid = self._chat_id()
        if cid is None:
            return None
        old = self._issued.pop(user_id, None)
        if old:
            await self.revoke(session, old)
        try:
            link = await self.api.call(
                session,
                "createChatInviteLink",
                chat_id=cid,
                name=f"u{user_id}",
                expire_date=int(time.time()) + INVITE_TTL,
                member_limit=1,
                creates_join_request=False,
            )
        except Exception:
            log.exception("invite creation failed")
            return None
        self._issued[user_id] = link["invite_link"]
        log.info("invite issued for %s, ttl %ss", user_id, INVITE_TTL)
        return link["invite_link"]

    async def revoke(self, session: ClientSession, link: str) -> None:
        cid = self._chat_id()
        for user_id, known in list(self._issued.items()):
            if known == link:
                self._issued.pop(user_id, None)
        if cid is None:
            return
        try:
            await self.api.call(
                session, "revokeChatInviteLink", chat_id=cid, invite_link=link
            )
            log.info("invite revoked")
        except Exception as exc:
            log.info("invite revoke skipped: %s", exc)

    async def revoke_later(
        self, session: ClientSession, link: str, delay: int = INVITE_TTL
    ) -> None:
        async def _job() -> None:
            try:
                await asyncio.sleep(delay)
                await self.revoke(session, link)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("delayed revoke failed")

        asyncio.create_task(_job())

    async def retire_legacy(self, session: ClientSession) -> None:
        """Kill the static link once; per-user links replace it from then on."""
        if self._legacy_retired or not self.enabled() or self.fixed:
            return
        self._legacy_retired = True
        link = binding.legacy_link()
        if not link:
            return
        try:
            await self.api.call(
                session, "revokeChatInviteLink",
                chat_id=binding.channel_id(), invite_link=link,
            )
            log.info("legacy invite retired")
        except Exception as exc:
            log.info("legacy invite not retired: %s", exc)
        finally:
            # one attempt per binding — a foreign link cannot be revoked by us
            binding.drop_legacy()
