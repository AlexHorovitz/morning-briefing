"""Render a brief as calm, single-column HTML and as plain text.

The HTML uses tables and inline CSS so common mail clients can show it.
Every piece of model text is escaped before it is inserted.
"""

from __future__ import annotations

from datetime import datetime

from morning_brief.textutil import escape

_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title></head>
<body style="margin:0;padding:0;background:#f3ede1;">
<div style="display:none;max-height:0;overflow:hidden;mso-hide:all;">{preheader}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3ede1;">
<tr><td align="center" style="padding:28px 12px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:620px;background:#fbf8f1;border:1px solid #e4dccb;border-radius:10px;">
<tr><td style="padding:34px 36px 6px 36px;">
<div style="font-family:Arial,Helvetica,sans-serif;font-size:12px;letter-spacing:2px;text-transform:uppercase;color:#5f6f67;">{date_line}</div>
<h1 style="margin:10px 0 6px 0;font-family:Georgia,'Times New Roman',serif;font-weight:normal;font-size:30px;line-height:1.25;color:#33433b;">{theme}</h1>
<div style="width:56px;height:2px;background:#a9b8a5;margin-top:14px;"></div>
</td></tr>
{body}
<tr><td style="padding:8px 36px 32px 36px;">
<div style="border-top:1px solid #e4dccb;padding-top:14px;font-family:Arial,Helvetica,sans-serif;font-size:12px;line-height:1.5;color:#8a877c;">{footer}</div>
{notes}
</td></tr>
</table>
</td></tr></table>
</body></html>
"""

_SECTION = """<tr><td style="padding:22px 36px 4px 36px;">
<h2 style="margin:0 0 10px 0;font-family:Georgia,'Times New Roman',serif;font-weight:normal;font-size:20px;color:#4a5d52;">{heading}</h2>
<div style="font-family:Georgia,'Times New Roman',serif;font-size:16px;line-height:1.65;color:#3b3a36;">{body}</div>
</td></tr>
"""

_QUOTE = """<tr><td style="padding:26px 36px 6px 36px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eef1ea;border-left:4px solid #8fa391;border-radius:6px;">
<tr><td style="padding:20px 22px;font-family:Georgia,'Times New Roman',serif;">
<div style="font-size:19px;line-height:1.5;color:#33433b;font-style:italic;">&ldquo;{text}&rdquo;</div>
<div style="margin-top:10px;font-family:Arial,Helvetica,sans-serif;font-size:13px;color:#5f6f67;">{citation}</div>
</td></tr></table>
</td></tr>
"""

_CLOSING = """<tr><td style="padding:24px 36px 6px 36px;">
<div style="font-family:Georgia,'Times New Roman',serif;font-size:16px;line-height:1.6;color:#4a5d52;font-style:italic;">&ldquo;{text}&rdquo;</div>
<div style="margin-top:6px;font-family:Arial,Helvetica,sans-serif;font-size:13px;color:#5f6f67;">{citation}</div>
</td></tr>
"""


def date_line(now: datetime) -> str:
    return f"{now.strftime('%A')} · {now.strftime('%B')} {now.day}, {now.year}"


def render_html(brief: dict, *, when: datetime, footer: str) -> str:
    theme = str(brief.get("theme") or "Morning").strip()
    parts = [
        _section("Yesterday", _paragraphs(brief.get("yesterday") or [])),
        _section("Today", _today(brief)),
        _quote_box(brief.get("opening_quote") or {}),
        _section(str(brief.get("lens_heading") or "The lens"), _paragraphs(brief.get("lens") or [])),
        _section("Practices for today", _practices(brief.get("practices") or [])),
        _closing(brief.get("closing_quote") or {}),
    ]
    notes = _notes(brief.get("source_notes") or [])
    preheader = theme
    return _PAGE.format(
        title=escape(theme),
        preheader=escape(preheader),
        date_line=escape(date_line(when)),
        theme=escape(theme),
        body="".join(parts),
        footer=escape(footer or "Your morning brief."),
        notes=notes,
    )


def render_text(brief: dict, *, when: datetime, footer: str) -> str:
    lines = [date_line(when), str(brief.get("theme") or "").strip(), ""]
    lines.append("YESTERDAY")
    for paragraph in brief.get("yesterday") or []:
        lines.append(str(paragraph).strip())
        lines.append("")
    lines.append("TODAY")
    for item in brief.get("today_schedule") or []:
        if isinstance(item, dict):
            lines.append(f"{item.get('time', '')} · {item.get('item', '')}".strip())
    for item in brief.get("today_loose_ends") or []:
        lines.append(str(item).strip())
    lines.append("")
    opening = brief.get("opening_quote") or {}
    lines.append(f"\"{opening.get('text', '')}\"")
    lines.append(str(opening.get("citation") or ""))
    lines.append("")
    lines.append(str(brief.get("lens_heading") or "The lens").upper())
    for paragraph in brief.get("lens") or []:
        lines.append(str(paragraph).strip())
        lines.append("")
    lines.append("PRACTICES FOR TODAY")
    for practice in brief.get("practices") or []:
        if isinstance(practice, dict):
            title = str(practice.get("title") or "").strip()
            body = str(practice.get("body") or "").strip()
            lines.append(f"{title} {body}".strip())
    lines.append("")
    closing = brief.get("closing_quote") or {}
    lines.append(f"\"{closing.get('text', '')}\"")
    lines.append(str(closing.get("citation") or ""))
    lines.append("")
    lines.append(footer or "Your morning brief.")
    for note in brief.get("source_notes") or []:
        lines.append(str(note).strip())
    return "\n".join(lines).strip() + "\n"


def subject_for(cfg: dict, brief: dict, when: datetime) -> str:
    theme = " ".join(str(brief.get("theme") or "Morning").split())
    template = cfg.get("subject_format") or "Morning brief: {weekday}, {month} {day}: {theme}"
    from morning_brief.textutil import fill

    return fill(
        template,
        {
            "weekday": when.strftime("%A"),
            "month": when.strftime("%B"),
            "day": when.day,
            "theme": theme,
        },
    )


def _section(heading: str, body: str) -> str:
    return _SECTION.format(heading=escape(heading), body=body)


def _paragraphs(items) -> str:
    paragraphs = [str(item).strip() for item in items if str(item).strip()]
    if not paragraphs:
        paragraphs = ["Nothing in yesterday's notes asked to be carried forward."]
    return "".join(
        f'<p style="margin:0 0 12px 0;">{escape(paragraph)}</p>' for paragraph in paragraphs
    )


def _today(brief: dict) -> str:
    chunks = []
    schedule = brief.get("today_schedule") or []
    loose = [str(item).strip() for item in (brief.get("today_loose_ends") or []) if str(item).strip()]
    if schedule:
        rows = []
        for item in schedule:
            if not isinstance(item, dict):
                continue
            time = escape(item.get("time") or "")
            title = escape(item.get("item") or "")
            rows.append(
                f'<li style="margin:0 0 8px 0;"><b>{time}</b> · {title}</li>'
            )
        if rows:
            chunks.append(
                '<ul style="margin:0;padding-left:20px;">' + "".join(rows) + "</ul>"
            )
    if loose:
        chunks.append(
            '<div style="font-family:Arial,Helvetica,sans-serif;font-size:12px;letter-spacing:1px;'
            'text-transform:uppercase;color:#5f6f67;margin:14px 0 8px 0;">Loose ends</div>'
        )
        rows = [
            f'<li style="margin:0 0 8px 0;">{escape(item)}</li>' for item in loose
        ]
        chunks.append('<ul style="margin:0;padding-left:20px;">' + "".join(rows) + "</ul>")
    if not chunks:
        return '<p style="margin:0 0 12px 0;">Nothing is scheduled, and no loose end is waiting.</p>'
    return "".join(chunks)


def _practices(items) -> str:
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if title and not title.endswith("."):
            title += "."
        body = str(item.get("body") or "").strip()
        rows.append(
            f'<li style="margin:0 0 10px 0;"><b>{escape(title)}</b> {escape(body)}</li>'
        )
    if not rows:
        return '<p style="margin:0;">No practice was tied to today.</p>'
    return '<ul style="margin:0;padding-left:20px;">' + "".join(rows) + "</ul>"


def _quote_box(quote: dict) -> str:
    return _QUOTE.format(
        text=escape((quote or {}).get("text") or ""),
        citation=escape((quote or {}).get("citation") or ""),
    )


def _closing(quote: dict) -> str:
    return _CLOSING.format(
        text=escape((quote or {}).get("text") or ""),
        citation=escape((quote or {}).get("citation") or ""),
    )


def _notes(notes) -> str:
    clean = [str(note).strip() for note in notes if str(note).strip()]
    if not clean:
        return ""
    body = " ".join(escape(note) for note in clean)
    return (
        '<div style="margin-top:8px;font-family:Arial,Helvetica,sans-serif;font-size:12px;'
        f'line-height:1.5;color:#8a877c;">{body}</div>'
    )
