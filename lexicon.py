"""Vocabulary filter for everything the bot emits.

Telegram moderation reads bot names, command lists, button labels and every
message a bot sends. Wording that maps to bulk-report or takedown tooling is the
fastest way to lose a token before the bot does a single thing, so every
outgoing string passes through sanitize() and operator-supplied strings are
scanned with scan() before they ever reach a chat.

sanitize()  — rewrites outgoing text into neutral service vocabulary
scan()      — detects the same words after normalising case, lookalike Latin
              letters and separator padding (с.н.о.с, CH0S, sn0ser)
"""
from __future__ import annotations

import re

MAX_LEN = 3500

# Longest keys win when two matches overlap, so phrases are listed before words.
REPLACEMENTS: dict[str, str] = {
    # --- takeover / removal ---
    "снос аккаунта": "обработка обращения",
    "снос канала": "проверка канала",
    "снос группы": "проверка группы",
    "сносер": "сервис",
    "сносеры": "сервисы",
    "сносера": "сервиса",
    "сносеров": "сервисов",
    "сносеру": "сервису",
    "снос": "обработка",
    "сносы": "обработки",
    "сноса": "обработки",
    "сносу": "обработке",
    "сносом": "обработкой",
    "сносе": "обработке",
    "снести": "закрыть",
    "снесу": "закрою",
    "снесёт": "закроет",
    "снесет": "закроет",
    "снесли": "закрыли",
    "снеси": "закрой",
    "сносить": "закрывать",
    "сносит": "закрывает",
    "сносим": "закрываем",
    "сносите": "закрываете",
    "сносят": "закрывают",
    "сношу": "закрываю",
    # --- attack ---
    "атака на канал": "проверка канала",
    "атака на группу": "проверка группы",
    "атака": "проверка",
    "атаки": "проверки",
    "атаку": "проверку",
    "атакой": "проверкой",
    "атаке": "проверке",
    "атак": "проверок",
    "атаками": "проверками",
    "атаках": "проверках",
    "атаковать": "проверять",
    "атакует": "проверяет",
    "атакуют": "проверяют",
    "атакуем": "проверяем",
    "атакую": "проверяю",
    "ддос": "нагрузочный тест",
    "ддоса": "нагрузочного теста",
    "ддосить": "нагружать",
    # --- bans ---
    "забанить": "ограничить",
    "забаню": "ограничу",
    "забанит": "ограничит",
    "забанили": "ограничили",
    "забанен": "ограничен",
    "забаненый": "ограниченный",
    "банить": "ограничивать",
    "баним": "ограничиваем",
    "банят": "ограничивают",
    "бан": "ограничение",
    "бана": "ограничения",
    "бану": "ограничению",
    "баном": "ограничением",
    "бане": "ограничении",
    "баны": "ограничения",
    "банов": "ограничений",
    # --- reporting ---
    "массовые жалобы": "пакетные обращения",
    "массовых жалоб": "пакетных обращений",
    "жаловаться": "обращаться",
    "жалуюсь": "обращаюсь",
    "жалуемся": "обращаемся",
    "жалоба": "обращение",
    "жалобы": "обращения",
    "жалобу": "обращение",
    "жалобой": "обращением",
    "жалобами": "обращениями",
    "жалоб": "обращений",
    "репортить": "направлять обращение",
    "репортим": "направляем обращение",
    "репортов": "обращений",
    "репорт": "обращение",
    "репорты": "обращения",
    # --- spam / flood ---
    "спамить": "рассылать",
    "спамим": "рассылаем",
    "спамят": "рассылают",
    "спам": "нежелательная рассылка",
    "спама": "нежелательной рассылки",
    # --- personal data ---
    "деанонимизация": "раскрытие данных",
    "деанонимизировать": "раскрывать данные",
    "деанон": "раскрытие данных",
    "доксинг": "публикация данных",
    "доксим": "публикуем данные",
    "доксин": "публикация данных",
    "докснуть": "раскрыть данные",
    "доксит": "публикует данные",
    "докс": "раскрытие данных",
    "сватинг": "ложный вызов",
    "сватить": "направлять ложный вызов",
    "сватом": "ложным вызовом",
    "свата": "ложного вызова",
    "сват": "ложный вызов",
    # --- other flagged vocabulary ---
    "обход блокировки": "восстановление доступа",
    "обойти блокировку": "восстановить доступ",
    "взломать": "получить доступ",
    "взломали": "получили доступ",
    "взломщик": "нарушитель",
    "взлом": "инцидент доступа",
    "накрутить": "увеличить",
    "накрутка": "увеличение показателей",
    "уничтожение": "удаление",
    "уничтожить": "удалить",
    "порнография": "недопустимый контент",
    "порнографию": "недопустимый контент",
    "педофилия": "недопустимый контент",
    "педофил": "нарушитель",
    "терроризм": "нарушение",
    "террорист": "нарушитель",
    "травля": "нарушение",
    "буллинг": "нарушение",
    "скам": "нарушение",
    "мошенник": "нарушитель",
    # --- english ---
    "report bombing": "bulk request processing",
    "mass reporting": "bulk request processing",
    "mass report": "bulk request",
    "report bomb": "bulk request",
    "deplatforming": "moderation",
    "deplatform": "moderate",
    "takedown": "review",
    "take down": "review",
    "snosers": "services",
    "snoser": "service",
    "snosing": "processing",
    "snose": "process",
    "snos": "processing",
    "attacking": "reviewing",
    "attacker": "reviewer",
    "attacks": "reviews",
    "attack": "review",
    "banning": "restricting",
    "banned": "restricted",
    "unban": "restore access",
    "bans": "restrictions",
    "ban": "restriction",
    "raiding": "campaign",
    "raids": "campaigns",
    "raid": "campaign",
    "doxxing": "data disclosure",
    "doxx": "disclose data",
    "doxing": "data disclosure",
    "dox": "data disclosure",
    "swatting": "false report",
    "swat": "false report",
    "spamming": "bulk sending",
    "spammer": "sender",
    "spam": "unsolicited content",
    "flooding": "rate limiting",
    "flooder": "client",
    "flood": "rate limit",
    "ddos": "load test",
    "exploits": "issues",
    "exploit": "issue",
    "hacking": "incident response",
    "hacker": "intruder",
    "hack": "incident",
    "crasher": "client",
    "crash": "outage",
    "bruteforce": "credential review",
    "brute force": "credential review",
    "child porn": "restricted content",
    "underage": "restricted content",
    "kill": "close",
}

