import asyncio, os, shlex
from telethon import TelegramClient, Button, events, errors, types
from telethon.sessions import StringSession

FIELDS={'target':'Участник','group':'Группа','speed':'WPM','text':'Текст'}
KEYS=[[Button.inline('Участник',b'target'),Button.inline('Группа',b'group')],[Button.inline('Скорость',b'speed'),Button.inline('Текст',b'text')],[Button.inline('▶ Запуск',b'run'),Button.inline('■ Стоп',b'stop')]]

def args(raw):
    p=shlex.split(raw)
    if len(p)<5 or p[0]!='.troll': raise ValueError('.troll "участник" "группа" "WPM" "текст"')
    if not p[3].isdigit() or int(p[3])<1: raise ValueError('WPM должен быть больше нуля.')
    return p[1],p[2],int(p[3]),' '.join(p[4:]).split()

async def get_entity(c, ref, group=False):
    ref=str(ref).strip()
    if ref.startswith('@'): ref=ref[1:]
    if ref.startswith('https://t.me/'): ref=ref.rstrip('/').split('/')[-1]
    try:
        obj=None
        if ref.lstrip('-').isdigit():
            ident=int(ref)
            wanted=abs(ident)
            if str(ident).startswith('-100'): wanted=int(str(ident)[4:])
            async for dialog in c.iter_dialogs():
                ent=dialog.entity
                if getattr(ent,'id',None) in (ident,wanted):
                    obj=ent
                    break
            if obj is None: obj=await c.get_entity(ident)
        else:
            obj=await c.get_entity(ref)
    except (ValueError,errors.RPCError):
        raise ValueError(f'Сущность не найдена: {ref}. Укажи @username или корректный ID.')
    if group and not isinstance(obj,(types.Chat,types.Channel)):
        raise ValueError('Укажи группу или канал, а не пользователя.')
    return obj

class Panel:
    def __init__(self,c,owner): self.c,self.owner,self.f,self.edit,self.job=c,owner,{'target':'','group':'','speed':'30','text':''},None,None
    async def show(self,e,msg=''):
        s=('Подключён' if self.c.is_connected() else 'Отключён')+'\n'
        s+='\n'.join(f'{FIELDS[k]}: {self.f[k] or "—"}' for k in FIELDS)
        await e.respond((msg+'\n\n' if msg else '')+s,buttons=KEYS,parse_mode=None)
    def stop(self):
        if self.job and not self.job.done(): self.job.cancel(); return True
        return False
    async def send(self,e,a):
        try:
            tr,gr,wpm,words=a
            group=await get_entity(self.c,gr,True)
            target=await get_entity(self.c,tr)
            uid=getattr(target,'id',None)
            if uid is None: raise ValueError('Не удалось определить ID участника.')
            reply=None; refresh=0
            for word in words:
                async with self.c.action(group,'typing'): await asyncio.sleep(60/wpm)
                now=asyncio.get_running_loop().time()
                if now>=refresh:
                    reply=None
                    async for m in self.c.iter_messages(group,limit=200):
                        if m.sender_id==uid and not m.action: reply=m.id; break
                    if reply is None: raise ValueError('Сообщение участника не найдено в этой группе.')
                    refresh=now+60
                await self.c.send_message(group,word,reply_to=reply,parse_mode=None,link_preview=False)
            await e.respond('Отправка завершена.',buttons=KEYS)
        except asyncio.CancelledError: await e.respond('Остановлено.',buttons=KEYS)
        except (ValueError,errors.RPCError) as x: await e.respond(str(x),buttons=KEYS,parse_mode=None)
    async def handle(self,e):
        if e.sender_id!=self.owner or e.chat_id!=self.owner:return
        cb=isinstance(e,events.CallbackQuery.Event)
        if cb: await e.answer()
        raw='' if cb else e.raw_text.strip(); act=e.data.decode() if cb else raw.split(' ',1)[0] if raw else '/start'
        if act in ('/start','start','status'): return await self.show(e)
        if act in ('stop','.stop','/stop'): await e.respond('Остановлено.' if self.stop() else 'Активной отправки нет.',buttons=KEYS); return
        if cb and act in FIELDS: self.edit=act; await e.respond(f'Введи {FIELDS[act]}.'); return
        if not cb and self.edit: self.f[self.edit]=raw; self.edit=None; return await self.show(e)
        if act in ('.troll','run'):
            if self.job and not self.job.done(): raise ValueError('Уже идёт отправка.')
            a=args(raw) if act=='.troll' else args(f'.troll "{self.f["target"]}" "{self.f["group"]}" "{self.f["speed"]}" "{self.f["text"]}"')
            self.job=asyncio.create_task(self.send(e,a)); return
        await self.show(e)

async def main():
    c=TelegramClient(StringSession(os.environ['TG_SESSION']),int(os.environ['TG_API_ID']),os.environ['TG_API_HASH'],flood_sleep_threshold=0)
    await c.connect(); me=await c.get_me(); owner=me.id
    b=TelegramClient(None,int(os.environ['TG_API_ID']),os.environ['TG_API_HASH'])
    p=Panel(c,int(os.environ.get('TG_OWNER_ID') or owner))
    b.add_event_handler(p.handle,events.NewMessage(incoming=True)); b.add_event_handler(p.handle,events.CallbackQuery())
    await b.start(bot_token=os.environ['TG_BOT_TOKEN']); print('Панель запущена.',flush=True); await b.run_until_disconnected()

asyncio.run(main())
