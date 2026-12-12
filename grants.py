"""Checked-in operator grants, applied once on startup.

Runtime state lives in the encrypted cache, which nothing can edit by hand, so
a grant that must survive a disposable runner travels in the repo instead.
Application is idempotent: subs.activate_once tags the record per plan and
guard.add is a set, so every later boot is a no-op.
"""
from __future__ import annotations

import json
import logging

import guard
import subs
from config import settings

log = logging.getLogger("grants")

FILE = settings.root / "grants.json"


def apply() -> int:
    try:
        raw = json.loads(FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return 0
    except Exception as exc:
        log.warning("grants.json unreadable: %s", exc)
        return 0
    if not isinstance(raw, dict):
        return 0

    applied = 0
    for entry in raw.get("users") or []:
        if not isinstance(entry, dict):
            continue
        try:
            uid = int(entry.get("id"))
        except (TypeError, ValueError):
            continue
        for key in entry.get("plans") or []:
            try:
                if subs.activate_once(uid, str(key), method="grant"):
                    applied += 1
            except Exception as exc:
                log.warning("grant %s for %s failed: %s", key, uid, exc)

    for target in raw.get("allow") or []:
        try:
            guard.add(str(target))
        except Exception as exc:
            log.warning("allow seed %r failed: %s", target, exc)

    if applied:
        log.info("grants: applied %s plan(s)", applied)
    return applied
