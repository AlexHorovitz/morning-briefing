"""A full pretend day, so the app can be tried with no accounts connected."""

from __future__ import annotations

from datetime import datetime, timedelta


def sample_bundle(now: datetime) -> dict:
    yesterday = now - timedelta(days=1)
    y_date = yesterday.date().isoformat()
    t_date = now.date().isoformat()
    return {
        "yesterday": {
            "calendar": [
                {"time": "9:00 AM", "title": "Project standup", "date": y_date},
                {"time": "2:00 PM", "title": "Spec review", "date": y_date},
            ],
            "email": [
                {
                    "folder": "INBOX",
                    "from": "teammate@example.com",
                    "to": "you@example.com",
                    "subject": "Launch checklist",
                    "snippet": "Three items on the launch checklist are still open and need a reply.",
                },
                {
                    "folder": "Sent",
                    "from": "you@example.com",
                    "to": "teammate@example.com",
                    "subject": "Notes on the draft",
                    "snippet": "I left three notes on the draft and one open question about scope.",
                },
            ],
            "tasks": ["Done: Outline the decision note"],
        },
        "today": {
            "calendar": [
                {"time": "9:15 AM", "title": "Weekly planning", "date": t_date},
                {"time": "11:00 AM", "title": "Design review", "date": t_date},
                {"time": "2:30 PM", "title": "One to one", "date": t_date},
            ],
            "email": [],
            "tasks": [
                "Reply to the launch checklist",
                "Update the decision note",
                "Batch the small follow-ups",
            ],
        },
        "unavailable": [],
    }


def sources_are_sample(cfg: dict) -> bool:
    sources = cfg.get("sources") or {}
    enabled = [item for item in sources.values() if isinstance(item, dict) and item.get("enabled")]
    if not enabled:
        return True
    return all((item.get("type") or "sample") == "sample" for item in enabled)
