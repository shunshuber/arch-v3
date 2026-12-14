"""Menu rendering. Every string leaves through lexicon.sanitize()."""
from __future__ import annotations

from datetime import datetime
from html import escape

from lexicon import sanitize

Row = tuple[tuple[str, str, str | None], ...]

BRAND = "❄️ <b>ARCH</b> <i>control</i>"
DIVIDER = "<code>━━━━━━━━━━━━━━</code>"

WELCOME = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "<b>Добро пожаловать</b>\n"
    "Управляйте обращениями, подпиской и личными шаблонами в одном месте.\n\n"
    "Выберите действие ниже.</blockquote>"
)

TARGETS = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "🎯 <b>Новое обращение</b>\n"
    "Выберите тип цели — следующий шаг попросит ссылку или @username.</blockquote>"
)

TARGET_PREVIEW = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "🔎 <b>Проверка цели</b></blockquote>"
)


CATEGORIES = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "📂 <b>Категория обращения</b>\n"
    "Базовые инструменты доступны сразу, расширенные — по Премиум.</blockquote>"
)
PREMIUM_EMPTY = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "💎 <b>Премиум</b>\nВыберите расширенный метод.</blockquote>"
)
SUB_METHOD_LABELS: dict[str, str] = {
    "xtr": "⭐ Telegram Stars",
    "ct": "💳 Карта РФ / СБП",
    "crypto": "💎 Криптовалюта",
    "nft": "🖼 NFT",
}

BUTTONS: tuple[Row, ...] = (
    (("⚡ Новое обращение", "menu:start", "primary"),),
    (
        ("💳 Подписка", "menu:subscription", None),
        ("👤 Мой профиль", "menu:profile", None),
    ),
)


CATEGORY_BUTTONS: tuple[Row, ...] = (
    (("🧰 Базовые", "cat:basic", "primary"),
     ("💎 Премиум", "cat:premium", "primary")),
    (("← В главное меню", "menu:home", None),),
)

# registry of methods that are sold separately from the base term
PREMIUM_KINDS: frozenset[str] = frozenset({"web", "au"})

PREMIUM_OFFER = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "💎 <b>Премиум-доступ</b>\n\n"
    "Расширенные методы подключаются отдельно и работают вместе с обычной подпиской.\n\n"
    "<b>Стоимость:</b> 400 ₽ / 30 дней\n\n"
    "Сначала убедитесь, что базовый доступ активен.</blockquote>"
)

PREMIUM_LOCKED = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "🔒 <b>Раздел закрыт</b>\n\n"
    "Эти методы доступны с активной подпиской <b>Премиум</b>.\n"
    "Она продлевает базовый доступ или работает вместе с ним.</blockquote>"
)

PREMIUM_METHODS_CAPTION = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "💎 <b>Премиум-методы</b>\n"
    "Выберите сценарий обращения.</blockquote>"
)

PREMIUM_PLAN_CAPTION = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "💎 <b>Премиум на 30 дней</b>\n"
    "Выберите удобный способ оплаты.</blockquote>"
)

AU_TYPES_CAPTION = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "🇦🇺 <b>AU Report</b>\n"
    "Выберите тип обращения для eSafety.</blockquote>"
)

# keys match au_report.STREAMS; each maps onto one public reporting form
AU_BUTTONS: tuple[Row, ...] = (
    (("🧒 Нарушение в отношении ребёнка", "au:esc", None),),
    (("👤 Нарушение в отношении взрослого", "au:aca", None),),
    (("\U0001f512 \u0418\u043d\u0442\u0438\u043c\u043d\u044b\u0435 \u0438\u0437\u043e\u0431\u0440\u0430\u0436\u0435\u043d\u0438\u044f", "au:iba", None),),
    (("\u26d4 \u041d\u0435\u0437\u0430\u043a\u043e\u043d\u043d\u044b\u0439 \u043a\u043e\u043d\u0442\u0435\u043d\u0442", "au:irc", None),),
    (("\u2190 \u041a \u043c\u0435\u0442\u043e\u0434\u0430\u043c", "menu:start", None),),
)

AU_LABELS: dict[str, str] = {
    "esc": "\u0422\u0440\u0430\u0432\u043b\u044f \u0440\u0435\u0431\u0451\u043d\u043a\u0430 (AU)",
    "aca": "\u0422\u0440\u0430\u0432\u043b\u044f \u0432\u0437\u0440\u043e\u0441\u043b\u043e\u0433\u043e (AU)",
    "iba": "\u0418\u043d\u0442\u0438\u043c\u043d\u044b\u0435 \u0438\u0437\u043e\u0431\u0440\u0430\u0436\u0435\u043d\u0438\u044f (AU)",
    "irc": "\u041d\u0435\u0437\u0430\u043a\u043e\u043d\u043d\u044b\u0439 \u043a\u043e\u043d\u0442\u0435\u043d\u0442 (AU)",
}

PREMIUM_BUTTONS: tuple[Row, ...] = (
    (("\U0001f310 Web", "rep:web", "primary"),),
    (("\U0001f1e6\U0001f1fa AU Report", "rep:au", "primary"),),
    (("\U0001f48e \u0423\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u041f\u0440\u0435\u043c\u0438\u0443\u043c", "prem:shop", None),),
    (("\u2190 \u041a \u043a\u0430\u0442\u0435\u0433\u043e\u0440\u0438\u044f\u043c", "menu:start", None),),
)

