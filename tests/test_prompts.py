from datetime import datetime
from zoneinfo import ZoneInfo

from morning_brief.config import default_config
from morning_brief.prompts import build_prompts
from morning_brief.sample_data import sample_bundle


def test_placeholders_fill_and_schema_braces_stay():
    cfg = default_config()
    cfg["name"] = ""
    cfg["timezone"] = "America/Chicago"
    cfg["exclude_topics"] = ["health appointments", "family finances"]
    now = datetime(2026, 12, 15, 7, 40, tzinfo=ZoneInfo("America/Chicago"))
    bundle = sample_bundle(now)
    system, user = build_prompts(cfg, bundle, now, ["Seneca, Letters 1 (Richard M. Gummere translation)"])
    assert "{name}" not in system
    assert "the reader" in system
    assert "health appointments" in system
    assert '"theme"' in system
    assert "The Stoic lens" in system
    assert "There are things which are within our power" in system
    assert "Design review" in user
    assert "America/Chicago" in user
    assert "do not repeat" in user.lower() or "Recently used quotes" in user
    assert "{" in system and "}" in system
