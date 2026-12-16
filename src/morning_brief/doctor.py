"""Check settings and connections, and explain each fix in plain language."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from morning_brief.config import placeholder_address, placeholder_host
from morning_brief.delivery import assert_self_only, sending_identity, test_smtp
from morning_brief.errors import BriefError
from morning_brief.llm import credential_problems, selected_model, test_model
from morning_brief.paths import archive_dir, display_path, log_file, state_dir
from morning_brief.quotes import quotes_for
from morning_brief.sample_data import sources_are_sample
from morning_brief.schedule import detect_platform, schedule_installed
from morning_brief.secrets import get_secret
from morning_brief.sources.gather import test_source


@dataclass
class Check:
    id: str
    severity: str
    summary: str
    fix: str | None = None

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "ok": self.severity != "error",
            "severity": self.severity,
            "summary": self.summary,
            "fix": self.fix,
        }


def run_doctor(
    cfg: dict,
    *,
    home: Path,
    config_path: Path | None = None,
    offline: bool = False,
    secret=get_secret,
    now=None,
) -> dict:
    checks: list[Check] = []
    checks.append(_python())
    checks.append(_config_file(config_path))
    checks.extend(_static(cfg))
    checks.append(_quotes(cfg))
    checks.append(_writable("archive", archive_dir(cfg, home)))
    checks.append(_writable("log", log_file(cfg, home).parent, file_path=log_file(cfg, home)))
    checks.append(_schedule(home))
    if offline:
        checks.append(
            Check(
                "connections",
                "warning",
                "Connection tests were skipped.",
                "Run brief doctor without --offline to test the model, sources, and mail.",
            )
        )
        checks.extend(_oauth_problem_checks(cfg, secret))
        checks.extend(_llm_checks(cfg, secret, live=False))
    else:
        checks.extend(_connections(cfg, secret, now))
    errors = sum(1 for check in checks if check.severity == "error")
    warnings = sum(1 for check in checks if check.severity == "warning")
    return {
        "ok": errors == 0,
        "ready_to_send": _ready(cfg, checks),
        "errors": errors,
        "warnings": warnings,
        "checks": [check.as_dict() for check in checks],
    }


def format_report(report: dict) -> str:
    lines = ["Morning Brief doctor", ""]
    for check in report["checks"]:
        label = {"ok": "OK", "warning": "Warning", "error": "Fix"}[check["severity"]]
        lines.append(f"{label:7} {check['summary']}")
        if check.get("fix"):
            lines.append(f"        {check['fix']}")
    lines.append("")
    ready = "yes" if report["ready_to_send"] else "no"
    lines.append(f"Ready to send a real daily brief: {ready}")
    lines.append(f"Errors: {report['errors']}. Warnings: {report['warnings']}.")
    return "\n".join(lines)


def _python() -> Check:
    if sys.version_info >= (3, 11):
        return Check("python", "ok", f"Python {sys.version_info.major}.{sys.version_info.minor} is new enough.")
    return Check(
        "python",
        "error",
        f"Python {sys.version_info.major}.{sys.version_info.minor} is too old.",
        "Install Python 3.11 or newer and run the command with that interpreter.",
    )


def _config_file(path: Path | None) -> Check:
    if path and path.exists():
        return Check("config", "ok", f"Config file is readable at {display_path(path)}.")
    return Check(
        "config",
        "warning",
        "No config file yet. Defaults and sample data are in use.",
        "Run brief setup and save the wizard. That writes config.yaml.",
    )


def _static(cfg: dict) -> list[Check]:
    checks = [
        Check("timezone", "ok", f"Timezone is {cfg.get('timezone')}."),
        Check("send_time", "ok", f"Send time is {cfg.get('send_time')} local."),
        Check("days", "ok", "Send days: " + ", ".join(cfg.get("days") or []) + "."),
    ]
    try:
        assert_self_only(cfg)
        checks.append(Check("recipient", "ok", "Recipient matches your from address, so mail can only go to you."))
    except BriefError as exc:
        checks.append(Check("recipient", "error", str(exc), "Put the same address in recipient and smtp.from_address."))
    recipient = str(cfg.get("recipient") or "")
    sender = str((cfg.get("smtp") or {}).get("from_address") or "")
    if placeholder_address(recipient) or placeholder_address(sender):
        checks.append(
            Check(
                "address_placeholder",
                "warning",
                "The email address is still the example placeholder.",
                "Type your own address in the wizard. The brief is only sent to you.",
            )
        )
    return checks


def _quotes(cfg: dict) -> Check:
    try:
        quotes = quotes_for(cfg)
    except BriefError as exc:
        return Check("quotes", "error", str(exc), "Fix the quotes file path, or clear quotes.file to use the built-in list.")
    mode = ((cfg.get("quotes") or {}).get("mode") or "curated")
    return Check("quotes", "ok", f"Quote list has {len(quotes)} lines for this lens ({mode} mode).")


def _writable(name: str, folder: Path, file_path: Path | None = None) -> Check:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = file_path or (folder / ".write-probe")
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text(probe.read_text(encoding="utf-8") if probe.exists() and file_path else "", encoding="utf-8")
        if file_path is None and probe.name == ".write-probe":
            probe.unlink(missing_ok=True)
    except OSError:
        return Check(
            name,
            "error",
            f"Cannot write the {name} location at {display_path(folder)}.",
            "Choose a folder you can write to, or fix the permissions.",
        )
    shown = display_path(file_path or folder)
    return Check(name, "ok", f"{name.capitalize()} location is writable ({shown}).")


def _schedule(home: Path) -> Check:
    try:
        installed = schedule_installed(platform_name=detect_platform(), home=home)
    except Exception:
        installed = False
    if installed:
        return Check("schedule", "ok", "A daily schedule is installed.")
    return Check(
        "schedule",
        "warning",
        "Daily sending is off.",
        "When the preview looks right, use Turn on daily in the wizard, or run brief schedule on.",
    )


def _connections(cfg: dict, secret, now) -> list[Check]:
    checks = _llm_checks(cfg, secret, live=True)
    for name in ("calendar", "email", "tasks", "chat"):
        settings = (cfg.get("sources") or {}).get(name) or {}
        if not settings.get("enabled"):
            checks.append(Check(f"source_{name}", "ok", f"{name.capitalize()} is off."))
            continue
        if (settings.get("type") or "sample") == "sample":
            checks.append(
                Check(
                    f"source_{name}",
                    "warning",
                    f"{name.capitalize()} is using sample data.",
                    f"Connect a real {name} source in the wizard when you want your own day in the brief.",
                )
            )
            continue
        blocked = _oauth_problem_checks(cfg, secret)
        blocked_ids = {item.id: item for item in blocked}
        source_id = f"source_{name}"
        if source_id in blocked_ids:
            checks.append(blocked_ids[source_id])
            continue
        try:
            summary = test_source(name, cfg, now or _now(cfg), secret)
            checks.append(Check(f"source_{name}", "ok", summary))
        except BriefError as exc:
            checks.append(
                Check(
                    f"source_{name}",
                    "error",
                    str(exc),
                    _oauth_fix(str(exc), name),
                )
            )
    method = ((cfg.get("delivery") or {}).get("method") or "smtp").lower()
    if method in {"google", "microsoft"}:
        delivery_block = next((item for item in _oauth_problem_checks(cfg, secret) if item.id == "delivery"), None)
        if delivery_block is not None:
            checks.append(delivery_block)
        else:
            try:
                from morning_brief.oauth import access_token

                access_token(method, cfg, secret)
                email = sending_identity(cfg)
                checks.append(Check("delivery", "ok", f"Ready to send from {email}."))
            except BriefError as exc:
                checks.append(Check("delivery", "error", str(exc), _oauth_fix(str(exc), "delivery")))
    elif method == "http":
        url = (((cfg.get("delivery") or {}).get("http") or {}).get("url") or "").strip()
        if not url:
            checks.append(
                Check(
                    "delivery",
                    "error",
                    "Mail API URL is empty.",
                    "Paste the URL on the delivery screen, or switch to SMTP.",
                )
            )
        else:
            checks.append(Check("delivery", "ok", "A mail API URL is set. Use Send test to confirm it."))
    else:
        host = ((cfg.get("smtp") or {}).get("host") or "")
        if placeholder_host(host):
            checks.append(
                Check(
                    "delivery",
                    "warning",
                    "SMTP is still the example host, so a real message cannot be sent yet.",
                    "Enter your SMTP host, port, and app password on the delivery screen.",
                )
            )
        else:
            try:
                summary = test_smtp(cfg, secret=secret)
                checks.append(Check("delivery", "ok", summary))
            except BriefError as exc:
                checks.append(
                    Check(
                        "delivery",
                        "error",
                        str(exc),
                        "Check the host, port, and app password. Port 587 with STARTTLS is the usual choice.",
                    )
                )
    provider = ((cfg.get("llm") or {}).get("provider") or "sample").lower()
    if sources_are_sample(cfg) and provider == "sample":
        checks.append(
            Check(
                "sample_mode",
                "warning",
                "Nothing personal is connected. Dry runs use the built-in sample day.",
                "That is enough to preview the layout. Connect sources and a model when you want your own day.",
            )
        )
    return checks


def _llm_checks(cfg: dict, secret, *, live: bool) -> list[Check]:
    provider = ((cfg.get("llm") or {}).get("provider") or "sample").lower()
    if provider == "sample":
        return [
            Check(
                "llm",
                "warning",
                "The model provider is sample, so the brief is written on this machine.",
                "Choose a provider in the wizard when you want a hosted or local model to write it.",
            )
        ]
    checks: list[Check] = []
    llm = cfg.get("llm") or {}
    if not selected_model(llm):
        if provider == "azure":
            checks.append(
                Check(
                    "llm_model",
                    "error",
                    "No Azure deployment is selected.",
                    "Type the deployment name from your Foundry resource, or press Refresh after you sign in.",
                )
            )
        else:
            checks.append(
                Check(
                    "llm_model",
                    "error",
                    "No model is selected.",
                    "On the AI screen, pick a model from the list, or choose Custom and type the model id.",
                )
            )
    for problem in credential_problems(cfg, secret):
        checks.append(Check("llm", "error", problem, _llm_fix(problem)))
    if checks or not live:
        return checks
    try:
        summary = test_model(cfg, secret=secret)
        checks.append(Check("llm", "ok", summary))
    except BriefError as exc:
        checks.append(Check("llm", "error", str(exc), _llm_fix(str(exc))))
    return checks


def _llm_fix(message: str) -> str:
    if message.startswith("Reconnect"):
        return "Open the wizard, go to AI model, and press Reconnect."
    if message.startswith("Add your") or message.startswith("Save the Google"):
        return "On the AI screen, add the OAuth client from the provider console, then press Sign in."
    if "console.x.ai" in message:
        return "Open console.x.ai, create a key, and paste it on the AI screen. Do not paste it into chat."
    if "platform.openai.com" in message:
        return "Open platform.openai.com/api-keys, create a key, and paste it on the AI screen. Do not paste it into chat."
    if "console.anthropic.com" in message:
        return "Open console.anthropic.com/settings/keys, create a key, and paste it on the AI screen. Do not paste it into chat."
    if "aistudio.google.com" in message:
        return "Open aistudio.google.com/apikey, create a key, and paste it on the AI screen. Do not paste it into chat."
    if "cannot use this resource" in message:
        return "In the Azure portal, assign Cognitive Services OpenAI User on the Foundry resource, then press Reconnect."
    if "ai.azure.com" in message or "Azure OpenAI endpoint" in message or message.startswith("No Azure"):
        return "On the AI screen, set the Azure OpenAI endpoint and deployment, then sign in or paste a key."
    return "Check the provider, model, and key on the AI screen, then press Test."


def _oauth_problem_checks(cfg: dict, secret) -> list[Check]:
    from morning_brief.oauth import account_problem, delivery_problem, provider_for_source

    checks = []
    for name in ("calendar", "email"):
        settings = (cfg.get("sources") or {}).get(name) or {}
        if not settings.get("enabled"):
            continue
        if (settings.get("type") or "sample") == "sample":
            continue
        provider = provider_for_source(name, settings)
        if not provider:
            continue
        problem = account_problem(cfg, provider, secret)
        if problem:
            checks.append(Check(f"source_{name}", "error", problem, _oauth_fix(problem, name)))
    problem = delivery_problem(cfg, secret)
    if problem:
        checks.append(Check("delivery", "error", problem, _oauth_fix(problem, "delivery")))
    return checks


def _oauth_fix(message: str, name: str) -> str:
    if message.startswith("Reconnect your"):
        return "Open the wizard, go to Sources, and press Reconnect."
    if message.startswith("Save the Google client secret"):
        return "On Sources, paste the Google client secret and press Save secret. Do not paste it into chat."
    if message.startswith("Add your"):
        return "On Sources, paste the OAuth client ID from the provider console, then press Sign in."
    if name == "delivery":
        return "On Sources, sign in again and allow sending, or switch delivery back to SMTP."
    return f"Use Connect and Test on the {name} card. You can also turn that source off and still get a brief."


def _ready(cfg: dict, checks: list[Check]) -> bool:
    if any(check.severity == "error" for check in checks):
        return False
    provider = ((cfg.get("llm") or {}).get("provider") or "sample").lower()
    if provider == "sample" or sources_are_sample(cfg):
        return False
    if placeholder_address(str(cfg.get("recipient") or "")):
        return False
    host = ((cfg.get("smtp") or {}).get("host") or "")
    method = ((cfg.get("delivery") or {}).get("method") or "smtp").lower()
    if method == "smtp" and placeholder_host(host):
        return False
    return True


def _now(cfg: dict):
    from morning_brief.pipeline import local_now

    return local_now(cfg)


def env_has(name: str) -> bool:
    return bool(os.environ.get(name))