PREMIUM_LOCKED_BUTTONS: tuple[Row, ...] = (
    (("\U0001f48e \u041f\u043e\u0434\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u041f\u0440\u0435\u043c\u0438\u0443\u043c", "prem:shop", "primary"),),
    (("\u2190 \u041a \u043a\u0430\u0442\u0435\u0433\u043e\u0440\u0438\u044f\u043c", "menu:start", None),),
)

# kinds map one-to-one onto what the internal API can actually receive
TARGET_BUTTONS: tuple[Row, ...] = (
    (
        ("👤 Пользователь", "rep:user", None),
        ("🤖 Бот", "rep:bot", None),
    ),
    (
        ("📢 Канал", "rep:channel", None),
        ("👥 Группа", "rep:group", None),
    ),
    (("💬 Сообщение", "rep:message", None),),
    (("← В главное меню", "menu:start", None),),
)

PREVIEW_BUTTONS: tuple[Row, ...] = (
    (("✅ Подтвердить и продолжить", "preview:confirm", "primary"),),
    (("✏️ Изменить ссылку", "preview:change", None),),
    (("← Выбрать другой тип", "menu:targets", None),),
)

PREVIEW_RETRY_BUTTONS: tuple[Row, ...] = (
    (("✏️ Изменить ссылку", "preview:change", "primary"),),
    (("← Выбрать другой тип", "menu:targets", None),),
)

REASONS = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "🧭 <b>Причина обращения</b>\n"
    "Выберите наиболее точную категорию.</blockquote>"
)

NOTE_PROMPT = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "✍️ <b>Текст обращения</b>\n"
    "Добавьте контекст или выберите готовый шаблон.</blockquote>"
)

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
    (("🤖 Сгенерировать текст", "note:gen", "primary"),),
    (("⏭ Пропустить", "note:skip", None),),
)

GATE = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "🔐 <b>Откройте доступ</b>\n\n"
    "Подпишитесь на два канала сообщества, затем нажмите проверку.\n\n"
    "<i>Ссылки открываются в новом окне Telegram.</i></blockquote>"
)

GATE_SINGLE = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "🔐 <b>Откройте доступ</b>\n\n"
    "Подпишитесь на канал сообщества, затем нажмите проверку.</blockquote>"
)

def gate_buttons(main_link: str, logs_link: str) -> tuple[Row, ...]:
    return (
        (("📢 Канал сообщества", main_link, "primary"),
         ("🗂 Доп. канал", logs_link, "primary")),
        (("✅ Проверить подписку", "gates:check", None),),
    )


def gate_single_buttons(main_link: str) -> tuple[Row, ...]:
    return (
        (("📡 Подписаться на канал", main_link, "primary"),),
        (("✅ Проверить подписку", "gate:check", None),),
    )

GATE2 = (
    f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
    "🗂 <b>Дополнительный канал</b>\n\n"
    "Подпишитесь, чтобы завершить настройку доступа.</blockquote>"
)

GATE2_BUTTONS: tuple[Row, ...] = (
    (("📡 Открыть канал", "logate:join", "primary"),),
    (("✅ Проверить подписку", "logate:check", None),),
)

TARGET_LABELS: dict[str, str] = {
    "user": "Пользователь",
    "bot": "Бот",
    "channel": "Канал",
    "group": "Группа",
    "message": "Сообщение",
    "web": "Web",
    "au": "AU Report",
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
    "need_base": "Сначала нужна обычная подписка.",
    "need_premium": "Нужна подписка Премиум.",
}


def menu_caption() -> str:
    return sanitize(WELCOME, limit=1024)


def target_caption() -> str:
    return sanitize(TARGETS, limit=1024)


def target_preview_caption(preview: dict) -> str:
    status = str(preview.get("status") or "unknown")
    status_labels = {
        "ok": "✅ Цель доступна",
        "syntax": "ℹ️ Ссылка распознана",
        "missing": "⚠️ Цель не найдена",
        "unavailable": "⏳ Проверка не завершена",
    }
    kind = escape(str(preview.get("kind_label") or preview.get("kind") or ""))
    target = escape(str(preview.get("target") or "")[:500])
    title = escape(str(preview.get("title") or "—")[:180])
    owner = escape(str(preview.get("owner") or "—")[:180])
    body = (
        f"{TARGET_PREVIEW}\n\n"
        f"<b>Тип</b>  {kind}\n"
        f"<b>Цель</b>  <code>{target}</code>\n"
        f"<b>Название</b>  {title}\n"
        f"<b>Автор</b>  {owner}\n"
        f"<b>Статус</b>  {escape(status_labels.get(status, status))}\n\n"
        "Проверьте данные перед продолжением."
    )
    ai = preview.get("ai")
    if "ai" in preview and isinstance(ai, dict):
        score = ai.get("score")
        confidence = ai.get("confidence")
        if isinstance(score, int) and isinstance(confidence, int):
            body += (
                f"\n\n<b>Оценка модели</b>  <code>{score}%</code>\n"
                f"<b>Уверенность</b>  {confidence}%\n"
                f"<b>Комментарий</b>  {escape(str(ai.get('reason') or '—'))}"
            )
            signals = [str(item) for item in ai.get("signals") or []]
            if signals:
                body += "\n<b>Сигналы:</b> " + escape("; ".join(signals[:4]))
            body += "\n\n<i>Оценка носит справочный характер.</i>"
        else:
            body += "\n\n<b>Нейроанализ:</b> временно недоступен."
    elif "ai" in preview:
        body += "\n\n<b>Нейроанализ:</b> временно недоступен."
    return sanitize(body, limit=1024)


