"""Menu rendering. Every string leaves through lexicon.sanitize()."""
from __future__ import annotations

from html import escape

from lexicon import sanitize

Row = tuple[tuple[str, str, str | None], ...]

WELCOME = "<blockquote>⛄️ Добро пожаловать! Меню:</blockquote>"

TARGETS = "<blockquote>⛄️ <b>Обычный:</b></blockquote>"


CATEGORIES = "<blockquote>📂 <b>Категории методов</b></blockquote>\n\nВыберите категорию:"
PREMIUM_EMPTY = "<blockquote>\U0001f48e <b>\u041f\u0440\u0435\u043c\u0438\u0443\u043c</b></blockquote>\n\n\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u043c\u0435\u0442\u043e\u0434:"
SUB_METHOD_LABELS: dict[str, str] = {
    "xtr": "⭐ Telegram Stars",
    "ct": "💳 Карта РФ / СБП",
    "crypto": "💎 Криптовалюта",
    "nft": "🖼 NFT",
}

BUTTONS: tuple[Row, ...] = (
    (("🚀 Начать", "menu:start", "primary"),),
    (
        ("💳 Подписка", "menu:subscription", None),
        ("👤 Профиль", "menu:profile", None),
    ),
)


CATEGORY_BUTTONS: tuple[Row, ...] = (
    (("\U0001f4e6 \u0411\u0430\u0437\u043e\u0432\u044b\u0435", "cat:basic", "primary"),),
    (("\U0001f48e \u041f\u0440\u0435\u043c\u0438\u0443\u043c", "cat:premium", "primary"),),
    (("\u2190 \u041d\u0430\u0437\u0430\u0434", "menu:home", None),),
)

PREMIUM_BUTTONS: tuple[Row, ...] = (
    (("\U0001f310 Web", "rep:web", "primary"),),
    (("\u2190 \u041d\u0430\u0437\u0430\u0434", "menu:start", None),),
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
    (("← Назад", "menu:start", None),),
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
    "web": "Web",
}

STUBS: dict[str, str] = {}

PAY_ANSWERS: dict[str, str] = {
    "invoice_sent": "Счёт отправлен в чат.",
    "card_sent": "Счёт на оплату отправлен.",
    "card_down": "Оплата картой временно недоступна.",
    "no_plan": "Тариф недоступен.",
    "sending_failed": "Не удалось выставить счёт.",
    "paid": "Оплата подтверждена.",
    "not_found": "Оплата пока не найдена.",
    "stars_link": "Счёт открыт в боте оплаты.",
    "stars_down": "Оплата звёздами временно недоступна.",
    "crypto_sent": "Ссылка на оплату отправлена.",
    "crypto_down": "Оплата криптовалютой временно недоступна.",
    "nft_sent": "Напишите @fecuker в личные сообщения.",
}


def menu_caption() -> str:
    return sanitize(WELCOME, limit=1024)


def target_caption() -> str:
    return sanitize(TARGETS, limit=1024)

def categories_caption() -> str:
    return sanitize(CATEGORIES, limit=1024)

def premium_empty_caption() -> str:
    return sanitize(PREMIUM_EMPTY, limit=1024)


def sub_caption(label: str, paywall: bool = False, discount: str = "") -> str:
    if paywall:
        head = ("<blockquote>⛄️ <b>Доступ закрыт</b></blockquote>\n\n"
                "Для работы бота нужна активная подписка.")
    else:
        head = "<blockquote>⛄️ <b>Подписка</b></blockquote>"
    body = f"\n\n<b>Статус:</b> {label}"
    if discount:
        body += f"\n<b>Скидка:</b> {escape(discount)}"
    body += "\n\nВыберите способ оплаты:"
    return sanitize(head + body, limit=1024)


def sub_method_buttons(card: bool, crypto: bool = False, paywall: bool = False) -> tuple[Row, ...]:
    rows: list[Row] = [
        (("⭐ Telegram Stars", "sub:pm:xtr", "primary"),),
    ]
    if card:
        rows.append((("💳 Карта РФ / СБП", "sub:pm:ct", "primary"),))
    if crypto:
        rows.append((("💎 Криптовалюта", "sub:pm:crypto", "primary"),))
    rows.append((("🖼 NFT", "sub:pm:nft", "primary"),))
    if not paywall:
        rows.append((("← Назад", "menu:home", None),))
    return tuple(rows)


