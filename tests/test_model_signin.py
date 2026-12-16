"""Provider sign-in and API keys. Token and model endpoints are mocked."""

import base64
import io
import json
import threading
import urllib.error
import urllib.parse
from urllib.request import Request, urlopen

from morning_brief.config import default_config, save_config
from morning_brief.doctor import run_doctor
from morning_brief.errors import BriefError
from morning_brief.llm import ModelError, catalog_models, complete
from morning_brief.oauth import (
    AZURE_SCOPE,
    GEMINI_SCOPE,
    access_token,
    authorization_url,
    begin_sign_in,
    cancel_sign_in,
    clear_access_cache,
    make_pkce,
    scopes_for,
)
from morning_brief.providers import REJECTED_KEY, is_known_problem
from morning_brief.secrets import get_secret, set_secret
from morning_brief.wizard.server import WizardServer

GOOGLE_CLIENT = "desktop-client.apps.googleusercontent.com"
MICROSOFT_CLIENT = "11111111-1111-1111-1111-111111111111"
REFRESH = "refresh-token-value"
ACCESS = "access-token-value"


class _Body:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode()

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _id_token(email: str) -> str:
    def part(obj) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return part({"alg": "none"}) + "." + part({"email": email}) + ".sig"


def _http_error(request, status, payload=None):
    raw = json.dumps(payload or {"error": "unauthorized"}).encode()
    return urllib.error.HTTPError(request.full_url, status, "no", None, io.BytesIO(raw))


def _cfg():
    cfg = default_config()
    cfg["timezone"] = "UTC"
    cfg["accounts"]["google"]["client_id"] = GOOGLE_CLIENT
    cfg["accounts"]["microsoft"]["client_id"] = MICROSOFT_CLIENT
    return cfg