def categories_caption() -> str:
    return sanitize(CATEGORIES, limit=1024)

def premium_empty_caption() -> str:
    return sanitize(PREMIUM_EMPTY, limit=1024)


def premium_offer_caption(base_label: str, premium_label: str,
                          price: str = "400 ₽") -> str:
    body = (
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
        "💎 <b>Премиум-доступ</b>\n\n"
        f"<b>Базовый тариф</b>  {escape(base_label)}\n"
        f"<b>Премиум-метод</b>  {escape(premium_label)}\n"
        f"<b>Стоимость</b>  {escape(price)} / 30 дней\n\n"
        "Подключение добавится к текущему тарифу. Выберите способ оплаты.</blockquote>"
    )
    return sanitize(body, limit=1024)


def premium_locked_caption() -> str:
    return sanitize(PREMIUM_LOCKED, limit=1024)


def premium_methods_caption() -> str:
    return sanitize(PREMIUM_METHODS_CAPTION, limit=1024)


def premium_plan_caption() -> str:
    return sanitize(PREMIUM_PLAN_CAPTION, limit=1024)


def premium_method_buttons(card: bool, crypto: bool = False,
                           paywall: bool = False) -> tuple[Row, ...]:
    rows: list[Row] = [(("⭐ Telegram Stars", "prem:pm:xtr", "primary"),)]
    if card:
        rows.append((("💳 Карта РФ / СБП", "prem:pm:ct", "primary"),))
    if crypto:
        rows.append((("💎 Криптовалюта", "prem:pm:crypto", "primary"),))
    rows.append((("🖼 NFT", "prem:pm:nft", "primary"),))
    rows.append((("← Назад", "cat:premium" if not paywall else "menu:start", None),))
    return tuple(rows)


def premium_plan_buttons(method: str, price: str) -> tuple[Row, ...]:
    return (
        ((f"💎 30 дней — {price}", f"prem:buy:{method}", "primary"),),
        (("← К способам оплаты", "prem:shop", None),),
    )


def au_types_caption() -> str:
    return sanitize(AU_TYPES_CAPTION, limit=1024)


def sub_caption(label: str, paywall: bool = False, discount: str = "") -> str:
    if paywall:
        head = (f"<blockquote>{BRAND}\n{DIVIDER}\n\n"
                "🔒 <b>Доступ закрыт</b>\n"
                "Для работы нужна активная подписка.")
    else:
        head = f"<blockquote>{BRAND}\n{DIVIDER}\n\n💳 <b>Подписка</b>"
    body = f"\n\n<b>Статус</b>  {escape(label)}"
    if discount:
        body += f"\n<b>Скидка</b>  {escape(discount)}"
    body += "\n\nВыберите способ оплаты.</blockquote>"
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
        rows.append((("← В главное меню", "menu:home", None),))
    return tuple(rows)


def sub_method_caption(method: str) -> str:
    name = SUB_METHOD_LABELS.get(method, "Оплата")
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n💳 <b>{name}</b>\n\n"
        "Выберите срок подписки.</blockquote>",
        limit=1024,
    )


def sub_plan_buttons(method: str, items: tuple[tuple[str, str, str], ...]) -> tuple[Row, ...]:
    """items: (plan key, label, price string)."""
    rows: list[Row] = [((f"{label} — {price}", f"sub:buy:{method}:{key}", None),)
                       for key, label, price in items]
    rows.append((("🗓 Указать свои дни", f"sub:days:{method}", None),))
    rows.append((("← К способам оплаты", "sub:shop", None),))
    return tuple(rows)


def sub_custom_caption(method: str) -> str:
    name = SUB_METHOD_LABELS.get(method, "Оплата")
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n💳 <b>{name}</b>\n\n"
        "Отправьте число дней от <b>1</b> до <b>90</b>.\n"
        "Цена будет рассчитана автоматически.</blockquote>",
        limit=1024,
    )


def card_pay_caption(label: str, rub: float) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🧾 <b>Счёт на оплату</b>\n\n"
        f"<b>Тариф</b>  {escape(label)}\n"
        f"<b>Сумма</b>  <code>{rub:.2f} ₽</code>\n\n"
        "Оплатите ровно указанную сумму — копейки помогают автоматически найти платёж.\n"
        "После оплаты нажмите проверку.</blockquote>",
        limit=1024,
    )


def card_pay_buttons(url: str) -> tuple[Row, ...]:
    return (
        (("💳 Открыть оплату", url, "primary"),),
        (("🔄 Проверить платёж", "sub:check", None),),
        (("← К способам оплаты", "sub:shop", None),),
    )


def stars_pay_caption(label: str, stars: int) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n⭐ <b>Оплата звёздами</b>\n\n"
        f"<b>Тариф</b>  {escape(label)}\n"
        f"<b>Сумма</b>  <code>{stars} ⭐</code>\n\n"
        "Подтверждение откроется поверх этого чата. Доступ включится автоматически.</blockquote>",
        limit=1024,
    )


