"""Write a brief from the gathered facts when no model is configured.

Every sentence points at something in the bundle. Missing facts are left out.
"""

from __future__ import annotations

from datetime import datetime

from morning_brief.prompts import lens_heading
from morning_brief.quotes import choose_pair, quotes_for


def compose(bundle: dict, cfg: dict, now: datetime, recent: list[str]) -> dict:
    weekend = now.weekday() >= 5
    light = weekend and (cfg.get("weekend_mode") or "light") == "light"
    schedule = _schedule(bundle, limit=2 if light else 8)
    loose = _loose_ends(bundle, limit=2 if light else 5)
    opening, closing = choose_pair(quotes_for(cfg), recent, now.toordinal())
    notes = [
        f"{name.replace('_', ' ').capitalize()} source unavailable today"
        for name in (bundle.get("unavailable") or [])
    ]
    return {
        "theme": _theme(schedule, light),
        "yesterday": _yesterday(bundle, light),
        "today_schedule": schedule,
        "today_loose_ends": loose,
        "opening_quote": {"text": opening["text"], "citation": opening["citation"]},
        "lens_heading": lens_heading(cfg),
        "lens": _lens(cfg, schedule, loose, light),
        "practices": _practices(cfg, schedule, loose, light),
        "closing_quote": {"text": closing["text"], "citation": closing["citation"]},
        "source_notes": notes,
    }


def _theme(schedule: list[dict], light: bool) -> str:
    if light:
        return "Room to go slowly"
    if len(schedule) >= 3:
        return "One thing at a time"
    if schedule:
        return "Do what is essential"
    return "A steady morning"


def _schedule(bundle: dict, limit: int) -> list[dict]:
    rows = []
    for item in (bundle.get("today") or {}).get("calendar") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("item") or "").strip()
        when = str(item.get("time") or "All day").strip()
        if title:
            rows.append({"time": when, "item": title})
    return rows[:limit]


def _loose_ends(bundle: dict, limit: int) -> list[str]:
    tasks = []
    for item in (bundle.get("today") or {}).get("tasks") or []:
        text = item if isinstance(item, str) else str((item or {}).get("title") or "")
        text = text.strip()
        if text and not text.lower().startswith("done:"):
            tasks.append(text)
    return tasks[:limit]


def _yesterday(bundle: dict, light: bool) -> list[str]:
    events = [e for e in (bundle.get("yesterday") or {}).get("calendar") or [] if isinstance(e, dict)]
    emails = [e for e in (bundle.get("yesterday") or {}).get("email") or [] if isinstance(e, dict)]
    paragraphs = []
    if events:
        bits = [f"{e.get('title')} at {e.get('time')}" for e in events[:3] if e.get("title")]
        if len(bits) == 1:
            paragraphs.append(
                f"Yesterday's timed piece was {bits[0]}. "
                "It can stay in the past unless something from it is still open today."
            )
        elif bits:
            listed = _join(bits)
            paragraphs.append(
                f"Yesterday's meetings were {listed}. "
                "They were separate pieces of work, and they do not all need to be reopened this morning."
            )
    received = [e for e in emails if str(e.get("folder") or "").lower() != "sent"]
    sent = [e for e in emails if str(e.get("folder") or "").lower() == "sent"]
    if received or sent:
        sentences = []
        if received:
            mail = received[0]
            sentences.append(
                f"A message came in from {mail.get('from')} with the subject \"{mail.get('subject')}\"."
            )
        if sent:
            mail = sent[0]
            sentences.append(f"You sent \"{mail.get('subject')}\" to {mail.get('to')}.")
        if not light:
            sentences.append("What still matters is the reply or the edit that is actually due, not a full replay.")
        paragraphs.append(" ".join(sentences))
    if not paragraphs:
        paragraphs.append(
            "Yesterday's sources did not include a meeting or a message worth carrying into this morning."
        )
    if len(paragraphs) == 1 and not light:
        paragraphs.append(
            "Use one concrete leftover if there is one. Leave the rest of yesterday where it is."
        )
    return paragraphs[:2 if light else 3]


