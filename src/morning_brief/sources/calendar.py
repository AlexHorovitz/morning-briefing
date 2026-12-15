"""Calendar adapters: ICS, a local ICS file, CalDAV, Google, and Microsoft."""

from __future__ import annotations

import base64
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from morning_brief.errors import BriefError
from morning_brief.sources.http import request_bytes, request_json
from morning_brief.textutil import format_clock

_WINDOW_GRACE = timedelta(minutes=1)


def gather_calendar(settings: dict, cfg: dict, now: datetime, secret) -> dict:
    kind = (settings.get("type") or "ics").lower()
    lookback = int(cfg.get("lookback_hours") or 24)
    minimal = bool(cfg.get("minimal_data"))
    if kind in {"ics", "ics_url"}:
        url = secret(settings.get("url_env") or "BRIEF_CAL_ICS_URL")
        if not url:
            raise BriefError(
                "The calendar ICS link is missing. Paste it in the wizard. "
                "It is stored in the keychain, not in config.yaml."
            )
        raw = request_bytes(url, timeout=30, headers={"User-Agent": "morning-brief"})
        return parse_ics(raw, now, lookback, minimal=minimal)
    if kind in {"ics_file", "file"}:
        path = (settings.get("file") or "").strip()
        if not path:
            raise BriefError("Set the path to a local .ics file.")
        from pathlib import Path

        file = Path(path).expanduser()
        if not file.exists():
            raise BriefError(f"Calendar file was not found: {file}")
        return parse_ics(file.read_bytes(), now, lookback, minimal=minimal)
    if kind == "google":
        token = secret(settings.get("token_env") or "BRIEF_GOOGLE_TOKEN")
        if not token:
            raise BriefError("The Google calendar token is missing. Paste a read-only token in the wizard.")
        return fetch_google(token, now, lookback)
    if kind == "microsoft":
        token = secret(settings.get("token_env") or "BRIEF_MICROSOFT_TOKEN")
        if not token:
            raise BriefError("The Microsoft calendar token is missing. Paste a read-only token in the wizard.")
        return fetch_microsoft(token, now, lookback)
    if kind == "caldav":
        url = (settings.get("caldav_url") or "").strip()
        user = secret(settings.get("user_env") or "BRIEF_CALDAV_USER")
        password = secret(settings.get("password_env") or "BRIEF_CALDAV_PASSWORD")
        if not url or not user or not password:
            raise BriefError("CalDAV needs a URL plus a user and password saved in the wizard.")
        raw = fetch_caldav(url, user, password, now, lookback)
        return parse_ics(raw, now, lookback, minimal=minimal)
    raise BriefError(f"Unknown calendar type {kind}. Use ics, ics_file, caldav, google, or microsoft.")


def test_calendar(settings: dict, cfg: dict, now: datetime, secret) -> str:
    result = gather_calendar(settings, cfg, now, secret)
    count = len(result["yesterday"]) + len(result["today"])
    return f"Calendar responded with {count} events in the window."


def parse_ics(raw: bytes, now: datetime, lookback_hours: int, minimal: bool = True) -> dict:
    try:
        from icalendar import Calendar
    except ImportError as exc:
        raise BriefError("The icalendar package is not installed.") from exc
    try:
        calendar = Calendar.from_ical(raw)
    except Exception as exc:
        raise BriefError("The calendar file could not be read as ICS.") from exc
    tz = now.tzinfo
    window_start = now - timedelta(hours=lookback_hours)
    window_end = now.replace(hour=23, minute=59, second=59, microsecond=0)
    yesterday, today = [], []
    for event in calendar.walk("VEVENT"):
        title = str(event.get("SUMMARY") or "Untitled").strip()
        for moment, all_day in _occurrences(event, window_start, window_end, tz):
            item = {"time": "All day" if all_day else _clock(moment), "title": title, "date": moment.date().isoformat()}
            if not minimal:
                location = str(event.get("LOCATION") or "").strip()
                if location:
                    item["location"] = location
            if _is_today(moment, now, all_day):
                today.append(item)
            elif window_start - _WINDOW_GRACE <= moment < now or (all_day and moment.date() == (now.date() - timedelta(days=1))):
                yesterday.append(item)
    today.sort(key=lambda row: (row["time"] == "All day", row["date"], row["time"]))
    return {"yesterday": yesterday, "today": today}


