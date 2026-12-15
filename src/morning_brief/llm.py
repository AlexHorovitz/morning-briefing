"""One completion function for several model providers."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from urllib.parse import urlparse

from morning_brief.errors import BriefError
from morning_brief.secrets import get_secret
from morning_brief.textutil import redact

_TEST_PROMPT = "Reply with the single word ok."
MODEL_LIST_TIMEOUT = 5

# Short built-in lists used when the provider cannot be asked yet.
CURATED_MODELS = {
    "openai_compatible": ("gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-4o"),
    "anthropic": ("claude-sonnet-4-5", "claude-haiku-4-5", "claude-opus-4-5"),
    "google": ("gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"),
    "ollama": ("llama3.2", "llama3.1", "mistral", "qwen2.5"),
}
DEFAULT_MODEL = {name: models[0] for name, models in CURATED_MODELS.items()}
NOTE_NEEDS_KEY = "Showing default list; enter your key to load all models."
NOTE_UNREACHABLE = "Showing default list. The provider did not answer. Press Refresh to try again."
NOTE_OLLAMA = "Showing default list. Press Refresh to load the models on this computer."
NOTE_EMPTY = "Showing default list. The provider returned no model names."

_OPENAI_SKIP = (
    "embedding",
    "whisper",
    "tts",
    "dall-e",
    "moderation",
    "realtime",
    "transcri",
    "audio",
    "image",
    "davinci",
    "babbage",
    "ada",
    "curie",
)


class ModelError(BriefError):
    def __init__(self, message: str, code: int | None = None, detail: str = ""):
        super().__init__(message)
        self.code = code
        self.detail = detail


def complete(cfg: dict, system: str, user: str, secret=get_secret, timeout: int = 180) -> str:
    llm = cfg.get("llm") or {}
    provider = (llm.get("provider") or "sample").lower()
    if provider == "sample":
        raise ModelError("The model provider is sample, so no API is called.")
    model = (llm.get("model") or "").strip()
    if not model:
        raise ModelError("Choose a model name on the AI screen.")
    temperature = float(llm.get("temperature") if llm.get("temperature") is not None else 0.4)
    max_tokens = int(llm.get("max_output_tokens") or 2000)
    if provider in {"openai_compatible", "ollama"}:
        return _openai_like(llm, provider, model, system, user, temperature, max_tokens, secret, timeout)
    if provider == "anthropic":
        return _anthropic(llm, model, system, user, temperature, max_tokens, secret, timeout)
    if provider == "google":
        return _google(llm, model, system, user, temperature, max_tokens, secret, timeout)
    raise ModelError("Unknown model provider. Use sample, openai_compatible, anthropic, google, or ollama.")


def test_model(cfg: dict, secret=get_secret) -> str:
    llm = cfg.get("llm") or {}
    if (llm.get("provider") or "sample") == "sample":
        return "Sample writer is on. No API key is required."
    text = complete(
        cfg,
        "You reply with exactly the single word ok.",
        _TEST_PROMPT,
        secret=secret,
        timeout=45,
    )
    if "ok" not in text.lower():
        raise ModelError("The model answered, but not with the expected test word.")
    return f"Model {llm.get('model')} answered the test."


def list_models(cfg: dict, secret=get_secret, timeout: int = 20) -> list[str]:
    """Live model ids. Raises ModelError when the provider cannot be asked."""
    return _live_models(_llm_view(cfg), secret, timeout)


def catalog_models(
    cfg: dict,
    secret=get_secret,
    *,
    provider: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout: int = MODEL_LIST_TIMEOUT,
) -> dict:
    """Model ids for the wizard. A failed or unauthenticated fetch returns the curated list."""
    llm = _llm_view(cfg, provider=provider, base_url=base_url)
    name = (llm.get("provider") or "sample").lower()
    if name == "sample":
        return {
            "ok": True,
            "provider": name,
            "models": [],
            "default": "",
            "source": "default",
            "note": "The sample writer does not use a model name.",
        }
    if name not in CURATED_MODELS:
        raise ModelError("Unknown model provider. Use sample, openai_compatible, anthropic, google, or ollama.")

    def lookup(secret_name: str):
        if api_key and secret_name == (llm.get("api_key_env") or "BRIEF_LLM_API_KEY"):
            return api_key
        return secret(secret_name) if secret else None

    needs_key = name != "ollama"
    key_name = llm.get("api_key_env") or "BRIEF_LLM_API_KEY"
    if needs_key and not lookup(key_name):
        return _curated(name, NOTE_NEEDS_KEY)
    try:
        models = _live_models(llm, lookup, timeout)
    except ModelError:
        note = NOTE_OLLAMA if name == "ollama" else NOTE_UNREACHABLE
        return _curated(name, note)
    if not models:
        return _curated(name, NOTE_EMPTY)
    preferred = DEFAULT_MODEL[name]
    return {
        "ok": True,
        "provider": name,
        "models": models,
        "default": preferred if preferred in models else models[0],
        "source": "live",
        "note": "",
    }


def chat_capable(model_id: str) -> bool:
    """True for OpenAI ids that are chat models rather than audio, image, or embedding models."""
    name = model_id.lower()
    if any(part in name for part in _OPENAI_SKIP):
        return False
    if name.startswith(("gpt-", "chatgpt-", "ft:gpt", "o1", "o3", "o4")):
        return True
    return "gpt" in name


def _curated(provider: str, note: str) -> dict:
    models = list(CURATED_MODELS[provider])
    return {
        "ok": True,
        "provider": provider,
        "models": models,
        "default": DEFAULT_MODEL[provider],
        "source": "default",
        "note": note,
    }


def _llm_view(cfg: dict, provider: str | None = None, base_url: str | None = None) -> dict:
    llm = dict(cfg.get("llm") or {})
    if provider:
        llm["provider"] = provider.strip().lower()
    if base_url is not None and base_url.strip():
        llm["base_url"] = base_url.strip()
    return llm


def _live_models(llm: dict, secret, timeout: int) -> list[str]:
    provider = (llm.get("provider") or "sample").lower()
    if provider == "sample":
        return []
    if provider == "ollama":
        base = _http_base(llm.get("base_url") or "http://127.0.0.1:11434")
        payload = _get_json(base + "/api/tags", {}, timeout=timeout)
        return _unique(item.get("name") for item in payload.get("models") or [])
    if provider == "openai_compatible":
        root = _openai_root(llm.get("base_url") or "")
        key = _key(llm, secret, required=True)
        payload = _get_json(root + "/models", {"Authorization": f"Bearer {key}"}, timeout=timeout)
        ids = _unique(item.get("id") for item in payload.get("data") or [])
        if _is_openai_host(root):
            ids = [model_id for model_id in ids if chat_capable(model_id)]
        return ids
    if provider == "anthropic":
        key = _key(llm, secret, required=True)
        payload = _get_json(
            "https://api.anthropic.com/v1/models",
            {"x-api-key": key, "anthropic-version": "2023-06-01"},
            timeout=timeout,
        )
        return _unique(item.get("id") for item in payload.get("data") or [])
    if provider == "google":
        key = _key(llm, secret, required=True)
        payload = _get_json(
            "https://generativelanguage.googleapis.com/v1beta/models",
            {"x-goog-api-key": key},
            timeout=timeout,
        )
        names = []
        for item in payload.get("models") or []:
            methods = [str(method).lower() for method in item.get("supportedGenerationMethods") or []]
            if methods and "generatecontent" not in methods:
                continue
            name = str(item.get("name") or "")
            if name.startswith("models/"):
                name = name.split("/", 1)[1]
            if name:
                names.append(name)
        return _unique(names)
    raise ModelError("This provider does not have a model list.")


def _unique(names) -> list[str]:
    seen = set()
    ordered = []
    for name in names:
        text = str(name or "").strip()
        if text and text not in seen:
            seen.add(text)
            ordered.append(text)
    return ordered


def _is_openai_host(base: str) -> bool:
    return (urlparse(base).hostname or "").lower() == "api.openai.com"


def _http_base(base: str) -> str:
    root = _root(base)
    parsed = urlparse(root)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ModelError("The base URL must start with http:// or https://.")
    return root


def _openai_like(llm, provider, model, system, user, temperature, max_tokens, secret, timeout) -> str:
    if provider == "ollama":
        base = _root(llm.get("base_url") or "http://127.0.0.1:11434")
        if base.endswith("/v1"):
            url = base + "/chat/completions"
            headers = {}
            payload = _chat_payload(model, system, user, temperature, max_tokens, json_mode=True)
            data = _post(url, payload, headers, timeout)
            return _openai_text(data)
        url = base + "/api/chat"
        payload = {
            "model": model,
            "stream": False,
            "format": "json",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": temperature},
        }
        data = _post(url, payload, {}, timeout)
        return str((data.get("message") or {}).get("content") or "")
    url = _openai_root(llm.get("base_url") or "") + "/chat/completions"
    key = _key(llm, secret, required=True)
    headers = {"Authorization": f"Bearer {key}"}
    payload = _chat_payload(model, system, user, temperature, max_tokens, json_mode=True)
    try:
        data = _post(url, payload, headers, timeout)
    except ModelError as exc:
        if exc.code == 400 and "response_format" in (exc.detail or "").lower():
            payload = _chat_payload(model, system, user, temperature, max_tokens, json_mode=False)
            data = _post(url, payload, headers, timeout)
        else:
            raise
    return _openai_text(data)


def _chat_payload(model, system, user, temperature, max_tokens, json_mode: bool) -> dict:
    payload = {
        "model": model,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    return payload


def _openai_text(data: dict) -> str:
    try:
        return str(data["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelError("The model service returned an unexpected reply.") from exc


def _anthropic(llm, model, system, user, temperature, max_tokens, secret, timeout) -> str:
    key = _key(llm, secret, required=True)
    payload = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    data = _post(
        "https://api.anthropic.com/v1/messages",
        payload,
        {"x-api-key": key, "anthropic-version": "2023-06-01"},
        timeout,
    )
    try:
        return str(data["content"][0]["text"])
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelError("The model service returned an unexpected reply.") from exc


def _google(llm, model, system, user, temperature, max_tokens, secret, timeout) -> str:
    key = _key(llm, secret, required=True)
    payload = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
            "responseMimeType": "application/json",
        },
    }
    safe_model = quote_model(model)
    data = _post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{safe_model}:generateContent",
        payload,
        {"x-goog-api-key": key},
        timeout,
    )
    try:
        return str(data["candidates"][0]["content"]["parts"][0]["text"])
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelError("The model service returned an unexpected reply.") from exc


def quote_model(model: str) -> str:
    from urllib.parse import quote

    return quote(model, safe="")


def _key(llm: dict, secret, required: bool) -> str:
    name = llm.get("api_key_env") or "BRIEF_LLM_API_KEY"
    value = secret(name) if secret else None
    if required and not value:
        raise ModelError(
            f"The model API key ({name}) is missing. Type it into the wizard. "
            "Do not paste it into chat or into config.yaml."
        )
    return value or ""


def _root(base: str) -> str:
    return (base or "").strip().rstrip("/")


def _openai_root(base: str) -> str:
    root = _http_base(base) if base else ""
    if not root:
        raise ModelError("Set the base URL for the OpenAI-compatible provider.")
    if root.endswith("/v1"):
        return root
    return root + "/v1"


def _post(url: str, payload: dict, headers: dict, timeout: int) -> dict:
    body = json.dumps(payload).encode()
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json", **headers},
        method="POST",
    )
    return _read(request, timeout)


def _get_json(url: str, headers: dict, timeout: int) -> dict:
    request = urllib.request.Request(url, headers={"Accept": "application/json", **headers})
    return _read(request, timeout)


def _read(request, timeout: int) -> dict:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = redact(exc.read().decode("utf-8", errors="replace")[:400])
        raise ModelError(f"The model service returned HTTP {exc.code}.", code=exc.code, detail=detail) from exc
    except urllib.error.URLError as exc:
        raise ModelError("The model service could not be reached.") from exc
    except TimeoutError as exc:
        raise ModelError("The model service did not answer in time.") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ModelError("The model service did not return JSON.") from exc
    if not isinstance(data, dict):
        raise ModelError("The model service returned an unexpected payload.")
    return data
