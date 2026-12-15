"""Model catalog: live provider lists, and the curated fallback."""

import io
import json
import threading
import urllib.error
from urllib.request import Request, urlopen

from morning_brief.config import default_config, save_config
from morning_brief.doctor import run_doctor
from morning_brief.llm import NOTE_NEEDS_KEY, catalog_models, chat_capable
from morning_brief.wizard.server import WizardServer


class _Body:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode()

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _cfg(provider, base_url=""):
    cfg = default_config()
    cfg["llm"]["provider"] = provider
    cfg["llm"]["base_url"] = base_url
    cfg["llm"]["model"] = ""
    return cfg


def _install(monkeypatch, handler):
    monkeypatch.setattr("morning_brief.llm.urllib.request.urlopen", handler)


def test_openai_list_keeps_chat_models_only(monkeypatch):
    seen = {}

    def fake(request, timeout=0):
        seen["timeout"] = timeout
        seen["url"] = request.full_url
        seen["auth"] = request.get_header("Authorization")
        return _Body(
            {
                "data": [
                    {"id": "gpt-4.1-mini"},
                    {"id": "gpt-4o"},
                    {"id": "text-embedding-3-small"},
                    {"id": "whisper-1"},
                    {"id": "dall-e-3"},
                    {"id": "gpt-4o-mini-tts"},
                    {"id": "o3-mini"},
                ]
            }
        )

    _install(monkeypatch, fake)
    result = catalog_models(
        _cfg("openai_compatible", "https://api.openai.com/v1"),
        secret=lambda name: "sk-test-value",
    )
    assert seen["timeout"] == 5
    assert seen["url"] == "https://api.openai.com/v1/models"
    assert seen["auth"] == "Bearer sk-test-value"
    assert result["source"] == "live"
    assert result["models"] == ["gpt-4.1-mini", "gpt-4o", "o3-mini"]
    assert result["default"] == "gpt-4.1-mini"
    assert result["note"] == ""
    assert "sk-test-value" not in json.dumps(result)
    assert chat_capable("gpt-4o")
    assert not chat_capable("whisper-1")


def test_compatible_host_returns_every_id(monkeypatch):
    def fake(request, timeout=0):
        assert request.full_url == "http://127.0.0.1:8000/v1/models"
        return _Body({"data": [{"id": "local-chat"}, {"id": "local-embed"}]})

    _install(monkeypatch, fake)
    result = catalog_models(
        _cfg("openai_compatible", "http://127.0.0.1:8000/v1"),
        secret=lambda name: "sk-local",
    )
    assert result["source"] == "live"
    assert result["models"] == ["local-chat", "local-embed"]


