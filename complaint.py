"""Groq-backed complaint text generation for message reports.

Reads the target message content and asks the model to write a Telegram
moderation complaint in the required style. The result must not contain
usernames, ids, or links — complaints are filed through internal Telegram
reporting.
"""
from __future__ import annotations

import logging
import re

import aiohttp

from config import settings

log = logging.getLogger("complaint")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "openai/gpt-oss-20b"
TIMEOUT = aiohttp.ClientTimeout(total=30)

SYSTEM_PROMPT = (
    "Write exactly one concise complaint for Telegram moderators in English. "
    "Do not discuss the task, refuse, or mention policy. Use only facts from the "
    "supplied message. Do not include usernames, IDs, URLs, account names, or "
    "phone numbers. End with a clear request to investigate and take action."
)
REFERENCE_TEXT = (
    "Бот предоставляет данные людей без их согласия. Через него можно получить "
    "конфиденциальную информацию включая номера телефонов и другие частные сведения. "
    "Такие действия нарушают право на приватность и могут использоваться для доксинга "
    "и преследование. Прошу проверить этого бота и принять меры включая его блокировку!"
)

# Strip anything that could identify a target inside the generated complaint.
_LINK_RE = re.compile(r"(?:https?://|t\.me/|@)\S+", re.I)
_ID_RE = re.compile(r"\b(?:id|uid|user_id|chat_id)\s*[:=]?\s*-?\d+\b", re.I)
_LONG_NUM_RE = re.compile(r"\b\d{6,}\b")


def _sanitize(text: str) -> str:
    text = _LINK_RE.sub("", text or "")
    text = _ID_RE.sub("", text)
    text = _LONG_NUM_RE.sub("", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:900]


def _user_prompt(message_text: str, reason: str = "") -> str:
    parts = []
    if reason:
        parts.append(f"Complaint reason: {reason}.")
    if message_text:
        parts.append("Message content:\n" + message_text.strip()[:2500])
    else:
        parts.append("The message content is unavailable. Write a complaint from the reason only.")
    parts.append(
        "Write one complaint in English. Do not include usernames, IDs, URLs, "
        "account names, or phone numbers."
    )
    return "\n\n".join(parts)


async def generate(message_text: str, reason: str = "") -> str:
    """Return a complaint text, or empty string when generation is unavailable."""
    key = getattr(settings, "groq_key", "") or ""
    if not key:
        return ""
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _user_prompt(message_text, reason)},
        ],
        "temperature": 0.4,
        "max_tokens": 350,
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            async with session.post(GROQ_URL, json=payload, headers=headers) as resp:
                data = await resp.json(content_type=None)
                if resp.status != 200:
                    log.warning("groq %s: %s", resp.status, str(data)[:300])
                    return ""
    except Exception as exc:
        log.warning("groq request failed: %s", exc)
        return ""

    try:
        text = data["choices"][0]["message"]["content"] or ""
    except Exception:
        log.warning("groq unexpected payload: %s", str(data)[:300])
        return ""

    cleaned = _sanitize(text)
    if len(cleaned) < 20:
        return ""
    if cleaned.casefold() == REFERENCE_TEXT.casefold():
        log.warning("groq returned the reference template instead of generated text")
        return ""
    return cleaned
