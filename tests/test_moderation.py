import unittest
from types import SimpleNamespace as Obj
from unittest.mock import patch, AsyncMock
from datetime import datetime
import moderation as m


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_pool_skips_empty_and_deduplicates(self):
        from contextlib import asynccontextmanager
        from pyrogram.enums import ChatType
        groups = {"first": [], "second": [-1001], "third": [-1001, -1002]}

        @asynccontextmanager
        async def open_session(pool, lock, name):
            async def dialogs():
                for group in groups[name]:
                    yield Obj(chat=Obj(id=group, type=ChatType.SUPERGROUP))
            yield Obj(get_dialogs=dialogs)

        with patch.object(m, "pooled", open_session), patch.object(m, "allowed", return_value=True):
            routes = await m.pool_groups(Obj(names=lambda: list(groups)), None, 7, [], AsyncMock())
            self.assertEqual(routes, {-1001: "second", -1002: "third"})

    async def test_partial_history(self):
        async def stream(*args):
            yield Obj(id=15, chat=Obj(id=-100123), sender_chat=None, from_user=Obj(id=9),
                      text="Я тебя убью", date=datetime.now())
            await m.asyncio.sleep(5)

        client = AsyncMock()
        client.get_chat.return_value = Obj(type="supergroup", title="Example")
        with patch.object(m, "allowed", return_value=True), patch.object(m, "messages", stream):
            result = await m.review(client, -100123, 8, 9, budget=0.05)
            self.assertIn("Частичный", result)
            self.assertIn("https://t.me/c/123/15", result)

    async def test_empty_pool(self):
        api = AsyncMock()
        with patch.dict(m.os.environ, {"AUDIT_SESSION": "", "AUDIT_GROUPS": ""}):
            await m.command("/audit 123", 8, api, None, None, Obj(names=lambda: []), m.asyncio.Lock())
            await m._running
        self.assertIn("не запускался", api.call.await_args.kwargs["text"])

    async def test_discovery(self):
        async def dialogs():
            for group, kind in [(1, "private"), (2, "channel"), (-1003, "supergroup"),
                                (-1004, "supergroup"), (-1005, "supergroup")]:
                yield Obj(chat=Obj(id=group, type=kind))

        client = Obj(get_dialogs=dialogs)
        with patch.object(m, "allowed", side_effect=[True, False, True]) as check:
            self.assertEqual(await m.discover(client, 9, []), ([-1003, -1005], 0))
            self.assertEqual(check.await_count, 3)
        with patch.object(m, "allowed", return_value=True):
            self.assertEqual(await m.discover(client, 9, ["-1004"]), ([-1004], 0))

    async def test_session_cleanup(self):
        lock = m.asyncio.Lock()
        client = Obj(connect=AsyncMock(return_value=True), is_connected=True,
                     get_me=AsyncMock(return_value=Obj(is_bot=False)), disconnect=AsyncMock())
        pool = Obj(names=lambda: ["one"], client=lambda name: client)
        with self.assertRaises(TimeoutError):
            async with m.pooled(pool, lock, "one"):
                self.assertTrue(lock.locked())
                raise TimeoutError
        client.disconnect.assert_awaited_once()
        self.assertFalse(lock.locked())
        client.connect.return_value = False
        with self.assertRaises(RuntimeError):
            async with m.pooled(pool, lock, "one"):
                self.fail("unauthorized session")
        self.assertFalse(lock.locked())

    def test_rules(self):
        for text in ("Я тебя УБЬЮ!", "Переведи деньги, иначе опубликую фото",
                     "пришли код из СМС", "Сливаю его адрес"):
            self.assertTrue(m.classify(text))
        self.assertFalse(m.classify("Никому не сообщайте пароль"))

    async def test_access(self):
        client = AsyncMock()
        client.get_chat.return_value = Obj(type="supergroup")
        with patch.object(m, "allowed", return_value=False), patch.object(m, "messages") as source:
            self.assertIn("Пропущена", await m.review(client, -100123, 8, 9))
            source.assert_not_called()

    async def test_filter(self):
        client = AsyncMock()
        client.get_chat.return_value = Obj(type="supergroup", title="Example")

        async def sample(*args):
            for i, author in [(1, 9), (1, 9), (2, 4), (3, 9)]:
                yield Obj(id=i, from_user=Obj(id=author), sender_chat=None, chat=Obj(id=-100123),
                          text=None, caption="Я тебя убью" if i != 3 else "тест", date=datetime.now())

        with patch.object(m, "allowed", return_value=True), patch.object(m, "messages", sample):
            result = await m.review(client, -100123, 8, 9)
            self.assertIn("С текстом: 2. На проверку: 1.", result)
            self.assertEqual(result.count("https://t.me/c/123/1"), 1)
            self.assertNotIn("убью", result)
        with patch.object(m, "allowed", side_effect=[True, False]), patch.object(m, "messages", sample):
            self.assertNotIn("t.me", await m.review(client, -100123, 8, 9))
