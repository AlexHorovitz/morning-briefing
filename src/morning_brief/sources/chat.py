"""Chat source.

Two built-in kinds are included:

- ``export_file`` reads a JSON list, or JSON lines, of objects with
  ``time``, ``channel``, ``sender``, and ``text``.
- ``api`` loads a callable you name in ``adapter``.

Adapter signature::

    def gather(settings: dict, secret, now) -> dict:
        return {"yesterday": [...], "today": [...]}

``secret`` is ``secret(env_name) -> str | None``. The default name is
``BRIEF_CHAT_TOKEN``. Read messages only. Do not post, edit, or delete.
Do not log message text.

If chat is enabled with type ``api`` and no adapter, the source is reported
as unavailable and the brief continues with the other sources.
"""

from __future__ import annotations

import importlib
import json
from datetime import datetime, timedelta
from pathlib import Path

from morning_brief.errors import BriefError


def gather_chat(settings: dict, cfg: dict, now: datetime, secret) -> dict:
    kind = (settings.get("type") or "export_file").lower()
    if kind in {"export_file", "file"}:
        return _export_file(settings, cfg, now)
    if kind == "api":
        return _api(settings, cfg, now, secret)
    raise BriefError("Unknown chat type. Use export_file or api.")


def test_chat(settings: dict, cfg: dict, now: datetime, secret) -> str:
    result = gather_chat(settings, cfg, now, secret)
    count = len(result["yesterday"]) + len(result["today"])
    return f"Chat source returned {count} messages."


def _export_file(settings: dict, cfg: dict, now: datetime) -> dict:
    raw_path = (settings.get("path") or "").strip()
    if not raw_path:
        raise BriefError("Set the path to a chat export file, or turn chat off.")
    path = Path(raw_path).expanduser()
    if not path.exists():
        raise BriefError(f"Chat export was not found: {path}")
    text = path.read_text(encoding="utf-8", errors="replace")
    rows = _load_rows(text)
    return _split(rows, now, int(cfg.get("lookback_hours") or 24), settings.get("channels") or [])


def _api(settings: dict, cfg: dict, now: datetime, secret) -> dict:
    target = (settings.get("adapter") or "").strip()
    if not target or ":" not in target:
        raise BriefError(
            "Chat is optional. To use a live service, set sources.chat.adapter to "
            "'your_module:gather'. The function returns yesterday and today, and it reads only. "
            "Until then, use an export file or leave chat off."
        )
    module_name, func_name = target.split(":", 1)
    try:
        module = importlib.import_module(module_name)
        func = getattr(module, func_name)
    except (ImportError, AttributeError) as exc:
        raise BriefError(f"Could not load the chat adapter {target}.") from exc
    result = func(settings, secret, now)
    if not isinstance(result, dict):
        raise BriefError("The chat adapter did not return a dictionary.")
    return {
        "yesterday": list(result.get("yesterday") or []),
        "today": list(result.get("today") or []),
    }


def _load_rows(text: str) -> list:
    stripped = text.strip()
    if not stripped:
        return []
    if stripped.startswith("[") or stripped.startswith("{"):
        try:
            loaded = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise BriefError("The chat export is not valid JSON.") from exc
        if isinstance(loaded, dict):
            loaded = loaded.get("messages") or []
        if isinstance(loaded, list):
            return loaded
        raise BriefError("The chat export should be a list of messages.")
    rows = []
    for line in stripped.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise BriefError("A line in the chat export is not valid JSON.") from exc
    return rows


def _split(rows: list, now: datetime, lookback: int, channels: list) -> dict:
    allowed = {str(name).lower() for name in channels if str(name).strip()}
    start = now - timedelta(hours=lookback)
    yesterday = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        channel = str(row.get("channel") or "")
        if allowed and channel.lower() not in allowed:
            continue
        moment = _parse_time(str(row.get("time") or ""), now)
        if moment is not None and not (start <= moment <= now):
            continue
        yesterday.append(
            {
                "time": str(row.get("time") or ""),
                "channel": channel,
                "sender": str(row.get("sender") or ""),
                "text": str(row.get("text") or "")[:400],
            }
        )
    return {"yesterday": yesterday[:50], "today": []}


def _parse_time(value: str, now: datetime):
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=now.tzinfo)
    return moment.astimezone(now.tzinfo)
