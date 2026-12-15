import unittest
from types import SimpleNamespace as Obj
from unittest.mock import patch, AsyncMock
from datetime import datetime
import moderation as m


class ReviewTests(unittest.IsolatedAsyncioTestCase):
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