def fetch_google(token: str, now: datetime, lookback_hours: int) -> dict:
    start = (now - timedelta(hours=lookback_hours)).isoformat()
    end = now.replace(hour=23, minute=59, second=59, microsecond=0).isoformat()
    url = (
        "https://www.googleapis.com/calendar/v3/calendars/primary/events"
        f"?singleEvents=true&orderBy=startTime&timeMin={quote(start)}&timeMax={quote(end)}"
    )
    payload = request_json(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    return _split_api_events(payload.get("items") or [], now, lookback_hours, google=True)


def fetch_microsoft(token: str, now: datetime, lookback_hours: int) -> dict:
    start = (now - timedelta(hours=lookback_hours)).isoformat()
    end = now.replace(hour=23, minute=59, second=59, microsecond=0).isoformat()
    url = (
        "https://graph.microsoft.com/v1.0/me/calendarView"
        f"?startDateTime={quote(start)}&endDateTime={quote(end)}"
    )
    payload = request_json(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    return _split_api_events(payload.get("value") or [], now, lookback_hours, google=False)


def fetch_caldav(url: str, user: str, password: str, now: datetime, lookback_hours: int) -> bytes:
    start = (now - timedelta(hours=lookback_hours)).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    end = now.replace(hour=23, minute=59, second=59, microsecond=0).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    body = (
        '<?xml version="1.0" encoding="utf-8" ?>'
        '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
        "<d:prop><c:calendar-data/></d:prop><c:filter>"
        '<c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
        f'<c:time-range start="{start}" end="{end}"/>'
        "</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>"
    ).encode()
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    raw = request_bytes(
        url,
        method="REPORT",
        data=body,
        headers={"Authorization": f"Basic {token}", "Content-Type": "application/xml", "Depth": "1"},
        timeout=30,
    )
    chunks = []
    text = raw.decode("utf-8", errors="replace")
    lower = text.lower()
    cursor = 0
    while True:
        begin = lower.find("begin:vcalendar", cursor)
        if begin < 0:
            break
        finish = lower.find("end:vcalendar", begin)
        if finish < 0:
            break
        chunks.append(text[begin : finish + len("end:vcalendar")])
        cursor = finish + 10
    if not chunks:
        raise BriefError("The CalDAV server returned no calendar data. An ICS link is the simpler path.")
    return "\r\n".join(chunks).encode()


def _split_api_events(items: list, now: datetime, lookback_hours: int, google: bool) -> dict:
    window_start = now - timedelta(hours=lookback_hours)
    yesterday, today = [], []
    for item in items:
        if google:
            start = (item.get("start") or {})
            title = item.get("summary") or "Untitled"
            if item.get("status") == "cancelled":
                continue
        else:
            start = item.get("start") or {}
            title = item.get("subject") or "Untitled"
        moment, all_day = _api_moment(start, now.tzinfo)
        if moment is None:
            continue
        if moment < window_start - _WINDOW_GRACE and not (all_day and moment.date() >= window_start.date()):
            continue
        if moment.date() > now.date():
            continue
        row = {"time": "All day" if all_day else _clock(moment), "title": str(title), "date": moment.date().isoformat()}
        if _is_today(moment, now, all_day):
            today.append(row)
        else:
            yesterday.append(row)
    return {"yesterday": yesterday, "today": today}


def _api_moment(start: dict, tz) -> tuple[datetime | None, bool]:
    if start.get("dateTime"):
        try:
            moment = datetime.fromisoformat(str(start["dateTime"]).replace("Z", "+00:00"))
        except ValueError:
            return None, False
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=tz)
        return moment.astimezone(tz), False
    if start.get("date"):
        try:
            day = date.fromisoformat(str(start["date"])[:10])
        except ValueError:
            return None, True
        return datetime(day.year, day.month, day.day, tzinfo=tz), True
    return None, False


def _occurrences(event, window_start: datetime, window_end: datetime, tz):
    raw_start = event.decoded("DTSTART")
    all_day = isinstance(raw_start, date) and not isinstance(raw_start, datetime)
    start = _as_aware(raw_start, tz)
    if start is None:
        return []
    rule = event.get("RRULE")
    if not rule:
        if _covers(start, all_day, window_start, window_end):
            return [(start, all_day)]
        return []
    try:
        from dateutil.rrule import rrulestr

        ical = rule.to_ical().decode()
        dtstart = start.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        parsed = rrulestr(f"DTSTART:{dtstart}\nRRULE:{ical}", forceset=True)
        found = []
        for moment in parsed.between(window_start, window_end, inc=True):
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            local = moment.astimezone(tz)
            if _excluded(event, local, tz):
                continue
            found.append((local, all_day))
        return found
    except Exception:
        if _covers(start, all_day, window_start, window_end):
            return [(start, all_day)]
        return []


def _excluded(event, moment: datetime, tz) -> bool:
    raw = event.get("EXDATE")
    if not raw:
        return False
    items = raw if isinstance(raw, list) else [raw]
    for item in items:
        dts = getattr(item, "dts", None) or []
        for one in dts:
            other = _as_aware(one.dt, tz)
            if other and abs((other - moment).total_seconds()) < 60:
                return True
    return False


def _covers(start: datetime, all_day: bool, window_start: datetime, window_end: datetime) -> bool:
    if all_day:
        return window_start.date() <= start.date() <= window_end.date()
    return window_start - _WINDOW_GRACE <= start <= window_end


def _is_today(moment: datetime, now: datetime, all_day: bool) -> bool:
    if moment.date() != now.date():
        return False
    if all_day:
        return True
    return moment >= now - _WINDOW_GRACE


def _as_aware(value, tz) -> datetime | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=tz)
        return value.astimezone(tz)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=tz)
    return None


def _clock(moment: datetime) -> str:
    return format_clock(moment.hour, moment.minute)