def sub_method_caption(method: str) -> str:
    name = SUB_METHOD_LABELS.get(method, "Оплата")
    return sanitize(
        f"<blockquote>⛄️ <b>{name}</b></blockquote>\n\nВыберите срок:",
        limit=1024,
    )


def sub_plan_buttons(method: str, items: tuple[tuple[str, str, str], ...]) -> tuple[Row, ...]:
    """items: (plan key, label, price string)."""
    rows: list[Row] = [((f"{label} — {price}", f"sub:buy:{method}:{key}", None),)
                       for key, label, price in items]
    rows.append((("🗓 Свои дни", f"sub:days:{method}", None),))
    rows.append((("← К способам", "sub:shop", None),))
    return tuple(rows)


def sub_custom_caption(method: str) -> str:
    name = SUB_METHOD_LABELS.get(method, "Оплата")
    return sanitize(
        f"<blockquote>⛄️ <b>{name}</b></blockquote>\n\n"
        "Пришлите число дней от <b>1</b> до <b>90</b>. "
        "Цена посчитается по тарифу.",
        limit=1024,
    )


def card_pay_caption(label: str, rub: float) -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Счёт на оплату</b></blockquote>\n\n"
        f"<b>Тариф:</b> {escape(label)}\n"
        f"<b>К оплате:</b> {rub:.2f} ₽\n\n"
        "Копейки в сумме — метка вашего платежа: платите ровно эту сумму, "
        "по ним бот находит платёж и выдаёт подписку.\n"
        "Доступ включится автоматически в течение минуты.",
        limit=1024,
    )


def card_pay_buttons(url: str) -> tuple[Row, ...]:
    return (
        (("💳 Перейти к оплате", url, None),),
        (("🔄 Проверить оплату", "sub:check", None),),
        (("← К способам", "sub:shop", None),),
    )


def stars_pay_caption(label: str, stars: int) -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Оплата звёздами</b></blockquote>\n\n"
        f"<b>Тариф:</b> {escape(label)}\n"
        f"<b>К оплате:</b> {stars} ⭐\n\n"
        "Нажмите «Оплатить» — подтверждение откроется поверх этого чата. "
        "Доступ включится в течение минуты после платежа.",
        limit=1024,
    )


def stars_pay_buttons(url: str, stars: int) -> tuple[Row, ...]:
    return (
        ((f"⭐ Оплатить {stars} ⭐", url, None),),
        (("← К способам", "sub:shop", None),),
    )


def crypto_pay_caption(label: str, usd: float, rub: int) -> str:
    return sanitize(
        f"<blockquote>💎 <b>Оплата криптовалютой</b></blockquote>\n\n"
        f"<b>План:</b> {escape(label)}\n"
        f"<b>К оплате:</b> ${usd:.2f} (≈{rub} ₽)\n\n"
        "Откройте ссылку и оплатите. "
        "После оплаты нажмите «Проверить оплату».",
        limit=1024,
    )


def crypto_pay_buttons(url: str) -> tuple[Row, ...]:
    return (
        (("💎 Оплатить", url, None),),
        (("🔄 Проверить оплату", "sub:check_crypto", None),),
        (("← К способам", "sub:shop", None),),
    )


def nft_caption() -> str:
    return sanitize(
        "<blockquote>🖼 <b>Оплата NFT</b></blockquote>\n\n"
        "Напишите @fecuker в личные сообщения. "
        "Он согласует условия и выдаст "
        "доступ после оплаты.",
        limit=1024,
    )


def nft_pay_buttons() -> tuple[Row, ...]:
    return (
        (("✉️ Написать @fecuker", "https://t.me/fecuker", None),),
        (("← К способам", "sub:shop", None),),
    )


def paid_usage() -> str:
    return sanitize(
        "<blockquote>⛄️ <b>Оплата по сумме</b></blockquote>\n\n"
        "<code>/paid 500.47</code> — найти платёж с такой суммой и выдать "
        "подписку.\n<code>/paid</code> — показать ожидающие счета.",
        limit=1024,
    )


def paid_waiting(rows: list[dict]) -> str:
    head = "<blockquote>⛄️ <b>Ожидают оплаты</b></blockquote>\n\n"
    if not rows:
        return sanitize(head + "Открытых счетов нет.", limit=1024)
    lines = [
        f"<code>{row['amount']:.2f} ₽</code> — <code>{row['uid']}</code> · "
        f"{escape(row['plan'])} · {row['age'] // 60} мин"
        for row in rows[:20]
    ]
    return sanitize(head + "\n".join(lines), limit=1024)


