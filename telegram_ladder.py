from telethon import TelegramClient, Button, events, errors, types, utils
from telethon.sessions import StringSession
import asyncio, os, re

API = r"""(?:"[^"]*"|'[^']*'|“[^”]*”|«[^»]*»|[^\s"'“”«»]+)"""
CMD = re.compile(rf"\.troll\s+({API})\s+({API})\s+({API})\s+(.+)", re.DOTALL)
QUOTES = {'"':'"', "'":"'", '“':'”', '«':'»'}
FIELDS = {'target':'Участник','group':'Группа','speed':'Слов в минуту','text':'Текст'}
BUTTONS = [[Button.inline('Участник',b'target'),Button.inline('Группа',b'group')],[Button.inline('Скорость',b'speed'),Button.inline('Текст',b'text')],[Button.inline('▶ Запуск',b'run'),Button.inline('■ Стоп',b'stop')],[Button.inline('Статус',b'status')]]

def unquote(value):
    if value[:1] not in QUOTES: return value
    if not value.endswith(QUOTES[value[0]]): raise ValueError('Закрой кавычки.')
    return value[1:-1]

def parse(raw):
    match = CMD.fullmatch(raw.strip())
    if not match: raise ValueError('.troll "участник" "группа" "WPM" "текст"')
    target, group, speed, text = (unquote(x) for x in match.groups())
    if not speed.isdecimal() or int(speed) < 1: raise ValueError('WPM должен быть целым числом больше нуля.')
    words = text.split()
    if not words: raise ValueError('Текст пуст.')
    return target, group, int(speed), words

async def entity(client, ref, want_group=False):
    try: obj = await client.get_entity(int(ref) if ref.lstrip('-').isdigit() else ref)
    except (ValueError, errors.RPCError): raise ValueError('Сущность не найдена или не была видна этой сессии.')
    if want_group:
        if isinstance(obj, types.Channel) and not (obj.megagroup or obj.gigagroup): raise ValueError('Нужна группа, а не канал.')
        if not isinstance(obj, (types.Chat, types.Channel)): raise ValueError('Укажи группу.')
    return await client.get_input_entity(obj)

class Panel:
    def __init__(self, account, owner):
        self.account, self.owner = account, owner
        self.fields = {'target':'','group':'','speed':'30','text':''}
        self.editing, self.job, self.last_reply = None, None, 0

    def stop(self):
        if self.job and not self.job.done(): self.job.cancel(); return True
        return False

    async def show(self, event, extra=''):
        status = 'подключён' if self.account.is_connected() else 'отключён'
        text = f'Аккаунт {status}.\n'
        for key, title in FIELDS.items(): text += f'{title}: {self.fields[key] or "—"}\n'
        text += 'Участник должен ответить .join на твоё сообщение в группе.'
        if extra: text = extra + '\n\n' + text
        await event.respond(text, buttons=BUTTONS, parse_mode=None)

    async def on_group(self, event):
        if not event.is_group: return
        if event.raw_text.strip() == '.leave': return
        if event.is_reply:
            parent = await event.get_reply_message()
            if parent and parent.sender_id == self.owner: self.last_reply = event.sender_id

    async def send(self, event, args):
        try:
            target_ref, group_ref, wpm, words = args
            group = await entity(self.account, group_ref, True)
            target = await entity(self.account, target_ref)
            target_id = getattr(target, 'user_id', 0)
            if self.last_reply != target_id:
                await event.respond('Участник должен ответить .join на твоё сообщение в группе.')
                return
            reply_id = None
            for word in words:
                async with self.account.action(group, 'typing'): await asyncio.sleep(60 / wpm)
                if reply_id is None or asyncio.get_running_loop().time() >= self._next:
                    async for msg in self.account.iter_messages(group, limit=200):
                        if msg.sender_id == target_id and not msg.action: reply_id = msg.id; break
                    if reply_id is None: raise ValueError('Сообщение участника не найдено.')
                    self._next = asyncio.get_running_loop().time() + 60
                await self.account.send_message(group, word, reply_to=reply_id, parse_mode=None, link_preview=False)
                reply_id = None
            await event.respond('Отправка завершена.', buttons=BUTTONS)
        except asyncio.CancelledError: await event.respond('Остановлено.', buttons=BUTTONS)
        except (ValueError, errors.RPCError) as exc: await event.respond(str(exc), buttons=BUTTONS, parse_mode=None)

    async def handle(self, event):
        if event.sender_id != self.owner or event.chat_id != self.owner: return
        callback = isinstance(event, events.CallbackQuery.Event)
        if callback: await event.answer()
        raw = '' if callback else event.raw_text.strip()
        action = event.data.decode() if callback else raw.partition(' ')[0]
        if action in ('stop','.stop','/stop'):
            await event.respond('Отправка остановлена.' if self.stop() else 'Активной отправки нет.', buttons=BUTTONS); return
        if action in ('/start','start','menu','status'): await self.show(event); return
        if callback and action in FIELDS:
            self.editing = action; await event.respond(f'Введи значение: {FIELDS[action]}. Для отмены отправь /start'); return
        if not callback and self.editing:
            if self.editing == 'speed' and (not raw.isdecimal() or int(raw)<1): raise ValueError('Некорректный WPM.')
            self.fields[self.editing] = raw; self.editing = None; await self.show(event); return
        if action in ('.troll','run'):
            if not self.account.is_connected(): raise ValueError('Аккаунт ещё не подключён.')
            if self.job and not self.job.done(): raise ValueError('Уже идёт отправка. Нажми Стоп.')
            args = parse(raw) if action == '.troll' else parse('.troll "{target}" "{group}" "{speed}" "{text}"'.format(**self.fields))
            self._next = 0; self.job = asyncio.create_task(self.send(event,args)); return
        await self.show(event)

async def main():
    api_id, api_hash, token = int(os.environ['TG_API_ID']), os.environ['TG_API_HASH'], os.environ['TG_BOT_TOKEN']
    session, owner = os.environ.get('TG_SESSION',''), int(os.environ.get('TG_OWNER_ID','0') or 0)
    if not session: raise SystemExit('TG_SESSION не задан.')
    account = TelegramClient(StringSession(session), api_id, api_hash, flood_sleep_threshold=0)
    await account.connect(); me = await account.get_me()
    if not me or me.bot: raise SystemExit('TG_SESSION должна быть пользовательской.')
    owner = owner or me.id
    if me.id != owner: raise SystemExit('TG_OWNER_ID не совпадает с аккаунтом TG_SESSION.')
    bot = TelegramClient(None, api_id, api_hash)
    panel = Panel(account, owner)
    bot.add_event_handler(panel.handle, events.NewMessage(incoming=True))
    bot.add_event_handler(panel.handle, events.CallbackQuery())
    account.add_event_handler(panel.on_group, events.NewMessage(incoming=True))
    await bot.start(bot_token=token); print('Панель запущена.', flush=True)
    try: await bot.run_until_disconnected()
    finally: panel.stop(); await bot.disconnect(); await account.disconnect()

asyncio.run(main())
