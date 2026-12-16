"""One completion function for several model providers."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from urllib.parse import quote, urlparse

from morning_brief.errors import BriefError
from morning_brief.providers import (
    AZURE_ENDPOINT_MISSING,
    MODEL_PROVIDERS,
    azure_origin,
    is_known_problem,
    key_names,
    missing_message,
    rejected_message,
)
from morning_brief.secrets import get_secret
from morning_brief.textutil import redact

_TEST_PROMPT = "Reply with the single word ok."
MODEL_LIST_TIMEOUT = 5
# Newer Azure api-versions 404 this data-plane list. The management API needs a
# different token and a subscription id, so this older route is best-effort.
_AZURE_LIST_VERSION = "2023-03-15-preview"

# Short built-in lists used when the provider cannot be asked yet.
# grok-4 and grok-3-mini are retired. grok-4.7 is the current frontier model.
_OPENAI_MODELS = ("gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-4o")
CURATED_MODELS = {
    "openai": _OPENAI_MODELS,
    "openai_compatible": _OPENAI_MODELS,
    "xai": ("grok-4.7", "grok-4.6", "grok-4.5"),
    "anthropic": ("claude-sonnet-4-5", "claude-haiku-4-5", "claude-opus-4-5"),
    "google": ("gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"),
    "azure": (),
    "ollama": ("llama3.2", "llama3.1", "mistral", "qwen2.5"),
}
DEFAULT_MODEL = {name: models[0] for name, models in CURATED_MODELS.items() if models}
NOTE_NEEDS_KEY = "Showing default list; enter your key to load all models."
NOTE_UNREACHABLE = "Showing default list. The provider did not answer. Press Refresh to try again."
NOTE_OLLAMA = "Showing default list. Press Refresh to load the models on this computer."
NOTE_EMPTY = "Showing default list. The provider returned no model names."
NOTE_AZURE_LIST = (
    "Showing the deployment you typed. The resource did not return a deployment list. "
    "Press Refresh to try again, or copy the name from the Foundry page."
)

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
_XAI_SKIP = ("image", "video", "imagine", "tts", "embedding")


class ModelError(BriefError):
    def __init__(self, message: str, code: int | None = None, detail: str = ""):
        super().__init__(message)
        self.code = code
        self.detail = detail


def uses_signin(llm: dict) -> bool:
    provider = (llm.get("provider") or "").lower()
    return provider in {"google", "azure"} and str(llm.get("auth") or "key").lower() == "signin"


def selected_model(llm: dict) -> str:
    provider = (llm.get("provider") or "").lower()
    if provider == "azure":
        return str(llm.get("azure_deployment") or llm.get("model") or "").strip()
    return str(llm.get("model") or "").strip()


def complete(cfg: dict, system: str, user: str, secret=get_secret, timeout: int = 180) -> str:
    llm = cfg.get("llm") or {}
    provider = (llm.get("provider") or "sample").lower()
    if provider == "sample":
        raise ModelError("The model provider is sample, so no API is called.")
    if provider not in MODEL_PROVIDERS:
        raise ModelError("Unknown model provider.")
    model = selected_model(llm)
    if not model:
        raise ModelError("Choose a model name on the AI screen.")
    temperature = float(llm.get("temperature") if llm.get("temperature") is not None else 0.4)
    max_tokens = int(llm.get("max_output_tokens") or 2000)
    if provider in {"openai", "openai_compatible", "xai", "ollama"}:
        return _openai_like(llm, provider, model, system, user, temperature, max_tokens, secret, timeout)
    if provider == "azure":
        return _azure(cfg, llm, model, system, user, temperature, max_tokens, secret, timeout)
    if provider == "anthropic":
        return _anthropic(llm, model, system, user, temperature, max_tokens, secret, timeout)
    if provider == "google":
        return _google(cfg, llm, model, system, user, temperature, max_tokens, secret, timeout)
    raise ModelError("Unknown model provider.")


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
    shown = selected_model(llm)
    return f"Model {shown} answered the test."


def list_models(cfg: dict, secret=get_secret, timeout: int = 20) -> list[str]:
    """Live model ids. Raises ModelError when the provider cannot be asked."""
    return _live_models(cfg, _llm_view(cfg), secret, timeout)


def credential_problems(cfg: dict, secret) -> list[str]:
    """Setup sentences that do not call the network."""
    llm = cfg.get("llm") or {}
    provider = (llm.get("provider") or "sample").lower()
    if provider in {"sample", "ollama"}:
        return []
    if provider not in MODEL_PROVIDERS:
        return ["Unknown model provider."]
    problems: list[str] = []
    if provider == "azure":
        endpoint = str(llm.get("azure_endpoint") or "").strip()
        if not endpoint:
            problems.append(AZURE_ENDPOINT_MISSING)
        else:
            try:
                azure_origin(endpoint)
            except BriefError as exc:
                problems.append(str(exc))
    if provider == "openai_compatible" and not str(llm.get("base_url") or "").strip():
        problems.append("Set the base URL for the OpenAI-compatible provider.")
    if uses_signin(llm):
        from morning_brief.oauth import account_problem

        oauth_name = "gemini" if provider == "google" else "azure"
        problem = account_problem(cfg, oauth_name, secret)
        if problem:
            problems.append(problem)
        return problems
    if not resolve_key(llm, secret, required=False):
        problems.append(missing_message(provider))
    return problems


def catalog_models(
    cfg: dict,
    secret=get_secret,
    *,
    provider: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    auth: str | None = None,
    azure_endpoint: str | None = None,
    azure_deployment: str | None = None,
    timeout: int = MODEL_LIST_TIMEOUT,
) -> dict:
    """Model ids for the wizard. A failed or unauthenticated fetch returns the curated list."""
    llm = _llm_view(
        cfg,
        provider=provider,
        base_url=base_url,
        auth=auth,
        azure_endpoint=azure_endpoint,
        azure_deployment=azure_deployment,
    )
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
        raise ModelError("Unknown model provider.")
    extra = [selected_model(llm)] if name == "azure" and selected_model(llm) else []
    if name != "ollama" and not _can_list(cfg, llm, secret, api_key):
        note = _blocked_note(cfg, llm, secret)
        return _curated(name, note, extra=extra)
    try:
        models = _live_models(cfg, llm, secret, timeout, typed=api_key)
    except BriefError as exc:
        if is_known_problem(str(exc)):
            return _curated(name, str(exc), extra=extra)
        if not isinstance(exc, ModelError):
            raise
        note = NOTE_OLLAMA if name == "ollama" else (NOTE_AZURE_LIST if name == "azure" else NOTE_UNREACHABLE)
        return _curated(name, note, extra=extra)
    if not models:
        note = NOTE_AZURE_LIST if name == "azure" else NOTE_EMPTY
        return _curated(name, note, extra=extra)
    preferred = DEFAULT_MODEL.get(name, "")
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


def xai_chat(model_id: str) -> bool:
    name = model_id.lower()
    return not any(part in name for part in _XAI_SKIP)


def resolve_key(llm: dict, secret, *, required: bool, typed: str | None = None) -> str:
    if typed and str(typed).strip():
        return str(typed).strip()
    provider = (llm.get("provider") or "").lower()
    for name in key_names(provider, str(llm.get("api_key_env") or "")):
        value = secret(name) if secret else None
        if value and str(value).strip():
            return str(value).strip()
    if required:
        raise ModelError(missing_message(provider))
    return ""


def _can_list(cfg: dict, llm: dict, secret, typed: str | None) -> bool:
    if uses_signin(llm):
        return _blocked_note(cfg, llm, secret) == ""
    return bool(resolve_key(llm, secret, required=False, typed=typed))


def _blocked_note(cfg: dict, llm: dict, secret) -> str:
    if uses_signin(llm):
        from morning_brief.oauth import account_problem

        provider = (llm.get("provider") or "").lower()
        problem = account_problem(cfg, "gemini" if provider == "google" else "azure", secret)
        return problem or ""
    return NOTE_NEEDS_KEY


def _curated(provider: str, note: str, extra: list[str] | None = None) -> dict:
    models = list(CURATED_MODELS[provider])
    for name in extra or []:
        if name and name not in models:
            models.insert(0, name)
    default = DEFAULT_MODEL.get(provider, "")
    if default not in models:
        default = models[0] if models else ""
    return {
        "ok": True,
        "provider": provider,
        "models": models,
        "default": default,
        "source": "default",
        "note": note,
    }


def _llm_view(
    cfg: dict,
    provider: str | None = None,
    base_url: str | None = None,
    auth: str | None = None,
    azure_endpoint: str | None = None,
    azure_deployment: str | None = None,
) -> dict:
    llm = dict(cfg.get("llm") or {})
    if provider:
        requested = provider.strip().lower()
        if requested != (llm.get("provider") or "").lower():
            # The saved model belongs to the previous provider. Azure must
            # not treat a Gemini id as a deployment name.
            llm["model"] = ""
        llm["provider"] = requested
    if base_url is not None and base_url.strip():
        llm["base_url"] = base_url.strip()
    if auth:
        picked = auth.strip().lower()
        if picked not in {"key", "signin"}:
            raise ModelError("Model access must be key or signin.")
        llm["auth"] = picked
    if azure_endpoint is not None and azure_endpoint.strip():
        llm["azure_endpoint"] = azure_endpoint.strip()
    if azure_deployment is not None and azure_deployment.strip():
        llm["azure_deployment"] = azure_deployment.strip()
    return llm


def _live_models(cfg: dict, llm: dict, secret, timeout: int, typed: str | None = None) -> list[str]:
    provider = (llm.get("provider") or "sample").lower()
    if provider == "sample":
        return []
    if provider == "ollama":
        base = _http_base(llm.get("base_url") or "http://127.0.0.1:11434")
        payload = _get_json(base + "/api/tags", {}, timeout=timeout, provider=provider)
        return _unique(item.get("name") for item in payload.get("models") or [])
    if provider in {"openai", "openai_compatible", "xai"}:
        root = _openai_root(_fixed_base(llm, provider))
        key = resolve_key(llm, secret, required=True, typed=typed)
        payload = _get_json(
            root + "/models",
            {"Authorization": f"Bearer {key}"},
            timeout=timeout,
            provider=provider,
        )
        ids = _unique(item.get("id") for item in payload.get("data") or [])
        if provider == "xai":
            ids = [model_id for model_id in ids if xai_chat(model_id)]
        elif provider == "openai" or _is_openai_host(root):
            ids = [model_id for model_id in ids if chat_capable(model_id)]
        return ids
    if provider == "anthropic":
        key = resolve_key(llm, secret, required=True, typed=typed)
        payload = _get_json(
            "https://api.anthropic.com/v1/models",
            {"x-api-key": key, "anthropic-version": "2023-06-01"},
            timeout=timeout,
            provider=provider,
        )
        return _unique(item.get("id") for item in payload.get("data") or [])
    if provider == "google":
        headers, signed_in = _google_headers(cfg, llm, secret, typed)
        return _google_model_names(headers, timeout, signed_in=signed_in)
    if provider == "azure":
        return _azure_model_names(cfg, llm, secret, timeout, typed)
    raise ModelError("This provider does not have a model list.")


def _google_model_names(headers: dict, timeout: int, *, signed_in: bool) -> list[str]:
    payload = _get_json(
        "https://generativelanguage.googleapis.com/v1beta/models",
        headers,
        timeout=timeout,
        provider="google",
        signed_in=signed_in,
    )
    return _gemini_names(payload)


def _gemini_names(payload: dict) -> list[str]:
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


def _azure_model_names(cfg: dict, llm: dict, secret, timeout: int, typed: str | None) -> list[str]:
    headers, signed_in = _azure_headers(cfg, llm, secret, typed)
    origin = azure_origin(str(llm.get("azure_endpoint") or ""))
    urls = (
        f"{origin}/openai/deployments?api-version={_AZURE_LIST_VERSION}",
        f"{origin}/openai/v1/models",
    )
    last = None
    for url in urls:
        try:
            payload = _get_json(url, headers, timeout=timeout, provider="azure", signed_in=signed_in)
        except ModelError as exc:
            if exc.code in {401, 403}:
                raise
            last = exc
            continue
        names = _azure_names(payload)
        if names:
            return names
    if last:
        raise last
    return []


def _azure_names(payload: dict) -> list[str]:
    rows = payload.get("data") if isinstance(payload.get("data"), list) else payload.get("value") or []
    names = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        status = str(item.get("status") or props.get("provisioningState") or "").lower()
        if status and status not in {"succeeded", "success"}:
            continue
        name = str(item.get("id") or item.get("name") or "").strip()
        if name.startswith("/"):
            name = name.rstrip("/").rsplit("/", 1)[-1]
        if name:
            names.append(name)
    return _unique(names)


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


def _fixed_base(llm: dict, provider: str) -> str:
    if provider == "openai":
        return "https://api.openai.com/v1"
    if provider == "xai":
        return "https://api.x.ai/v1"
    return str(llm.get("base_url") or "")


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
            payload = _chat_payload(model, system, user, temperature, max_tokens, json_mode=True)
            data = _post(url, payload, {}, timeout, provider=provider)
            return _openai_text(data)
        url = base + "/api/chat"
        payload = {
            "model": model,
            "stream": False,
            "format": "json",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": temperature},
        }
        data = _post(url, payload, {}, timeout, provider=provider)
        return str((data.get("message") or {}).get("content") or "")
    url = _openai_root(_fixed_base(llm, provider)) + "/chat/completions"
    key = resolve_key(llm, secret, required=True)
    headers = {"Authorization": f"Bearer {key}"}
    payload = _chat_payload(model, system, user, temperature, max_tokens, json_mode=True)
    try:
        data = _post(url, payload, headers, timeout, provider=provider)
    except ModelError as exc:
        if exc.code == 400 and "response_format" in (exc.detail or "").lower():
            payload = _chat_payload(model, system, user, temperature, max_tokens, json_mode=False)
            data = _post(url, payload, headers, timeout, provider=provider)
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
    key = resolve_key(llm, secret, required=True)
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
        provider="anthropic",
    )
    try:
        return str(data["content"][0]["text"])
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelError("The model service returned an unexpected reply.") from exc


def _google(cfg, llm, model, system, user, temperature, max_tokens, secret, timeout) -> str:
    headers, signed_in = _google_headers(cfg, llm, secret, None)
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
        headers,
        timeout,
        provider="google",
        signed_in=signed_in,
    )
    try:
        return str(data["candidates"][0]["content"]["parts"][0]["text"])
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelError("The model service returned an unexpected reply.") from exc


def _azure(cfg, llm, model, system, user, temperature, max_tokens, secret, timeout) -> str:
    headers, signed_in = _azure_headers(cfg, llm, secret, None)
    origin = azure_origin(str(llm.get("azure_endpoint") or ""))
    version = quote(str(llm.get("azure_api_version") or "2024-10-21"), safe="")
    url = f"{origin}/openai/deployments/{quote(model, safe='')}/chat/completions?api-version={version}"
    payload = _chat_payload(model, system, user, temperature, max_tokens, json_mode=True)
    try:
        data = _post(url, payload, headers, timeout, provider="azure", signed_in=signed_in)
    except ModelError as exc:
        if exc.code == 400 and "response_format" in (exc.detail or "").lower():
            payload = _chat_payload(model, system, user, temperature, max_tokens, json_mode=False)
            data = _post(url, payload, headers, timeout, provider="azure", signed_in=signed_in)
        else:
            raise
    return _openai_text(data)


def _google_headers(cfg: dict, llm: dict, secret, typed: str | None) -> tuple[dict, bool]:
    if uses_signin(llm):
        from morning_brief.oauth import access_token

        token = access_token("gemini", cfg, secret)
        return {"Authorization": f"Bearer {token}"}, True
    key = resolve_key(llm, secret, required=True, typed=typed)
    return {"x-goog-api-key": key}, False


def _azure_headers(cfg: dict, llm: dict, secret, typed: str | None) -> tuple[dict, bool]:
    if uses_signin(llm):
        from morning_brief.oauth import access_token

        token = access_token("azure", cfg, secret)
        return {"Authorization": f"Bearer {token}"}, True
    key = resolve_key(llm, secret, required=True, typed=typed)
    return {"api-key": key}, False


def quote_model(model: str) -> str:
    return quote(model, safe="")


def _root(base: str) -> str:
    return (base or "").strip().rstrip("/")


def _openai_root(base: str) -> str:
    root = _http_base(base) if base else ""
    if not root:
        raise ModelError("Set the base URL for the OpenAI-compatible provider.")
    if root.endswith("/v1"):
        return root
    return root + "/v1"


def _post(url: str, payload: dict, headers: dict, timeout: int, provider: str | None = None, signed_in: bool = False) -> dict:
    body = json.dumps(payload).encode()
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json", **headers},
        method="POST",
    )
    return _read(request, timeout, provider=provider, signed_in=signed_in)


def _get_json(url: str, headers: dict, timeout: int, provider: str | None = None, signed_in: bool = False) -> dict:
    request = urllib.request.Request(url, headers={"Accept": "application/json", **headers})
    return _read(request, timeout, provider=provider, signed_in=signed_in)


def _read(request, timeout: int, provider: str | None = None, signed_in: bool = False) -> dict:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = redact(exc.read().decode("utf-8", errors="replace")[:400])
        if provider and (exc.code == 401 or (exc.code == 403 and signed_in)):
            raise ModelError(
                rejected_message(provider, signed_in=signed_in, code=exc.code),
                code=exc.code,
                detail=detail,
            ) from exc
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
