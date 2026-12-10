"""Menu rendering. Every string leaves through lexicon.sanitize()."""
from __future__ import annotations

from html import escape

from lexicon import sanitize

Row = tuple[tuple[str, str, str | None], ...]

WELCOME = "<blockquote>⛄️ Добро пожаловать! Меню:</blockquote>"

CATEGORIES = "<blockquote>⛄️ Выберите какую категорию методов открыть:</blockquote>"

TARGETS = "<blockquote>⛄️ <b>Обычный:</b></blockquote>"

PREMIUM_TARGETS = "<blockquote>⛄️ <b>Премиум:</b></blockquote>"

BUTTONS: tuple[Row, ...] = (
    (("🚀 Начать", "menu:start", "primary"),),
    (
        ("💳 Подписка", "menu:subscription", None),
        ("👤 Профиль", "menu:profile", None),
    ),
)

CATEGORY_BUTTONS: tuple[Row, ...] = (
    (
        ("Обычный", "cat:basic", "primary"),
        ("Премиум", "cat:premium", "primary"),
    ),
)

# kinds map one-to-one onto what the internal API can actually receive
TARGET_BUTTONS: tuple[Row, ...] = (
    (
        ("Пользователь", "rep:user", None),
        ("Бот", "rep:bot", None),
    ),
    (
        ("Канал", "rep:channel", None),
        ("Группа", "rep:group", None),
    ),
    (("Сообщение", "rep:message", None),),
    (("← Назад", "menu:home", None),),
)

REASONS = "<blockquote>⛄ <b>Выберите причину обращения:</b></blockquote>"

NOTE_PROMPT = "<blockquote>⛄ <b>Отправьте текст обращения:</b></blockquote>"

# keys match report.REASON_LABELS — the raw API needs them verbatim
REASON_BUTTONS: tuple[Row, ...] = (
    (
        ("🚫 Спам", "why:spam", None),
        ("🎭 Обман", "why:fake", None),
    ),
    (
        ("⚔️ Насилие", "why:violence", None),
        ("💊 Наркотики", "why:drugs", None),
    ),
    (
        ("🔞 Взрослый контент", "why:porn", None),
        ("🪪 Персональные данные", "why:personal", None),
    ),
    (
        ("©️ Авторские права", "why:copyright", None),
        ("📄 Другое", "why:other", None),
    ),
    (("← Назад", "menu:targets", None),),
)

NOTE_BUTTONS: tuple[Row, ...] = (
    (("⏭ Без текста", "note:skip", None),),
)

GATE = (
    "<blockquote>⛄️ <b>Доступ к боту</b></blockquote>\n\n"
    "Для работы с ботом требуется подписка на канал сообщества."
)

GATE_BUTTONS: tuple[Row, ...] = (
    (("📡 Получить ссылку", "gate:join", "primary"),),
    (("✅ Проверить", "gate:check", None),),
)

GATE2 = (
    "<blockquote>⛄️ <b>Подписка на канал</b></blockquote>\n\n"
    "Для работы с ботом требуется подписка на дополнительный канал."
)

GATE2_BUTTONS: tuple[Row, ...] = (
    (("📡 Получить ссылку", "logate:join", "primary"),),
    (("✅ Проверить", "logate:check", None),),
)

TARGET_LABELS: dict[str, str] = {
    "user": "Пользователь",
    "bot": "Бот",
    "channel": "Канал",
    "group": "Группа",
    "message": "Сообщение",
}

STUBS: dict[str, str] = {
    "menu:subscription": "Управление подпиской появится в ближайшем обновлении.",
}


def menu_caption() -> str:
    return sanitize(WELCOME, limit=1024)


def category_caption() -> str:
    return sanitize(CATEGORIES, limit=1024)


def target_caption() -> str:
    return sanitize(TARGETS, limit=1024)


def premium_caption() -> str:
    return sanitize(PREMIUM_TARGETS, limit=1024)


def reason_caption(note: str = "") -> str:
    body = "⛄ <b>Выберите причину обращения:</b>"
    if note:
        body += f"\n\n✏️ <i>{escape(note)}</i>"
    return sanitize(f"<blockquote>{body}</blockquote>", limit=1024)


def note_prompt() -> str:
    return sanitize(NOTE_PROMPT, limit=1024)


def gate_caption() -> str:
    return sanitize(GATE, limit=1024)


def gate2_caption() -> str:
    return sanitize(GATE2, limit=1024)


