"""Secrets live in the OS keychain, with an environment variable fallback.

Nothing in this module writes secrets to config, logs, or the repository.
"""

from __future__ import annotations

import os

from morning_brief.config import SECRET_NAMES
from morning_brief.errors import BriefError

SERVICE = "morning-brief"


def get_secret(name: str | None) -> str | None:
    if not name:
        return None
    value = os.environ.get(name)
    if value:
        return value
    try:
        import keyring

        stored = keyring.get_password(SERVICE, name)
    except Exception:
        return None
    return stored or None


def secret_source(name: str | None) -> str:
    """Return env, keyring, missing, or unavailable. Never return the value."""
    if not name:
        return "missing"
    if os.environ.get(name):
        return "env"
    try:
        import keyring

        stored = keyring.get_password(SERVICE, name)
    except Exception:
        return "unavailable"
    return "keyring" if stored else "missing"


def set_secret(name: str, value: str) -> str:
    if name not in SECRET_NAMES:
        raise BriefError("That secret name is not used by Morning Brief.")
    try:
        import keyring
    except ImportError as exc:
        raise BriefError(
            "The keyring package is not installed, so the OS keychain is unavailable. "
            f"Export {name} in the environment instead. Do not put it in config.yaml."
        ) from exc
    try:
        if value:
            keyring.set_password(SERVICE, name, value)
            return "keyring"
        try:
            keyring.delete_password(SERVICE, name)
        except Exception:
            pass
        return "missing"
    except Exception as exc:
        raise BriefError(
            "Could not reach the OS keychain. "
            f"Export {name} in the environment and start the command again. "
            "Do not paste the secret into chat."
        ) from exc


def status_map() -> dict[str, str]:
    return {name: secret_source(name) for name in SECRET_NAMES}


def require_secret(name: str, purpose: str) -> str:
    value = get_secret(name)
    if not value:
        raise BriefError(
            f"{purpose} needs {name}. Type it into the wizard, or export it in the environment. "
            "Do not paste it into chat or into config.yaml."
        )
    return value