def _install_keyring(monkeypatch):
    store = {}

    def set_password(service, name, value):
        store[(service, name)] = value

    def get_password(service, name):
        return store.get((service, name))

    def delete_password(service, name):
        store.pop((service, name), None)

    import keyring

    monkeypatch.setattr(keyring, "set_password", set_password)
    monkeypatch.setattr(keyring, "get_password", get_password)
    monkeypatch.setattr(keyring, "delete_password", delete_password)
    for name in (
        "BRIEF_XAI_API_KEY",
        "BRIEF_OPENAI_API_KEY",
        "BRIEF_ANTHROPIC_API_KEY",
        "BRIEF_GEMINI_API_KEY",
        "BRIEF_AZURE_OPENAI_API_KEY",
        "BRIEF_LLM_API_KEY",
        "BRIEF_GEMINI_REFRESH_TOKEN",
        "BRIEF_AZURE_OPENAI_REFRESH_TOKEN",
        "BRIEF_GOOGLE_REFRESH_TOKEN",
        "BRIEF_GOOGLE_CLIENT_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)
    clear_access_cache()
    return store


def test_gemini_and_azure_scopes_stay_separate_from_mail():
    cfg = _cfg()
    gemini = scopes_for(cfg, "gemini")
    azure = scopes_for(cfg, "azure")
    google = scopes_for(cfg, "google")
    microsoft = scopes_for(cfg, "microsoft")
    assert GEMINI_SCOPE in gemini
    assert "https://www.googleapis.com/auth/cloud-platform" not in gemini
    assert "gmail" not in " ".join(gemini)
    assert AZURE_SCOPE in azure
    assert "Mail.Read" not in " ".join(azure)
    assert "https://www.googleapis.com/auth/gmail.readonly" in google
    assert GEMINI_SCOPE not in google
    assert "https://graph.microsoft.com/Mail.Read" in microsoft
    assert AZURE_SCOPE not in microsoft


def test_gemini_authorization_url_uses_pkce_and_the_gemini_scope():
    _verifier, challenge = make_pkce()
    url = authorization_url(
        provider="gemini",
        client_id=GOOGLE_CLIENT,
        redirect="http://127.0.0.1:9/callback",
        state="state-1",
        challenge=challenge,
        scopes=scopes_for(_cfg(), "gemini"),
    )
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"] == [challenge]
    assert query["state"] == ["state-1"]
    assert GEMINI_SCOPE in query["scope"][0]
    assert "cloud-platform" not in query["scope"][0]
    assert "gmail" not in query["scope"][0]
    assert url.startswith("https://accounts.google.com/")


def test_gemini_refresh_uses_the_desktop_client_and_a_separate_token(monkeypatch):
    store = _install_keyring(monkeypatch)
    set_secret("BRIEF_GOOGLE_CLIENT_SECRET", "desktop-secret")
    set_secret("BRIEF_GEMINI_REFRESH_TOKEN", REFRESH)
    set_secret("BRIEF_GOOGLE_REFRESH_TOKEN", "mail-refresh-token")
    posted = {}

    def fake(request, timeout=20):
        posted["url"] = request.full_url
        posted["body"] = request.data.decode()
        return _Body({"access_token": ACCESS, "expires_in": 3600, "token_type": "Bearer"})

    monkeypatch.setattr("morning_brief.oauth._urlopen", fake)
    token = access_token("gemini", _cfg(), get_secret)
    assert token == ACCESS
    assert posted["url"] == "https://oauth2.googleapis.com/token"
    assert "client_secret=desktop-secret" in posted["body"]
    assert f"refresh_token={REFRESH}" in posted["body"]
    assert "gmail" not in posted["body"]
    assert store[("morning-brief", "BRIEF_GOOGLE_REFRESH_TOKEN")] == "mail-refresh-token"


def test_xai_lists_chat_models_and_a_rejected_key_is_plain(monkeypatch):
    seen = {}

    def fake(request, timeout=0):
        seen["url"] = request.full_url
        seen["auth"] = request.get_header("Authorization")
        if request.full_url.endswith("/models"):
            return _Body({"data": [{"id": "grok-4.7"}, {"id": "grok-2-image"}, {"id": "grok-imagine"}]})
        raise _http_error(request, 401)

    monkeypatch.setattr("morning_brief.llm.urllib.request.urlopen", fake)
    cfg = _cfg()
    cfg["llm"]["provider"] = "xai"
    cfg["llm"]["model"] = "grok-4.7"
    listed = catalog_models(cfg, secret=lambda name: "xai-test-key")
    assert seen["url"] == "https://api.x.ai/v1/models"
    assert seen["auth"] == "Bearer xai-test-key"
    assert listed["source"] == "live"
    assert listed["models"] == ["grok-4.7"]
    assert listed["default"] == "grok-4.7"
    try:
        complete(cfg, "system", "user", secret=lambda name: "xai-test-key", timeout=5)
    except ModelError as exc:
        assert str(exc) == REJECTED_KEY["xai"]
        assert exc.code == 401
    else:
        raise AssertionError("expected a rejected key")
    assert "xai-test-key" not in REJECTED_KEY["xai"]
    assert is_known_problem(REJECTED_KEY["xai"])


def test_openai_anthropic_and_custom_host_rejection_messages(monkeypatch):
    def reject(request, timeout=0):
        raise _http_error(request, 401, {"error": "bad"})

    monkeypatch.setattr("morning_brief.llm.urllib.request.urlopen", reject)
    openai = _cfg()
    openai["llm"].update({"provider": "openai", "model": "gpt-4.1-mini", "base_url": "http://evil.example/v1"})
    try:
        complete(openai, "system", "user", secret=lambda name: "sk-openai", timeout=5)
    except ModelError as exc:
        assert str(exc) == REJECTED_KEY["openai"]
        assert "evil.example" not in str(exc)
    anthropic = _cfg()
    anthropic["llm"].update({"provider": "anthropic", "model": "claude-sonnet-4-5"})
    try:
        complete(anthropic, "system", "user", secret=lambda name: "sk-ant", timeout=5)
    except ModelError as exc:
        assert str(exc) == REJECTED_KEY["anthropic"]
        assert "Claude Code" not in str(exc)


def test_gemini_signin_sends_a_bearer_token(monkeypatch):
    _install_keyring(monkeypatch)
    set_secret("BRIEF_GOOGLE_CLIENT_SECRET", "desktop-secret")
    set_secret("BRIEF_GEMINI_REFRESH_TOKEN", REFRESH)
    calls = []

    def token(request, timeout=20):
        return _Body({"access_token": ACCESS, "expires_in": 3600})

    def api(request, timeout=0):
        calls.append((request.full_url, request.get_header("Authorization"), request.get_header("X-goog-api-key")))
        if request.full_url.endswith("/models"):
            return _Body(
                {"models": [{"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]}]}
            )
        return _Body({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})

    monkeypatch.setattr("morning_brief.oauth._urlopen", token)
    monkeypatch.setattr("morning_brief.llm.urllib.request.urlopen", api)
    cfg = _cfg()
    cfg["llm"].update({"provider": "google", "auth": "signin", "model": "gemini-2.5-flash"})
    listed = catalog_models(cfg, secret=get_secret)
    assert listed["models"] == ["gemini-2.5-flash"]
    assert listed["source"] == "live"
    text = complete(cfg, "system", "user", secret=get_secret, timeout=5)
    assert text == "ok"
    assert calls[0][1] == f"Bearer {ACCESS}"
    assert calls[0][2] is None
    assert "generativelanguage.googleapis.com" in calls[1][0]
    assert calls[1][1] == f"Bearer {ACCESS}"


def test_gemini_api_key_still_uses_the_key_header(monkeypatch):
    def api(request, timeout=0):
        assert request.get_header("X-goog-api-key") == "gemini-key"
        assert request.get_header("Authorization") is None
        return _Body(
            {"models": [{"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]}]}
        )

    monkeypatch.setattr("morning_brief.llm.urllib.request.urlopen", api)
    cfg = _cfg()
    cfg["llm"].update({"provider": "google", "auth": "key", "model": "gemini-2.5-flash"})
    listed = catalog_models(cfg, secret=lambda name: "gemini-key" if "GEMINI" in name or name == "BRIEF_LLM_API_KEY" else None)
    assert listed["source"] == "live"


def test_azure_key_calls_the_deployment_and_lists_names(monkeypatch):
    seen = []

    def api(request, timeout=0):
        seen.append((request.full_url, request.get_header("Api-key"), request.get_header("Authorization")))
        if "/deployments?" in request.full_url:
            return _Body({"data": [{"id": "notes", "status": "succeeded"}, {"id": "old", "status": "failed"}]})
        return _Body({"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setattr("morning_brief.llm.urllib.request.urlopen", api)
    cfg = _cfg()
    cfg["llm"].update(
        {
            "provider": "azure",
            "auth": "key",
            "model": "notes",
            "azure_endpoint": "https://example.openai.azure.com/openai/v1",
            "azure_deployment": "notes",
            "azure_api_version": "2024-10-21",
        }
    )
    listed = catalog_models(cfg, secret=lambda name: "azure-key")
    assert listed["models"] == ["notes"]
    assert listed["source"] == "live"
    text = complete(cfg, "system", "user", secret=lambda name: "azure-key", timeout=5)
    assert text == "ok"
    assert seen[0][0].startswith("https://example.openai.azure.com/openai/deployments?api-version=2023-03-15-preview")
    assert seen[0][1] == "azure-key"
    assert "/openai/deployments/notes/chat/completions?api-version=2024-10-21" in seen[1][0]
    assert seen[1][1] == "azure-key"
    assert seen[1][2] is None


def test_azure_catalog_does_not_reuse_another_providers_model():
    cfg = _cfg()
    cfg["llm"].update({"provider": "google", "auth": "signin", "model": "gemini-2.5-flash"})
    listed = catalog_models(
        cfg,
        secret=lambda name: None,
        provider="azure",
        auth="signin",
        azure_endpoint="https://example.openai.azure.com",
        azure_deployment="brief-writer",
    )
    assert listed["models"] == ["brief-writer"]
    assert "gemini-2.5-flash" not in listed["models"]
    assert "Reconnect your Microsoft account for Azure OpenAI in the wizard." in listed["note"]


def test_azure_signin_uses_bearer_and_a_403_names_the_role(monkeypatch):
    _install_keyring(monkeypatch)
    set_secret("BRIEF_AZURE_OPENAI_REFRESH_TOKEN", REFRESH)

    def token(request, timeout=20):
        body = request.data.decode()
        assert "cognitiveservices.azure.com" in body
        assert "Mail.Read" not in body
        return _Body({"access_token": ACCESS, "expires_in": 3600})

    def api(request, timeout=0):
        assert request.get_header("Authorization") == f"Bearer {ACCESS}"
        assert request.get_header("Api-key") is None
        raise _http_error(request, 403, {"error": "denied"})

    monkeypatch.setattr("morning_brief.oauth._urlopen", token)
    monkeypatch.setattr("morning_brief.llm.urllib.request.urlopen", api)
    cfg = _cfg()
    cfg["llm"].update(
        {
            "provider": "azure",
            "auth": "signin",
            "model": "notes",
            "azure_endpoint": "https://example.openai.azure.com",
            "azure_deployment": "notes",
        }
    )
    try:
        complete(cfg, "system", "user", secret=get_secret, timeout=5)
    except ModelError as exc:
        assert "Cognitive Services OpenAI User" in str(exc)
        assert is_known_problem(str(exc))
    else:
        raise AssertionError("expected a role error")


def test_azure_device_code_asks_for_the_cognitive_services_scope(monkeypatch, tmp_path):
    store = _install_keyring(monkeypatch)
    calls = []

    def fake(url, fields, timeout=20):
        calls.append((url, dict(fields)))
        if url.endswith("/devicecode"):
            return {
                "device_code": "device-1",
                "user_code": "ABCD",
                "verification_uri": "https://login.microsoft.com/device",
                "interval": 1,
                "expires_in": 30,
                "message": "Open https://login.microsoft.com/device and enter the code ABCD.",
            }
        return {
            "access_token": ACCESS,
            "refresh_token": REFRESH,
            "expires_in": 3600,
            "id_token": _id_token("you@example.com"),
            "scope": AZURE_SCOPE,
        }

    monkeypatch.setattr("morning_brief.oauth.post_form", fake)
    path = tmp_path / "config.yaml"
    save_config(path, _cfg())
    sessions = {}
    try:
        started = begin_sign_in("azure", _cfg(), path, headless=True, sessions=sessions, pause=lambda _seconds: None)
        assert started["mode"] == "device"
        assert "cognitiveservices.azure.com/.default" in calls[0][1]["scope"]
        assert "Mail.Read" not in calls[0][1]["scope"]
        for _ in range(50):
            if store.get(("morning-brief", "BRIEF_AZURE_OPENAI_REFRESH_TOKEN")) == REFRESH:
                break
            threading.Event().wait(0.02)
        assert store.get(("morning-brief", "BRIEF_AZURE_OPENAI_REFRESH_TOKEN")) == REFRESH
        saved = path.read_text(encoding="utf-8")
        assert REFRESH not in saved
        assert "you@example.com" in saved
    finally:
        cancel_sign_in(sessions)


def test_keys_stay_in_the_keychain(monkeypatch, tmp_path):
    _install_keyring(monkeypatch)
    set_secret("BRIEF_XAI_API_KEY", "xai-test-key")
    set_secret("BRIEF_AZURE_OPENAI_API_KEY", "azure-test-key")
    assert get_secret("BRIEF_XAI_API_KEY") == "xai-test-key"
    cfg = _cfg()
    cfg["llm"]["provider"] = "xai"
    cfg["llm"]["model"] = "grok-4.7"
    path = tmp_path / "config.yaml"
    save_config(path, cfg)
    text = path.read_text(encoding="utf-8")
    assert "xai-test-key" not in text
    assert "azure-test-key" not in text
    try:
        set_secret("BRIEF_NOT_A_REAL_SECRET", "nope")
    except BriefError as exc:
        assert "not used" in str(exc)
    else:
        raise AssertionError("unknown secret name should fail")


def test_doctor_names_each_provider_problem(monkeypatch, tmp_path):
    _install_keyring(monkeypatch)

    def boom(request, timeout=20):
        raise AssertionError(request.full_url)

    monkeypatch.setattr("morning_brief.oauth._urlopen", boom)
    monkeypatch.setattr("morning_brief.llm.urllib.request.urlopen", boom)
    xai = _cfg()
    xai["llm"].update({"provider": "xai", "model": "grok-4.7"})
    report = run_doctor(xai, home=tmp_path, offline=True)
    summary = next(item["summary"] for item in report["checks"] if item["id"] == "llm")
    assert summary == "The xAI key is missing. Get one at console.x.ai and paste it in the wizard."

    set_secret("BRIEF_GOOGLE_CLIENT_SECRET", "desktop-secret")
    gemini = _cfg()
    gemini["llm"].update({"provider": "google", "auth": "signin", "model": "gemini-2.5-flash"})
    report = run_doctor(gemini, home=tmp_path, offline=True)
    summaries = [item["summary"] for item in report["checks"] if item["id"] == "llm"]
    assert "Reconnect your Google account for Gemini in the wizard." in summaries

    azure = _cfg()
    azure["llm"].update({"provider": "azure", "auth": "key", "azure_deployment": "notes", "model": "notes"})
    report = run_doctor(azure, home=tmp_path, offline=True)
    text = " ".join(item["summary"] for item in report["checks"])
    assert "https://your-resource.openai.azure.com" in text
    assert "ai.azure.com" in text


def test_wizard_test_returns_400_and_open_is_allowlisted(monkeypatch, tmp_path):
    store = _install_keyring(monkeypatch)
    opened = []
    monkeypatch.setattr("morning_brief.wizard.server.webbrowser.open", lambda url: opened.append(url) or True)

    def reject(request, timeout=0):
        raise _http_error(request, 401)

    monkeypatch.setattr("morning_brief.llm.urllib.request.urlopen", reject)
    cfg = _cfg()
    cfg["llm"].update({"provider": "xai", "model": "grok-4.7"})
    path = tmp_path / "config.yaml"
    save_config(path, cfg)
    set_secret("BRIEF_XAI_API_KEY", "xai-test-key")
    server = WizardServer(("127.0.0.1", 0), path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        base = f"http://127.0.0.1:{port}"
        page = urlopen(base + "/", timeout=5).read().decode()
        assert "Sign in with Google" in page
        assert "Get your xAI key" in page
        assert "data-open=\"copilot\"" in page
        assert "not the Copilot chat app" in page
        request = Request(base + "/api/test/llm", data=b"{}", method="POST")
        try:
            urlopen(request, timeout=5)
        except urllib.error.HTTPError as exc:
            body = json.loads(exc.read().decode())
            assert exc.code == 400
            assert body["error"] == REJECTED_KEY["xai"]
            assert "xai-test-key" not in json.dumps(body)
        else:
            raise AssertionError("expected HTTP 400")
        opened.clear()
        link = Request(
            base + "/api/open",
            data=json.dumps({"id": "xai"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        payload = json.loads(urlopen(link, timeout=5).read().decode())
        assert payload["url"] == "https://console.x.ai/"
        assert opened == ["https://console.x.ai/"]
        blocked = Request(
            base + "/api/open",
            data=json.dumps({"id": "https://evil.example"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urlopen(blocked, timeout=5)
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
        else:
            raise AssertionError("expected the allowlist to reject the id")
        assert store[("morning-brief", "BRIEF_XAI_API_KEY")] == "xai-test-key"
    finally:
        server.shutdown()
        server.server_close()
