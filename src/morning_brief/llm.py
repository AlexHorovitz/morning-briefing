"""One completion function for several model providers."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from morning_brief.errors import BriefError
from morning_brief.secrets import get_secret
from morning_brief.textutil import redact

_TEST_PROMPT = "Reply with the single word ok."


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


def list_models(cfg: dict, secret=get_secret) -> list[str]:
    llm = cfg.get("llm") or {}
    provider = (llm.get("provider") or "sample").lower()
    if provider == "sample":
        return []
    if provider == "ollama":
        base = _root(llm.get("base_url") or "http://127.0.0.1:11434")
        payload = _get_json(base + "/api/tags", {}, timeout=15)
        return [item.get("name") for item in payload.get("models") or [] if item.get("name")]
    if provider == "openai_compatible":
        url = _openai_root(llm.get("base_url") or "") + "/models"
        key = _key(llm, secret, required=True)
        payload = _get_json(url, {"Authorization": f"Bearer {key}"}, timeout=20)
        return [item.get("id") for item in payload.get("data") or [] if item.get("id")]
    if provider == "anthropic":
        key = _key(llm, secret, required=True)
        payload = _get_json(
            "https://api.anthropic.com/v1/models",
            {"x-api-key": key, "anthropic-version": "2023-06-01"},
            timeout=20,
        )
        rows = payload.get("data") or []
        return [item.get("id") for item in rows if item.get("id")]
    if provider == "google":
        key = _key(llm, secret, required=True)
        payload = _get_json(
            "https://generativelanguage.googleapis.com/v1beta/models",
            {"x-goog-api-key": key},
            timeout=20,
        )
        names = []
        for item in payload.get("models") or []:
            name = str(item.get("name") or "")
            if name.startswith("models/"):
                name = name.split("/", 1)[1]
            if name:
                names.append(name)
        return names
    raise ModelError("This provider does not have a model list.")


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
    root = _root(base)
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
