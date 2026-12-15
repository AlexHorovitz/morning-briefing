"""Small string helpers shared by prompts, rendering, and filters."""

from __future__ import annotations

import html
import re

_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_SECRET = re.compile(
    r"(sk-ant-[A-Za-z0-9_\-]{8,}|sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z_\-]{10,}"
    r"|ghp_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|xox[baprs]-[A-Za-z0-9\-]{8,}"
    r"|Bearer\s+[A-Za-z0-9\-._~+/]+=*)",
    re.IGNORECASE,
)
_CLOCK = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)$", re.IGNORECASE)


def fill(template: str, values: dict) -> str:
    """Replace {name} placeholders. Unknown placeholders and JSON braces stay put."""

    def repl(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in values:
            return str(values[key])
        return match.group(0)

    return _PLACEHOLDER.sub(repl, template)


def escape(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def redact(text: str) -> str:
    return _SECRET.sub("[redacted]", text or "")


def looks_like_secret(value: str) -> bool:
    if not value or not isinstance(value, str):
        return False
    stripped = value.strip()
    if _SECRET.search(stripped):
        return True
    if stripped.startswith("-----BEGIN"):
        return True
    return False


def normalize_time(value: str) -> str:
    text = (value or "").strip().lower().replace(".", "")
    if text in {"all day", "all-day", "allday"}:
        return "all day"
    match = _CLOCK.match(text.replace(" ", ""))
    if not match:
        match = _CLOCK.match(re.sub(r"\s+", " ", text))
    if not match:
        compact = re.sub(r"\s+", "", text)
        match = re.match(r"^(\d{1,2})(?::(\d{2}))?(am|pm)$", compact)
    if not match:
        return text
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    suffix = match.group(3).lower()
    return f"{hour}:{minute:02d} {suffix}"


def format_clock(hour: int, minute: int) -> str:
    suffix = "AM" if hour < 12 else "PM"
    hour12 = hour % 12 or 12
    return f"{hour12}:{minute:02d} {suffix}"


def word_count(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))