def paid_found(amount: float, user_id: int, label: str) -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Платёж найден</b></blockquote>\n\n"
        f"<b>Сумма:</b> {amount:.2f} ₽\n"
        f"<b>Пользователь:</b> <code>{user_id}</code>\n"
        f"<b>Подписка:</b> {escape(label)}",
        limit=1024,
    )


def paid_missing(amount: float) -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Сумма не найдена</b></blockquote>\n\n"
        f"<b>{amount:.2f} ₽</b> не совпала ни с одним ожидающим счётом. "
        "Проверьте копейки или срок счёта.",
        limit=1024,
    )


def sub_paid_caption(plan_label: str, until: str) -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Оплата получена</b></blockquote>\n\n"
        f"<b>Тариф:</b> {escape(plan_label)}\n"
        f"<b>Доступ:</b> {until}\n\nМожно работать.",
        limit=1024,
    )


def sub_paid_broken() -> str:
    return sanitize(
        "⚠️ Платёж принят, но тариф не распознан. Напишите администратору.",
        limit=200,
    )


def card_closed() -> str:
    return sanitize(
        "<blockquote>⛄️ <b>Счёт закрыт</b></blockquote>\n\n"
        "Срок действия ссылки истёк. Выставьте новый счёт в разделе подписки.",
        limit=1024,
    )


def profile_caption(user_id: int, label: str, channels: str = "",
                    discount: str = "") -> str:
    body = (
        f"<blockquote>⛄️ <b>Профиль</b></blockquote>\n\n"
        f"<b>ID:</b> <code>{user_id}</code>\n"
        f"<b>Подписка:</b> {escape(label)}"
    )
    if discount:
        body += f"\n<b>Скидка:</b> {escape(discount)}"
    if channels:
        body += f"\n<b>Каналы:</b> {channels}"
    return sanitize(body, limit=1024)


PROFILE_BUTTONS: tuple[Row, ...] = (
    (("🎟 Промокод", "menu:promo", "primary"),),
    (("📝 Шаблоны", "menu:notes", None),),
    (("🤝 Рефералка", "menu:ref", None),),
    (("← Назад", "menu:home", None),),
)

REF_BUTTONS: tuple[Row, ...] = (
    (("← Назад", "menu:profile", None),),
)


def referral_caption(link: str, count: int, left: int) -> str:
    body = (
        "<blockquote>⛄️ <b>Рефералка</b></blockquote>\n\n"
        f"<b>Ваша ссылка:</b>\n<code>{escape(link)}</code>\n\n"
        f"<b>Приглашено:</b> {count}\n"
        f"<b>До награды:</b> {left} чел.\n\n"
        "За каждые <b>10</b> приглашённых — <b>+1 день</b> подписки."
    )
    return sanitize(body, limit=1024)


def referral_reward_caption(days: int, total: int) -> str:
    body = (
        f"<b>Реферальная награда</b>\n\n"
        f"За приглашения начислено: <b>+{days} дн.</b>\n"
        f"Всего приглашено: <b>{total}</b>"
    )
    return sanitize(f"<blockquote>⛄️ {body}</blockquote>", limit=1024)


def grant_caption(user_id: int, label: str) -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Доступ выдан</b></blockquote>\n\n"
        f"<b>Пользователь:</b> <code>{user_id}</code>\n"
        f"<b>Подписка:</b> {label}",
        limit=1024,
    )


def grant_usage() -> str:
    return sanitize(
        "<blockquote>⛄️ <b>Доступ</b></blockquote>\n\n"
        "<b>Выдать:</b> <code>/grant 123456789 30</code>\n"
        "<b>Бессрочно:</b> <code>/grant 123456789 forever</code>\n"
        "<b>Закрыть:</b> <code>/revoke 123456789</code>",
        limit=1024,
    )


def revoke_caption(user_id: int) -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Доступ закрыт</b></blockquote>\n\n"
        f"<b>Пользователь:</b> <code>{user_id}</code>",
        limit=1024,
    )


def protected_caption() -> str:
    return sanitize(
        "<blockquote>⛄️ <b>Объект защищён</b></blockquote>\n\n"
        "Этот объект входит в список защиты. Обработка по нему недоступна.",
        limit=1024,
    )


def allow_usage() -> str:
    return sanitize(
        "<blockquote>⛄️ <b>Список защиты</b></blockquote>\n\n"
        "<b>Добавить:</b> <code>/allow @name</code>\n"
        "<b>Удалить:</b> <code>/unallow @name</code>\n"
        "<b>Показать:</b> <code>/allowlist</code>",
        limit=1024,
    )


