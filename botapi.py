"""Raw Bot API client.

Pyrogram 2.0.106 predates InlineKeyboardButton.style, and its TL schema has no
way to carry that field, so the menu message goes out over plain HTTPS with the
same token. Updates still arrive through Pyrogram — sendPhoto and getUpdates do
not contend. Everything else stays inside Pyrogram.

If the API rejects the style field (older endpoint, future schema change), the
call retries the same message without it instead of dropping the menu.
"""
from __future__ import annotations

import json
from pathlib import Path

from aiohttp import ClientSession, FormData


class BotAPI:
    def __init__(self, token: str) -> None:
        self._token = token
        self._base = f"https://api.telegram.org/bot{token}"

    @staticmethod
    def _markup(buttons, with_style: bool) -> dict:
        rows = []
        for row in buttons:
            line = []
            for text, data, style in row:
                button: dict[str, str] = {"text": text}
                if data.startswith(("http://", "https://")):
                    button["url"] = data
                else:
                    button["callback_data"] = data
                    if with_style and style:
                        button["style"] = style
                line.append(button)
            rows.append(line)
        return {"inline_keyboard": rows}

    async def send_menu(
        self,
        session: ClientSession,
        chat_id: int,
        banner: Path,
        caption: str,
        buttons,
    ) -> dict:
        last_error = "sendPhoto failed"
        for with_style in (True, False):
            form = FormData()
            form.add_field("chat_id", str(chat_id))
            form.add_field("caption", caption)
            form.add_field("parse_mode", "HTML")
            form.add_field(
                "reply_markup",
                json.dumps(self._markup(buttons, with_style), ensure_ascii=False),
            )
            form.add_field(
                "photo",
                banner.read_bytes(),
                filename=banner.name,
                content_type="image/png",
            )
            async with session.post(f"{self._base}/sendPhoto", data=form) as response:
                payload = await response.json()

            if payload.get("ok"):
                return payload["result"]

            last_error = payload.get("description", last_error)
            if with_style and "style" not in last_error.lower():
                break
        raise RuntimeError(last_error)

    async def edit_menu(
        self,
        session: ClientSession,
        chat_id: int,
        message_id: int,
        banner: Path,
        caption: str,
        buttons,
    ) -> dict:
        """Swap caption and keyboard on an existing photo message."""
        media = json.dumps(
            {
                "type": "photo",
                "media": "attach://banner",
                "caption": caption,
                "parse_mode": "HTML",
            },
            ensure_ascii=False,
        )
        last_error = "editMessageMedia failed"
        for with_style in (True, False):
            form = FormData()
            form.add_field("chat_id", str(chat_id))
            form.add_field("message_id", str(message_id))
            form.add_field("media", media)
            form.add_field(
                "reply_markup",
                json.dumps(self._markup(buttons, with_style), ensure_ascii=False),
            )
            form.add_field(
                "banner",
                banner.read_bytes(),
                filename=banner.name,
                content_type="image/png",
            )
            async with session.post(f"{self._base}/editMessageMedia", data=form) as response:
                payload = await response.json()

            if payload.get("ok"):
                return payload["result"]

            last_error = payload.get("description", last_error)
            lowered = last_error.lower()
            if "not modified" in lowered:
                return {}
            if with_style and "style" not in lowered:
                break
        raise RuntimeError(last_error)

    async def send_prompt(
        self,
        session: ClientSession,
        chat_id: int,
        text: str,
        buttons=None,
    ) -> dict:
        params = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
        if buttons:
            params["reply_markup"] = json.dumps(
                self._markup(buttons, True), ensure_ascii=False
            )
        return await self.call(session, "sendMessage", **params)

    async def send_invite(
        self,
        session: ClientSession,
        chat_id: int,
        text: str,
        link: str,
        label: str = "📡 Войти в канал",
    ) -> dict:
        """Plain text plus a url button — the link is single-use and short-lived."""
        markup = {"inline_keyboard": [[{"text": label, "url": link}]]}
        return await self.call(
            session,
            "sendMessage",
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=json.dumps(markup, ensure_ascii=False),
        )

    async def edit_text(
        self, session: ClientSession, chat_id: int, message_id: int, text: str
    ) -> dict:
        return await self.call(
            session,
            "editMessageText",
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            parse_mode="HTML",
            reply_markup=json.dumps({"inline_keyboard": []}),
        )

    async def download(self, session: ClientSession, file_id: str) -> bytes:
        info = await self.call(session, "getFile", file_id=file_id)
        url = f"https://api.telegram.org/file/bot{self._token}/{info['file_path']}"
        async with session.get(url) as response:
            if response.status != 200:
                raise RuntimeError(f"file download: HTTP {response.status}")
            return await response.read()

    async def send_document(
        self,
        session: ClientSession,
        chat_id: int,
        path: Path,
        caption: str = "",
    ) -> dict:
        form = FormData()
        form.add_field("chat_id", str(chat_id))
        if caption:
            form.add_field("caption", caption)
            form.add_field("parse_mode", "HTML")
        form.add_field(
            "document",
            path.read_bytes(),
            filename=path.name,
            content_type="text/plain",
        )
        async with session.post(f"{self._base}/sendDocument", data=form) as response:
            payload = await response.json()
        if not payload.get("ok"):
            raise RuntimeError(f"sendDocument: {payload.get('description')}")
        return payload["result"]

    async def edit_caption(
        self,
        session: ClientSession,
        chat_id: int,
        message_id: int,
        caption: str,
        buttons=None,
    ) -> dict:
        """Swap only the caption; buttons=None strips the keyboard."""
        markup = {"inline_keyboard": []} if buttons is None else self._markup(buttons, True)
        params = {
            "chat_id": chat_id,
            "message_id": message_id,
            "caption": caption,
            "parse_mode": "HTML",
            "reply_markup": json.dumps(markup, ensure_ascii=False),
        }
        try:
            return await self.call(session, "editMessageCaption", **params)
        except RuntimeError as exc:
            lowered = str(exc).lower()
            if "not modified" in lowered:
                return {}
            if "style" not in lowered:
                raise
        params["reply_markup"] = json.dumps(self._markup(buttons, False),
                                            ensure_ascii=False)
        return await self.call(session, "editMessageCaption", **params)

    async def call(self, session: ClientSession, method: str, **params) -> dict:
        async with session.post(f"{self._base}/{method}", json=params) as response:
            payload = await response.json()
        if not payload.get("ok"):
            raise RuntimeError(f"{method}: {payload.get('description')}")
        return payload["result"]
