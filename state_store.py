"""Python 3.11: atomic JSON state with verified recovery copies.

A missing store is empty; an unreadable existing store is never empty. Keep a
verified mirror and preserve damaged bytes before recovery. No external I/O.
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import wraps
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import uuid

log = logging.getLogger("state")
_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


class StateError(RuntimeError):
    pass


@contextmanager
def locked(path: Path):
    key = str(path.resolve())
    with _locks_guard:
        lock = _locks.setdefault(key, threading.RLock())
    with lock:
        yield


def transactional(path_fn):
    """Serialize synchronous read/modify/write operations in this process."""
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            with locked(path_fn()):
                return fn(*args, **kwargs)
        return wrapped
    return decorate


def _atomic(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise StateError(f"refusing symlink store: {path.name}")
    fd, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        if os.name != "nt":
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        tmp.unlink(missing_ok=True)


def _decode(path: Path, expected, validator):
    if path.is_symlink():
        raise StateError(f"refusing symlink store: {path.name}")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, expected) or (validator and not validator(data)):
        raise ValueError("invalid state shape")
    return data


def read_json(path: Path, default=dict, *, expected=dict, validator=None):
    with locked(path):
        backup = path.with_name(path.name + ".bak")
        if not path.exists() and not backup.exists():
            if path.is_symlink() or backup.is_symlink():
                raise StateError(f"refusing broken symlink store: {path.name}")
            return default()
        try:
            return _decode(path, expected, validator)
        except (OSError, ValueError, StateError) as primary_error:
            try:
                data = _decode(backup, expected, validator)
            except (OSError, ValueError, StateError) as backup_error:
                raise StateError(f"{path.name}: primary and recovery copy unavailable") from backup_error
            if path.is_symlink():
                raise StateError(f"refusing symlink store: {path.name}") from primary_error
            if path.exists():
                damaged = path.with_name(path.name + ".corrupt-" + uuid.uuid4().hex)
                _atomic(damaged, path.read_bytes())
            _atomic(path, json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"))
            log.warning("recovered %s from verified backup", path.name)
            return data


def write_json(path: Path, data, *, expected=dict, validator=None) -> None:
    if not isinstance(data, expected) or (validator and not validator(data)):
        raise StateError(f"invalid data for {path.name}")
    payload = json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False).encode("utf-8")
    with locked(path):
        # Refuse to overwrite an unreadable store, including one without a backup.
        read_json(path, expected=expected, validator=validator,
                  default=list if expected is list else dict)
        _atomic(path, payload)
        try:
            _atomic(path.with_name(path.name + ".bak"), payload)
        except OSError:
            # Primary commit is already durable: do not report it as rolled back.
            log.exception("recovery mirror update failed for %s", path.name)


def records(data: dict) -> bool:
    return all(isinstance(value, dict) for value in data.values())
