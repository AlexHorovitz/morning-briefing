"""Citations used on recent days, so the next brief can avoid repeating them."""

from __future__ import annotations

import json
from pathlib import Path


def load_recent(path: Path, limit: int = 14) -> list[str]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    citations = []
    for item in data:
        if isinstance(item, dict) and item.get("citation"):
            citations.append(str(item["citation"]))
        elif isinstance(item, str):
            citations.append(item)
    return citations[-limit:]


def remember(path: Path, citations: list[str], day: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = []
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                existing = loaded
        except json.JSONDecodeError:
            existing = []
    for citation in citations:
        text = (citation or "").strip()
        if text:
            existing.append({"date": day, "citation": text})
    path.write_text(json.dumps(existing[-40:], indent=2), encoding="utf-8")
