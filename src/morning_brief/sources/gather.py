"""Collect every enabled source. A failed source does not stop the brief."""

from __future__ import annotations

from datetime import datetime

from morning_brief.errors import BriefError
from morning_brief.sample_data import sample_bundle
from morning_brief.secrets import get_secret
from morning_brief.sources.calendar import gather_calendar, test_calendar
from morning_brief.sources.chat import gather_chat, test_chat
from morning_brief.sources.mail import gather_email, test_email
from morning_brief.sources.tasks import gather_tasks, test_tasks

_GATHER = {
    "calendar": gather_calendar,
    "email": gather_email,
    "tasks": gather_tasks,
    "chat": gather_chat,
}
_TEST = {
    "calendar": test_calendar,
    "email": test_email,
    "tasks": test_tasks,
    "chat": test_chat,
}


def gather(cfg: dict, now: datetime, *, sample: bool = False, secret=get_secret) -> dict:
    sources = cfg.get("sources") or {}
    demo = sample_bundle(now)
    bundle = {"yesterday": {}, "today": {}, "unavailable": [], "errors": {}}
    for name in ("calendar", "email", "tasks", "chat"):
        settings = sources.get(name) or {}
        if not settings.get("enabled"):
            continue
        if sample or (settings.get("type") or "sample") == "sample":
            bundle["yesterday"][name] = list((demo.get("yesterday") or {}).get(name) or [])
            bundle["today"][name] = list((demo.get("today") or {}).get(name) or [])
            continue
        try:
            result = _GATHER[name](settings, cfg, now, secret)
            bundle["yesterday"][name] = list(result.get("yesterday") or [])
            bundle["today"][name] = list(result.get("today") or [])
        except BriefError as exc:
            bundle["unavailable"].append(name)
            bundle["errors"][name] = str(exc)
        except Exception:
            bundle["unavailable"].append(name)
            bundle["errors"][name] = f"{name.capitalize()} could not be read. The rest of the brief will still be built."
    return bundle


def test_source(name: str, cfg: dict, now: datetime, secret=get_secret) -> str:
    settings = (cfg.get("sources") or {}).get(name) or {}
    if not settings.get("enabled"):
        return f"{name.capitalize()} is turned off."
    if (settings.get("type") or "sample") == "sample":
        return f"{name.capitalize()} is using sample data, so there is nothing to connect."
    if name not in _TEST:
        raise BriefError(f"Unknown source {name}.")
    return _TEST[name](settings, cfg, now, secret)