def ref_caption(count: int, link: str = "") -> str:
    body = (
        "<blockquote>⛄️ <b>Доступ по приглашениям</b></blockquote>\n\n"
        f"<b>Приглашено:</b> {count} из 2\n\n"
        "Откройте свою ссылку и пригласите двух человек. "
        "После этого доступ к боту откроется навсегда."
    )
    if link:
        # beside the button, the same link stays copyable as plain text
        body += f"\n\n<b>Ваша ссылка:</b>\n<code>{escape(link)}</code>"
    return sanitize(body, limit=1024)


def ref_buttons(link: str) -> tuple[Row, ...]:
    rows: list[Row] = []
    if link:
        rows.append((("👥 Пригласить двух", link, "primary"),))
    rows.append((("🔄 Проверить", "ref:check", None),))
    rows.append((("← Назад", "menu:home", None),))
    return tuple(rows)


def ref_ready() -> str:
    return sanitize(
        "<blockquote>⛄️ <b>Доступ открыт</b></blockquote>\n\n"
        "Приглашено 2 человека. Бот доступен постоянно.",
        limit=1024,
    )


def ref_answer(count: int, ready: bool) -> str:
    if ready:
        return sanitize("Доступ открыт.", limit=200)
    return sanitize(f"Приглашено {count} из 2.", limit=200)


def maintenance_caption() -> str:
    return sanitize(
        "<blockquote>⛄️ <b>Технические работы</b></blockquote>\n\n"
        "Приём обращений временно приостановлен. Загляните позже.",
        limit=1024,
    )


def captcha_caption(a: int, b: int, wrong: bool = False) -> str:
    head = "Неверно. Попробуйте ещё:" if wrong else "Подтвердите, что вы не робот:"
    return sanitize(
        f"<blockquote>⛄️ <b>Подтверждение</b></blockquote>\n\n"
        f"{head}\n<b>{a} + {b} = ?</b>",
        limit=1024,
    )


def captcha_buttons(options: tuple[int, ...]) -> tuple[Row, ...]:
    rows = []
    for index in range(0, len(options), 2):
        pair = options[index:index + 2]
        rows.append(tuple((str(value), f"cpt:{value}", None) for value in pair))
    return tuple(rows)


def gate_link(link: str) -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Ссылка на вход</b></blockquote>\n\n"
        f'<a href="{escape(link)}">Перейти в канал</a>\n'
        f"Ссылка действует 60 секунд и только для вас.",
        limit=1024,
    )


def gate_opened() -> str:
    return sanitize(
        "<blockquote>⛄️ <b>Доступ открыт</b></blockquote>\n\nСсылка погашена.",
        limit=1024,
    )


def gate_unavailable() -> str:
    return sanitize("⚠️ Выдача ссылок временно недоступна.", limit=200)


def sessions_loaded(count: int, total: int) -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Сессии приняты</b></blockquote>\n\n"
        f"<b>Загружено:</b> {count}\n"
        f"<b>В пуле:</b> {total}",
        limit=1024,
    )


def channel_bound(title: str, cid: int) -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Канал привязан</b></blockquote>\n\n"
        f"<b>Канал:</b> {escape(title)}\n"
        f"<b>ID:</b> <code>{cid}</code>",
        limit=1024,
    )


def _target_label(label: str, link: str = "") -> str:
    """Nickname as text, or as a link to the exact message when one exists."""
    text = escape(label)
    if link:
        return f'<a href="{escape(link, quote=True)}">{text}</a>'
    return text


def monitor_started(label: str, link: str = "") -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Цель под наблюдением</b></blockquote>\n\n"
        f"<b>Объект:</b> {_target_label(label, link)}",
        limit=1024,
    )


def monitor_gone(label: str, initiator: int | None = None,
                 link: str = "", title: str = "Цель удалена") -> str:
    body = (
        f"<blockquote>⛄️ <b>{escape(title)}</b></blockquote>\n\n"
        f"<b>Объект:</b> {_target_label(label, link)}\n"
    )
    if initiator:
        body += f"<b>Инициатор:</b> <code>{initiator}</code>\n"
    body += "Наблюдение завершено."
    return sanitize(body, limit=1024)


def admin_caption(stats: dict) -> str:
    return sanitize(
        "<blockquote>⛄️ <b>Панель управления</b></blockquote>\n\n"
        f"<b>Пользователей:</b> {stats['users']}\n"
        f"<b>Доступ открыт:</b> {stats['granted']}\n"
        f"<b>Наблюдений:</b> {stats['watches']}\n"
        f"<b>Сессий:</b> {stats['sessions']}\n"
        f"<b>Каналы:</b> {stats['channels']}",
        limit=1024,
    )


