"""Referral access: two invited users buy a permanent key to the bot.

The GH bot runs on disposable Actions runners, so the ledger is a plain JSON
file that the workflow packs into the same encrypted state cache as monitors
and the channel binding. Written through a temp file: a half-written referral
file would silently lock everybody out on the next runner.

A code is bound to the numerical user id, never chosen by the buyer; the
invitee's id comes from the Telegram update, so clicking your own link or
reusing one account cannot add a second invite.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import time
from pathlib import Path

from config import settings

log = logging.getLogger("refs")

FILE = settings.root / "refs.json"
NEEDED = 2
# operator-ordered removal from the referral store; idempotent across boots
PURGE_IDS = (8901835539, 8997099937)   # @policiaofrussia, @eraser_support
_username = ""


def purge() -> None:
    """Drop the listed users from every referral bucket, on every boot."""
    data = load()
    keys = {str(value) for value in PURGE_IDS}
    changed = False
    for field in ("codes", "invited", "granted", "pending"):
        bucket = data.get(field) or {}
        for key in keys:
            if bucket.pop(key, None) is not None:
                changed = True
    # the same ids can sit as guests under somebody else's referral list
    for uid, guests in list((data.get("invited") or {}).items()):
        kept = [item for item in (guests or []) if str(item) not in keys]
        if len(kept) != len(guests or []):
            data["invited"][uid] = kept
            changed = True
    kept_used = [item for item in (data.get("used") or [])
                 if str(item) not in keys]
    if len(kept_used) != len(data.get("used") or []):
        data["used"] = kept_used
        changed = True
    if changed:
        _save(data)
        log.info("refs: purged %s", ", ".join(sorted(keys)))


def grant(user_id: int) -> None:
    """Operator override: permanent access, independent of invite count."""
    data = load()
    data.setdefault("granted", {})[str(user_id)] = round(time.time(), 3)
    _save(data)
    log.info("refs: granted %s by operator", user_id)


def revoke(user_id: int) -> None:
    """Take the access away and drop the invites that produced it."""
    data = load()
    key = str(user_id)
    granted = data.get("granted") or {}
    invited = data.get("invited") or {}
    guests = invited.pop(key, None) or []
    used = {str(item) for item in (data.get("used") or [])}
    for guest in guests:
        used.discard(str(guest))
    data["used"] = sorted(used, key=lambda value: int(value) if value.isdigit() else 0)
    pending = data.get("pending") or {}
    pending.pop(key, None)
    granted.pop(key, None)
    _save(data)
    log.info("refs: revoked %s by operator", user_id)


def total_users() -> int:
    data = load()
    ids = set(data.get("codes") or {})
    ids |= set(data.get("invited") or {})
    ids |= set(data.get("granted") or {})
    ids |= set(data.get("pending") or {})
    return len(ids)


def bind_username(name: str) -> None:
    global _username
    _username = name.strip().lstrip("@")


def load() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as exc:
        log.warning("refs.json unreadable: %s", exc)
        return {}


def _save(data: dict) -> None:
    tmp = FILE.with_name(FILE.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, FILE)


def code(user_id: int) -> str:
    """Stable personal code; generated once and kept across runner restarts."""
    data = load()
    codes = data.setdefault("codes", {})
    key = str(user_id)
    if not codes.get(key):
        codes[key] = secrets.token_urlsafe(9)
        _save(data)
    return str(codes[key])


def link(user_id: int) -> str:
    if not _username:
        return ""
    return f"https://t.me/{_username}?start=ref_{code(user_id)}"


def owner(secret: str) -> int:
    secret = (secret or "").strip()
    if not secret:
        return 0
    for uid, value in (load().get("codes") or {}).items():
        if str(value) == secret and str(uid).isdigit():
            return int(uid)
    return 0


def count(user_id: int) -> int:
    invites = (load().get("invited") or {}).get(str(user_id)) or []
    return len({int(item) for item in invites if str(item).isdigit()})


def granted(user_id: int) -> bool:
    return str(user_id) in (load().get("granted") or {})


def active(user_id: int) -> bool:
    return granted(user_id) or count(user_id) >= NEEDED


def _invited_any(data: dict) -> set[str]:
    taken: set[str] = set()
    for guests in (data.get("invited") or {}).values():
        taken |= {str(item) for item in guests or []}
    return taken


def stage(referrer: int, invitee: int) -> None:
    """Remember who invited whom, but do not count it yet.

    A guest only becomes a real invite after passing the captcha and joining
    the channel. The pending pair lives in the same file, so an invitation
    opened in one Actions run can be settled in the next one.
    """
    if not referrer or not invitee or referrer == invitee:
        return
    data = load()
    guest = str(invitee)
    if (guest in {str(item) for item in (data.get("used") or [])}
            or guest in _invited_any(data) or granted(invitee)):
        return
    data.setdefault("pending", {})[guest] = str(referrer)
    _save(data)
    log.info("referral staged: %s -> %s", referrer, invitee)


def claim(invitee: int) -> tuple[int, int, bool] | None:
    """Count a staged invite once the guest cleared captcha and the channel."""
    data = load()
    pending = data.get("pending") or {}
    ref = pending.pop(str(invitee), None)
    if not ref or not str(ref).isdigit():
        return None
    data["pending"] = pending
    _save(data)
    result = invite(int(ref), invitee)
    if result is None:
        return None
    count, fresh = result
    return int(ref), count, fresh


def invite(referrer: int, invitee: int) -> tuple[int, bool] | None:
    """Credit one invite. None when it is a duplicate or a self-invite."""
    if not referrer or not invitee or referrer == invitee:
        return None
    data = load()
    used = {str(item) for item in (data.get("used") or [])}
    if str(invitee) in used:
        return None

    invited = data.setdefault("invited", {})
    key = str(referrer)
    already = {str(item) for item in (invited.get(key) or [])}
    if str(invitee) in already:
        return None
    already.add(str(invitee))
    invited[key] = sorted(already, key=lambda value: int(value))
    used.add(str(invitee))
    data["used"] = sorted(used, key=lambda value: int(value))

    total = len(invited[key])
    fresh = False
    if total >= NEEDED and not granted(referrer):
        data.setdefault("granted", {})[key] = round(time.time(), 3)
        fresh = True
    _save(data)
    log.info("referral: uid=%s invited=%s -> %s/%s",
             referrer, invitee, total, NEEDED)
    return total, fresh