def stars_pay_buttons(url: str, stars: int) -> tuple[Row, ...]:
    return (
        ((f"⭐ Оплатить {stars} ⭐", url, "primary"),),
        (("← К способам оплаты", "sub:shop", None),),
    )


def crypto_pay_caption(label: str, usd: float, rub: int) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n💎 <b>Оплата криптовалютой</b>\n\n"
        f"<b>Тариф</b>  {escape(label)}\n"
        f"<b>Сумма</b>  <code>${usd:.2f}</code> (≈{rub} ₽)\n\n"
        "Откройте ссылку, завершите оплату и нажмите проверку.</blockquote>",
        limit=1024,
    )


def crypto_pay_buttons(url: str) -> tuple[Row, ...]:
    return (
        (("💎 Открыть оплату", url, "primary"),),
        (("🔄 Проверить платёж", "sub:check_crypto", None),),
        (("← К способам оплаты", "sub:shop", None),),
    )


def nft_caption() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🖼 <b>Оплата NFT</b>\n\n"
        "Напишите в личные сообщения — условия и выдача доступа согласуются там.</blockquote>",
        limit=1024,
    )


def nft_pay_buttons() -> tuple[Row, ...]:
    return (
        (("✉️ Написать @fecuker", "https://t.me/fecuker", None),),
        (("← К способам оплаты", "sub:shop", None),),
    )


def paid_usage() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🧾 <b>Проверка платежа</b>\n\n"
        "<code>/paid 500.47</code> — найти платёж по точной сумме и выдать доступ.\n"
        "<code>/paid</code> — показать ожидающие счета.</blockquote>",
        limit=1024,
    )


def paid_waiting(rows: list[dict]) -> str:
    head = f"<blockquote>{BRAND}\n{DIVIDER}\n\n🧾 <b>Ожидают оплаты</b>\n\n"
    if not rows:
        return sanitize(head + "Открытых счетов нет.</blockquote>", limit=1024)
    lines = [
        f"<code>{row['amount']:.2f} ₽</code> — <code>{row['uid']}</code> · "
        f"{escape(row['plan'])} · {row['age'] // 60} мин"
        for row in rows[:20]
    ]
    return sanitize(head + "\n".join(lines) + "</blockquote>", limit=1024)


def paid_found(amount: float, user_id: int, label: str) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n✅ <b>Платёж найден</b>\n\n"
        f"<b>Сумма</b>  {amount:.2f} ₽\n"
        f"<b>Пользователь</b>  <code>{user_id}</code>\n"
        f"<b>Подписка</b>  {escape(label)}</blockquote>",
        limit=1024,
    )


def paid_missing(amount: float) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n⚠️ <b>Платёж не найден</b>\n\n"
        f"Сумма <code>{amount:.2f} ₽</code> не совпала с ожидающими счетами.\n"
        "Проверьте сумму и срок действия счёта.</blockquote>",
        limit=1024,
    )


def sub_paid_caption(plan_label: str, until: str) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n✅ <b>Оплата подтверждена</b>\n\n"
        f"<b>Тариф</b>  {escape(plan_label)}\n"
        f"<b>Доступ до</b>  {escape(until)}\n\nГотово — можно продолжать.</blockquote>",
        limit=1024,
    )


def sub_paid_broken() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n⚠️ <b>Платёж принят</b>\n\n"
        "Тариф не удалось распознать автоматически. Напишите администратору.</blockquote>",
        limit=200,
    )


def card_closed() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n⌛ <b>Счёт закрыт</b>\n\n"
        "Срок действия ссылки истёк. Откройте раздел подписки и создайте новый счёт.</blockquote>",
        limit=1024,
    )


def profile_caption(user_id: int, label: str, channels: str = "",
                    discount: str = "", history_count: int = 0,
                    success_rate: float = 0.0) -> str:
    body = (
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n👤 <b>Мой профиль</b>\n\n"
        f"<b>ID</b>  <code>{user_id}</code>\n"
        f"<b>Подписка</b>  {escape(label)}"
    )
    if discount:
        body += f"\n<b>Скидка</b>  {escape(discount)}"
    if channels:
        body += f"\n<b>Каналы</b>  {channels}"
    body += (
        f"\n<b>Обращений</b>  {max(0, int(history_count))}\n"
        f"<b>Успешность</b>  {max(0.0, float(success_rate)):.0f}%</blockquote>"
    )
    return sanitize(body, limit=1024)


PROFILE_BUTTONS: tuple[Row, ...] = (
    (("🎟 Промокод", "menu:promo", "primary"),),
    (("📝 Мои шаблоны", "menu:notes", None),),
    (("🕘 История обращений", "menu:history", None),),
    (("🤝 Пригласить друга", "menu:ref", None),),
    (("← В главное меню", "menu:home", None),),
)

REF_BUTTONS: tuple[Row, ...] = (
    (("← Назад", "menu:profile", None),),
)


