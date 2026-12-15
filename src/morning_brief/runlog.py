"""Append-only run log. Lines hold status and counts, never brief text or secrets."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from morning_brief.textutil import redact


def log_event(path: Path, level: str, message: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    line = f"{stamp} {level.upper()} {redact(message)}\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line)


def tail(path: Path, limit: int = 80) -> list[str]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines[-limit:]
