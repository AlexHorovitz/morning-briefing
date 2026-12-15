"""Where config, logs, archives, and send markers live."""

from __future__ import annotations

import os
from pathlib import Path


def app_home() -> Path:
    override = os.environ.get("MORNING_BRIEF_HOME")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".morning-brief"


def resolve_config_path(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get("MORNING_BRIEF_CONFIG")
    if env:
        return Path(env).expanduser()
    return app_home() / "config.yaml"


def data_home(config_path: Path | None = None) -> Path:
    override = os.environ.get("MORNING_BRIEF_HOME")
    if override:
        return Path(override).expanduser()
    if config_path is not None:
        return Path(config_path).expanduser().resolve().parent
    return app_home()


def archive_dir(cfg: dict, home: Path) -> Path:
    raw = (cfg.get("save_copy_dir") or "").strip()
    if raw:
        return Path(raw).expanduser()
    return home / "archive"


def log_file(cfg: dict, home: Path) -> Path:
    raw = (cfg.get("log_file") or "").strip()
    if raw:
        return Path(raw).expanduser()
    return home / "brief.log"


def state_dir(home: Path) -> Path:
    return home / "state"


def display_path(path: Path | str) -> str:
    """Show a path from the home directory when it lives there."""
    candidate = Path(path).expanduser()
    try:
        relative = candidate.resolve().relative_to(Path.home().resolve())
    except (ValueError, OSError):
        return str(candidate)
    text = relative.as_posix()
    if text == ".":
        return "~"
    return "~/" + text
