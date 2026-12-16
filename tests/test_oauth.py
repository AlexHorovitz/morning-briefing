"""OAuth sign-in: PKCE, state, refresh, and keychain storage. Token endpoints are mocked."""

import base64
import hashlib
import io
import json
import threading
import time
import urllib.error
import urllib.parse
from datetime import datetime
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import pytest

from morning_brief.cli import main
from morning_brief.config import default_config, save_config, validate_config
from morning_brief.delivery import send_message
from morning_brief.doctor import run_doctor
from morning_brief.errors import BriefError
from morning_brief.oauth import (
    GOOGLE_SEND_SCOPE,
    RECONNECT,
    SECRET_MISSING,
    access_token,
    authorization_url,
    begin_sign_in,
    cancel_sign_in,
    clear_access_cache,
    make_pkce,
    status_for,
)
from morning_brief.secrets import get_secret, set_secret
from morning_brief.sources.calendar import gather_calendar
from morning_brief.sources.mail import gather_email
from morning_brief.wizard.server import WizardServer

REFRESH = "refresh-token-value"
ACCESS = "access-token-value"
GOOGLE_SECRET = "google-client-secret-value"
GOOGLE_CLIENT = "desktop-client.apps.googleusercontent.com"
MICROSOFT_CLIENT = "11111111-1111-1111-1111-111111111111"
GOOGLE_EMAIL = "you@example.com"
MICROSOFT_EMAIL = "you@example.net"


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


def _http_error(url: str, status: int, payload: dict) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url,
        status,
        "error",
        None,
        io.BytesIO(json.dumps(payload).encode()),
    )


@pytest.fixture
def keyring_store(monkeypatch):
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
        "BRIEF_GOOGLE_REFRESH_TOKEN",
        "BRIEF_MICROSOFT_REFRESH_TOKEN",
        "BRIEF_GOOGLE_CLIENT_SECRET",
        "BRIEF_GOOGLE_TOKEN",
        "BRIEF_MICROSOFT_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    clear_access_cache()
    return store


def _cfg():
    cfg = default_config()
    cfg["timezone"] = "UTC"
    cfg["accounts"]["google"]["client_id"] = GOOGLE_CLIENT
    cfg["accounts"]["microsoft"]["client_id"] = MICROSOFT_CLIENT
    cfg["accounts"]["microsoft"]["tenant"] = "common"
    return cfg


def _tokens(email: str, *, scope: str) -> dict:
    return {
        "access_token": ACCESS,
        "refresh_token": REFRESH,
        "expires_in": 3600,
        "token_type": "Bearer",
        "id_token": _id_token(email),
        "scope": scope,
    }


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def test_pkce_challenge_is_s256():
    verifier, challenge = make_pkce()
    assert challenge == _challenge(verifier)
    assert "=" not in challenge
    url = authorization_url(
        provider="google",
        client_id=GOOGLE_CLIENT,
        redirect="http://127.0.0.1:9/callback",
        state="state-1",
        challenge=challenge,
        scopes=["openid", "email"],
        send=False,
    )
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert query["code_challenge"] == [challenge]
    assert query["code_challenge_method"] == ["S256"]
    assert query["state"] == ["state-1"]
    assert "client_secret" not in url


def test_config_rejects_a_client_secret_and_a_bad_tenant():
    cfg = _cfg()
    assert validate_config(cfg) == []
    cfg["delivery"]["method"] = "google"
    assert validate_config(cfg) == []
    leaked = _cfg()
    leaked["accounts"]["google"]["client_secret"] = "local-only"
    assert any("secret" in problem.lower() for problem in validate_config(leaked))
    bad = _cfg()
    bad["accounts"]["microsoft"]["tenant"] = "common/../elsewhere"
    assert any("tenant" in problem.lower() for problem in validate_config(bad))