def allow_list(items: list[str]) -> str:
    body = "<blockquote>⛄️ <b>Список защиты</b></blockquote>\n\n"
    if not items:
        body += "Список пуст."
    else:
        body += "\n".join(f"<code>{escape(item)}</code>" for item in items[:40])
        if len(items) > 40:
            body += f"\n… ещё {len(items) - 40}"
    return sanitize(body, limit=1024)


def allow_added(value: str, added: bool) -> str:
    state = "добавлен" if added else "уже в списке"
    return sanitize(
        f"<blockquote>⛄️ <b>Список защиты</b></blockquote>\n\n"
        f"<b>Объект:</b> <code>{escape(value)}</code> — {state}.",
        limit=1024,
    )


def allow_removed(value: str, removed: bool) -> str:
    state = "удалён" if removed else "в списке не найден"
    return sanitize(
        f"<blockquote>⛄️ <b>Список защиты</b></blockquote>\n\n"
        f"<b>Объект:</b> <code>{escape(value)}</code> — {state}.",
        limit=1024,
    )


def pay_answer(key: str) -> str:
    return sanitize(PAY_ANSWERS.get(key, "Недоступно."), limit=200)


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
    text_value = escape(label)
    if link:
        return f'<a href="{escape(link, quote=True)}">{text_value}</a>'
    return text_value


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
        f"<b>С подпиской:</b> {stats['granted']}\n"
        f"<b>Наблюдений:</b> {stats['watches']}\n"
        f"<b>Сессий:</b> {stats['sessions']}\n"
        f"<b>Каналы:</b> {stats['channels']}",
        limit=1024,
    )


