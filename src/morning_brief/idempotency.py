"""One send per local day. A lock keeps overlapping runs from both sending."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

LOCK_SECONDS = 15 * 60


def marker_path(state: Path, day) -> Path:
    return state / f"sent-{day.isoformat()}"


def already_sent(state: Path, day) -> bool:
    return marker_path(state, day).exists()


def mark_sent(state: Path, when: datetime) -> None:
    state.mkdir(parents=True, exist_ok=True)
    payload = {"sent_at": when.isoformat(timespec="seconds"), "status": "sent"}
    marker_path(state, when.date()).write_text(json.dumps(payload), encoding="utf-8")


def acquire_lock(state: Path) -> bool:
    state.mkdir(parents=True, exist_ok=True)
    lock = state / "send.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            age = time.time() - lock.stat().st_mtime
        except OSError:
            return False
        if age < LOCK_SECONDS:
            return False
        try:
            lock.unlink()
        except OSError:
            return False
        return acquire_lock(state)
    try:
        os.write(fd, str(int(time.time())).encode())
    finally:
        os.close(fd)
    return True


def release_lock(state: Path) -> None:
    lock = state / "send.lock"
    try:
        lock.unlink()
    except OSError:
        pass
