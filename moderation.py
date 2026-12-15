"""Private admin review. No forwarding to report jobs, models or databases."""
import asyncio
import logging
import os
import re
import unicodedata
from collections import Counter

HELP = ("<blockquote>🔎 <b>Проверка сообщений</b></blockquote>\n\n"
        "Отправьте <code>/audit 123456789</code> с ID автора.\n"
        "Поиск по подключённым супергруппам, которыми вы управляете. "
        "Проверяются тексты и подписи. Совпадения требуют ручной проверки.")
RULES = {
    "Возможная угроза": r"\b(?:я\s+тебя\s+(?:убью|зарежу|изобью)|убью\s+тебя|i(?:'ll| will) kill you)\b",
    "Возможное вымогательство": r"\b(?:переведи|скинь|заплати|send money)\b.{0,90}\b(?:иначе|или я|or i)\b",
    "Запрос секретных данных": r"\b(?:пришли|назови|скинь|отправь|send me)\b.{0,40}\b(?:код из (?:смс|sms|телеграм)|пароль|seed phrase|otp|сид-фразу)\b",
    "Возможная публикация личных данных": r"\b(?:выкладываю|сливаю|публикую)\s+(?:его|её|ее|твой|ваш)\s+(?:адрес|номер|паспорт)\b",
}
_running = None


def classify(text):
    clean = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    return [label for label, pattern in RULES.items() if re.search(pattern, clean)]


async def allowed(client, group, admin):
    from pyrogram.enums import ChatMembersFilter
    async for member in client.get_chat_members(group, filter=ChatMembersFilter.ADMINISTRATORS):
        if member.user and member.user.id == admin:
            return True
    return False


async def messages(client, group, author):
    from pyrogram.errors import PeerIdInvalid
    try:
        async for msg in client.search_messages(group, from_user=author):
            yield msg
    except PeerIdInvalid:
        # A fresh in-memory session may lack the author's access hash.
        async for msg in client.get_chat_history(group):
            yield msg


async def review(client, group, admin, author):
    chat = await client.get_chat(group)
    if (getattr(chat.type, "value", chat.type) != "supergroup"
            or not await allowed(client, group, admin)):
        return "Пропущена — не подтверждены права администратора супергруппы."
    counts = Counter()
    seen = set()
    links = []
    checked = flagged = 0
    async for msg in messages(client, group, author):
        if (msg.id in seen or msg.chat.id != group or msg.sender_chat
                or not msg.from_user or msg.from_user.id != author):
            continue
        seen.add(msg.id)
        body = msg.text or msg.caption
        if not body:
            continue
        checked += 1
        labels = classify(body)
        if labels:
            flagged += 1
            counts.update(labels)
            if len(links) < 10:
                links.append(f"{msg.date:%Y-%m-%d} · {', '.join(labels)}\n"
                             f"https://t.me/c/{str(group)[4:]}/{msg.id}")
    if not await allowed(client, group, admin):
        return "Права изменились. Результаты скрыты."
    title = " ".join(chat.title.split())[:80]
    return "\n".join([title, f"Найдено сообщений автора: {len(seen)}. "
                      f"С текстом: {checked}. На проверку: {flagged}.",
                      *(f"{k}: {v}" for k, v in counts.items()),
                      *links, *(["Показаны 10 последних совпадений."] if flagged > 10 else [])])


async def command(text, admin, api, http, settings):
    global _running

    async def send(body):
        await api.call(http, "sendMessage", chat_id=admin, text=body,
                       disable_web_page_preview=True)

    match = re.fullmatch(r"/audit\s+([1-9][0-9]{0,15})", text)
    if not match:
        return await send("Пример команды с числовым ID автора — /audit 123456789")
    groups = list(dict.fromkeys(os.getenv("AUDIT_GROUPS", "").replace(",", " ").split()))
    session = os.getenv("AUDIT_SESSION", "").strip()
    if not session or not groups or any(not re.fullmatch(r"-100[1-9][0-9]{0,11}", g) for g in groups):
        return await send("Настройте AUDIT_SESSION и AUDIT_GROUPS (ID супергрупп через запятую).")
    if _running and not _running.done():
        return await send("Уже идёт проверка. Дождитесь её завершения.")
    author = int(match[1])

    async def worker():
        try:
            from pyrogram import Client
            from pyrogram.errors import FloodWait
            await send(f"Проверяю сообщения автора {author}. Групп в списке: {len(groups)}.")
            async with Client("audit", api_id=settings.api_id, api_hash=settings.api_hash,
                              session_string=session, in_memory=True, no_updates=True,
                              sleep_threshold=0) as client:
                pending = set(groups)
                async for dialog in client.get_dialogs():
                    pending.discard(str(dialog.chat.id))
                    if not pending:
                        break
                for group in groups:
                    if group in pending:
                        await send(f"Группа {group} отсутствует в диалогах сессии. Пропущена.")
                        continue
                    try:
                        result = await asyncio.wait_for(review(client, int(group), admin, author), 600)
                    except FloodWait as exc:
                        await send(f"Telegram ограничил поиск на {exc.value} с. Проверка неполная.")
                        return
                    except asyncio.TimeoutError:
                        result = "Превышено время поиска. Группа не проверена полностью."
                    except Exception as exc:
                        result = f"Группа не проверена ({type(exc).__name__})."
                    await send(f"Группа {group}\n{result}")
            await send("Обход завершён. Откройте совпадения и проверьте контекст. Жалобы не отправлялись.")
        except Exception as exc:
            logging.warning("Admin review interrupted: %s", type(exc).__name__)
            await send("Проверка прервана. Проверьте сессию и доступ к Telegram.")

    _running = asyncio.create_task(worker(), name="admin-review")