ADMIN_BUTTONS: tuple[Row, ...] = (
    (("📊 Обновить", "admin:stats", "primary"),),
    (
        ("✅ Выдать доступ", "admin:grant", None),
        ("🚫 Забрать доступ", "admin:revoke", None),
    ),
    (("👁 Наблюдатели", "admin:monitors", None),),
    (("📢 Рассылка", "admin:broadcast", None),),
    (("← Назад", "menu:home", None),),
)


def admin_monitor_caption(total: int, shown: int) -> str:
    return sanitize(
        "<blockquote>⛄️ <b>Наблюдатели</b></blockquote>\n\n"
        f"<b>Всего:</b> {total} · <b>Показано:</b> {shown}",
        limit=1024,
    )


def admin_monitor_buttons(entries: list[tuple[int, str]]) -> tuple[Row, ...]:
    rows: list[Row] = [
        ((f"🗑 {label[:38]}", f"adm:del:{index}", None),)
        for index, label in entries
    ]
    rows.append((("🗑 Удалить все", "adm:delall", None),))
    rows.append((("← В панель", "admin:menu", None),))
    return tuple(rows)


def admin_prompt_caption(action: str) -> str:
    prompts = {
        "grant": "Пришлите id пользователя, которому открыть доступ.",
        "revoke": "Пришлите id пользователя, у которого забрать доступ.",
        "broadcast": "Пришлите текст рассылки.",
    }
    return sanitize(
        "<blockquote>⛄️ <b>Панель управления</b></blockquote>\n\n"
        f"{prompts.get(action, 'Пришлите значение.')}",
        limit=1024,
    )


def admin_done_caption(text: str) -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Готово</b></blockquote>\n\n{escape(text)}",
        limit=1024,
    )


def access_revoked() -> str:
    return sanitize(
        "<blockquote>⛄️ <b>Доступ закрыт</b></blockquote>\n\n"
        "Обратитесь к администратору.",
        limit=1024,
    )


def profile_caption(user_id: int, username: str, invited: int,
                    ready: bool, channels: str, link: str) -> str:
    body = (
        "<blockquote>⛄️ <b>Профиль</b></blockquote>\n\n"
        f"<b>ID:</b> <code>{user_id}</code>\n"
    )
    if username:
        body += f"<b>Имя:</b> @{escape(username)}\n"
    body += (
        f"<b>Приглашено:</b> {invited} из 2\n"
        f"<b>Доступ:</b> {'открыт' if ready else 'закрыт'}\n"
        f"<b>Каналы:</b> {channels}"
    )
    if link:
        body += f"\n\n<b>Ваша ссылка:</b>\n<code>{escape(link)}</code>"
    return sanitize(body, limit=1024)


PROFILE_BUTTONS: tuple[Row, ...] = (
    (("← Назад", "menu:home", None),),
)


def stub_answer(data: str) -> str:
    return sanitize(STUBS.get(data, "Раздел недоступен."), limit=200)


TARGET_PROMPTS: dict[str, str] = {
    "user": "Отправьте ссылку/юзернейм на пользователя:",
    "bot": "Отправьте ссылку/юзернейм на бота:",
    "channel": "Отправьте ссылку на канал:",
    "group": "Отправьте ссылку на группу:",
    "message": "Отправьте ссылку на сообщение:",
}


def target_prompt(kind: str) -> str:
    line = TARGET_PROMPTS.get(kind, TARGET_PROMPTS["user"])
    return sanitize(f"<blockquote>⛄️ <b>{line}</b></blockquote>", limit=1024)


def progress_text(done: int, total: int) -> str:
    return sanitize(
        f"⏳ <b>Обработка</b>\n<code>{done} / {total}</code>",
        limit=200,
    )


# braille spinner: characters only, no artwork — just enough to show it's alive
_SPINNER: tuple[str, ...] = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def sending_caption(frame: int, done: int, total: int) -> str:
    spin = _SPINNER[frame % len(_SPINNER)]
    filled = 10 if total and done >= total else (
        0 if not total else round(10 * done / total)
    )
    bar = "▰" * filled + "▱" * (10 - filled)
    return sanitize(
        f"⛄ <b>Отправка...</b> {spin}\n\n"
        f"<code>{bar}</code> {done} / {total}",
        limit=1024,
    )


def summary_text(result: dict, reason_label: str = "") -> str:
    lines = [f"<b>Успешно:</b> {result['ok']} из {result['total']}"]
    if reason_label:
        lines.append(f"<b>Причина:</b> {reason_label}")
    return sanitize("\n".join(lines), limit=1024)
