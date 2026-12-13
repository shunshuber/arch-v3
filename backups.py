"""Python 3.11: export explicit state files, never credentials or source trees."""
from __future__ import annotations

import io
import os
import stat
from pathlib import Path
import tarfile
import tempfile

import state_store

STATE_FILES = (
    "allowlist.json", "channel.json", "ct_pending.json", "forever.json",
    "grants.json", "metrics.json", "method_cooldown.json", "monitors.json",
    "history.json", "notes.json", "payments.jsonl", "promos.json", "refs.json",
    "stars_pending.json", "stars_used.json", "subs.json", "users.json",
    "verified.json", "xrocket_pending.json",
)


def pack_state(root: Path) -> Path:
    root = root.resolve()
    fd, name = tempfile.mkstemp(prefix="state_backup_", suffix=".tar.gz", dir=root)
    os.close(fd)
    archive = Path(name)
    try:
        with tarfile.open(archive, "w:gz") as tar:
            for base in STATE_FILES:
                for filename in (base, base + ".bak"):
                    path = root / filename
                    if path.is_symlink():
                        raise state_store.StateError(f"backup refuses symlink: {filename}")
                    if not path.exists():
                        continue
                    if not path.is_file() or path.resolve().parent != root:
                        raise state_store.StateError(f"invalid backup member: {filename}")
                    with state_store.locked(path):
                        # Opening the descriptor first prevents symlink races on POSIX.
                        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
                        file_fd = os.open(path, flags)
                        with os.fdopen(file_fd, "rb") as stream:
                            opened, current = os.fstat(stream.fileno()), path.lstat()
                            if (not stat.S_ISREG(current.st_mode)
                                    or (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino)):
                                raise state_store.StateError(f"backup member changed while opening: {filename}")
                            payload = stream.read()
                    info = tarfile.TarInfo(filename)
                    info.size = len(payload)
                    info.mode = 0o600
                    tar.addfile(info, io.BytesIO(payload))
        return archive
    except BaseException:
        archive.unlink(missing_ok=True)
        raise