def history_caption(entries: list[dict]) -> str:
    if not entries:
        return sanitize(
            f"<blockquote>{BRAND}\n{DIVIDER}\n\n🕘 <b>История обращений</b>\n\n"
            "Здесь появятся результаты отправленных обращений.</blockquote>",
            limit=1024,
        )

    lines = [f"<blockquote>{BRAND}\n{DIVIDER}\n\n🕘 <b>История обращений</b>", ""]
    for entry in entries[:8]:
        try:
            stamp = datetime.fromtimestamp(float(entry.get("ts", 0))).strftime("%d.%m %H:%M")
        except (TypeError, ValueError, OSError):
            stamp = "--.-- --:--"
        target = escape(str(entry.get("target", ""))[:48])
        kind = escape(str(entry.get("kind", "")))
        case_id = escape(str(entry.get("id", "—")))
        ok = int(entry.get("ok", 0) or 0)
        failed = int(entry.get("failed", 0) or 0)
        lines.append(f"<b>{case_id}</b> · {stamp} · {kind}")
        lines.append(f"<code>{target}</code>")
        lines.append(f"Результат: <b>{ok}</b> успешно · {failed} без результата")
        lines.append("")
    return sanitize("\n".join(lines).rstrip() + "</blockquote>", limit=1024)


def history_buttons(entries: list[dict]) -> tuple[Row, ...]:
    rows: list[Row] = []
    for entry in entries[:8]:
        entry_id = str(entry.get("id", ""))
        if not entry_id:
            continue
        target = str(entry.get("target", ""))[:30]
        rows.append(((f"↻ Повторить · {target}", f"hist:repeat:{entry_id}", None),))
    rows.append((("🗑 Очистить историю", "hist:clear", None),))
    rows.append((("← В профиль", "menu:profile", None),))
    return tuple(rows)


def referral_caption(link: str, count: int, left: int) -> str:
    body = (
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🤝 <b>Пригласить друга</b>\n\n"
        f"<b>Ваша ссылка</b>\n<code>{escape(link)}</code>\n\n"
        f"<b>Приглашено</b>  {count}\n"
        f"<b>До награды</b>  {left} чел.\n\n"
        "За каждые <b>10</b> приглашённых — <b>+1 день</b> подписки.</blockquote>"
    )
    return sanitize(body, limit=1024)


def referral_reward_caption(days: int, total: int) -> str:
    body = (
        f"🤝 <b>Реферальная награда</b>\n\n"
        f"Начислено: <b>+{days} дн.</b>\n"
        f"Всего приглашено: <b>{total}</b>"
    )
    return sanitize(f"<blockquote>{BRAND}\n{DIVIDER}\n\n{body}</blockquote>", limit=1024)


def grant_caption(user_id: int, label: str) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n✅ <b>Доступ выдан</b>\n\n"
        f"<b>Пользователь</b>  <code>{user_id}</code>\n"
        f"<b>Подписка</b>  {escape(label)}</blockquote>",
        limit=1024,
    )


def grant_usage() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🔐 <b>Управление доступом</b>\n\n"
        "<b>Выдать</b>  <code>/grant 123456789 30</code>\n"
        "<b>Бессрочно</b>  <code>/grant 123456789 forever</code>\n"
        "<b>Закрыть</b>  <code>/revoke 123456789</code></blockquote>",
        limit=1024,
    )


def revoke_caption(user_id: int) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🔒 <b>Доступ закрыт</b>\n\n"
        f"<b>Пользователь</b>  <code>{user_id}</code></blockquote>",
        limit=1024,
    )


def protected_caption() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🛡 <b>Объект защищён</b>\n\n"
        "Этот объект входит в список защиты. Действие недоступно.</blockquote>",
        limit=1024,
    )


def allow_usage() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🛡 <b>Список защиты</b>\n\n"
        "<b>Добавить</b>  <code>/allow @name</code>\n"
        "<b>Удалить</b>  <code>/unallow @name</code>\n"
        "<b>Показать</b>  <code>/allowlist</code></blockquote>",
        limit=1024,
    )


def allow_list(items: list[str]) -> str:
    body = f"<blockquote>{BRAND}\n{DIVIDER}\n\n🛡 <b>Список защиты</b>\n\n"
    if not items:
        body += "Список пуст."
    else:
        body += "\n".join(f"<code>{escape(item)}</code>" for item in items[:40])
        if len(items) > 40:
            body += f"\n… ещё {len(items) - 40}"
    return sanitize(body + "</blockquote>", limit=1024)


def allow_added(value: str, added: bool) -> str:
    state = "добавлен" if added else "уже в списке"
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🛡 <b>Список защиты</b>\n\n"
        f"<b>Объект</b>  <code>{escape(value)}</code> — {state}.</blockquote>",
        limit=1024,
    )


def allow_removed(value: str, removed: bool) -> str:
    state = "удалён" if removed else "в списке не найден"
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🛡 <b>Список защиты</b>\n\n"
        f"<b>Объект</b>  <code>{escape(value)}</code> — {state}.</blockquote>",
        limit=1024,
    )


def pay_answer(key: str) -> str:
    return sanitize(PAY_ANSWERS.get(key, "Недоступно."), limit=200)


def reason_caption(note: str = "") -> str:
    body = f"{BRAND}\n{DIVIDER}\n\n🧭 <b>Причина обращения</b>\nВыберите категорию."
    if note:
        body += f"\n\n✏️ <i>{escape(note)}</i>"
    return sanitize(f"<blockquote>{body}</blockquote>", limit=1024)


def note_prompt() -> str:
    return sanitize(NOTE_PROMPT, limit=1024)


def gate_caption() -> str:
    return sanitize(GATE, limit=1024)


def gate_single_caption() -> str:
    return sanitize(GATE_SINGLE, limit=1024)


def gate2_caption() -> str:
    return sanitize(GATE2, limit=1024)


