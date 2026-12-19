import argparse
import html
import json
import logging
import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

PACK = "TgAndroidIcons"
REPORT_HELP = "https://telegram.org/faq#q-theres-illegal-content-on-telegram-how-do-i-take-it-down"
ICON_CHOICES = {
    "report": ("🚩", "⚠", "🛡"),
    "profile": ("👤", "👨"),
    "plans": ("⭐", "💳"),
    "invite": ("👥", "🔗"),
    "help": ("💬", "❓", "ℹ"),
    "channel": ("📢", "📣", "✅"),
    "check": ("🔄", "✅", "✔"),
    "back": ("⬅", "🔙"),
}


class TelegramError(Exception):
    def __init__(self, code, retry_after=0, description=""):
        super().__init__(f"Bot API error {code}")
        self.code = code
        self.retry_after = retry_after
        self.description = description


class Telegram:
    def __init__(self, token):
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
            raise ValueError("Задайте TELEGRAM_BOT_TOKEN.")
        self.base = f"https://api.telegram.org/bot{token}/"

    def call(self, method, **params):
        request = Request(
            self.base + method,
            data=json.dumps(params).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=45) as response:
                payload = json.load(response)
        except HTTPError as error:
            try:
                with error:
                    payload = json.load(error)
            except ValueError:
                raise TelegramError(error.code) from None
        except (URLError, TimeoutError, ValueError):
            raise TelegramError(0) from None
        if not payload.get("ok"):
            raise TelegramError(
                payload.get("error_code", 0),
                payload.get("parameters", {}).get("retry_after", 0),
                payload.get("description", ""),
            )
        return payload["result"]


def pack_stickers(api):
    pack = api.call("getStickerSet", name=PACK)
    if pack["sticker_type"] != "custom_emoji":
        raise ValueError(f"{PACK}: Telegram вернул набор другого типа.")
    return [sticker for sticker in pack["stickers"] if sticker.get("custom_emoji_id")]


def choose_icons(stickers, overrides):
    icons_by_emoji = {}
    for sticker in stickers:
        emoji = sticker.get("emoji", "").replace("\ufe0f", "")
        icons_by_emoji.setdefault(emoji, sticker["custom_emoji_id"])
    valid_ids = {sticker["custom_emoji_id"] for sticker in stickers}
    icons = {}
    for role, choices in ICON_CHOICES.items():
        if role in overrides:
            icon_id = str(overrides[role])
            if icon_id not in valid_ids:
                raise ValueError(f"Иконка для {role} не найдена в наборе {PACK}.")
            icons[role] = icon_id
        else:
            for emoji in choices:
                if emoji in icons_by_emoji:
                    icons[role] = icons_by_emoji[emoji]
                    break
    return icons


