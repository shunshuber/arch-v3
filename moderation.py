"""Private admin review. No forwarding to report jobs, models or databases."""
import asyncio
import logging
import os
import re
import unicodedata
from contextlib import asynccontextmanager
from collections import Counter

HELP = ("<blockquote>🔎 <b>Проверка сообщений</b></blockquote>\n\n"
        "Отправьте <code>/audit 123456789</code> с ID автора.\n"
        "Поиск по супергруппам, доступным сессиям Arch, где вы администратор. "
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


async def review(client, group, admin, author, budget=70):
    chat = await client.get_chat(group)
    if (getattr(chat.type, "value", chat.type) != "supergroup"
            or not await allowed(client, group, admin)):
        return "Пропущена — не подтверждены права администратора супергруппы."
    counts = Counter()
    seen = set()
    links = []
    checked = flagged = 0
    partial = False
    stream = messages(client, group, author)
    deadline = asyncio.get_running_loop().time() + budget
    while True:
        try:
            msg = await asyncio.wait_for(anext(stream), deadline - asyncio.get_running_loop().time())
        except StopAsyncIteration:
            break
        except asyncio.TimeoutError:
            partial = True
            break
        if (not msg or not msg.chat or msg.id in seen or msg.chat.id != group or msg.sender_chat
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
    return "\n".join([title, *(["Частичный результат — поиск прерван по таймауту."] if partial else []),
                      f"Найдено сообщений автора: {len(seen)}. "
                      f"С текстом: {checked}. На проверку: {flagged}.",
                      *(f"{k}: {v}" for k, v in counts.items()),
                      *links, *(["Показаны 10 последних совпадений."] if flagged > 10 else [])])


@asynccontextmanager
async def pooled(pool, lock, name):
    async with lock:
        if name not in pool.names():
            raise RuntimeError("session unavailable")
        client = pool.client(name)
        try:
            if not await asyncio.wait_for(client.connect(), 25):
                raise RuntimeError("session not authorized")
            client.me = await asyncio.wait_for(client.get_me(), 15)
            if not client.me or client.me.is_bot:
                raise RuntimeError("user session required")
            yield client
        finally:
            if client.is_connected:
                await client.disconnect()


async def discover(client, admin, groups, known=()):
    selected = []
    skipped = 0
    async for dialog in client.get_dialogs():
        chat = dialog.chat
        if getattr(chat.type, "value", chat.type) != "supergroup":
            continue
        if chat.id in known or (groups and str(chat.id) not in groups):
            continue
        try:
            if chat.id not in selected and await allowed(client, chat.id, admin):
                selected.append(chat.id)
        except Exception as exc:
            from pyrogram.errors import FloodWait
            if isinstance(exc, FloodWait):
                raise
            skipped += 1
    return selected, skipped


async def pool_groups(pool, lock, admin, groups, send):
    from pyrogram.errors import FloodWait
    routes = {}
    failures = skipped = checked = 0
    names = pool.names()
    for index, name in enumerate(names, 1):
        try:
            async with pooled(pool, lock, name) as client:
                found, errors = await asyncio.wait_for(
                    discover(client, admin, groups, routes), 90)
            checked += 1
            skipped += errors
            routes.update(dict.fromkeys(found, name))
        except FloodWait:
            raise
        except Exception as exc:
            failures += 1
            logging.warning("Audit discovery failed: %s", type(exc).__name__)
        if groups and len(routes) == len(groups):
            break
        if index % 5 == 0 and index < len(names):
            await send(f"Проверено сессий: {index}/{len(names)}. Подходящих групп: {len(routes)}.")
        await asyncio.sleep(0)
    await send(f"Доступно сессий: {checked}. Ошибок сессий: {failures}. "
               f"Ошибок проверки прав: {skipped}. Супергрупп: {len(routes)}.")
    return routes


async def command(text, admin, api, http, settings, pool, lock):
    global _running

    async def send(body):
        await api.call(http, "sendMessage", chat_id=admin, text=body,
                       disable_web_page_preview=True)

    match = re.fullmatch(r"/audit\s+([1-9][0-9]{0,15})", text)
    if not match:
        return await send("Пример команды с числовым ID автора — /audit 123456789")
    groups = list(dict.fromkeys(os.getenv("AUDIT_GROUPS", "").replace(",", " ").split()))
    session = os.getenv("AUDIT_SESSION", "").strip()
    if any(not re.fullmatch(r"-100[1-9][0-9]{0,11}", g) for g in groups):
        return await send("Проверьте AUDIT_GROUPS. Нужны ID супергрупп через запятую.")
    if _running and not _running.done():
        return await send("Уже идёт проверка. Дождитесь её завершения.")
    author = int(match[1])

    async def worker():
        try:
            from pyrogram import Client
            from pyrogram.errors import FloodWait
            await send(f"Ищу доступные супергруппы для проверки автора {author}…")
            async def scan_group(client, group):
                try:
                    result = await asyncio.wait_for(review(client, group, admin, author), 100)
                except FloodWait:
                    raise
                except asyncio.TimeoutError:
                    result = "Таймаут доступа. Группа не проверена."
                except Exception as exc:
                    result = f"Группа не проверена ({type(exc).__name__})."
                return result

            if session:
                async with Client("audit", api_id=settings.api_id, api_hash=settings.api_hash,
                                  session_string=session, no_updates=True, sleep_threshold=0) as client:
                    selected, skipped = await asyncio.wait_for(discover(client, admin, groups), 90)
                    await send(f"Супергрупп: {len(selected)}. Ошибок проверки прав: {skipped}.")
                    for group in selected:
                        await send(await scan_group(client, group))
            else:
                selected = await pool_groups(pool, lock, admin, groups, send)
                for group, name in selected.items():
                    try:
                        async with pooled(pool, lock, name) as client:
                            result = await scan_group(client, group)
                    except FloodWait:
                        raise
                    except Exception as exc:
                        result = f"Сессия недоступна ({type(exc).__name__}). Группа пропущена."
                    await send(result)
            if not selected:
                return await send("Поиск по сообщениям не запускался. Нужна общая супергруппа "
                                  "с сессией Arch, где у вас есть права администратора. "
                                  "Проверьте также фильтр AUDIT_GROUPS.")
            await send("Обход завершён. Откройте совпадения и проверьте контекст. Жалобы не отправлялись.")
        except FloodWait as exc:
            await send(f"Telegram ограничил поиск на {exc.value} с. Проверка неполная.")
        except asyncio.TimeoutError:
            await send("Поиск групп прерван по таймауту. Проверка неполная.")
        except Exception as exc:
            logging.warning("Admin review interrupted: %s", type(exc).__name__)
            await send("Проверка прервана. Проверьте сессию и доступ к Telegram.")

    _running = asyncio.create_task(worker(), name="admin-review")
