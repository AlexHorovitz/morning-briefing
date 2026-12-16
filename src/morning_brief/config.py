"""Load, check, and write config.yaml. This file never stores secrets."""

from __future__ import annotations

import copy
from pathlib import Path

import yaml

from morning_brief.errors import BriefError
from morning_brief.providers import (
    MODEL_PROVIDERS,
    api_version_problem,
    azure_endpoint_problem,
    deployment_problem,
)
from morning_brief.textutil import looks_like_secret

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKEND_MODES = {"light", "normal", "off"}
LENGTHS = {"short", "medium", "long"}
TRADITIONS = {"stoic", "buddhist", "taoist", "mindfulness", "custom"}
PROVIDERS = MODEL_PROVIDERS
QUOTE_MODES = {"curated", "model"}
DELIVERY_METHODS = {"smtp", "http", "google", "microsoft"}

SECRET_NAMES = (
    "BRIEF_LLM_API_KEY",
    "BRIEF_CAL_ICS_URL",
    "BRIEF_IMAP_USER",
    "BRIEF_IMAP_PASSWORD",
    "BRIEF_SMTP_USER",
    "BRIEF_SMTP_PASSWORD",
    "BRIEF_CHAT_TOKEN",
    "BRIEF_MAIL_API_TOKEN",
    "BRIEF_GOOGLE_TOKEN",
    "BRIEF_MICROSOFT_TOKEN",
    "BRIEF_GOOGLE_REFRESH_TOKEN",
    "BRIEF_MICROSOFT_REFRESH_TOKEN",
    "BRIEF_GEMINI_REFRESH_TOKEN",
    "BRIEF_AZURE_OPENAI_REFRESH_TOKEN",
    "BRIEF_GOOGLE_CLIENT_SECRET",
    "BRIEF_OPENAI_API_KEY",
    "BRIEF_ANTHROPIC_API_KEY",
    "BRIEF_GEMINI_API_KEY",
    "BRIEF_XAI_API_KEY",
    "BRIEF_AZURE_OPENAI_API_KEY",
    "BRIEF_CALDAV_USER",
    "BRIEF_CALDAV_PASSWORD",
)

_FORBIDDEN_KEYS = {
    "api_key",
    "password",
    "token",
    "secret",
    "imap_password",
    "smtp_password",
    "access_token",
    "refresh_token",
}

HEADER = """# Morning Brief settings.
# Secrets do not belong in this file.
# Store them in the OS keychain from the wizard, or export the named environment variables.
# Edit this file by hand if you prefer, then run: brief doctor
"""

DEFAULTS: dict = {
    "name": "",
    "timezone": "UTC",
    "send_time": "07:45",
    "schedule_lead_minutes": 8,
    "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
    "weekend_mode": "light",
    "recipient": "you@example.com",
    "own_addresses": [],
    "footer": "Your morning brief · one thing at a time.",
    "lookback_hours": 24,
    "sources": {
        "calendar": {
            "enabled": True,
            "type": "sample",
            "url_env": "BRIEF_CAL_ICS_URL",
            "file": "",
            "token_env": "BRIEF_GOOGLE_TOKEN",
            "user_env": "BRIEF_CALDAV_USER",
            "password_env": "BRIEF_CALDAV_PASSWORD",
            "caldav_url": "",
        },
        "email": {
            "enabled": True,
            "type": "sample",
            "host": "imap.example.com",
            "port": 993,
            "ssl": True,
            "starttls": False,
            "user_env": "BRIEF_IMAP_USER",
            "password_env": "BRIEF_IMAP_PASSWORD",
            "token_env": "BRIEF_GOOGLE_TOKEN",
            "folders": ["INBOX", "Sent"],
            "max_messages": 60,
            "fields": ["from", "to", "subject", "snippet"],
        },
        "chat": {
            "enabled": False,
            "type": "export_file",
            "path": "",
            "adapter": "",
            "token_env": "BRIEF_CHAT_TOKEN",
            "channels": [],
        },
        "tasks": {
            "enabled": True,
            "type": "sample",
            "path": "",
            "due_window_days": 2,
        },
    },
    "lens": {
        "tradition": "stoic",
        "custom_description": "",
        "preferred_sources": [
            "Epictetus, Enchiridion",
            "Marcus Aurelius, Meditations",
            "Seneca, Letters",
        ],
    },
    "tone": "calm, warm, specific, plain words, no hype",
    "length": "medium",
    "practices_count": 5,
    "growth_areas": ["single-tasking", "delegating clearly"],
    "exclude_topics": ["health appointments", "family finances"],
    "exclude_senders": [],
    "minimal_data": False,
    "quotes": {"mode": "curated", "file": ""},
    "llm": {
        "provider": "sample",
        "base_url": "https://api.openai.com/v1",
        "model": "",
        "api_key_env": "BRIEF_LLM_API_KEY",
        "auth": "key",
        "azure_endpoint": "",
        "azure_deployment": "",
        "azure_api_version": "2024-10-21",
        "temperature": 0.4,
        "max_output_tokens": 2000,
    },
    "accounts": {
        "google": {
            "client_id": "",
            "email": "",
            "send": False,
            "scopes": [],
        },
        "microsoft": {
            "client_id": "",
            "tenant": "common",
            "email": "",
            "send": False,
            "scopes": [],
        },
        "gemini": {
            "email": "",
            "scopes": [],
        },
        "azure": {
            "email": "",
            "scopes": [],
        },
    },
    "delivery": {
        "method": "smtp",
        "http": {"url": "", "token_env": "BRIEF_MAIL_API_TOKEN"},
    },
    "smtp": {
        "host": "smtp.example.com",
        "port": 587,
        "starttls": True,
        "ssl": False,
        "user_env": "BRIEF_SMTP_USER",
        "password_env": "BRIEF_SMTP_PASSWORD",
        "from_address": "you@example.com",
    },
    "subject_format": "Morning brief: {weekday}, {month} {day}: {theme}",
    "save_copy_dir": "",
    "log_file": "",
}


