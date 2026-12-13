"""Admin-only Groq scoring for the target confirmation screen."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import re

import aiohttp

from config import settings

log = logging.getLogger("target-analysis")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "openai/gpt-oss-20b"
TIMEOUT = aiohttp.ClientTimeout(total=20)

SYSTEM_PROMPT = (
    "You estimate the probability that a Telegram moderation report will lead "
    "to removal or blocking. This is an internal forecast, not a decision. "
    "Use only the supplied text and metadata. Return JSON only with keys "
    "score (integer 0..100), confidence (integer 0..100), reason (short string), "
    "signals (array of short strings). Do not include usernames, IDs, links, "
    "personal data, or instructions. Fresh entities can have a higher risk, "
    "but do not treat freshness alone as proof of a violation."
)


def _number(value, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _date(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _age_score(preview: dict) -> tuple[int, str]:
    """Estimate freshness from a creation date, then fall back to an ID proxy."""
    now = datetime.now(timezone.utc)
    created = _date(preview.get("created_at"))
    if created is not None:
        age_days = max(0, (now - created).days)
        if age_days < 7:
            return 86, "дата создания: меньше недели"
        if age_days < 30:
            return 72, "дата создания: меньше месяца"
        if age_days < 90:
            return 56, "дата создания: меньше трёх месяцев"
        return 28, "дата создания: старше трёх месяцев"

    # Telegram does not expose a universal account creation timestamp. Numeric
    # ids grow over time, so this is deliberately labelled as a weak proxy.
    ident = abs(_number(preview.get("entity_id")) or 0)
    if ident is not None:
        if ident >= 7_000_000_000:
            return 68, "свежесть оценена по диапазону Telegram ID"
        if ident >= 4_000_000_000:
            return 52, "возраст оценён по диапазону Telegram ID"
        return 30, "старый диапазон Telegram ID"
    return 45, "дата создания недоступна"


def _metadata_score(preview: dict) -> tuple[int, list[str]]:
    kind = str(preview.get("kind") or "")
    if kind == "message":
        return 0, []

    score, age_signal = _age_score(preview)
    signals = [age_signal]
    members = _number(preview.get("members_count"))
    if members is not None:
        if members < 10:
            score += 8
            signals.append("очень небольшая аудитория")
        elif members > 10000:
            score -= 5
            signals.append("крупная аудитория")
    if preview.get("is_bot"):
        score += 5
        signals.append("объект является ботом")
    return max(0, min(100, score)), signals


def _prompt(preview: dict, baseline: int, signals: list[str]) -> str:
    content = str(preview.get("content") or "").strip()[:4000]
    metadata = {
        "type": preview.get("kind"),
        "created_at": preview.get("created_at"),
        "last_active": preview.get("last_active"),
        "views": preview.get("views"),
        "forwards": preview.get("forwards"),
        "members_count": preview.get("members_count"),
        "is_bot": bool(preview.get("is_bot")),
        "freshness_baseline": baseline,
        "freshness_signals": signals,
    }
    return (
        "Metadata:\n" + json.dumps(metadata, ensure_ascii=False, default=str)
        + "\n\nContent:\n" + (content or "[content unavailable]")
        + "\n\nReturn JSON only."
    )


def _parse(text: str) -> dict | None:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned,
                         flags=re.I | re.S).strip()
    try:
        data = json.loads(cleaned)
    except (TypeError, ValueError):
        match = re.search(r"\{.*\}", cleaned, flags=re.S)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except (TypeError, ValueError):
            return None
    if not isinstance(data, dict):
        return None
    score = _number(data.get("score"), 0) or 0
    confidence = _number(data.get("confidence"), 0) or 0
    signals = data.get("signals")
    if not isinstance(signals, list):
        signals = []
    return {
        "score": max(0, min(100, round(score))),
        "confidence": max(0, min(100, round(confidence))),
        "reason": str(data.get("reason") or "Недостаточно данных")[:240],
        "signals": [str(item)[:100] for item in signals[:4]],
    }


async def analyze(preview: dict) -> dict | None:
    """Return a bounded forecast, or None when Groq is not configured."""
    key = getattr(settings, "groq_key", "") or ""
    if not key:
        return None
    baseline, signals = _metadata_score(preview)
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _prompt(preview, baseline, signals)},
        ],
        "temperature": 0.1,
        "max_tokens": 240,
    }
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            async with session.post(
                GROQ_URL,
                json=payload,
                headers={"Authorization": f"Bearer {key}",
                         "Content-Type": "application/json"},
            ) as response:
                if response.status != 200:
                    log.warning("Groq target analysis returned HTTP %s", response.status)
                    return None
                data = await response.json(content_type=None)
        text = data["choices"][0]["message"]["content"]
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError,
            IndexError, TypeError):
        log.exception("Groq target analysis failed")
        return None

    result = _parse(text)
    if result is None:
        return None
    if baseline:
        result["score"] = round(result["score"] * 0.75 + baseline * 0.25)
    result["signals"] = (signals + result["signals"])[:4]
    result["basis"] = "содержание и доступные метаданные"
    return result