ADMIN_BUTTONS: tuple[Row, ...] = (
    (("📊 Обновить", "admin:stats", "primary"),),
    (("📈 Статистика", "admin:dash", "primary"),),
    (
        ("✅ Выдать доступ", "admin:grant", None),
        ("🚫 Забрать доступ", "admin:revoke", None),
    ),
    (
        ("👁 Наблюдатели", "admin:monitors", None),
        ("🌐 Прокси", "admin:proxies", None),
    ),
    (
        ("🎟 Промокоды", "admin:promos", None),
        ("📢 Рассылка", "admin:broadcast", None),
    ),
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


def admin_done_caption(text_value: str) -> str:
    return sanitize(
        f"<blockquote>⛄️ <b>Готово</b></blockquote>\n\n{escape(text_value)}",
        limit=1024,
    )


def access_revoked() -> str:
    return sanitize(
        "<blockquote>⛄️ <b>Доступ закрыт</b></blockquote>\n\n"
        "Обратитесь к администратору.",
        limit=1024,
    )


def stub_answer(data: str) -> str:
    return sanitize(STUBS.get(data, "Раздел недоступен."), limit=200)


TARGET_PROMPTS: dict[str, str] = {
    "user": "Отправьте ссылку/юзернейм на пользователя:",
    "bot": "Отправьте ссылку/юзернейм на бота:",
    "channel": "Отправьте ссылку на канал:",
    "group": "Отправьте ссылку на группу:",
    "message": "Отправьте ссылку на сообщение:",
    "web": "Отправьте ссылку на цель для web-жалобы:",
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

def cooldown_caption(kind: str, wait: int) -> str:
    name = TARGET_LABELS.get(kind, kind)
    mins, secs = divmod(max(0, int(wait)), 60)
    if mins:
        when = f"{mins} мин {secs:02d} сек"
    else:
        when = f"{secs} сек"
    body = (
        f"<b>Метод на перезарядке</b>\n\n"
        f"<b>Метод:</b> {escape(name)}\n"
        f"<b>Доступен через:</b> {when}"
    )
    return sanitize(f"<blockquote>⛄️ {body}</blockquote>", limit=1024)


# --------------------------------------------------------------------------
# promo codes
# --------------------------------------------------------------------------

PROMO_BUTTONS: tuple[Row, ...] = (
    (("← В профиль", "menu:profile", None),),
)


def promo_caption() -> str:
    return sanitize(
        "<blockquote>🎟 <b>Промокод</b></blockquote>\n\n"
        "Отправьте код сообщением. Одна активация на аккаунт.\n"
        "Нужен <b>@ArchV3Here</b> в имени профиля.",
        limit=1024,
    )


def promo_badge_caption() -> str:
    return sanitize(
        "<blockquote>🎟 <b>Промокод</b></blockquote>\n\n"
        "Коды доступны тем, у кого в имени профиля стоит "
        "<b>@ArchV3Here</b>.\n\n"
        "Настройки Telegram → «Изменить профиль» → добавьте "
        "@ArchV3Here в имя или фамилию, сохраните и вернитесь сюда.",
        limit=1024,
    )


PROMO_BADGE_BUTTONS: tuple[Row, ...] = (
    (("🔁 Проверить", "promo:recheck", "primary"),),
    (("← В профиль", "menu:profile", None),),
)


def promo_days_caption(days: int, label: str) -> str:
    return sanitize(
        f"<blockquote>🎟 <b>Промокод активирован</b></blockquote>\n\n"
        f"<b>Начислено:</b> +{days} дн.\n"
        f"<b>Подписка:</b> {escape(label)}",
        limit=1024,
    )


def promo_discount_caption(percent: int, until: str) -> str:
    return sanitize(
        f"<blockquote>🎟 <b>Промокод активирован</b></blockquote>\n\n"
        f"<b>Скидка:</b> −{percent}%\n"
        f"<b>Действует до:</b> {escape(until)}\n\n"
        "Применяется к оплате картой и криптовалютой.",
        limit=1024,
    )


def promo_error(status: str) -> str:
    lines = {
        "not_found": "Код не найден.",
        "used": "Вы уже активировали этот код.",
        "expired": "Срок действия кода истёк.",
        "exhausted": "Лимит активаций исчерпан.",
        "forever": "У вас бессрочная подписка — дни не нужны.",
    }
    return sanitize(
        "<blockquote>🎟 <b>Промокод</b></blockquote>\n\n"
        + lines.get(status, "Код не подошёл."),
        limit=1024,
    )


def promos_admin_caption(rows: list[dict], note: str = "") -> str:
    body = "<blockquote>🎟 <b>Промокоды</b></blockquote>\n\n"
    if note:
        body += escape(note) + "\n\n"
    if rows:
        for row in rows[:12]:
            limit = row["limit"] if row["limit"] else "∞"
            term = f"до {row['until_date']}" if row.get("until_date") else "бессрочно"
            if row["type"] == "discount":
                value = f"−{row['percent']}%"
            else:
                value = f"+{row['days']} дн."
            state = " · истёк" if row.get("expired") else ""
            body += (f"<code>{escape(row['code'])}</code> — {value} · "
                     f"{row['used']}/{limit} · {term}{state}\n")
    else:
        body += "Кодов пока нет.\n"
    body += ("\n<b>Создать:</b> кнопки ниже или "
             "<code>/promo add КОД 7 100 31.12.2026</code>\n"
             "<b>Удалить:</b> <code>/promo del КОД</code>\n"
             "Лимит 0 — без ограничения.")
    return sanitize(body, limit=1024)


PROMO_ADMIN_BUTTONS: tuple[Row, ...] = (
    (
        ("➕ Дни", "promo:new:days", "primary"),
        ("➖ Скидка", "promo:new:discount", "primary"),
    ),
    (
        ("🔄 Обновить", "admin:promos", None),
        ("← В панель", "admin:menu", None),
    ),
)

PROMO_NEW_BUTTONS: tuple[Row, ...] = (
    (("← Отмена", "admin:promos", None),),
)


def promo_new_caption(kind: str, note: str = "") -> str:
    if kind == "discount":
        form = "КОД 10 50 20.12.2026"
        hint = "Процент 5–90. Лимит и дата необязательны."
    else:
        form = "КОД 7 100 31.12.2026"
        hint = "Дней 1–365. Лимит и дата необязательны."
    body = "<blockquote>🎟 <b>Новый промокод</b></blockquote>\n\n"
    if note:
        body += escape(note) + "\n\n"
    body += (f"Пришлите одной строкой:\n<code>{form}</code>\n\n"
             "<b>Код:</b> 2–24 символа, A–Z, 0–9, «-», «_».\n" + hint)
    return sanitize(body, limit=1024)


# --------------------------------------------------------------------------
# appeal templates
# --------------------------------------------------------------------------

def notes_caption(items: list[dict]) -> str:
    body = ("<blockquote>📝 <b>Шаблоны текста</b></blockquote>\n\n"
            "Шаблон подставляется в обращение одной кнопкой. "
            "{target} заменяется на цель.")
    if items:
        body += f"\n\n<b>Сохранено:</b> {len(items)} из 10\n"
        for index, item in enumerate(items, 1):
            body += f"{index}. {escape(item['title'])}\n"
    else:
        body += "\n\nШаблонов пока нет. Добавьте первый — он появится на шаге текста."
    return sanitize(body.rstrip(), limit=1024)


def notes_buttons(items: list[dict]) -> tuple[Row, ...]:
    rows: list[Row] = [
        ((f"🗑 {sanitize(item['title'], limit=30)}", f"note:del:{index}", None),)
        for index, item in enumerate(items)
    ]
    rows.append((("➕ Добавить", "note:add", "primary"),))
    rows.append((("← В профиль", "menu:profile", None),))
    return tuple(rows)


def template_prompt() -> str:
    return sanitize(
        "<blockquote>📝 <b>Новый шаблон</b></blockquote>\n\n"
        "Отправьте текст. {target} заменится на цель.",
        limit=1024,
    )


def template_saved(total: int) -> str:
    return sanitize(
        f"<blockquote>📝 <b>Шаблон сохранён</b></blockquote>\n\n"
        f"<b>Всего шаблонов:</b> {total}",
        limit=1024,
    )


def template_error(reason: str) -> str:
    lines = {
        "empty": "Текст слишком короткий.",
        "full": "Достигнут лимит: 10 шаблонов. Удалите лишний.",
    }
    return sanitize(
        "<blockquote>📝 <b>Шаблоны</b></blockquote>\n\n"
        + lines.get(reason, "Не удалось сохранить шаблон."),
        limit=1024,
    )


def note_buttons(items: list[dict]) -> tuple[Row, ...]:
    rows: list[Row] = [
        ((f"📝 {sanitize(item['title'], limit=32)}", f"note:t:{index}", None),)
        for index, item in enumerate(items)
    ]
    rows.append((("⏭ Без текста", "note:skip", None),))
    return tuple(rows)


# --------------------------------------------------------------------------
# admin dashboard and proxy panel
# --------------------------------------------------------------------------

def admin_dash_caption(stats: dict) -> str:
    body = (
        "<blockquote>📈 <b>Статистика</b></blockquote>\n\n"
        f"<b>Пользователей:</b> {stats['users']} · "
        f"<b>С подпиской:</b> {stats['granted']}\n"
        f"<b>Активны сегодня:</b> {stats['dau']} · "
        f"<b>за {stats['days']} дней:</b> {stats['active']}\n"
        f"<b>Платили:</b> {stats['payers']} · "
        f"<b>конверсия:</b> {stats['conversion']:.1f}%\n\n"
        f"<b>Обработки:</b> {stats['runs']} запусков\n"
        f"<b>Успешно:</b> {stats['rate']:.1f}% "
        f"({stats['ok']} / {stats['total']})\n"
    )
    if stats["money_lines"]:
        body += "\n<b>Доход за период</b>\n" + "\n".join(stats["money_lines"]) + "\n"
    if stats["reason_lines"]:
        body += "\n<b>Частые причины</b>\n" + "\n".join(stats["reason_lines"])
    return sanitize(body.rstrip(), limit=1024)


DASH_BUTTONS: tuple[Row, ...] = (
    (("🔄 Обновить", "admin:dash", "primary"),),
    (("← В панель", "admin:menu", None),),
)


def admin_proxies_caption(info: dict) -> str:
    last = info.get("last") or {}
    if info.get("age"):
        mins, secs = divmod(int(info["age"]), 60)
        age = f"{mins} мин" if mins else f"{secs} сек"
    else:
        age = "—"
    body = (
        "<blockquote>🌐 <b>Прокси-пул</b></blockquote>\n\n"
        f"<b>Живых:</b> {info['pool']}\n"
        f"<b>Возраст пула:</b> {age}\n"
    )
    if last:
        body += (
            f"<b>Собрано:</b> {last.get('raw', 0)} → "
            f"<b>отобрано:</b> {last.get('good', 0)}\n"
            f"<b>Источников с данными:</b> "
            f"{last.get('sources_ok', 0)} / {last.get('sources_tried', 0)}\n"
            f"<b>Заняло:</b> {last.get('elapsed', 0)} с\n"
        )
        top = (last.get("per_source") or [])[:8]
        if top:
            body += "\n<b>Топ источников</b>\n"
            body += "\n".join(
                f"{escape(item['source'])} — {item['raw']}" for item in top
            )
    else:
        body += "\nПул ещё не собирался в этом запуске."
    return sanitize(body, limit=1024)


PROXY_BUTTONS: tuple[Row, ...] = (
    (("🔄 Обновить пул", "adm:refresh", "primary"),),
    (("← В панель", "admin:menu", None),),
)
