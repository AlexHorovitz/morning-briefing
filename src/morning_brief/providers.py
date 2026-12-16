"""Model provider ids, keychain names, and plain-language credential errors.

No secrets belong in this module. URLs here are public console pages.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

MODEL_PROVIDERS = {
    "sample",
    "openai",
    "openai_compatible",
    "xai",
    "anthropic",
    "google",
    "azure",
    "ollama",
}

KEY_NAME = {
    "openai": "BRIEF_OPENAI_API_KEY",
    "openai_compatible": "BRIEF_LLM_API_KEY",
    "xai": "BRIEF_XAI_API_KEY",
    "anthropic": "BRIEF_ANTHROPIC_API_KEY",
    "google": "BRIEF_GEMINI_API_KEY",
    "azure": "BRIEF_AZURE_OPENAI_API_KEY",
}

CONSOLE_URLS = {
    "xai": "https://console.x.ai/",
    "openai": "https://platform.openai.com/api-keys",
    "anthropic": "https://console.anthropic.com/settings/keys",
    "gemini_key": "https://aistudio.google.com/apikey",
    "azure": "https://ai.azure.com/",
    "copilot": "https://copilot.microsoft.com/",
    "google_cloud": "https://console.cloud.google.com/apis/credentials",
    "entra": "https://entra.microsoft.com/",
}

REJECTED_KEY = {
    "xai": "Your xAI key was rejected. Get a new one at console.x.ai.",
    "openai": "Your OpenAI key was rejected. Get a new one at platform.openai.com/api-keys.",
    "openai_compatible": "The key was rejected. Check the base URL and paste a new key in the wizard.",
    "anthropic": "Your Anthropic key was rejected. Get a new one at console.anthropic.com/settings/keys.",
    "google": "Your Gemini key was rejected. Get a new one at aistudio.google.com/apikey.",
    "azure": "Your Azure OpenAI key was rejected. Get a new one at ai.azure.com.",
}

MISSING_KEY = {
    "xai": "The xAI key is missing. Get one at console.x.ai and paste it in the wizard.",
    "openai": "The OpenAI key is missing. Get one at platform.openai.com/api-keys and paste it in the wizard.",
    "openai_compatible": (
        "The model API key (BRIEF_LLM_API_KEY) is missing. Type it into the wizard. "
        "Do not paste it into chat or into config.yaml."
    ),
    "anthropic": (
        "The Anthropic key is missing. Get one at console.anthropic.com/settings/keys and paste it in the wizard."
    ),
    "google": "The Gemini key is missing. Get one at aistudio.google.com/apikey and paste it in the wizard.",
    "azure": "The Azure OpenAI key is missing. Get one at ai.azure.com and paste it in the wizard.",
}

AZURE_ROLE = (
    "Your Azure OpenAI sign-in cannot use this resource. "
    "Give the account the Cognitive Services OpenAI User role, then reconnect in the wizard."
)
AZURE_ENDPOINT_MISSING = (
    "Set the Azure OpenAI endpoint. It looks like https://your-resource.openai.azure.com."
)
GEMINI_RECONNECT = "Reconnect your Google account for Gemini in the wizard."
AZURE_RECONNECT = "Reconnect your Microsoft account for Azure OpenAI in the wizard."

_AZURE_HOSTS = (".openai.azure.com", ".cognitiveservices.azure.com", ".services.ai.azure.com")
_DEPLOYMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_API_VERSION = re.compile(r"\d{4}-\d{2}-\d{2}(-preview)?|v1|preview|latest")


def console_url(link_id: str) -> str:
    url = CONSOLE_URLS.get((link_id or "").strip())
    if not url:
        from morning_brief.errors import BriefError

        raise BriefError("That page is not in the list of provider sites.")
    return url


def key_names(provider: str, configured: str | None) -> list[str]:
    primary = KEY_NAME.get(provider, "BRIEF_LLM_API_KEY")
    names: list[str] = []
    custom = (configured or "").strip()
    if custom and custom != "BRIEF_LLM_API_KEY":
        names.append(custom)
    if primary not in names:
        names.append(primary)
    if "BRIEF_LLM_API_KEY" not in names:
        names.append("BRIEF_LLM_API_KEY")
    return names


def rejected_message(provider: str, *, signed_in: bool, code: int) -> str:
    if signed_in and provider == "google":
        return GEMINI_RECONNECT
    if signed_in and provider == "azure" and code == 403:
        return AZURE_ROLE
    if signed_in and provider == "azure":
        return AZURE_RECONNECT
    return REJECTED_KEY.get(provider, "The model service rejected the credentials.")


def missing_message(provider: str) -> str:
    return MISSING_KEY.get(provider, MISSING_KEY["openai_compatible"])


def is_known_problem(message: str) -> bool:
    text = message or ""
    markers = (
        "was rejected",
        "key is missing",
        "The model API key",
        "Reconnect your ",
        "Add your ",
        "Save the Google client secret",
        "Set the Azure OpenAI endpoint",
        "The Azure OpenAI endpoint",
        "The Azure deployment",
        "cannot use this resource",
        "The sign-in service could not be reached",
        "Choose a model name",
        "Azure API version",
    )
    return any(marker in text for marker in markers)


def azure_endpoint_problem(value: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host or parsed.username or parsed.password:
        return (
            "The Azure OpenAI endpoint must be an https address, "
            "for example https://your-resource.openai.azure.com."
        )
    if not host.endswith(_AZURE_HOSTS):
        return (
            "The Azure OpenAI endpoint must be on openai.azure.com, "
            "cognitiveservices.azure.com, or services.ai.azure.com."
        )
    return None


def azure_origin(value: str) -> str:
    from morning_brief.errors import BriefError

    text = (value or "").strip()
    if not text:
        raise BriefError(AZURE_ENDPOINT_MISSING)
    problem = azure_endpoint_problem(text)
    if problem:
        raise BriefError(problem)
    return "https://" + (urlparse(text).hostname or "")


def deployment_problem(value: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _DEPLOYMENT.fullmatch(text):
        return "The Azure deployment name can use letters, numbers, dots, underscores, and hyphens."
    return None


def api_version_problem(value: str) -> str | None:
    text = (value or "").strip()
    if not text or _API_VERSION.fullmatch(text):
        return None
    return "Azure API version must look like 2024-10-21."
