"""Channel binding.

The gate needs a numeric chat_id, and an invite link does not carry one. The
bot is an administrator in the channel, so the first channel post it sees
carries the id — one post from the owner binds it for good. The binding is
written next to monitors.json so it survives a restart (and rides along in the
GitHub Actions state cache).
"""
from __future__ import annotations

import json
import logging

from config import settings

log = logging.getLogger("binding")

PATH = settings.root / "channel.json"

_state: dict = {"loaded": False, "id": 0, "title": "", "legacy": ""}


def _save() -> None:
    try:
        PATH.write_text(
            json.dumps(
                {
                    "id": _state["id"],
                    "title": _state["title"],
                    "legacy": _state["legacy"],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except Exception:
        log.exception("channel.json write failed")


def _load() -> None:
    if _state["loaded"]:
        return
    _state["loaded"] = True
    if not PATH.exists():
        return
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        _state["id"] = int(data.get("id") or 0)
        _state["title"] = str(data.get("title") or "")
        _state["legacy"] = str(data.get("legacy") or "")
    except Exception:
        log.warning("channel.json is unreadable, gate stays unbound")


def channel_id() -> int | None:
    _load()
    return _state["id"] or None


def title() -> str:
    _load()
    return _state["title"]


def bind(chat_id: int, name: str) -> None:
    _load()
    _state["id"] = int(chat_id)
    _state["title"] = name
    # the static link in .env is retired on the first start after binding
    _state["legacy"] = settings.channel_link
    _save()


def legacy_link() -> str:
    _load()
    return _state["legacy"]


def drop_legacy() -> None:
    _state["legacy"] = ""
    _save()