def test_state_mismatch_does_not_exchange_and_success_stores_refresh_token(keyring_store, monkeypatch, tmp_path):
    posted = []

    def fake(request, timeout=20):
        posted.append((request.full_url, request.data.decode()))
        return _Body(
            _tokens(
                GOOGLE_EMAIL,
                scope="openid email https://www.googleapis.com/auth/gmail.readonly "
                "https://www.googleapis.com/auth/calendar.readonly",
            )
        )

    monkeypatch.setattr("morning_brief.oauth._urlopen", fake)
    monkeypatch.setattr("morning_brief.oauth.open_system_browser", lambda url: True)
    set_secret("BRIEF_GOOGLE_CLIENT_SECRET", GOOGLE_SECRET)
    path = tmp_path / "config.yaml"
    save_config(path, _cfg())
    server = WizardServer(("127.0.0.1", 0), path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        page = urlopen(base + "/", timeout=5).read().decode()
        assert "Sign in with Google" in page
        assert "Sign in with Microsoft" in page
        assert "Save Google token" not in page
        started = _post(base + "/api/oauth/start", {"provider": "google"})
        blob = json.dumps(started)
        assert GOOGLE_SECRET not in blob
        assert REFRESH not in blob
        assert started["state"] == "waiting"
        assert started["mode"] == "browser"
        query = urllib.parse.parse_qs(urllib.parse.urlparse(started["url"]).query)
        state = query["state"][0]
        redirect = query["redirect_uri"][0]
        nasty = '"><script>'
        with pytest.raises(urllib.error.HTTPError) as caught:
            urlopen(redirect + "?state=" + urllib.parse.quote(nasty) + "&code=nope", timeout=5)
        body = caught.value.read().decode()
        assert caught.value.code == 400
        assert nasty not in body
        assert "not started by Morning Brief" in body
        assert posted == []
        waiting = json.loads(urlopen(base + "/api/oauth/status?provider=google", timeout=5).read().decode())
        assert waiting["state"] == "waiting"
        done = urlopen(
            redirect + "?state=" + urllib.parse.quote(state) + "&code=auth-code-1",
            timeout=5,
        ).read().decode()
        assert "Signed in" in done
        assert "auth-code-1" not in done
        status = _poll(base, "google")
        assert status["state"] == "signed_in"
        assert status["email"] == GOOGLE_EMAIL
        status_blob = json.dumps(status)
        assert REFRESH not in status_blob
        assert ACCESS not in status_blob
        assert GOOGLE_SECRET not in status_blob
        assert "auth-code-1" not in status_blob
        assert len(posted) == 1
        form = urllib.parse.parse_qs(posted[0][1])
        assert form["code"] == ["auth-code-1"]
        assert form["code_verifier"][0]
        assert _challenge(form["code_verifier"][0]) == query["code_challenge"][0]
        assert form["client_secret"] == [GOOGLE_SECRET]
        assert form["redirect_uri"] == [redirect]
        saved = path.read_text(encoding="utf-8")
        assert GOOGLE_EMAIL in saved
        assert REFRESH not in saved
        assert GOOGLE_SECRET not in saved
        assert ACCESS not in saved
        assert keyring_store[("morning-brief", "BRIEF_GOOGLE_REFRESH_TOKEN")] == REFRESH
        signed_out = _post(base + "/api/oauth/signout", {"provider": "google"})
        assert signed_out["state"] == "signed_out"
        assert REFRESH not in json.dumps(signed_out)
        assert ("morning-brief", "BRIEF_GOOGLE_REFRESH_TOKEN") not in keyring_store
        from morning_brief.config import load_config

        assert load_config(path)["accounts"]["google"]["email"] == ""
    finally:
        cancel_sign_in(server.oauth_sessions)
        server.shutdown()
        server.server_close()


def test_microsoft_loopback_has_no_client_secret(keyring_store, monkeypatch, tmp_path):
    posted = []

    def fake(request, timeout=20):
        posted.append(request.data.decode())
        return _Body(
            _tokens(
                MICROSOFT_EMAIL,
                scope="openid email offline_access https://graph.microsoft.com/Mail.Read "
                "https://graph.microsoft.com/Calendars.Read",
            )
        )

    monkeypatch.setattr("morning_brief.oauth._urlopen", fake)
    path = tmp_path / "config.yaml"
    save_config(path, _cfg())
    sessions = {}
    try:
        started = begin_sign_in(
            "microsoft",
            _cfg(),
            path,
            headless=False,
            opener=lambda url: True,
            sessions=sessions,
            timeout=5,
        )
        query = urllib.parse.parse_qs(urllib.parse.urlparse(started["url"]).query)
        assert "login.microsoftonline.com/common/" in started["url"]
        assert "client_secret" not in started["url"]
        redirect = query["redirect_uri"][0]
        urlopen(redirect + "?state=" + urllib.parse.quote(query["state"][0]) + "&code=ms-code", timeout=5).read()
        status = _wait(path, "microsoft", sessions)
        assert status["state"] == "signed_in"
        assert status["email"] == MICROSOFT_EMAIL
        form = urllib.parse.parse_qs(posted[0])
        assert "client_secret" not in form
        assert _challenge(form["code_verifier"][0]) == query["code_challenge"][0]
        assert REFRESH not in json.dumps(status)
        assert keyring_store[("morning-brief", "BRIEF_MICROSOFT_REFRESH_TOKEN")] == REFRESH
    finally:
        cancel_sign_in(sessions)


def test_microsoft_device_code_when_no_browser(keyring_store, monkeypatch, tmp_path, capsys):
    calls = {"token": 0}
    slept = []

    def fake(request, timeout=20):
        if request.full_url.endswith("/devicecode"):
            fields = urllib.parse.parse_qs(request.data.decode())
            assert "client_secret" not in fields
            return _Body(
                {
                    "device_code": "device-secret-value",
                    "user_code": "ABCD-EFGH",
                    "verification_uri": "https://login.microsoftonline.com/common/oauth2/device",
                    "expires_in": 900,
                    "interval": 5,
                    "message": "Open https://login.microsoftonline.com/common/oauth2/device and enter ABCD-EFGH",
                }
            )
        calls["token"] += 1
        if calls["token"] == 1:
            raise _http_error(request.full_url, 400, {"error": "authorization_pending"})
        fields = urllib.parse.parse_qs(request.data.decode())
        assert fields["device_code"] == ["device-secret-value"]
        assert "client_secret" not in fields
        return _Body(
            _tokens(
                MICROSOFT_EMAIL,
                scope="openid email offline_access https://graph.microsoft.com/Mail.Read",
            )
        )

    monkeypatch.setattr("morning_brief.oauth._urlopen", fake)
    path = tmp_path / "config.yaml"
    save_config(path, _cfg())
    sessions = {}
    opened = []
    try:
        started = begin_sign_in(
            "microsoft",
            _cfg(),
            path,
            headless=True,
            opener=lambda url: opened.append(url) or True,
            sessions=sessions,
            timeout=5,
            pause=lambda seconds: slept.append(seconds),
        )
        assert opened == []
        assert started["mode"] == "device"
        if started["state"] == "waiting":
            assert started["user_code"] == "ABCD-EFGH"
        assert "device-secret-value" not in json.dumps(started)
        printed = capsys.readouterr().out
        assert "ABCD-EFGH" in printed
        assert "device-secret-value" not in printed
        status = _wait(path, "microsoft", sessions)
        assert status["state"] == "signed_in"
        assert slept == [5]
        assert keyring_store[("morning-brief", "BRIEF_MICROSOFT_REFRESH_TOKEN")] == REFRESH
    finally:
        cancel_sign_in(sessions)


def test_microsoft_device_code_when_the_browser_does_not_open(keyring_store, monkeypatch, tmp_path):
    def fake(request, timeout=20):
        if request.full_url.endswith("/devicecode"):
            return _Body(
                {
                    "device_code": "device-secret-value",
                    "user_code": "WXYZ-1234",
                    "verification_uri": "https://login.microsoftonline.com/common/oauth2/device",
                    "expires_in": 90,
                    "interval": 1,
                    "message": "Open the device page and enter WXYZ-1234",
                }
            )
        return _Body(_tokens(MICROSOFT_EMAIL, scope="openid email offline_access"))

    monkeypatch.setattr("morning_brief.oauth._urlopen", fake)
    path = tmp_path / "config.yaml"
    save_config(path, _cfg())
    sessions = {}
    opened = []
    try:
        started = begin_sign_in(
            "microsoft",
            _cfg(),
            path,
            headless=False,
            opener=lambda url: opened.append(url) or False,
            sessions=sessions,
            timeout=5,
            pause=lambda seconds: None,
        )
        assert opened
        assert "oauth2/v2.0/authorize" in opened[0]
        assert started["mode"] == "device"
        assert "device-secret-value" not in json.dumps(started)
        assert _wait(path, "microsoft", sessions)["email"] == MICROSOFT_EMAIL
    finally:
        cancel_sign_in(sessions)


def test_google_headless_prints_the_address(keyring_store, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(
        "morning_brief.oauth._urlopen",
        lambda request, timeout=20: _Body(_tokens(GOOGLE_EMAIL, scope="openid email")),
    )
    set_secret("BRIEF_GOOGLE_CLIENT_SECRET", GOOGLE_SECRET)
    path = tmp_path / "config.yaml"
    save_config(path, _cfg())
    sessions = {}
    opened = []
    try:
        started = begin_sign_in(
            "google",
            _cfg(),
            path,
            headless=True,
            opener=lambda url: opened.append(url) or True,
            sessions=sessions,
            timeout=5,
        )
        assert opened == []
        assert started["mode"] == "url"
        printed = capsys.readouterr().out
        assert started["url"] in printed
        assert GOOGLE_SECRET not in printed
        query = urllib.parse.parse_qs(urllib.parse.urlparse(started["url"]).query)
        urlopen(
            query["redirect_uri"][0] + "?state=" + urllib.parse.quote(query["state"][0]) + "&code=g-code",
            timeout=5,
        ).read()
        assert _wait(path, "google", sessions)["state"] == "signed_in"
    finally:
        cancel_sign_in(sessions)


def test_refresh_then_revoked_or_expired_token(keyring_store, monkeypatch):
    calls = {"n": 0}

    def fake(request, timeout=20):
        calls["n"] += 1
        form = urllib.parse.parse_qs(request.data.decode())
        assert form["refresh_token"] == [REFRESH]
        assert form["client_secret"] == [GOOGLE_SECRET]
        assert REFRESH not in request.full_url
        return _Body({"access_token": ACCESS, "expires_in": 3600, "token_type": "Bearer"})

    monkeypatch.setattr("morning_brief.oauth._urlopen", fake)
    cfg = _cfg()
    secret = _reader({"BRIEF_GOOGLE_REFRESH_TOKEN": REFRESH, "BRIEF_GOOGLE_CLIENT_SECRET": GOOGLE_SECRET})
    assert access_token("google", cfg, secret) == ACCESS
    assert access_token("google", cfg, secret) == ACCESS
    assert calls["n"] == 1

    def revoked(request, timeout=20):
        raise _http_error(
            request.full_url,
            400,
            {"error": "invalid_grant", "error_description": "Token has been expired or revoked."},
        )

    clear_access_cache()
    monkeypatch.setattr("morning_brief.oauth._urlopen", revoked)
    with pytest.raises(BriefError) as caught:
        access_token("google", cfg, secret)
    assert str(caught.value) == RECONNECT["google"]
    assert REFRESH not in str(caught.value)
    assert "expired or revoked" not in str(caught.value)

    def expired(request, timeout=20):
        raise _http_error(request.full_url, 401, {"error": "invalid_token"})

    monkeypatch.setattr("morning_brief.oauth._urlopen", expired)
    ms_secret = _reader({"BRIEF_MICROSOFT_REFRESH_TOKEN": REFRESH})
    with pytest.raises(BriefError) as caught:
        access_token("microsoft", cfg, ms_secret)
    assert str(caught.value) == RECONNECT["microsoft"]
    assert REFRESH not in str(caught.value)


def test_missing_refresh_does_not_call_the_network(monkeypatch):
    def fake(request, timeout=20):
        raise AssertionError("token endpoint should not be called")

    monkeypatch.setattr("morning_brief.oauth._urlopen", fake)
    cfg = _cfg()
    secret = _reader({"BRIEF_GOOGLE_CLIENT_SECRET": GOOGLE_SECRET})
    with pytest.raises(BriefError) as caught:
        access_token("google", cfg, secret)
    assert str(caught.value) == RECONNECT["google"]
    with pytest.raises(BriefError) as caught:
        access_token("google", cfg, lambda name: None)
    assert str(caught.value) == SECRET_MISSING


def test_sources_send_bearer_not_refresh_token(monkeypatch):
    clear_access_cache()
    token_calls = []

    def token_open(request, timeout=20):
        token_calls.append(request.data.decode())
        return _Body({"access_token": ACCESS, "expires_in": 3600, "token_type": "Bearer"})

    seen = []

    def api_open(request, timeout=30):
        seen.append((request.full_url, request.get_header("Authorization")))
        url = request.full_url
        if "gmail.googleapis.com" in url and url.endswith("/send"):
            return _Body({"id": "1"})
        if "gmail.googleapis.com" in url:
            return _Body({"messages": []})
        if "calendar/v3" in url:
            return _Body({"items": []})
        if "calendarView" in url:
            return _Body({"value": []})
        if "mailFolders" in url:
            return _Body({"value": []})
        if url.endswith("/sendMail"):
            return _Body({})
        raise AssertionError(url)

    monkeypatch.setattr("morning_brief.oauth._urlopen", token_open)
    monkeypatch.setattr("morning_brief.sources.http.urllib.request.urlopen", api_open)
    cfg = _cfg()
    cfg["accounts"]["google"]["send"] = True
    cfg["accounts"]["google"]["scopes"] = [
        "openid",
        "email",
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/calendar.readonly",
        GOOGLE_SEND_SCOPE,
    ]
    cfg["accounts"]["google"]["email"] = GOOGLE_EMAIL
    cfg["accounts"]["microsoft"]["email"] = MICROSOFT_EMAIL
    cfg["accounts"]["microsoft"]["scopes"] = [
        "offline_access",
        "https://graph.microsoft.com/Mail.Read",
        "https://graph.microsoft.com/Calendars.Read",
        "https://graph.microsoft.com/Mail.Send",
    ]
    cfg["recipient"] = GOOGLE_EMAIL
    secret = _reader(
        {
            "BRIEF_GOOGLE_REFRESH_TOKEN": REFRESH,
            "BRIEF_GOOGLE_CLIENT_SECRET": GOOGLE_SECRET,
            "BRIEF_MICROSOFT_REFRESH_TOKEN": REFRESH,
        }
    )
    now = datetime(2026, 12, 15, 8, 0, tzinfo=ZoneInfo("UTC"))
    calendar = dict(cfg["sources"]["calendar"])
    calendar["type"] = "google"
    gather_calendar(calendar, cfg, now, secret)
    mail = dict(cfg["sources"]["email"])
    mail["type"] = "gmail"
    gather_email(mail, cfg, now, secret)
    clear_access_cache()
    calendar["type"] = "microsoft"
    gather_calendar(calendar, cfg, now, secret)
    mail["type"] = "graph"
    gather_email(mail, cfg, now, secret)
    assert seen
    assert {auth for _, auth in seen} == {f"Bearer {ACCESS}"}
    assert all(REFRESH not in (auth or "") for _, auth in seen)
    assert any("gmail.googleapis.com" in url for url, _ in seen)
    assert any("calendar/v3" in url for url, _ in seen)
    assert any("calendarView" in url for url, _ in seen)
    assert any("mailFolders" in url for url, _ in seen)
    google_posts = [body for body in token_calls if "refresh_token=" + REFRESH in body and "client_secret=" in body]
    microsoft_posts = [body for body in token_calls if "client_secret" not in body]
    assert len(google_posts) == 1
    assert microsoft_posts

    cfg["delivery"]["method"] = "google"
    send_message(cfg, "Morning", "<p>Hello</p>", "Hello", secret=secret)
    send_urls = [url for url, _ in seen if url.endswith("/send")]
    assert send_urls == ["https://gmail.googleapis.com/gmail/v1/users/me/messages/send"]

    def forbidden(request, timeout=30):
        if request.full_url.endswith("/send"):
            raise _http_error(request.full_url, 403, {"error": "insufficientPermissions"})
        return api_open(request, timeout)

    monkeypatch.setattr("morning_brief.sources.http.urllib.request.urlopen", forbidden)
    with pytest.raises(BriefError) as caught:
        send_message(cfg, "Morning", "<p>Hello</p>", "Hello", secret=secret)
    assert str(caught.value) == "Reconnect your Google account in the wizard and allow sending."
    assert REFRESH not in str(caught.value)

    cfg["accounts"]["google"]["scopes"] = ["https://www.googleapis.com/auth/gmail.readonly"]
    with pytest.raises(BriefError) as caught:
        send_message(cfg, "Morning", "<p>Hello</p>", "Hello", secret=secret)
    assert str(caught.value) == "Reconnect your Google account in the wizard and allow sending."


def test_doctor_and_daily_run_report_reconnect(keyring_store, monkeypatch, tmp_path, capsys):
    def revoked(request, timeout=20):
        raise _http_error(request.full_url, 400, {"error": "invalid_grant"})

    monkeypatch.setattr("morning_brief.oauth._urlopen", revoked)
    monkeypatch.setenv("MORNING_BRIEF_HOME", str(tmp_path))
    set_secret("BRIEF_GOOGLE_CLIENT_SECRET", GOOGLE_SECRET)
    set_secret("BRIEF_GOOGLE_REFRESH_TOKEN", REFRESH)
    cfg = _cfg()
    cfg["sources"]["calendar"]["type"] = "google"
    path = tmp_path / "config.yaml"
    save_config(path, cfg)
    report = run_doctor(cfg, home=tmp_path, config_path=path, offline=False)
    calendar = next(check for check in report["checks"] if check["id"] == "source_calendar")
    assert calendar["severity"] == "error"
    assert calendar["summary"] == RECONNECT["google"]
    assert "Reconnect" in calendar["fix"]
    rendered = json.dumps(report)
    assert REFRESH not in rendered
    assert GOOGLE_SECRET not in rendered

    code = main(["--config", str(path), "run", "--dry-run"])
    assert code == 1
    output = capsys.readouterr().out
    assert RECONNECT["google"] in output
    assert REFRESH not in output
    html = (tmp_path / "archive").as_posix()
    copies = list((tmp_path / "archive").glob("brief-*.html"))
    assert copies
    text = copies[0].read_text(encoding="utf-8")
    assert RECONNECT["google"] in text
    assert REFRESH not in text
    log = (tmp_path / "brief.log").read_text(encoding="utf-8")
    assert RECONNECT["google"] in log
    assert REFRESH not in log
    assert html


def test_offline_doctor_reports_a_missing_refresh_token(keyring_store, monkeypatch, tmp_path):
    def fake(request, timeout=20):
        raise AssertionError("offline doctor should not refresh")

    monkeypatch.setattr("morning_brief.oauth._urlopen", fake)
    set_secret("BRIEF_GOOGLE_CLIENT_SECRET", GOOGLE_SECRET)
    cfg = _cfg()
    cfg["sources"]["email"]["type"] = "gmail"
    report = run_doctor(cfg, home=tmp_path, config_path=tmp_path / "config.yaml", offline=True)
    email = next(check for check in report["checks"] if check["id"] == "source_email")
    assert email["summary"] == RECONNECT["google"]
    assert report["ok"] is False


def _reader(values: dict):
    def secret(name):
        return values.get(name)

    return secret


def _post(url: str, payload: dict) -> dict:
    request = Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    return json.loads(urlopen(request, timeout=5).read().decode())


def _poll(base: str, provider: str) -> dict:
    deadline = time.monotonic() + 3
    last = {}
    while time.monotonic() < deadline:
        last = json.loads(urlopen(base + "/api/oauth/status?provider=" + provider, timeout=2).read().decode())
        if last["state"] in {"signed_in", "error"}:
            return last
        time.sleep(0.02)
    return last


def _wait(path, provider: str, sessions: dict) -> dict:
    from morning_brief.config import load_config

    deadline = time.monotonic() + 3
    last = {}
    while time.monotonic() < deadline:
        last = status_for(provider, load_config(path), get_secret, sessions)
        if last["state"] in {"signed_in", "error"}:
            return last
        time.sleep(0.02)
    return last
