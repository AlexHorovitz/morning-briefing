from pathlib import Path

import pytest

from morning_brief.config import default_config, load_config, save_config, validate_config
from morning_brief.errors import BriefError


def test_round_trip_keeps_days_and_nested_sources(tmp_path: Path):
    cfg = default_config()
    cfg["name"] = ""
    cfg["timezone"] = "America/Chicago"
    cfg["days"] = ["mon", "wed"]
    cfg["sources"]["tasks"]["path"] = "~/Notes/tasks"
    path = tmp_path / "config.yaml"
    save_config(path, cfg)
    loaded = load_config(path)
    assert loaded["days"] == ["mon", "wed"]
    assert loaded["sources"]["tasks"]["path"] == "~/Notes/tasks"
    assert loaded["llm"]["provider"] == "sample"
    text = path.read_text(encoding="utf-8")
    assert "api_key:" not in text
    assert "password:" not in text.split("password_env")[0]


def test_rejects_secret_field_and_secret_shaped_value(tmp_path: Path):
    cfg = default_config()
    cfg["llm"]["api_key"] = "sk-not-a-real-key"
    problems = validate_config(cfg)
    assert any("secret" in problem.lower() for problem in problems)
    cfg = default_config()
    cfg["tone"] = "sk-abcdefghijklmnopqrstuvwxyz"
    assert validate_config(cfg)
    with pytest.raises(BriefError):
        save_config(tmp_path / "config.yaml", cfg)


def test_rejects_calendar_link_in_config():
    cfg = default_config()
    cfg["sources"]["calendar"]["url"] = "https://calendar.example.com/private/feed.ics"
    problems = validate_config(cfg)
    assert any("calendar link" in problem.lower() for problem in problems)


def test_invalid_timezone_and_days():
    cfg = default_config()
    cfg["timezone"] = "Not/AZone"
    assert any("Timezone" in problem for problem in validate_config(cfg))
    cfg = default_config()
    cfg["days"] = ["monday"]
    assert any("Days" in problem for problem in validate_config(cfg))
