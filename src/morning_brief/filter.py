"""Drop excluded topics and senders before any model sees the bundle."""

from __future__ import annotations

import copy
import json

_BODY_KEYS = {
    "snippet",
    "body",
    "text",
    "preview",
    "description",
    "notes",
    "content",
    "bodypreview",
}


def apply_exclusions(bundle: dict, topics: list[str], senders: list[str]) -> dict:
    cleaned = copy.deepcopy(bundle)
    phrases = [t.strip().lower() for t in topics if t and len(t.strip()) >= 3]
    blocked = [s.strip().lower() for s in senders if s and s.strip()]
    for part in ("yesterday", "today"):
        section = cleaned.get(part) or {}
        for name, items in list(section.items()):
            if not isinstance(items, list):
                continue
            section[name] = [item for item in items if _keep(item, phrases, blocked)]
    return cleaned


def strip_bodies(bundle: dict) -> dict:
    """Minimal-data mode: titles, times, and senders only."""
    cleaned = copy.deepcopy(bundle)
    for part in ("yesterday", "today"):
        section = cleaned.get(part) or {}
        for name, items in list(section.items()):
            if isinstance(items, list):
                section[name] = [_strip_item(item) for item in items]
    return cleaned


def contains_topic(value, topics: list[str]) -> bool:
    phrases = [t.strip().lower() for t in topics if t and len(t.strip()) >= 3]
    if not phrases:
        return False
    return any(phrase in _blob(value) for phrase in phrases)


def scrub_brief(brief: dict, topics: list[str]) -> tuple[dict, int]:
    """Remove finished sentences that mention an excluded topic. Do not name the topic."""
    cleaned = copy.deepcopy(brief)
    dropped = 0
    for key in ("yesterday", "today_loose_ends", "lens", "source_notes"):
        kept, count = _scrub_list(cleaned.get(key) or [], topics)
        cleaned[key] = kept
        dropped += count
    if contains_topic(cleaned.get("theme", ""), topics):
        cleaned["theme"] = "A steady morning"
        dropped += 1
    practices = []
    for item in cleaned.get("practices") or []:
        if not isinstance(item, dict):
            dropped += 1
            continue
        if contains_topic(item.get("title", ""), topics) or contains_topic(item.get("body", ""), topics):
            dropped += 1
            continue
        practices.append(item)
    cleaned["practices"] = practices
    schedule = []
    for item in cleaned.get("today_schedule") or []:
        if isinstance(item, dict) and contains_topic(item, topics):
            dropped += 1
            continue
        schedule.append(item)
    cleaned["today_schedule"] = schedule
    return cleaned, dropped


def _scrub_list(items: list, topics: list[str]) -> tuple[list, int]:
    kept = []
    dropped = 0
    for item in items:
        if contains_topic(item, topics):
            dropped += 1
        else:
            kept.append(item)
    return kept, dropped


def _keep(item, phrases: list[str], senders: list[str]) -> bool:
    blob = _blob(item)
    if any(phrase in blob for phrase in phrases):
        return False
    if any(sender in blob for sender in senders):
        return False
    return True


def _blob(item) -> str:
    if isinstance(item, str):
        return item.lower()
    try:
        return json.dumps(item, ensure_ascii=False, default=str).lower()
    except TypeError:
        return str(item).lower()


def _strip_item(item):
    if not isinstance(item, dict):
        return item
    return {key: value for key, value in item.items() if key.lower() not in _BODY_KEYS}
