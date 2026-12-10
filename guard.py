"""Allowlist of objects the bot refuses to process.

Our own bots and every future mirror are the one class of target that must
never turn into a job: one processed request against them costs more than any
number of refused ones. The check runs twice - when a link is submitted and
again when the job starts - so a stored queue entry, a replayed callback or a
future code path cannot slip past it.

Values are normalised to bare usernames: t.me/X, @X, X/12, X?start - all
collapse to X. Numeric ids are kept as digits, so an account id and a username
can both live in the same list.
"""
from __future__ import annotations

import json
import logging
import os
import re

from config import settings

log = logging.getLogger("guard")

FILE = settings.root / "allowlist.json"

# infrastructure that exists outside this checkout: the legacy main bot and the
# Stars till. The running bot, its admins and the bound channel are added at
# startup, so a mirror only has to be listed once by the operator.
DEFAULTS = ("devarchrobot", "archv3bot")

_LINK = re.compile(r"^(?:https?://)?(?:www\.)?(?:t|telegram)\.me/")
_PRIVATE = re.compile(r"^(?:https?://)?(?:www\.)?(?:t|telegram)\.me/c/(\d+)")
_TAIL = re.compile(r"[/?#].*$")


def normalize(target: str) -> str:
    text = (target or "").strip().lower()
    # t.me/c/1234/56 addresses a chat by its internal id, not by a username:
    # collapse it to the -100... form so one entry covers every message link
    private = _PRIVATE.match(text)
    if private:
        return f"-100{private.group(1)}"
    text = _LINK.sub("", text)
    text = text.lstrip("@")
    text = _TAIL.sub("", text)
    return text.strip()


def load() -> list[str]:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except Exception as exc:
        log.warning("allowlist unreadable: %s", exc)
        return []
    items = data.get("targets") if isinstance(data, dict) else data
    cleaned: list[str] = []
    for item in items or []:
        value = normalize(str(item))
        if value and value not in cleaned:
            cleaned.append(value)
    return cleaned


def _save(items: list[str]) -> None:
    tmp = FILE.with_name(FILE.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump({"targets": items}, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, FILE)


def add(target: str) -> bool:
    value = normalize(target)
    if not value:
        return False
    items = load()
    if value in items:
        return False
    items.append(value)
    _save(items)
    log.info("allowlist: added %s", value)
    return True


def remove(target: str) -> bool:
    value = normalize(target)
    items = load()
    if value not in items:
        return False
    items.remove(value)
    _save(items)
    log.info("allowlist: removed %s", value)
    return True


def protected(target: str) -> bool:
    value = normalize(target)
    return bool(value) and value in load()


def seed(bot_username: str, bot_id: int, admins, channel_id: int | None = None) -> None:
    """Make sure the bot itself, its admins and the channel are always covered."""
    wanted = [bot_username, str(bot_id), *DEFAULTS]
    wanted += [str(uid) for uid in admins]
    if channel_id:
        wanted.append(str(channel_id))
    items = load()
    changed = False
    for value in wanted:
        value = normalize(value)
        if value and value not in items:
            items.append(value)
            changed = True
    if changed:
        _save(items)
        log.info("allowlist: seeded, %s entries", len(items))