def test_anthropic_google_and_ollama_lists(monkeypatch):
    payloads = {
        "https://api.anthropic.com/v1/models": {
            "data": [{"id": "claude-sonnet-4-5"}, {"id": "claude-haiku-4-5"}]
        },
        "https://generativelanguage.googleapis.com/v1beta/models": {
            "models": [
                {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
            ]
        },
        "http://127.0.0.1:11434/api/tags": {"models": [{"name": "llama3.2:latest"}, {"name": "mistral:latest"}]},
    }

    def fake(request, timeout=0):
        assert timeout == 5
        return _Body(payloads[request.full_url])

    _install(monkeypatch, fake)
    anthropic = catalog_models(_cfg("anthropic"), secret=lambda name: "sk-ant")
    assert anthropic["source"] == "live"
    assert anthropic["models"] == ["claude-sonnet-4-5", "claude-haiku-4-5"]
    google = catalog_models(_cfg("google"), secret=lambda name: "google-key")
    assert google["models"] == ["gemini-2.5-flash"]
    assert google["default"] == "gemini-2.5-flash"
    ollama = catalog_models(_cfg("ollama", "http://127.0.0.1:11434"), secret=lambda name: None)
    assert ollama["models"] == ["llama3.2:latest", "mistral:latest"]
    assert ollama["source"] == "live"


def test_missing_key_uses_curated_list_and_does_not_call_provider(monkeypatch):
    def fake(request, timeout=0):
        raise AssertionError(request.full_url)

    _install(monkeypatch, fake)
    result = catalog_models(_cfg("anthropic"), secret=lambda name: None)
    assert result["source"] == "default"
    assert result["note"] == NOTE_NEEDS_KEY
    assert result["default"] == "claude-sonnet-4-5"
    assert "claude-sonnet-4-5" in result["models"]
    assert len(result["models"]) <= 6


def test_timeout_falls_back_without_leaking_the_key(monkeypatch):
    def fake(request, timeout=0):
        raise TimeoutError("slow")

    _install(monkeypatch, fake)
    result = catalog_models(_cfg("google"), secret=lambda name: "secret-google-key")
    assert result["source"] == "default"
    assert "did not answer" in result["note"]
    assert "gemini-2.5-flash" in result["models"]
    assert "secret-google-key" not in json.dumps(result)


def test_http_error_falls_back(monkeypatch):
    def fake(request, timeout=0):
        raise urllib.error.HTTPError(request.full_url, 401, "no", hdrs=None, fp=io.BytesIO(b"bad key"))

    _install(monkeypatch, fake)
    result = catalog_models(_cfg("anthropic"), secret=lambda name: "sk-ant")
    assert result["source"] == "default"
    assert result["provider"] == "anthropic"


def test_ollama_down_uses_its_own_note(monkeypatch):
    def fake(request, timeout=0):
        raise urllib.error.URLError("connection refused")

    _install(monkeypatch, fake)
    result = catalog_models(_cfg("ollama", "http://127.0.0.1:11434"), secret=lambda name: None)
    assert result["source"] == "default"
    assert result["note"] == "Showing default list. Press Refresh to load the models on this computer."
    assert result["default"] == "llama3.2"


def test_doctor_asks_for_a_model_when_a_provider_is_chosen(tmp_path):
    cfg = _cfg("anthropic")
    report = run_doctor(cfg, home=tmp_path)
    checks = {item["id"]: item for item in report["checks"]}
    assert checks["llm_model"]["severity"] == "error"
    assert "Custom" in checks["llm_model"]["fix"]


def test_wizard_models_endpoint_hides_the_key(tmp_path, monkeypatch):
    store = {}

    def set_password(service, name, value):
        store[(service, name)] = value

    def get_password(service, name):
        return store.get((service, name))

    import keyring

    monkeypatch.setattr(keyring, "set_password", set_password)
    monkeypatch.setattr(keyring, "get_password", get_password)
    cfg = _cfg("anthropic")
    path = tmp_path / "config.yaml"
    save_config(path, cfg)
    server = WizardServer(("127.0.0.1", 0), path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        base = f"http://127.0.0.1:{port}"
        page = urlopen(base + "/", timeout=5).read().decode()
        assert '<select id="llm_model"' in page
        assert 'id="refresh_models"' in page
        assert 'list="model_list"' not in page
        fallback = json.loads(urlopen(base + "/api/models?provider=google", timeout=5).read().decode())
        assert fallback["source"] == "default"
        assert fallback["note"] == NOTE_NEEDS_KEY
        secret = "sk-wizard-secret"
        store[("morning-brief", "BRIEF_LLM_API_KEY")] = secret

        def fake(request, timeout=0):
            assert request.get_header("X-api-key") == secret
            assert timeout == 5
            return _Body({"data": [{"id": "claude-sonnet-4-5"}, {"id": "claude-haiku-4-5"}]})

        _install(monkeypatch, fake)
        live = json.loads(urlopen(base + "/api/models?provider=anthropic", timeout=5).read().decode())
        assert live["source"] == "live"
        assert live["models"] == ["claude-sonnet-4-5", "claude-haiku-4-5"]
        assert secret not in json.dumps(live)
        typed = "sk-typed-on-the-screen"
        store.clear()

        def fake_header(req, timeout=0):
            assert req.get_header("X-api-key") == typed
            return _Body({"data": [{"id": "claude-opus-4-5"}]})

        _install(monkeypatch, fake_header)
        request = Request(base + "/api/models?provider=anthropic", headers={"X-Brief-Key": typed})
        answered = json.loads(urlopen(request, timeout=5).read().decode())
        assert answered["models"] == ["claude-opus-4-5"]
        assert typed not in json.dumps(answered)
        assert secret not in json.dumps(answered)
    finally:
        server.shutdown()
        server.server_close()