def _lens(cfg: dict, schedule: list[dict], loose: list[str], light: bool) -> list[str]:
    tradition = ((cfg.get("lens") or {}).get("tradition") or "stoic").lower()
    custom = ((cfg.get("lens") or {}).get("custom_description") or "").strip()
    meeting = schedule[0]["item"] if schedule else ""
    when = schedule[0]["time"] if schedule else ""
    task = loose[0] if loose else ""
    if tradition == "buddhist":
        first = (
            f"Before {meeting} at {when}, notice the wish for a particular outcome, and let that wish be a thought rather than a job."
            if meeting
            else "Notice the pull to settle every open item before the morning has started. That pull is a thought, not a task."
        )
        second = "Right effort today is the next honest action, done once, without adding a second worry on top of it."
    elif tradition == "taoist":
        first = (
            f"For {meeting}, prepare the simple point you need and then let the conversation take its shape."
            if meeting
            else "Do the small thing that is already clear. Leave the rest unforced."
        )
        second = "Where pushing would only crowd the hour, step aside and keep the day simple."
    elif tradition == "mindfulness":
        first = (
            f"Give {meeting} at {when} your attention, then stop when it stops. The next hour can wait its turn."
            if meeting
            else "Name the one thing in front of you, stay with it, and return when attention wanders."
        )
        second = "One block at a time is the whole practice. You do not need a better mood to begin."
    elif tradition == "custom" and custom:
        first = custom
        second = (
            f"Apply that to {meeting} at {when}, and to the next real item after it."
            if meeting
            else "Apply that to the next real item on the list, and leave the hypotheticals out."
        )
    else:
        if meeting:
            first = (
                f"The part of {meeting} at {when} that is yours is your preparation, your attention, and how you respond. "
                "What other people decide, delay, or reply is not yours."
            )
        else:
            first = (
                "What is yours today is your attention, your effort, and the way you answer. "
                "Other people's timing and decisions are not yours."
            )
        if task:
            second = (
                f"\"{task}\" is in your hands if the next step is yours to take. "
                "If you are only waiting on someone else, you can prepare and then set it down."
            )
        else:
            second = "Do the next concrete thing and leave the outcome alone. That is enough of a lens for this morning."
    paragraphs = [first]
    if not light or tradition == "stoic":
        paragraphs.append(second)
    growth = [g for g in (cfg.get("growth_areas") or []) if str(g).strip()]
    if growth and not light:
        paragraphs[-1] = (
            paragraphs[-1].rstrip()
            + f" If a real moment offers it, let {growth[0]} be the small extra."
        )
    return paragraphs[:2]


_MEETING_SHAPES = (
    (
        "Before {item}.",
        "Ahead of {time}, write the one outcome you want from {item}. When that line is written, let the rest of the meeting be what it is.",
    ),
    (
        "One point in {item}.",
        "For {item} at {time}, decide the single point you will make. Other threads can wait until that point is said.",
    ),
    (
        "A light agenda.",
        "In {item} at {time}, name one question you will ask and one topic you will leave for later.",
    ),
)
_TASK_SHAPES = (
    (
        "The next step only.",
        "For \"{task}\", do the next visible step and then stop. Small and finished is enough.",
    ),
    (
        "Close one loop.",
        "Give \"{task}\" one concrete update. Do not open a second piece of work beside it.",
    ),
    (
        "Batch the small ones.",
        "Put \"{task}\" with the other short items and clear them in one sitting, then leave the list.",
    ),
)


def _practices(cfg: dict, schedule: list[dict], loose: list[str], light: bool) -> list[dict]:
    count = int(cfg.get("practices_count") or 5)
    if light:
        count = min(count, 4)
    practices: list[dict] = []
    for index, item in enumerate(schedule):
        if len(practices) >= count:
            break
        title, body = _MEETING_SHAPES[index % len(_MEETING_SHAPES)]
        practices.append(
            {
                "title": _fill(title, item=item["item"]),
                "body": _fill(body, item=item["item"], time=item["time"]),
            }
        )
    for index, task in enumerate(loose):
        if len(practices) >= count:
            break
        title, body = _TASK_SHAPES[index % len(_TASK_SHAPES)]
        practices.append({"title": title, "body": _fill(body, task=task)})
    growth = [str(g).strip() for g in (cfg.get("growth_areas") or []) if str(g).strip()]
    fillers = []
    if growth:
        fillers.append(
            {
                "title": "A light nudge.",
                "body": (
                    f"Where today already gives you a chance, practice {growth[0]}. "
                    "Skip it if the moment is not actually in front of you."
                ),
            }
        )
    fillers.extend(
        [
            {
                "title": "Single task.",
                "body": "Pick one block and leave the other work closed until that block is done.",
            },
            {
                "title": "A clear handoff.",
                "body": "If you ask someone for something today, name the owner and the next step in one sentence.",
            },
            {
                "title": "Leave a margin.",
                "body": "After the last meeting you actually have, stop adding new work to the day.",
            },
            {
                "title": "Close the loop you opened.",
                "body": "If you promised a note or a reply yesterday, send the next step and do not widen it.",
            },
        ]
    )
    for filler in fillers:
        if len(practices) >= count:
            break
        practices.append(filler)
    while len(practices) < count:
        practices.append(
            {
                "title": "Enough for today.",
                "body": "When the practices above are done, let the rest of the list wait until tomorrow.",
            }
        )
    return practices[:count]


def _fill(template: str, **values: str) -> str:
    text = template
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text


def _join(items: list[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"
