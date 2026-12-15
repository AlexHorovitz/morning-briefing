"""Curated quotes. The model copies these; it does not invent them."""

from __future__ import annotations

from pathlib import Path

import yaml

from morning_brief.errors import BriefError

_PACKAGED = Path(__file__).resolve().parent / "data" / "quotes.yaml"


def load_quote_bank(cfg: dict | None = None) -> dict:
    data = _read_yaml(_PACKAGED)
    custom = ((cfg or {}).get("quotes") or {}).get("file") or ""
    if custom:
        path = Path(custom).expanduser()
        if not path.exists():
            raise BriefError(f"Quotes file was not found: {path}")
        extra = _read_yaml(path)
        for key, items in extra.items():
            if isinstance(items, list):
                data.setdefault(key, [])
                data[key] = list(items) + list(data.get(key) or [])
    return data


def quotes_for(cfg: dict) -> list[dict]:
    tradition = ((cfg.get("lens") or {}).get("tradition") or "stoic").lower()
    bank = load_quote_bank(cfg)
    items = list(bank.get(tradition) or [])
    if tradition == "custom" and not items:
        items = list(bank.get("mindfulness") or [])
    if not items:
        items = list(bank.get("stoic") or [])
    cleaned = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        citation = str(item.get("citation") or "").strip()
        author = str(item.get("author") or "").strip() or citation.split(",")[0]
        if text and citation:
            cleaned.append({"text": text, "citation": citation, "author": author})
    if not cleaned:
        raise BriefError("The quote list is empty. Add a quotes file or switch quotes.mode to model.")
    return cleaned


def choose_pair(quotes: list[dict], recent: list[str], day_index: int) -> tuple[dict, dict]:
    recent_norm = {item.strip().lower() for item in recent if item}
    pool = [q for q in quotes if q["citation"].strip().lower() not in recent_norm] or list(quotes)
    # Prefer lines that fit a calm email. The model still receives the full list.
    short = [q for q in pool if len(q["text"]) <= 240] or pool
    opening = short[day_index % len(short)]
    closing = opening
    for offset in range(1, len(short) + 1):
        candidate = short[(day_index + offset) % len(short)]
        closing = candidate
        if candidate["author"].lower() != opening["author"].lower():
            break
    return opening, closing


def format_quote_list(quotes: list[dict]) -> str:
    lines = [f'- "{item["text"]}" ({item["citation"]})' for item in quotes]
    return "\n".join(lines)


def _read_yaml(path: Path) -> dict:
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise BriefError(f"Could not read quotes from {path.name}.") from exc
    if not isinstance(loaded, dict):
        raise BriefError(f"{path.name} must be a mapping of traditions to quotes.")
    return loaded
