from datetime import datetime
from zoneinfo import ZoneInfo

from morning_brief.config import default_config
from morning_brief.delivery import assert_self_only, build_email
from morning_brief.errors import BriefError
from morning_brief.pipeline import build_brief
from morning_brief.render import render_html, render_text
import pytest


def test_render_escapes_and_uses_inline_layout():
    when = datetime(2026, 12, 15, 7, 40, tzinfo=ZoneInfo("America/Chicago"))
    brief = {
        "theme": "One thing at a time",
        "yesterday": ["You sent <script>alert(1)</script> about the draft."],
        "today_schedule": [{"time": "11:00 AM", "item": "Design review"}],
        "today_loose_ends": ["Reply to the launch checklist"],
        "opening_quote": {"text": "Nothing, Lucilius, is ours, except time.", "citation": "Seneca, Letters 1"},
        "lens_heading": "The Stoic lens",
        "lens": ["Preparation is yours. The outcome is not."],
        "practices": [{"title": "Before the design review.", "body": "Write the one outcome."}],
        "closing_quote": {"text": "Do one thing, then the next.", "citation": "paraphrase, secular mindfulness"},
        "source_notes": [],
    }
    html = render_html(brief, when=when, footer="Your morning brief.")
    text = render_text(brief, when=when, footer="Your morning brief.")
    assert "<style" not in html.lower()
    assert "max-width:620px" in html
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "Yesterday" in html and "Practices for today" in html
    assert html.index("Yesterday") < html.index("Today") < html.index("The Stoic lens")
    assert "11:00 AM" in text
    assert "—" not in html
    message = build_email("Subject", "you@example.com", "you@example.com", html, text)
    assert message.get_content_type() == "multipart/alternative"


def test_sample_brief_looks_complete(tmp_path):
    cfg = default_config()
    cfg["timezone"] = "America/Chicago"
    when = datetime(2026, 12, 15, 7, 40, tzinfo=ZoneInfo("America/Chicago"))
    built = build_brief(cfg, now=when, sample=True, home=tmp_path)
    assert "Design review" in built.html
    assert "Launch checklist" in built.html
    assert "The Stoic lens" in built.html
    assert "health appointments" not in built.html.lower()
    assert built.subject.startswith("Morning brief:")
    assert built.used_composer is True


def test_refuses_to_send_to_someone_else():
    cfg = default_config()
    cfg["recipient"] = "other@example.com"
    cfg["smtp"]["from_address"] = "you@example.com"
    with pytest.raises(BriefError, match="only for you"):
        assert_self_only(cfg)
    cfg["own_addresses"] = ["other@example.com"]
    assert_self_only(cfg)
