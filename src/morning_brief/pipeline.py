"""Gather, filter, write, render, and optionally send one brief."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from morning_brief.compose import compose
from morning_brief.config import load_config
from morning_brief.delivery import send_message
from morning_brief.errors import BriefError
from morning_brief.filter import apply_exclusions, scrub_brief, strip_bodies
from morning_brief.idempotency import acquire_lock, already_sent, mark_sent, release_lock
from morning_brief.llm import ModelError, complete
from morning_brief.providers import is_known_problem
from morning_brief.model_json import align_schedule, parse_brief
from morning_brief.paths import archive_dir, data_home, display_path, log_file, state_dir
from morning_brief.prompts import build_prompts, lens_heading
from morning_brief.recent import load_recent, remember
from morning_brief.render import render_html, render_text, subject_for
from morning_brief.runlog import log_event
from morning_brief.sample_data import sources_are_sample
from morning_brief.secrets import get_secret
from morning_brief.sources.gather import gather


@dataclass
class BuiltBrief:
    brief: dict
    html: str
    text: str
    subject: str
    used_sample_sources: bool
    used_composer: bool
    counts: dict = field(default_factory=dict)
    when: datetime | None = None


@dataclass
class RunResult:
    status: str
    message: str
    path: str | None = None
    subject: str | None = None
    html: str | None = None
    attention: bool = False


def local_now(cfg: dict, now: datetime | None = None) -> datetime:
    tz = ZoneInfo(cfg.get("timezone") or "UTC")
    if now is None:
        return datetime.now(tz)
    if now.tzinfo is None:
        return now.replace(tzinfo=tz)
    return now.astimezone(tz)


def is_send_day(cfg: dict, now: datetime) -> bool:
    token = now.strftime("%a").lower()[:3]
    return token in {str(day).lower()[:3] for day in (cfg.get("days") or [])}


def build_brief(
    cfg: dict,
    *,
    now: datetime | None = None,
    sample: bool = False,
    secret=get_secret,
    home: Path | None = None,
) -> BuiltBrief:
    when = local_now(cfg, now)
    use_sample_sources = sample or sources_are_sample(cfg)
    bundle = gather(cfg, when, sample=sample, secret=secret)
    bundle = apply_exclusions(bundle, cfg.get("exclude_topics") or [], cfg.get("exclude_senders") or [])
    if cfg.get("minimal_data"):
        bundle = strip_bodies(bundle)
    recent_path = state_dir(home or data_home_for(cfg)) / "recent_quotes.json"
    recent = load_recent(recent_path)
    provider = ((cfg.get("llm") or {}).get("provider") or "sample").lower()
    use_composer = sample or provider == "sample"
    if use_composer:
        brief = compose(bundle, cfg, when, recent)
    else:
        brief = _from_model(cfg, bundle, when, recent, secret)
    if not brief.get("lens_heading"):
        brief["lens_heading"] = lens_heading(cfg)
    brief = align_schedule(brief, bundle)
    brief, dropped = scrub_brief(brief, cfg.get("exclude_topics") or [])
    limit = int(cfg.get("practices_count") or 5)
    brief["practices"] = (brief.get("practices") or [])[:limit]
    for name in bundle.get("unavailable") or []:
        note = _note_for(name, bundle)
        if note not in (brief.get("source_notes") or []):
            brief.setdefault("source_notes", []).append(note)
    footer = cfg.get("footer") or "Your morning brief."
    html = render_html(brief, when=when, footer=footer)
    text = render_text(brief, when=when, footer=footer)
    counts = {
        "yesterday": sum(len(v) for v in (bundle.get("yesterday") or {}).values() if isinstance(v, list)),
        "today": sum(len(v) for v in (bundle.get("today") or {}).values() if isinstance(v, list)),
        "unavailable": len(bundle.get("unavailable") or []),
        "dropped": dropped,
    }
    return BuiltBrief(
        brief=brief,
        html=html,
        text=text,
        subject=subject_for(cfg, brief, when),
        used_sample_sources=use_sample_sources,
        used_composer=use_composer,
        counts=counts,
        when=when,
    )


def execute(
    cfg: dict,
    *,
    dry_run: bool = False,
    sample: bool = False,
    force: bool = False,
    output: str | None = None,
    config_path: Path | None = None,
    secret=get_secret,
    now: datetime | None = None,
) -> RunResult:
    home = data_home(config_path) if config_path else data_home_for(cfg)
    when = local_now(cfg, now)
    log_path = log_file(cfg, home)
    state = state_dir(home)
    if not dry_run and not force and not is_send_day(cfg, when):
        message = "Today is not a send day. Nothing was sent."
        log_event(log_path, "info", "skip not_a_send_day")
        return RunResult("skipped_day", message)
    if not dry_run and not force and already_sent(state, when.date()):
        message = "A brief was already sent for this local date. Nothing was sent again."
        log_event(log_path, "info", "skip already_sent")
        return RunResult("already_sent", message)
    if not dry_run and not acquire_lock(state):
        message = "Another send is already running. Nothing was sent."
        log_event(log_path, "info", "skip locked")
        return RunResult("locked", message)
    try:
        built = build_brief(cfg, now=when, sample=sample, secret=secret, home=home)
        loud = _loud_lines(built.brief)
        for line in loud:
            log_event(log_path, "error", line)
        log_event(
            log_path,
            "info",
            "run start "
            f"dry_run={str(dry_run).lower()} "
            f"sources={'sample' if built.used_sample_sources else 'connected'} "
            f"writer={'offline' if built.used_composer else 'model'}",
        )
        path = _write_copy(cfg, home, built, output, dry_run)
        if not dry_run:
            remember(
                state / "recent_quotes.json",
                [built.brief.get("opening_quote", {}).get("citation", ""), built.brief.get("closing_quote", {}).get("citation", "")],
                when.date().isoformat(),
            )
        if dry_run:
            how = _how(built)
            log_event(
                log_path,
                "info",
                f"dry_run wrote bytes={path.stat().st_size} unavailable={built.counts['unavailable']}",
            )
            extra = f" {' '.join(loud)}" if loud else ""
            return RunResult(
                "dry_run",
                f"Dry run wrote {display_path(path)}. {how}{extra}",
                path=str(path),
                subject=built.subject,
                html=built.html,
                attention=bool(loud),
            )
        try:
            send_message(cfg, built.subject, built.html, built.text, secret=secret)
        except Exception as exc:
            from morning_brief.oauth import is_account_error

            text = str(exc)
            if is_account_error(text):
                log_event(log_path, "error", text)
            else:
                log_event(log_path, "error", "send failed; html kept")
            raise
        mark_sent(state, when)
        log_event(
            log_path,
            "info",
            "sent ok "
            f"yesterday={built.counts['yesterday']} today={built.counts['today']} "
            f"unavailable={built.counts['unavailable']}",
        )
        extra = f" {' '.join(loud)}" if loud else ""
        return RunResult(
            "sent",
            f"Sent today's brief. A copy is at {path}.{extra}",
            path=str(path),
            subject=built.subject,
            attention=bool(loud),
        )
    finally:
        if not dry_run:
            release_lock(state)


def load_for_run(config_path: Path | None) -> tuple[dict, Path | None]:
    if config_path and Path(config_path).exists():
        return load_config(config_path), Path(config_path)
    from morning_brief.paths import resolve_config_path

    path = resolve_config_path(str(config_path) if config_path else None)
    if path.exists():
        return load_config(path), path
    from morning_brief.config import default_config, guess_timezone

    cfg = default_config()
    cfg["timezone"] = guess_timezone()
    return cfg, None


def _note_for(name: str, bundle: dict) -> str:
    from morning_brief.oauth import is_account_error

    detail = str((bundle.get("errors") or {}).get(name) or "")
    if is_account_error(detail):
        return detail
    return f"{name.capitalize()} source unavailable today"


def _loud_lines(brief: dict) -> list[str]:
    from morning_brief.oauth import is_account_error

    lines = []
    for note in brief.get("source_notes") or []:
        text = str(note)
        if is_account_error(text) and text not in lines:
            lines.append(text)
    return lines


def data_home_for(cfg: dict) -> Path:
    from morning_brief.paths import app_home

    return app_home()


def _from_model(cfg, bundle, when, recent, secret) -> dict:
    system, user = build_prompts(cfg, bundle, when, recent)
    try:
        raw = complete(cfg, system, user, secret=secret)
        brief = parse_brief(raw)
    except (BriefError, ModelError) as exc:
        if is_known_problem(str(exc)):
            raise
        repair = user + "\n\nYour previous reply was not valid JSON. Reply again with only the JSON object."
        try:
            raw = complete(cfg, system, repair, secret=secret)
            brief = parse_brief(raw)
        except (BriefError, ModelError) as retry_exc:
            if is_known_problem(str(retry_exc)):
                raise
            raise BriefError(
                "The model did not return usable JSON after one retry. "
                "Use Test on the AI screen, lower the temperature, or switch to the sample writer."
            ) from retry_exc
    return brief


def _write_copy(cfg: dict, home: Path, built: BuiltBrief, output: str | None, dry_run: bool) -> Path:
    if output:
        path = Path(output).expanduser()
    else:
        folder = archive_dir(cfg, home)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = built.when.strftime("%Y-%m-%d") if built.when else "preview"
        name = f"brief-{stamp}.html" if not dry_run else f"brief-{stamp}.html"
        path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(built.html, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


def _how(built: BuiltBrief) -> str:
    parts = []
    if built.used_sample_sources:
        parts.append("Sources were sample data.")
    if built.used_composer:
        parts.append("The offline writer produced the text.")
    else:
        parts.append("The configured model produced the text.")
    return " ".join(parts)
