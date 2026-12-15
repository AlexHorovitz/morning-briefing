from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from morning_brief.config import default_config, save_config
from morning_brief.idempotency import already_sent
from morning_brief.paths import state_dir
from morning_brief.pipeline import execute
from morning_brief.sources.calendar import parse_ics
from morning_brief.sources.chat import gather_chat
from morning_brief.sources.tasks import gather_tasks

WHEN = datetime(2026, 12, 15, 7, 40, tzinfo=ZoneInfo("America/Chicago"))

ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//example//morning-brief//EN
BEGIN:VEVENT
UID:once@example.com
DTSTART:20261215T170000Z
DTEND:20261215T180000Z
SUMMARY:Design review
END:VEVENT
BEGIN:VEVENT
UID:weekly@example.com
DTSTART:20261201T150000Z
DTEND:20261201T153000Z
RRULE:FREQ=WEEKLY;BYDAY=TU
SUMMARY:Project standup
END:VEVENT
BEGIN:VEVENT
UID:private@example.com
DTSTART:20261215T220000Z
SUMMARY:Annual health appointments
END:VEVENT
END:VCALENDAR
"""


def test_ics_parses_timed_and_weekly_events_in_local_time():
    parsed = parse_ics(ICS.encode(), WHEN, 24)
    titles = [item["title"] for item in parsed["today"]]
    assert "Design review" in titles
    review = next(item for item in parsed["today"] if item["title"] == "Design review")
    assert review["time"] == "11:00 AM"
    assert "Project standup" in titles


def test_markdown_tasks_and_chat_export(tmp_path: Path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "today.md").write_text(
        "- [ ] Reply to the launch checklist due:2026-12-15\n- [x] Outline the decision note\n",
        encoding="utf-8",
    )
    cfg = default_config()
    result = gather_tasks({"type": "markdown_folder", "path": str(notes), "due_window_days": 2}, cfg, WHEN)
    assert "Reply to the launch checklist due:2026-12-15" in result["today"]
    export = tmp_path / "chat.json"
    export.write_text(
        '[{"time": "2026-12-14T15:00:00-06:00", "channel": "project", "sender": "teammate", "text": "Notes are in the draft."}]',
        encoding="utf-8",
    )
    chat = gather_chat({"type": "export_file", "path": str(export), "channels": []}, cfg, WHEN, lambda name: None)
    assert chat["yesterday"][0]["sender"] == "teammate"


def test_pipeline_filters_excluded_topic_and_sends_once(tmp_path, monkeypatch):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "today.md").write_text(
        "- [ ] Reply to the launch checklist\n- [ ] Annual health appointments\n",
        encoding="utf-8",
    )
    cfg = default_config()
    cfg["timezone"] = "America/Chicago"
    cfg["sources"]["tasks"]["enabled"] = True
    cfg["sources"]["tasks"]["type"] = "markdown_folder"
    cfg["sources"]["tasks"]["path"] = str(notes)
    path = tmp_path / "config.yaml"
    save_config(path, cfg)
    sent = {}

    def fake_send(cfg, subject, html, text, secret=None):
        sent["html"] = html
        sent["subject"] = subject

    monkeypatch.setattr("morning_brief.pipeline.send_message", fake_send)
    first = execute(cfg, config_path=path, now=WHEN)
    assert first.status == "sent"
    assert "health appointments" not in sent["html"].lower()
    assert "launch checklist" in sent["html"].lower()
    assert already_sent(state_dir(tmp_path), WHEN.date())
    second = execute(cfg, config_path=path, now=WHEN)
    assert second.status == "already_sent"
    dry = execute(cfg, config_path=path, now=WHEN, dry_run=True, output=str(tmp_path / "preview.html"))
    assert dry.status == "dry_run"
    assert "Design review" in Path(dry.path).read_text(encoding="utf-8")