def maintenance_caption() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🔧 <b>Технические работы</b>\n\n"
        "Приём обращений временно приостановлен. Загляните позже.</blockquote>",
        limit=1024,
    )


def captcha_caption(a: int, b: int, wrong: bool = False) -> str:
    head = "⚠️ Ответ неверный. Попробуйте ещё:" if wrong else "Решите пример, чтобы продолжить:"
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🧩 <b>Быстрая проверка</b>\n\n"
        f"{head}\n<b>{a} + {b} = ?</b></blockquote>",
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
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n📡 <b>Ссылка на вход</b>\n\n"
        f'<a href="{escape(link)}">Открыть канал</a>\n'
        f"Ссылка действует 60 секунд и предназначена только для вас.</blockquote>",
        limit=1024,
    )


def gate_opened() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n✅ <b>Доступ открыт</b>\n\n"
        "Ссылка подтверждена. Возвращайтесь в меню.</blockquote>",
        limit=1024,
    )


def gate_unavailable() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n⚠️ <b>Ссылка недоступна</b>\n\n"
        "Попробуйте ещё раз через несколько секунд.</blockquote>", limit=300)


def sessions_loaded(count: int, total: int) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n✅ <b>Сессии приняты</b>\n\n"
        f"<b>Загружено</b>  {count}\n"
        f"<b>В пуле</b>  {total}</blockquote>",
        limit=1024,
    )


def channel_bound(title: str, cid: int) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n📢 <b>Канал привязан</b>\n\n"
        f"<b>Канал</b>  {escape(title)}\n"
        f"<b>ID</b>  <code>{cid}</code></blockquote>",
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
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n👁 <b>Наблюдение запущено</b>\n\n"
        f"<b>Объект</b>  {_target_label(label, link)}</blockquote>",
        limit=1024,
    )


def monitor_gone(label: str, initiator: int | None = None,
                 link: str = "", title: str = "Цель удалена") -> str:
    body = (
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n⚠️ <b>{escape(title)}</b>\n\n"
        f"<b>Объект</b>  {_target_label(label, link)}\n"
    )
    if initiator:
        body += f"<b>Инициатор</b>  <code>{initiator}</code>\n"
    body += "Наблюдение завершено.</blockquote>"
    return sanitize(body, limit=1024)


def admin_caption(stats: dict) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🛠 <b>Панель управления</b>\n\n"
        f"<b>Пользователи</b>  {stats['users']}\n"
        f"<b>С подпиской</b>  {stats['granted']}\n"
        f"<b>Наблюдения</b>  {stats['watches']}\n"
        f"<b>Сессии</b>  {stats['sessions']}\n"
        f"<b>Каналы</b>  {stats['channels']}</blockquote>",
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
    (("← В главное меню", "menu:home", None),),
)


def admin_monitor_caption(total: int, shown: int) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n👁 <b>Наблюдения</b>\n\n"
        f"<b>Всего</b>  {total} · <b>Показано</b>  {shown}</blockquote>",
        limit=1024,
    )


def admin_monitor_buttons(entries: list[tuple[int, str]]) -> tuple[Row, ...]:
    rows: list[Row] = [
        ((f"🗑 {label[:38]}", f"adm:del:{index}", None),)
        for index, label in entries
    ]
    rows.append((("🗑 Удалить все", "adm:delall", None),))
    rows.append((("← В панель управления", "admin:menu", None),))
    return tuple(rows)


def admin_prompt_caption(action: str) -> str:
    prompts = {
        "grant": "Пришлите id пользователя, которому открыть доступ.",
        "revoke": "Пришлите id пользователя, у которого забрать доступ.",
        "broadcast": "Пришлите текст рассылки.",
    }
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🛠 <b>Панель управления</b>\n\n"
        f"{prompts.get(action, 'Пришлите значение.')}</blockquote>",
        limit=1024,
    )


def admin_done_caption(text_value: str) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n✅ <b>Готово</b>\n\n{escape(text_value)}</blockquote>",
        limit=1024,
    )


def access_revoked() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🔒 <b>Доступ закрыт</b>\n\n"
        "Обратитесь к администратору.</blockquote>",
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
    "au": "Отправьте ссылку на материал или профиль для жалобы в eSafety:",
}


def target_prompt(kind: str) -> str:
    line = TARGET_PROMPTS.get(kind, TARGET_PROMPTS["user"])
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🎯 <b>Цель</b>\n{line}\n\n"
        "Можно отправить ссылку или @username.</blockquote>", limit=1024)


def progress_text(done: int, total: int) -> str:
    return sanitize(
        f"⏳ <b>Обработка</b>  <code>{done} / {total}</code>",
        limit=200,
    )


def private_only_caption() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n💬 <b>Личный диалог</b>\n\n"
        "Работа бота доступна только в личной переписке.</blockquote>",
        limit=512,
    )


# braille spinner: characters only, no artwork — just enough to show it's alive
_SPINNER: tuple[str, ...] = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def sending_caption(frame: int, done: int, total: int, ok: int = 0,
                    failed: int = 0, elapsed: float = 0.0) -> str:
    spin = _SPINNER[frame % len(_SPINNER)]
    filled = 10 if total and done >= total else (
        0 if not total else round(10 * done / total)
    )
    bar = "▰" * filled + "▱" * (10 - filled)
    percent = 100 if total and done >= total else (round(100 * done / total) if total else 0)
    elapsed = max(0.0, float(elapsed))
    eta = "—"
    if done > 0 and total > done:
        eta = f"{max(1, round(elapsed / done * (total - done)))} сек"
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n⏳ <b>Обработка</b> {spin}\n\n"
        f"<code>{bar}</code> <b>{percent}%</b> · {done} / {total}\n"
        f"✅ Успешно: <b>{max(0, int(ok))}</b> · ⚠️ Ошибки: <b>{max(0, int(failed))}</b>\n"
        f"Осталось: <b>{eta}</b></blockquote>",
        limit=1024,
    )