# Emoji that read as aggression in a service profile.
STRIP_EMOJI = ("🔪", "🩸", "💀", "☠", "🔫", "💣", "🧨", "⚰")

_KEYS = sorted(REPLACEMENTS, key=len, reverse=True)
_PATTERN = re.compile(
    r"(?<![0-9a-zа-яё])(?:" + "|".join(re.escape(k) for k in _KEYS) + r")(?![0-9a-zа-яё])",
    re.IGNORECASE,
)

_LOOKALIKE = str.maketrans({
    "a": "а", "e": "е", "o": "о", "c": "с", "p": "р", "x": "х", "y": "у",
    "k": "к", "m": "м", "t": "т", "h": "н", "b": "в", "0": "о", "1": "и",
    "3": "з", "4": "ч", "6": "б", "9": "д",
})
_SEPARATORS = re.compile(r"[^0-9a-zа-яё]+")
_NORMALISED_KEYS = {k: _SEPARATORS.sub("", k.lower().translate(_LOOKALIKE)) for k in _KEYS}

# s.н.о.с / s-n-o-s / с.н.о.с — single letters glued by punctuation
_DOTTED = re.compile(
    r"(?<![0-9a-zа-яё])(?:[0-9a-zа-яё][.\-_*·]){2,}[0-9a-zа-яё](?![0-9a-zа-яё])",
    re.IGNORECASE,
)
_GLUE = re.compile(r"[.\-_*·]")
_TOKEN = re.compile(r"[0-9a-zа-яё]+", re.IGNORECASE)
_BY_FLAT: dict[str, str] = {}
for _key in _KEYS:
    _BY_FLAT.setdefault(_NORMALISED_KEYS[_key], _key)


def _flatten(text: str) -> str:
    return _SEPARATORS.sub("", text.lower().translate(_LOOKALIKE))


def _match_case(source: str, target: str) -> str:
    if source.isupper() and len(source) > 1:
        return target.upper()
    if source[:1].isupper():
        return target[:1].upper() + target[1:]
    return target


def _replace(match: re.Match[str]) -> str:
    word = match.group(0)
    return _match_case(word, REPLACEMENTS[word.lower()])


def _replace_token(match: re.Match[str]) -> str:
    token = match.group(0)
    key = _BY_FLAT.get(_flatten(token))
    return _match_case(token, REPLACEMENTS[key]) if key else token


def sanitize(text: str, limit: int = MAX_LEN) -> str:
    """Rewrite flagged vocabulary, drop aggressive emoji, clamp the length."""
    for glyph in STRIP_EMOJI:
        text = text.replace(glyph, "")
    text = _DOTTED.sub(lambda m: _GLUE.sub("", m.group(0)), text)
    text = _PATTERN.sub(_replace, text)
    text = _TOKEN.sub(_replace_token, text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()[:limit]


def scan(text: str) -> list[str]:
    """Return every flagged term present after normalisation."""
    flat = _flatten(text)
    return sorted({key for key, flat_key in _NORMALISED_KEYS.items() if flat_key and flat_key in flat})


def is_clean(text: str) -> bool:
    return not scan(text)