class Bot:
    def __init__(self, api, me, config, icons, db):
        self.api = api
        self.username = me["username"]
        self.title = html.escape(config["title"])
        self.channels = config["channels"]
        self.channel_links = {}
        self.support_url = config["support_url"]
        self.icons = icons
        self.db = db
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS users ("
            "id INTEGER PRIMARY KEY, referrer INTEGER REFERENCES users(id))"
        )

    def register(self, user_id, payload):
        match = re.fullmatch(r"via_([1-9][0-9]{0,15})", payload)
        referrer = int(match[1]) if match else None
        if referrer == user_id:
            referrer = None
        with self.db:
            self.db.execute(
                "INSERT INTO users (id, referrer) VALUES (?, "
                "(SELECT id FROM users WHERE id = ?)) ON CONFLICT(id) DO NOTHING",
                (user_id, referrer),
            )

    def button(self, role, text, *, action=None, url=None, primary=False):
        button = {"text": text}
        if url:
            button["url"] = url
        else:
            button["callback_data"] = action or role
        if role in self.icons:
            button["icon_custom_emoji_id"] = self.icons[role]
        if primary:
            button["style"] = "primary"
        return button

    def missing_channels(self, user_id):
        missing = []
        for channel in self.channels:
            member = self.api.call("getChatMember", chat_id=channel["id"], user_id=user_id)
            if member["status"] in {"creator", "administrator", "member"}:
                continue
            if member["status"] == "restricted" and member.get("is_member"):
                continue
            missing.append(channel)
        return missing

    def channel_url(self, channel):
        if url := channel.get("url"):
            return url
        chat_id = channel["id"]
        url, expires = self.channel_links.get(chat_id, (None, 0))
        now = int(time.time())
        if url and expires > now + 10:
            return url

        chat = self.api.call("getChat", chat_id=chat_id)
        if username := chat.get("username"):
            return f"https://t.me/{username}"

        invite = self.api.call("createChatInviteLink", chat_id=chat_id, expire_date=now + 60)
        url = invite["invite_link"]
        self.channel_links[chat_id] = (url, invite["expire_date"])
        return url

    def screen(self, user, action):
        user_id = user["id"]
        try:
            missing = self.missing_channels(user_id)
        except TelegramError as error:
            logging.warning("getChatMember: %s", error)
            return "Проверка каналов временно недоступна.", [
                [self.button("check", "Повторить проверку", action="home", primary=True)]
            ]
        if missing:
            rows = []
            unavailable = []
            for channel in missing:
                try:
                    url = self.channel_url(channel)
                except TelegramError as error:
                    logging.warning("Ссылка для канала %s: %s", channel["id"], error)
                    unavailable.append(html.escape(channel["label"]))
                    continue
                rows.append([self.button("channel", channel["label"], url=url)])
            rows.append([self.button("check", "Проверить подписку", action="home", primary=True)])
            text = f"<b>{self.title} · Вход</b>\n\n"
            if len(rows) > 1:
                text += "Вступите в каналы ниже и нажмите «Проверить подписку»."
            if unavailable:
                text += f"\nСсылки пока недоступны для следующих каналов: {', '.join(unavailable)}."
            return text, rows

        back = [self.button("back", "В меню", action="home")]
        if action == "profile":
            name = html.escape(user["first_name"])
            return f"<b>Профиль</b>\n\n{name}\nTelegram ID: <code>{user_id}</code>\nДоступ к меню открыт.", [back]
        if action == "plans":
            return "<b>Подписка</b>\n\nПлатные тарифы пока недоступны.", [back]
        if action == "invite":
            count, = self.db.execute("SELECT count(*) FROM users WHERE referrer = ?", (user_id,)).fetchone()
            link = f"https://t.me/{self.username}?start=via_{user_id}"
            return (
                f"<b>Пригласить друга</b>\n\nПерешли свою ссылку.\n<code>{link}</code>"
                f"\nПриглашений: {count}",
                [back],
            )
        if action == "help":
            rows = [[self.button("help", "Написать в поддержку", url=self.support_url)]] if self.support_url else []
            return "<b>Помощь</b>\n\nКак пожаловаться на сообщение и отправить его на проверку.", [
                *rows, [self.button("report", "Справка Telegram", url=REPORT_HELP)], back
            ]
        if action == "report":
            return (
                "<b>Как подать жалобу</b>\n\nОткройте нужное сообщение в Telegram, "
                "выберите «Пожаловаться» в его меню и укажите причину.",
                [[self.button("help", "Инструкция Telegram", url=REPORT_HELP)], back],
            )

        return f"<b>{self.title}</b>\nСправка по жалобам в Telegram", [
            [self.button("report", "Как подать жалобу", primary=True)],
            [self.button("plans", "Подписка"), self.button("profile", "Мой профиль")],
            [self.button("invite", "Пригласить друга"), self.button("help", "Помощь")],
        ]

    def render(self, user, chat_id, action, message_id=None):
        text, rows = self.screen(user, action)
        params = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
            "reply_markup": {"inline_keyboard": rows},
        }
        method = "sendMessage"
        if message_id is not None:
            method = "editMessageText"
            params["message_id"] = message_id
        try:
            self.api.call(method, **params)
        except TelegramError as error:
            if method == "editMessageText" and error.description.lower().startswith("bad request: message is not modified"):
                return
            raise

    def handle(self, update):
        if callback := update.get("callback_query"):
            self.api.call("answerCallbackQuery", callback_query_id=callback["id"])
            message = callback.get("message") or {}
            if message.get("date") and message["chat"]["type"] == "private":
                user = callback["from"]
                self.register(user["id"], "")
                self.render(user, message["chat"]["id"], callback.get("data"), message["message_id"])
        elif (message := update.get("message")) and message["chat"]["type"] == "private":
            command, _, payload = message.get("text", "").strip().partition(" ")
            if command in {"/start", f"/start@{self.username}"}:
                user = message["from"]
                self.register(user["id"], payload.strip())
                self.render(user, message["chat"]["id"], "home")

    def poll(self):
        offset = 0
        while True:
            try:
                updates = self.api.call(
                    "getUpdates", offset=offset, timeout=30, allowed_updates=["message", "callback_query"]
                )
            except TelegramError as error:
                if error.code in {401, 404, 409}:
                    raise
                logging.warning("getUpdates: %s", error)
                time.sleep(error.retry_after or 3)
                continue
            for update in updates:
                try:
                    self.handle(update)
                except TelegramError as error:
                    logging.warning("Обновление %s: %s", update["update_id"], error)
                    if error.retry_after:
                        time.sleep(error.retry_after)
                offset = update["update_id"] + 1


def main():
    parser = argparse.ArgumentParser(description="Справочный Telegram-бот")
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument("--list-icons", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        api = Telegram(os.getenv("TELEGRAM_BOT_TOKEN", "").strip())
        if args.list_icons:
            print(json.dumps(pack_stickers(api), ensure_ascii=False, indent=2))
            return
        config = json.loads(args.config.read_text(encoding="utf-8"))
        me = api.call("getMe")
        icons = choose_icons(pack_stickers(api), config["icon_ids"]) if config["use_pack_icons"] else {}
        if config["use_pack_icons"]:
            logging.info("Роли без иконок: %s", ", ".join(sorted(ICON_CHOICES.keys() - icons.keys())) or "нет")
        with sqlite3.connect("bot.sqlite3") as db:
            db.execute("PRAGMA foreign_keys = ON")
            logging.info("Запущен @%s", me["username"])
            Bot(api, me, config, icons, db).poll()
    except (KeyError, OSError, ValueError, TelegramError) as error:
        parser.exit(1, f"Ошибка запуска: {error}\n")


if __name__ == "__main__":
    main()
