"""Tasks from a Markdown folder, a todo.txt file, JSON, or CSV."""

from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from morning_brief.errors import BriefError

_OPEN = re.compile(r"^[-*]\s+\[\s\]\s+(.*)$")
_DONE = re.compile(r"^[-*]\s+\[[xX]\]\s+(.*)$")
_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def gather_tasks(settings: dict, cfg: dict, now: datetime, secret=None) -> dict:
    kind = (settings.get("type") or "markdown_folder").lower()
    path = (settings.get("path") or "").strip()
    if not path:
        raise BriefError("Set a path for the tasks source.")
    file = Path(path).expanduser()
    if not file.exists():
        raise BriefError(f"Tasks path was not found: {file}")
    window = int(settings.get("due_window_days") or 2)
    lookback = int(cfg.get("lookback_hours") or 24)
    if kind in {"markdown_folder", "markdown"}:
        return _markdown(file, now, window, lookback)
    if kind in {"todo_txt", "todotxt"}:
        return _todo_txt(file, now, window, lookback)
    if kind in {"json_file", "json"}:
        return _json_file(file, now, window, lookback)
    if kind in {"csv_file", "csv"}:
        return _csv_file(file, now, window, lookback)
    raise BriefError("Unknown tasks type. Use markdown_folder, todo_txt, json_file, or csv_file.")


def test_tasks(settings: dict, cfg: dict, now: datetime, secret=None) -> str:
    result = gather_tasks(settings, cfg, now, secret)
    return f"Tasks file has {len(result['today'])} open items in the window."


def _markdown(root: Path, now: datetime, window: int, lookback: int) -> dict:
    yesterday, today = [], []
    files = [root] if root.is_file() else sorted(path for path in root.rglob("*") if path.suffix.lower() in {".md", ".markdown", ".txt"})
    for path in files:
        if not path.is_file():
            continue
        recent = _file_is_recent(path, now, lookback)
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            open_match = _OPEN.match(line.strip())
            done_match = _DONE.match(line.strip())
            if open_match:
                title = open_match.group(1).strip()
                if _due_ok(title, now, window):
                    today.append(title)
            elif done_match and recent:
                yesterday.append("Done: " + done_match.group(1).strip())
    return {"yesterday": yesterday[:20], "today": today[:20]}


def _todo_txt(path: Path, now: datetime, window: int, lookback: int) -> dict:
    if path.is_dir():
        path = path / "todo.txt"
    if not path.exists():
        raise BriefError(f"todo.txt was not found at {path}")
    yesterday, today = [], []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("x "):
            dates = _DATE.findall(stripped)
            if dates and _date_in_lookback(dates[0], now, lookback):
                yesterday.append("Done: " + stripped[2:].strip())
            continue
        title = re.sub(r"^\([A-Z]\)\s+", "", stripped)
        if _due_ok(title, now, window):
            today.append(title)
    return {"yesterday": yesterday[:20], "today": today[:20]}


def _json_file(path: Path, now: datetime, window: int, lookback: int) -> dict:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BriefError("The tasks JSON file could not be parsed.") from exc
    rows = loaded.get("tasks") if isinstance(loaded, dict) else loaded
    if not isinstance(rows, list):
        raise BriefError("The tasks JSON file should be a list of tasks.")
    return _structured(rows, now, window, lookback)


def _csv_file(path: Path, now: datetime, window: int, lookback: int) -> dict:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return _structured(rows, now, window, lookback)


def _structured(rows: list, now: datetime, window: int, lookback: int) -> dict:
    yesterday, today = [], []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or row.get("task") or "").strip()
        if not title:
            continue
        done = str(row.get("done") or "").lower() in {"1", "true", "yes", "x"}
        due = str(row.get("due") or "")
        if done:
            if _date_in_lookback(due, now, lookback) or not due:
                yesterday.append("Done: " + title)
            continue
        if _due_ok(due or title, now, window):
            today.append(title)
    return {"yesterday": yesterday[:20], "today": today[:20]}


def _due_ok(text: str, now: datetime, window: int) -> bool:
    match = _DATE.search(text or "")
    if not match:
        return True
    try:
        due = datetime.strptime(match.group(1), "%Y-%m-%d").date()
    except ValueError:
        return True
    return now.date() - timedelta(days=1) <= due <= now.date() + timedelta(days=window)


def _date_in_lookback(value: str, now: datetime, lookback: int) -> bool:
    match = _DATE.search(value or "")
    if not match:
        return False
    try:
        day = datetime.strptime(match.group(1), "%Y-%m-%d").date()
    except ValueError:
        return False
    start = (now - timedelta(hours=lookback)).date()
    return start <= day <= now.date()


def _file_is_recent(path: Path, now: datetime, lookback: int) -> bool:
    try:
        modified = datetime.fromtimestamp(path.stat().st_mtime, tz=now.tzinfo)
    except OSError:
        return False
    return now - timedelta(hours=lookback) <= modified <= now + timedelta(minutes=1)