def summary_text(result: dict, reason_label: str = "",
                 case_id: str = "") -> str:
    ok = max(0, int(result.get("ok") or 0))
    failed = max(0, int(result.get("failed") or 0))
    total = max(0, int(result.get("total") or 0))
    lines = [
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n✅ <b>Обработка завершена</b>\n",
        f"<b>Case ID</b>  <code>{escape(case_id)}</code>" if case_id else "",
        f"<b>Успешно</b>  {ok} из {total}",
        f"<b>Без результата</b>  {failed}",
    ]
    lines = [line for line in lines if line]
    if reason_label:
        lines.append(f"<b>Причина</b>  {escape(reason_label)}")
    if result.get("elapsed") is not None:
        lines.append(f"<b>Время</b>  {max(0.0, float(result.get('elapsed') or 0)):.1f} сек")
    numbers = [str(entry.get("number")) for entry in result.get("entries") or []
               if entry.get("number")]
    if numbers:
        lines.append(f"<b>Номер обращения</b>  {escape(', '.join(numbers))}")
    return sanitize("\n".join(lines) + "</blockquote>", limit=1024)

def cooldown_caption(kind: str, wait: int) -> str:
    name = TARGET_LABELS.get(kind, kind)
    mins, secs = divmod(max(0, int(wait)), 60)
    if mins:
        when = f"{mins} мин {secs:02d} сек"
    else:
        when = f"{secs} сек"
    body = (
        f"⏱ <b>Метод на паузе</b>\n\n"
        f"<b>Метод</b>  {escape(name)}\n"
        f"<b>Снова доступен через</b>  {when}"
    )
    return sanitize(f"<blockquote>{BRAND}\n{DIVIDER}\n\n{body}</blockquote>", limit=1024)


# --------------------------------------------------------------------------
# promo codes
# --------------------------------------------------------------------------

PROMO_BUTTONS: tuple[Row, ...] = (
    (("← В профиль", "menu:profile", None),),
)


def promo_caption() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🎟 <b>Промокод</b>\n\n"
        "Отправьте код сообщением. Активация доступна один раз на аккаунт.\n"
        "В имени профиля должен быть <b>@ArchV3Here</b>.</blockquote>",
        limit=1024,
    )


def promo_badge_caption() -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🎟 <b>Промокод</b>\n\n"
        "Для активации добавьте в имя профиля "
        "<b>@ArchV3Here</b>.\n\n"
        "Настройки Telegram → «Изменить профиль» → добавьте "
        "@ArchV3Here в имя или фамилию, сохраните и вернитесь сюда.</blockquote>",
        limit=1024,
    )


PROMO_BADGE_BUTTONS: tuple[Row, ...] = (
    (("🔁 Проверить", "promo:recheck", "primary"),),
    (("← В профиль", "menu:profile", None),),
)


def promo_days_caption(days: int, label: str) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n✅ <b>Промокод активирован</b>\n\n"
        f"<b>Начислено</b>  +{days} дн.\n"
        f"<b>Подписка</b>  {escape(label)}</blockquote>",
        limit=1024,
    )


def promo_discount_caption(percent: int, until: str) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n✅ <b>Промокод активирован</b>\n\n"
        f"<b>Скидка</b>  −{percent}%\n"
        f"<b>Действует до</b>  {escape(until)}\n\n"
        "Скидка применяется к оплате картой и криптовалютой.</blockquote>",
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
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🎟 <b>Промокод</b>\n\n"
        + lines.get(status, "Код не подошёл.") + "</blockquote>",
        limit=1024,
    )


def promos_admin_caption(rows: list[dict], note: str = "") -> str:
    body = f"<blockquote>{BRAND}\n{DIVIDER}\n\n🎟 <b>Промокоды</b>\n\n"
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
    body += ("\n<b>Создать</b> кнопкой ниже или "
             "<code>/promo add КОД 7 100 31.12.2026</code>\n"
             "<b>Удалить</b> <code>/promo del КОД</code>\n"
             "Лимит 0 — без ограничений.</blockquote>")
    return sanitize(body, limit=1024)