def default_config() -> dict:
    return copy.deepcopy(DEFAULTS)


def deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(path: Path) -> dict:
    path = Path(path)
    if not path.exists():
        raise BriefError(f"No config file at {path}. Run brief setup to create one.")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise BriefError(f"Could not read {path.name}. Check the YAML and try again.") from exc
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise BriefError("config.yaml must be a mapping of settings.")
    merged = deep_merge(default_config(), raw)
    problems = validate_config(merged)
    if problems:
        raise BriefError(problems[0])
    return merged


def save_config(path: Path, cfg: dict) -> dict:
    path = Path(path)
    current = default_config()
    if path.exists():
        try:
            existing = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            existing = {}
        if isinstance(existing, dict):
            current = deep_merge(default_config(), existing)
    merged = deep_merge(current, cfg)
    problems = validate_config(merged)
    if problems:
        raise BriefError(problems[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    body = yaml.safe_dump(merged, sort_keys=False, allow_unicode=True)
    path.write_text(HEADER + body, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return merged


def validate_config(cfg: dict) -> list[str]:
    problems: list[str] = []
    _reject_secrets(cfg, "", problems)
    tz = str(cfg.get("timezone") or "")
    if not _valid_timezone(tz):
        problems.append(f"Timezone {tz!r} is not a known IANA name, for example America/Chicago.")
    if not _valid_clock(str(cfg.get("send_time") or "")):
        problems.append("Send time must look like 07:45, using 24 hour time.")
    days = cfg.get("days") or []
    if not isinstance(days, list) or not days or any(d not in DAYS for d in days):
        problems.append("Days must be a list drawn from mon, tue, wed, thu, fri, sat, sun.")
    if cfg.get("weekend_mode") not in WEEKEND_MODES:
        problems.append("Weekend mode must be light, normal, or off.")
    if cfg.get("length") not in LENGTHS:
        problems.append("Length must be short, medium, or long.")
    tradition = (cfg.get("lens") or {}).get("tradition")
    if tradition not in TRADITIONS:
        problems.append("Lens tradition must be stoic, buddhist, taoist, mindfulness, or custom.")
    try:
        count = int(cfg.get("practices_count"))
    except (TypeError, ValueError):
        count = 0
    if count < 1 or count > 8:
        problems.append("Practices count must be a number from 1 to 8.")
    llm = cfg.get("llm") or {}
    provider = llm.get("provider")
    if provider not in PROVIDERS:
        problems.append(
            "Model provider must be sample, openai, openai_compatible, xai, anthropic, google, azure, or ollama."
        )
    auth = str(llm.get("auth") or "key")
    if auth not in {"key", "signin"}:
        problems.append("Model access must be key or signin.")
    endpoint_problem = azure_endpoint_problem(str(llm.get("azure_endpoint") or ""))
    if endpoint_problem:
        problems.append(endpoint_problem)
    deploy_problem = deployment_problem(str(llm.get("azure_deployment") or ""))
    if deploy_problem:
        problems.append(deploy_problem)
    version_problem = api_version_problem(str(llm.get("azure_api_version") or ""))
    if version_problem:
        problems.append(version_problem)
    if (cfg.get("quotes") or {}).get("mode") not in QUOTE_MODES:
        problems.append("Quotes mode must be curated or model.")
    method = (cfg.get("delivery") or {}).get("method")
    if method not in DELIVERY_METHODS:
        problems.append("Delivery method must be smtp, http, google, or microsoft.")
    _validate_accounts(cfg, problems)
    try:
        hours = int(cfg.get("lookback_hours"))
    except (TypeError, ValueError):
        hours = 0
    if hours < 1 or hours > 168:
        problems.append("Lookback hours must be between 1 and 168.")
    recipient = str(cfg.get("recipient") or "")
    if recipient and "@" not in recipient:
        problems.append("Recipient must be an email address, and it must be your own.")
    if "," in recipient or ";" in recipient:
        problems.append("Recipient must be a single address. The brief is only sent to you.")
    return problems


def _validate_accounts(cfg: dict, problems: list[str]) -> None:
    import re

    accounts = cfg.get("accounts")
    if accounts is None:
        return
    if not isinstance(accounts, dict):
        problems.append("Accounts must be a mapping.")
        return
    tenant_ok = re.compile(
        r"^(common|organizations|consumers|"
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$"
    )
    for provider, label in (
        ("google", "Google"),
        ("microsoft", "Microsoft"),
        ("gemini", "Gemini"),
        ("azure", "Azure OpenAI"),
    ):
        account = accounts.get(provider)
        if account is None:
            continue
        if not isinstance(account, dict):
            problems.append(f"The {label} account settings must be a mapping.")
            continue
        client_id = account.get("client_id") or ""
        if not isinstance(client_id, str) or len(client_id) > 200 or any(ch.isspace() for ch in client_id):
            problems.append(f"The {label} client ID looks wrong. Paste the ID from the provider console.")
        if provider == "microsoft":
            tenant = str(account.get("tenant") or "common")
            if not tenant_ok.fullmatch(tenant):
                problems.append(
                    "Microsoft tenant must be common, organizations, consumers, or a directory id."
                )
        email = account.get("email") or ""
        if email and (not isinstance(email, str) or "@" not in email or "," in email or ";" in email):
            problems.append(f"The {label} account email must be a single email address.")
        if "send" in account and not isinstance(account.get("send"), bool):
            problems.append(f"Send from the {label} account must be true or false.")
        scopes = account.get("scopes")
        if scopes is None:
            continue
        if not isinstance(scopes, list) or any(
            not isinstance(item, str) or not item or len(item) > 200 or any(ch.isspace() for ch in item)
            for item in scopes
        ):
            problems.append(f"The {label} scopes list looks wrong.")


def _reject_secrets(node, path: str, problems: list[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            lowered = str(key).lower()
            here = f"{path}{key}"
            if lowered in _FORBIDDEN_KEYS or (
                (lowered.endswith("_password") or lowered.endswith("_token") or lowered.endswith("_secret"))
                and not lowered.endswith("_env")
            ):
                problems.append(
                    f"{here} looks like a secret field. Remove it. "
                    "Put the value in the keychain and keep only the environment variable name."
                )
                continue
            if lowered == "url" and isinstance(value, str) and value.startswith("http") and "calendar" in path:
                problems.append(
                    "A calendar link was written into config. Remove it. "
                    "Paste the link in the wizard so it stays in the keychain."
                )
                continue
            _reject_secrets(value, here + ".", problems)
    elif isinstance(node, list):
        for item in node:
            _reject_secrets(item, path, problems)
    elif isinstance(node, str) and looks_like_secret(node):
        problems.append(
            f"A value under {path or 'config'} looks like a secret. Remove it from config.yaml."
        )


def _valid_timezone(name: str) -> bool:
    if not name:
        return False
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo(name)
        return True
    except Exception:
        return False


def _valid_clock(value: str) -> bool:
    parts = value.split(":")
    if len(parts) != 2:
        return False
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return False
    return 0 <= hour <= 23 and 0 <= minute <= 59


def guess_timezone() -> str:
    import os

    from zoneinfo import ZoneInfo

    env = os.environ.get("TZ")
    if env:
        try:
            ZoneInfo(env)
            return env
        except Exception:
            pass
    link = Path("/etc/localtime")
    try:
        resolved = link.resolve()
        parts = resolved.parts
        if "zoneinfo" in parts:
            name = "/".join(parts[parts.index("zoneinfo") + 1 :])
            ZoneInfo(name)
            return name
    except Exception:
        pass
    return "UTC"


def placeholder_address(value: str) -> bool:
    text = (value or "").strip().lower()
    return text in {"", "you@example.com", "you@example.org"} or text.endswith("@example.com")


def placeholder_host(value: str) -> bool:
    text = (value or "").strip().lower()
    return text in {"", "smtp.example.com", "imap.example.com", "example.com"} or text.endswith(".example.com")
