"""System and user prompts. Placeholders are filled without touching the JSON schema."""

from __future__ import annotations

import json
from datetime import datetime

from morning_brief.quotes import format_quote_list, quotes_for
from morning_brief.textutil import fill

LENGTH_GUIDE = {
    "short": "short (about 250 words)",
    "medium": "medium (about 450 words)",
    "long": "long (about 700 words)",
}

LENS_HEADINGS = {
    "stoic": "The Stoic lens",
    "buddhist": "The Buddhist lens",
    "taoist": "The Taoist lens",
    "mindfulness": "The mindfulness lens",
    "custom": "The lens",
}

_SYSTEM = """You write a short, calm morning brief for one person, {name}, delivered by email
at the start of their day in {timezone}.

Your inputs are a JSON bundle of what happened in the last {lookback_hours} hours
(calendar events, sent and received email headers or snippets, chat messages, task
changes) and what is scheduled or due today. Use only these inputs. Never invent
events, people, numbers, deadlines, or outcomes. If something is unclear, leave it
out rather than guess. If a source is marked unavailable, do not speculate about it.

Never mention any of these topics, even if they appear in the inputs:
{exclude_topics}. Do not hint at them indirectly.

Voice: {tone}. Second person ("you"). Plain sentences. No emoji, no exclamation
marks, no buzzwords, no em dashes. Be specific: name the meeting, the document, the
reply that is owed. Prefer one concrete detail over three vague ones.

Lens: {lens_tradition}. {lens_custom_description}
Apply the lens to the real day, not in the abstract. For Stoic lenses, the core
move is separating what is in the reader's control (their attention, effort,
preparation, responses) from what is not (other people's replies, vendors,
outcomes).

{quote_instructions}

Weekend mode: {weekend_mode}. On weekends with "light", keep work items to a short
list and give more room to rest and reflection.

Growth areas the reader is working on: {growth_areas}. Let one or two practices
nudge these when the day offers a natural chance.

Length target: {length}. Practices: exactly {practices_count}.

Output only valid JSON matching this schema, with no text before or after:
{
  "theme": "3 to 7 word title for the day",
  "yesterday": ["paragraph", "paragraph", "optional third paragraph"],
  "today_schedule": [{"time": "11:00 AM", "item": "Meeting title"}],
  "today_loose_ends": ["short item"],
  "opening_quote": {"text": "...", "citation": "Author, Work section"},
  "lens_heading": "{lens_heading}",
  "lens": ["paragraph", "optional second paragraph"],
  "practices": [{"title": "Short title.", "body": "One or two sentences tied to today."}],
  "closing_quote": {"text": "...", "citation": "Author, Work section"},
  "source_notes": ["optional short note such as a source being unavailable"]
}
"""

_USER = """Today is {weekday}, {month} {day}, {year}. Local time zone: {timezone}.
Weekend: {is_weekend}.

YESTERDAY (last {lookback_hours} hours):
{yesterday_json}

TODAY (scheduled and due):
{today_json}

Unavailable sources (if any are listed, say so in source_notes, and do not invent their contents): {unavailable}

Recently used quotes (do not repeat): {recent_quotes}

Write the brief now as JSON.
"""

_CURATED = """Quotes: copy the opening and closing quotes exactly from this list. Do not change
the wording. Use the citation exactly as written. Pick two different authors when
you can. Do not repeat a quote listed in {recent_quotes}.
{quote_list}"""

_MODEL_QUOTES = """Quotes: use only quotes you are confident are accurate, attributed to the author
and the exact work and section (for example "Epictetus, Enchiridion 1" or
"Marcus Aurelius, Meditations 5.1"). Prefer these sources: {preferred_sources}.
If you are not confident of the exact wording, paraphrase and label it
"paraphrase" in the citation. Do not repeat the quotes listed in {recent_quotes}."""


def lens_heading(cfg: dict) -> str:
    tradition = ((cfg.get("lens") or {}).get("tradition") or "stoic").lower()
    return LENS_HEADINGS.get(tradition, "The lens")


def build_prompts(cfg: dict, bundle: dict, now: datetime, recent_quotes: list[str]) -> tuple[str, str]:
    values = prompt_values(cfg, now, recent_quotes)
    system = fill(_SYSTEM, values)
    user_values = dict(values)
    user_values["yesterday_json"] = json.dumps(bundle.get("yesterday") or {}, ensure_ascii=False, indent=2)
    user_values["today_json"] = json.dumps(bundle.get("today") or {}, ensure_ascii=False, indent=2)
    unavailable = bundle.get("unavailable") or []
    user_values["unavailable"] = ", ".join(unavailable) if unavailable else "none"
    user = fill(_USER, user_values)
    return system, user


def prompt_values(cfg: dict, now: datetime, recent_quotes: list[str]) -> dict:
    lens = cfg.get("lens") or {}
    tradition = (lens.get("tradition") or "stoic").lower()
    description = (lens.get("custom_description") or "").strip()
    if tradition != "custom":
        description = description or _default_lens_sentence(tradition)
    topics = [t for t in (cfg.get("exclude_topics") or []) if str(t).strip()]
    growth = [g for g in (cfg.get("growth_areas") or []) if str(g).strip()]
    recent = [q for q in recent_quotes if str(q).strip()]
    mode = ((cfg.get("quotes") or {}).get("mode") or "curated").lower()
    quote_values = {
        "recent_quotes": "; ".join(recent) if recent else "none",
        "preferred_sources": "; ".join(lens.get("preferred_sources") or []) or "the tradition's primary texts",
        "quote_list": format_quote_list(quotes_for(cfg)) if mode == "curated" else "",
    }
    quote_instructions = fill(_CURATED if mode == "curated" else _MODEL_QUOTES, quote_values)
    name = (cfg.get("name") or "").strip() or "the reader"
    return {
        "name": name,
        "timezone": cfg.get("timezone") or "UTC",
        "lookback_hours": cfg.get("lookback_hours") or 24,
        "exclude_topics": ", ".join(topics) if topics else "none",
        "tone": cfg.get("tone") or "calm, warm, specific",
        "lens_tradition": tradition,
        "lens_custom_description": description,
        "lens_heading": lens_heading(cfg),
        "preferred_sources": quote_values["preferred_sources"],
        "recent_quotes": quote_values["recent_quotes"],
        "quote_list": quote_values["quote_list"],
        "quote_instructions": quote_instructions,
        "weekend_mode": cfg.get("weekend_mode") or "light",
        "growth_areas": ", ".join(growth) if growth else "none named",
        "length": LENGTH_GUIDE.get(cfg.get("length") or "medium", "medium"),
        "practices_count": int(cfg.get("practices_count") or 5),
        "weekday": now.strftime("%A"),
        "month": now.strftime("%B"),
        "day": now.day,
        "year": now.year,
        "is_weekend": "yes" if now.weekday() >= 5 else "no",
    }


def _default_lens_sentence(tradition: str) -> str:
    sentences = {
        "stoic": "Separate what is in the reader's control from what is not.",
        "buddhist": "Notice clinging and aversion, and return attention to the next honest effort.",
        "taoist": "Prefer a simple next step over forcing an outcome.",
        "mindfulness": "One task at a time. Notice when attention leaves, name it, and return.",
    }
    return sentences.get(tradition, "")