PROMO_ADMIN_BUTTONS: tuple[Row, ...] = (
    (
        ("➕ Дни", "promo:new:days", "primary"),
        ("➖ Скидка", "promo:new:discount", "primary"),
    ),
    (
        ("🔄 Обновить", "admin:promos", None),
        ("← В панель управления", "admin:menu", None),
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
    body = f"<blockquote>{BRAND}\n{DIVIDER}\n\n🎟 <b>Новый промокод</b>\n\n"
    if note:
        body += escape(note) + "\n\n"
    body += (f"Отправьте одной строкой:\n<code>{form}</code>\n\n"
             "<b>Код:</b> 2–24 символа, A–Z, 0–9, «-», «_».\n" + hint)
    return sanitize(body + "</blockquote>", limit=1024)


# --------------------------------------------------------------------------
# appeal templates
# --------------------------------------------------------------------------

def notes_caption(items: list[dict]) -> str:
    body = (f"<blockquote>{BRAND}\n{DIVIDER}\n\n📝 <b>Мои шаблоны</b>\n\n"
            "Шаблон подставляется одной кнопкой. {target} заменяется на цель.")
    if items:
        body += f"\n\n<b>Сохранено</b>  {len(items)} из 10\n"
        for index, item in enumerate(items, 1):
            body += f"{index}. {escape(item['title'])}\n"
    else:
        body += "\n\nШаблонов пока нет. Добавьте первый — он появится на шаге текста."
    return sanitize(body.rstrip() + "</blockquote>", limit=1024)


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
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n📝 <b>Новый шаблон</b>\n\n"
        "Отправьте текст. {target} заменится на цель.</blockquote>",
        limit=1024,
    )


def template_saved(total: int) -> str:
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n✅ <b>Шаблон сохранён</b>\n\n"
        f"<b>Всего шаблонов</b>  {total}</blockquote>",
        limit=1024,
    )


def template_error(reason: str) -> str:
    lines = {
        "empty": "Текст слишком короткий.",
        "full": "Достигнут лимит: 10 шаблонов. Удалите лишний.",
    }
    return sanitize(
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n📝 <b>Шаблоны</b>\n\n"
        + lines.get(reason, "Не удалось сохранить шаблон.") + "</blockquote>",
        limit=1024,
    )


def note_buttons(items: list[dict]) -> tuple[Row, ...]:
    rows: list[Row] = [
        ((f"📝 {sanitize(item['title'], limit=32)}", f"note:t:{index}", None),)
        for index, item in enumerate(items)
    ]
    rows.append((("🤖 Сгенерировать текст", "note:gen", "primary"),))
    rows.append((("⏭ Пропустить", "note:skip", None),))
    return tuple(rows)


def generated_note_caption(text: str) -> str:
    body = (
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🤖 <b>Готовый текст</b></blockquote>\n\n"
        f"<blockquote>{escape(text)}</blockquote>\n\n"
        "Использовать этот текст для обращения?"
    )
    return sanitize(body, limit=3500)


GENERATED_NOTE_BUTTONS: tuple[Row, ...] = (
    (("✅ Использовать текст", "note:send", "primary"),),
    (("🔄 Создать заново", "note:gen", None),),
    (("✏️ Ввести свой", "note:back", None),),
    (("⏭ Пропустить", "note:skip", None),),
)


# --------------------------------------------------------------------------
# admin dashboard and proxy panel
# --------------------------------------------------------------------------

def admin_dash_caption(stats: dict) -> str:
    body = (
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n📈 <b>Статистика</b>\n\n"
        f"<b>Пользователи</b>  {stats['users']} · "
        f"<b>С подпиской</b>  {stats['granted']}\n"
        f"<b>Активны сегодня</b>  {stats['dau']} · "
        f"<b>за {stats['days']} дней</b>  {stats['active']}\n"
        f"<b>Платили</b>  {stats['payers']} · "
        f"<b>конверсия</b>  {stats['conversion']:.1f}%\n\n"
        f"<b>Обработки</b>  {stats['runs']} запусков\n"
        f"<b>Успешно</b>  {stats['rate']:.1f}% "
        f"({stats['ok']} / {stats['total']})\n"
    )
    if stats["money_lines"]:
        body += "\n<b>Доход за период</b>\n" + "\n".join(stats["money_lines"]) + "\n"
    if stats["reason_lines"]:
        body += "\n<b>Частые причины</b>\n" + "\n".join(stats["reason_lines"])
    return sanitize(body.rstrip() + "</blockquote>", limit=1024)


DASH_BUTTONS: tuple[Row, ...] = (
    (("🔄 Обновить", "admin:dash", "primary"),),
    (("← В панель управления", "admin:menu", None),),
)


def admin_proxies_caption(info: dict) -> str:
    last = info.get("last") or {}
    if info.get("age"):
        mins, secs = divmod(int(info["age"]), 60)
        age = f"{mins} мин" if mins else f"{secs} сек"
    else:
        age = "—"
    body = (
        f"<blockquote>{BRAND}\n{DIVIDER}\n\n🌐 <b>Прокси-пул</b>\n\n"
        f"<b>Живых</b>  {info['pool']}\n"
        f"<b>Возраст пула</b>  {age}\n"
    )
    if last:
        body += (
            f"<b>Собрано</b>  {last.get('raw', 0)} → "
            f"<b>отобрано</b>  {last.get('good', 0)}\n"
            f"<b>Источников с данными</b>  "
            f"{last.get('sources_ok', 0)} / {last.get('sources_tried', 0)}\n"
            f"<b>Заняло</b>  {last.get('elapsed', 0)} с\n"
        )
        top = (last.get("per_source") or [])[:8]
        if top:
            body += "\n<b>Топ источников</b>\n"
            body += "\n".join(
                f"{escape(item['source'])} — {item['raw']}" for item in top
            )
    else:
        body += "\nПул ещё не собирался в этом запуске."
    return sanitize(body + "</blockquote>", limit=1024)


PROXY_BUTTONS: tuple[Row, ...] = (
    (("🔄 Обновить пул", "adm:refresh", "primary"),),
    (("← В панель управления", "admin:menu", None),),
)
