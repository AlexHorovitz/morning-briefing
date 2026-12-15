"""Turn model text into a brief, and drop schedule times that were not in the calendar."""

from __future__ import annotations

import json
import re

from morning_brief.errors import BriefError
from morning_brief.textutil import normalize_time

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_brief(raw: str) -> dict:
    text = (raw or "").strip()
    text = _FENCE.sub("", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise BriefError("The model did not return a JSON object.")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise BriefError("The model returned text that was not valid JSON.") from exc
    if not isinstance(data, dict):
        raise BriefError("The model JSON was not an object.")
    return normalize_brief(data)


def normalize_brief(data: dict) -> dict:
    def strings(value) -> list[str]:
        if isinstance(value, str):
            text = value.strip()
            return [text] if text else []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        return []

    schedule = []
    for item in data.get("today_schedule") or []:
        if isinstance(item, dict):
            schedule.append(
                {"time": str(item.get("time") or "").strip(), "item": str(item.get("item") or "").strip()}
            )
        elif isinstance(item, str) and item.strip():
            schedule.append({"time": "", "item": item.strip()})
    practices = []
    for item in data.get("practices") or []:
        if isinstance(item, dict):
            title = str(item.get("title") or "").strip()
            body = str(item.get("body") or "").strip()
            if title or body:
                practices.append({"title": title, "body": body})
        elif isinstance(item, str) and item.strip():
            practices.append({"title": item.strip(), "body": ""})
    opening = _quote(data.get("opening_quote"))
    closing = _quote(data.get("closing_quote"))
    theme = " ".join(str(data.get("theme") or "A steady morning").split())
    return {
        "theme": theme,
        "yesterday": strings(data.get("yesterday")),
        "today_schedule": schedule,
        "today_loose_ends": strings(data.get("today_loose_ends")),
        "opening_quote": opening,
        "lens_heading": str(data.get("lens_heading") or "").strip(),
        "lens": strings(data.get("lens")),
        "practices": practices,
        "closing_quote": closing,
        "source_notes": strings(data.get("source_notes")),
    }


def align_schedule(brief: dict, bundle: dict) -> dict:
    """Keep only schedule rows whose time appears in the calendar input."""
    calendar = (bundle.get("today") or {}).get("calendar") or []
    allowed = set()
    fallback = []
    for item in calendar:
        if not isinstance(item, dict):
            continue
        stamp = normalize_time(str(item.get("time") or ""))
        if stamp:
            allowed.add(stamp)
        title = str(item.get("title") or item.get("item") or "").strip()
        if title:
            fallback.append({"time": str(item.get("time") or "All day"), "item": title})
    if not allowed:
        brief["today_schedule"] = []
        return brief
    kept = []
    for row in brief.get("today_schedule") or []:
        if normalize_time(str(row.get("time") or "")) in allowed and str(row.get("item") or "").strip():
            kept.append(row)
    brief["today_schedule"] = kept or fallback
    return brief


def _quote(value) -> dict:
    if isinstance(value, dict):
        return {
            "text": str(value.get("text") or "").strip(),
            "citation": str(value.get("citation") or "").strip(),
        }
    if isinstance(value, str):
        return {"text": value.strip(), "citation": ""}
    return {"text": "", "citation": ""}
