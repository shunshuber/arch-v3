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
        text += 'Отправка запускается сразу после выбора участника.'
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
