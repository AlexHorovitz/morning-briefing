"""OAuth sign-in for Google and Microsoft.

The owner supplies their own client ID. Refresh tokens stay in the OS keychain.
Access tokens are refreshed in memory and are never written to config or logs.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from morning_brief.config import save_config
from morning_brief.errors import BriefError
from morning_brief.secrets import get_secret, set_secret

_urlopen = urllib.request.urlopen

GOOGLE = "google"
MICROSOFT = "microsoft"
GEMINI = "gemini"
AZURE = "azure"
GOOGLE_CLIENT_SECRET = "BRIEF_GOOGLE_CLIENT_SECRET"
GOOGLE_REFRESH = "BRIEF_GOOGLE_REFRESH_TOKEN"
MICROSOFT_REFRESH = "BRIEF_MICROSOFT_REFRESH_TOKEN"
GEMINI_REFRESH = "BRIEF_GEMINI_REFRESH_TOKEN"
AZURE_REFRESH = "BRIEF_AZURE_OPENAI_REFRESH_TOKEN"

RECONNECT = {
    GOOGLE: "Reconnect your Google account in the wizard.",
    MICROSOFT: "Reconnect your Microsoft account in the wizard.",
    GEMINI: "Reconnect your Google account for Gemini in the wizard.",
    AZURE: "Reconnect your Microsoft account for Azure OpenAI in the wizard.",
}
RECONNECT_SEND = {
    GOOGLE: "Reconnect your Google account in the wizard and allow sending.",
    MICROSOFT: "Reconnect your Microsoft account in the wizard and allow sending.",
}
SETUP = {
    GOOGLE: "Add your Google OAuth client ID in the wizard, then sign in.",
    MICROSOFT: "Add your Microsoft OAuth client ID in the wizard, then sign in.",
}
SECRET_MISSING = "Save the Google client secret in the wizard. It stays in the keychain."
UNREACHABLE = "The sign-in service could not be reached."

GOOGLE_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
MICROSOFT_SEND_SCOPE = "https://graph.microsoft.com/Mail.Send"
GEMINI_SCOPE = "https://www.googleapis.com/auth/generative-language"
AZURE_SCOPE = "https://cognitiveservices.azure.com/.default"
_GOOGLE_READ = (
    "openid",
    "email",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
)
_MICROSOFT_READ = (
    "openid",
    "email",
    "offline_access",
    "https://graph.microsoft.com/Mail.Read",
    "https://graph.microsoft.com/Calendars.Read",
)
# generative-language is the Gemini API scope. cloud-platform is not requested:
# Google's OAuth quickstart pairs it with the retriever sample, and it grants every Cloud API.
_GEMINI_SCOPES = (
    "openid",
    "email",
    GEMINI_SCOPE,
)
_AZURE_SCOPES = (
    "openid",
    "email",
    "offline_access",
    AZURE_SCOPE,
)
_TENANT = (
    r"^(common|organizations|consumers|"
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$"
)
_LOUD_PREFIXES = (
    "Reconnect your ",
    "Add your ",
    "Save the Google client secret",
    UNREACHABLE,
)

_cache_lock = threading.Lock()
_cache: dict[str, tuple[float, str]] = {}


class TokenHTTPError(Exception):
    def __init__(self, status: int, error: str):
        super().__init__(error or f"http_{status}")
        self.status = status
        self.error = error


def normalize_provider(value: str) -> str:
    name = (value or "").strip().lower()
    if name not in {GOOGLE, MICROSOFT, GEMINI, AZURE}:
        raise BriefError("Choose Google, Microsoft, Gemini, or Azure OpenAI.")
    return name


def _google_family(provider: str) -> bool:
    return provider in {GOOGLE, GEMINI}


def _microsoft_family(provider: str) -> bool:
    return provider in {MICROSOFT, AZURE}


def _setup_key(provider: str) -> str:
    if provider == GEMINI:
        return GOOGLE
    if provider == AZURE:
        return MICROSOFT
    return provider


def reconnect_message(provider: str) -> str:
    return RECONNECT[normalize_provider(provider)]


def reconnect_send_message(provider: str) -> str:
    return RECONNECT_SEND[normalize_provider(provider)]


def is_account_error(message: str) -> bool:
    text = message or ""
    return text.startswith(_LOUD_PREFIXES)


def provider_for_source(name: str, settings: dict) -> str | None:
    kind = (settings.get("type") or "").lower()
    if name == "calendar" and kind == GOOGLE:
        return GOOGLE
    if name == "calendar" and kind == MICROSOFT:
        return MICROSOFT
    if name == "email" and kind == "gmail":
        return GOOGLE
    if name == "email" and kind in {"graph", "microsoft"}:
        return MICROSOFT
    return None


def refresh_name(provider: str) -> str:
    return {
        GOOGLE: GOOGLE_REFRESH,
        GEMINI: GEMINI_REFRESH,
        MICROSOFT: MICROSOFT_REFRESH,
        AZURE: AZURE_REFRESH,
    }[normalize_provider(provider)]


def make_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def clear_access_cache() -> None:
    with _cache_lock:
        _cache.clear()


def wants_send(cfg: dict, provider: str) -> bool:
    provider = normalize_provider(provider)
    if provider in {GEMINI, AZURE}:
        return False
    account = _account(cfg, provider)
    method = ((cfg.get("delivery") or {}).get("method") or "").lower()
    return bool(account.get("send")) or method == provider


def scopes_for(cfg: dict, provider: str) -> list[str]:
    provider = normalize_provider(provider)
    if provider == GEMINI:
        return list(_GEMINI_SCOPES)
    if provider == AZURE:
        return list(_AZURE_SCOPES)
    if provider == GOOGLE:
        scopes = list(_GOOGLE_READ)
        if wants_send(cfg, provider):
            scopes.append(GOOGLE_SEND_SCOPE)
        return scopes
    scopes = list(_MICROSOFT_READ)
    if wants_send(cfg, provider):
        scopes.append(MICROSOFT_SEND_SCOPE)
    return scopes


def has_send_scope(cfg: dict, provider: str) -> bool:
    provider = normalize_provider(provider)
    scopes = [str(item) for item in (_account(cfg, provider).get("scopes") or [])]
    if not scopes:
        return True
    needed = GOOGLE_SEND_SCOPE if provider == GOOGLE else MICROSOFT_SEND_SCOPE
    return needed in scopes


def account_problem(cfg: dict, provider: str, secret) -> str | None:
    """Return a setup or reconnect sentence, without calling the network."""
    provider = normalize_provider(provider)
    try:
        _require_client(cfg, provider, secret)
    except BriefError as exc:
        return str(exc)
    if not (secret(refresh_name(provider)) or "").strip():
        return reconnect_message(provider)
    return None


def delivery_problem(cfg: dict, secret) -> str | None:
    method = ((cfg.get("delivery") or {}).get("method") or "smtp").lower()
    if method not in {GOOGLE, MICROSOFT}:
        return None
    problem = account_problem(cfg, method, secret)
    if problem:
        return problem
    if not has_send_scope(cfg, method):
        return reconnect_send_message(method)
    email = str(_account(cfg, method).get("email") or "")
    if "@" not in email:
        return reconnect_message(method)
    return None


def access_token(provider: str, cfg: dict, secret) -> str:
    """Refresh and return a bearer token. Failures name the wizard, never the token."""
    provider = normalize_provider(provider)
    problem = account_problem(cfg, provider, secret)
    if problem:
        raise BriefError(problem)
    refresh = (secret(refresh_name(provider)) or "").strip()
    cached = _cached(provider, refresh)
    if cached:
        return cached
    account = _client_account(cfg, provider)
    client_id = _client_id(str(account.get("client_id") or ""), _setup_key(provider))
    tenant = _tenant(str(account.get("tenant") or "common")) if _microsoft_family(provider) else "common"
    fields = {
        "grant_type": "refresh_token",
        "refresh_token": refresh,
        "client_id": client_id,
    }
    if _google_family(provider):
        fields["client_secret"] = (secret(GOOGLE_CLIENT_SECRET) or "").strip()
    else:
        fields["scope"] = " ".join(scopes_for(cfg, provider))
    try:
        payload = post_form(token_endpoint(provider, tenant), fields)
    except TokenHTTPError as exc:
        _drop_cache(provider, refresh)
        raise BriefError(reconnect_message(provider)) from exc
    except BriefError:
        _drop_cache(provider, refresh)
        raise
    token = str(payload.get("access_token") or "").strip()
    if not token:
        raise BriefError(reconnect_message(provider))
    rotated = str(payload.get("refresh_token") or "").strip()
    if rotated and rotated != refresh:
        set_secret(refresh_name(provider), rotated)
        refresh = rotated
    _store_cache(provider, refresh, token, payload.get("expires_in"))
    return token


def prepare_send(cfg: dict, secret, provider: str) -> str:
    provider = normalize_provider(provider)
    problem = delivery_problem(cfg, secret)
    if problem:
        raise BriefError(problem)
    return access_token(provider, cfg, secret)


def authorization_url(
    *,
    provider: str,
    client_id: str,
    redirect: str,
    state: str,
    challenge: str,
    scopes: list[str],
    tenant: str = "common",
    send: bool = False,
) -> str:
    provider = normalize_provider(provider)
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect,
        "scope": " ".join(scopes),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if _google_family(provider):
        params["access_type"] = "offline"
        params["prompt"] = "consent"
        if send:
            params["include_granted_scopes"] = "true"
        base = "https://accounts.google.com/o/oauth2/v2/auth"
    else:
        params["prompt"] = "select_account"
        base = f"https://login.microsoftonline.com/{_tenant(tenant)}/oauth2/v2.0/authorize"
    return base + "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def token_endpoint(provider: str, tenant: str = "common") -> str:
    if _google_family(normalize_provider(provider)):
        return "https://oauth2.googleapis.com/token"
    return f"https://login.microsoftonline.com/{_tenant(tenant)}/oauth2/v2.0/token"


def open_system_browser(url: str) -> bool:
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def begin_sign_in(
    provider: str,
    cfg: dict,
    config_path: Path,
    *,
    headless: bool = False,
    opener=None,
    sessions: dict | None = None,
    timeout: int = 180,
    pause=None,
) -> dict:
    provider = normalize_provider(provider)
    _require_client(cfg, provider, get_secret)
    if sessions is None:
        raise BriefError("Sign-in needs a session.")
    opener = opener or open_system_browser
    pause = pause or time.sleep
    flow = _Flow(provider)
    previous = sessions.get(provider)
    sessions[provider] = flow
    if previous is not None:
        previous.cancel()
    scopes = scopes_for(cfg, provider)
    account = _client_account(cfg, provider)
    client_id = _client_id(str(account.get("client_id") or ""), _setup_key(provider))
    tenant = _tenant(str(account.get("tenant") or "common")) if _microsoft_family(provider) else "common"
    if _microsoft_family(provider) and headless:
        _begin_device(flow, config_path, client_id, tenant, scopes, timeout, pause)
        return flow.public()
    state = secrets.token_urlsafe(32)
    verifier, challenge = make_pkce()
    waiter = _CallbackWaiter(state)
    flow._waiter = waiter
    redirect = f"http://127.0.0.1:{waiter.port}/callback"
    url = authorization_url(
        provider=provider,
        client_id=client_id,
        redirect=redirect,
        state=state,
        challenge=challenge,
        scopes=scopes,
        tenant=tenant,
        send=wants_send(cfg, provider),
    )
    flow.url = url
    opened = False
    if not headless:
        try:
            opened = bool(opener(url))
        except Exception:
            opened = False
    if not opened and _microsoft_family(provider):
        waiter.close()
        flow._waiter = None
        _begin_device(flow, config_path, client_id, tenant, scopes, timeout, pause)
        return flow.public()
    if opened:
        flow.mode = "browser"
        flow.message = "Finish sign-in in the browser window, then come back here."
    else:
        flow.mode = "url"
        flow.message = "No browser opened. Open the address below on this computer to sign in."
        label = "Gemini" if provider == GEMINI else "Google"
        print(f"Open this {label} sign-in address in a browser on this computer:")
        print(url)
    thread = threading.Thread(
        target=_await_code,
        kwargs={
            "flow": flow,
            "waiter": waiter,
            "cfg": cfg,
            "config_path": Path(config_path),
            "client_id": client_id,
            "tenant": tenant,
            "redirect": redirect,
            "verifier": verifier,
            "scopes": scopes,
            "timeout": timeout,
        },
        daemon=True,
        name=f"morning-brief-oauth-{provider}",
    )
    thread.start()
    return flow.public()


def sign_out(provider: str, config_path: Path, sessions: dict | None = None) -> dict:
    provider = normalize_provider(provider)
    flow = (sessions or {}).get(provider)
    if flow is not None:
        flow.cancel()
    name = refresh_name(provider)
    set_secret(name, "")
    clear_access_cache()
    if os.environ.get(name):
        return {
            "ok": True,
            "provider": provider,
            "state": "signed_in",
            "mode": "",
            "url": "",
            "user_code": "",
            "email": str(_account_from_disk(config_path, provider).get("email") or ""),
            "message": f"Unset {name} in the environment to sign out. The keychain copy was removed.",
        }
    save_config(Path(config_path), {"accounts": {provider: {"email": "", "scopes": []}}})
    return {
        "ok": True,
        "provider": provider,
        "state": "signed_out",
        "mode": "",
        "url": "",
        "user_code": "",
        "email": "",
        "message": "Signed out.",
    }


def status_for(provider: str, cfg: dict, secret, sessions: dict | None) -> dict:
    provider = normalize_provider(provider)
    flow = (sessions or {}).get(provider)
    if flow is not None and flow.snapshot_state() == "waiting":
        return flow.public()
    if (secret(refresh_name(provider)) or "").strip():
        email = str(_account(cfg, provider).get("email") or "")
        # The status handler may have loaded config before this sign-in
        # finished writing the email. The flow already has that address.
        if not email and flow is not None and flow.snapshot_state() == "signed_in":
            email = str(flow.public().get("email") or "")
        return {
            "ok": True,
            "provider": provider,
            "state": "signed_in",
            "mode": "",
            "url": "",
            "user_code": "",
            "email": email,
            "message": f"Signed in as {email}." if email else "Signed in.",
        }
    if flow is not None and flow.snapshot_state() == "error":
        return flow.public()
    return {
        "ok": True,
        "provider": provider,
        "state": "idle",
        "mode": "",
        "url": "",
        "user_code": "",
        "email": "",
        "message": "",
    }


def cancel_sign_in(sessions: dict | None) -> None:
    for flow in list((sessions or {}).values()):
        flow.cancel()


def post_form(url: str, fields: dict, timeout: int = 20) -> dict:
    data = urllib.parse.urlencode(fields).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with _urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        payload = _json_dict(exc.read())
        raise TokenHTTPError(exc.code, str(payload.get("error") or "")) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BriefError(UNREACHABLE) from exc
    return _json_dict(raw)


def email_from_id_token(token: str) -> str:
    if not token or token.count(".") < 2:
        return ""
    payload = token.split(".")[1]
    pad = "=" * (-len(payload) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(payload + pad))
    except (json.JSONDecodeError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    email = str(data.get("email") or data.get("preferred_username") or data.get("upn") or "")
    if "@" not in email or any(mark in email for mark in " ,;\n\r"):
        return ""
    return email[:254]


class _Flow:
    def __init__(self, provider: str):
        self.provider = provider
        self.lock = threading.Lock()
        self.state = "waiting"
        self.mode = ""
        self.url = ""
        self.message = ""
        self.user_code = ""
        self.email = ""
        self.cancelled = False
        self._waiter: _CallbackWaiter | None = None

    def snapshot_state(self) -> str:
        with self.lock:
            return self.state

    def public(self) -> dict:
        with self.lock:
            return {
                "ok": self.state != "error",
                "provider": self.provider,
                "state": self.state,
                "mode": self.mode,
                "url": self.url,
                "message": self.message,
                "user_code": self.user_code,
                "email": self.email,
            }

    def fail(self, message: str) -> None:
        with self.lock:
            if self.cancelled:
                return
            self.state = "error"
            self.message = message
            self.user_code = ""

    def succeed(self, email: str) -> None:
        with self.lock:
            if self.cancelled:
                return
            self.state = "signed_in"
            self.email = email
            self.user_code = ""
            self.message = f"Signed in as {email}." if email else "Signed in."

    def is_cancelled(self) -> bool:
        with self.lock:
            return self.cancelled

    def cancel(self) -> None:
        with self.lock:
            self.cancelled = True
            if self.state in {"waiting", "storing"}:
                self.state = "idle"
                self.message = ""
                self.user_code = ""
            waiter = self._waiter
        if waiter is not None:
            waiter.cancel()


class _CallbackServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, waiter: _CallbackWaiter):
        self.waiter = waiter
        super().__init__(("127.0.0.1", 0), _CallbackHandler)


class _CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.waiter.handle(self)

    def log_message(self, fmt, *args):
        return


class _CallbackWaiter:
    def __init__(self, expected_state: str):
        self.expected_state = expected_state
        self.event = threading.Event()
        self.code = ""
        self.error = ""
        self._closed = False
        self.server = _CallbackServer(self)
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def handle(self, request: BaseHTTPRequestHandler) -> None:
        parsed = urllib.parse.urlparse(request.path)
        if parsed.path != "/callback":
            _reply(request, 404, "Not found.")
            return
        query = urllib.parse.parse_qs(parsed.query)
        state = (query.get("state") or [""])[0]
        if not _states_match(state, self.expected_state):
            _reply(
                request,
                400,
                "This sign-in link was not started by Morning Brief. Close this window and try again from the wizard.",
            )
            return
        if (query.get("error") or [""])[0]:
            self.error = "Sign-in was cancelled. You can close this window."
            _reply(request, 200, "Sign-in was cancelled. You can close this window and return to Morning Brief.")
            self.event.set()
            return
        code = (query.get("code") or [""])[0]
        if not code or len(code) > 2048:
            self.error = "Sign-in did not finish. You can close this window."
            _reply(request, 400, "Sign-in did not finish. Close this window and try again from the wizard.")
            self.event.set()
            return
        self.code = code
        _reply(request, 200, "Signed in. You can close this window and return to Morning Brief.")
        self.event.set()

    def cancel(self) -> None:
        self.event.set()
        self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.server.shutdown()
        except Exception:
            pass
        try:
            self.server.server_close()
        except Exception:
            pass


def _await_code(
    *,
    flow: _Flow,
    waiter: _CallbackWaiter,
    cfg: dict,
    config_path: Path,
    client_id: str,
    tenant: str,
    redirect: str,
    verifier: str,
    scopes: list[str],
    timeout: int,
) -> None:
    try:
        if not waiter.event.wait(timeout):
            if not flow.is_cancelled():
                flow.fail("Sign-in timed out. Start it again from the wizard.")
            return
        if flow.is_cancelled():
            return
        if waiter.error or not waiter.code:
            flow.fail(waiter.error or "Sign-in did not finish. Start it again from the wizard.")
            return
        fields = {
            "grant_type": "authorization_code",
            "code": waiter.code,
            "client_id": client_id,
            "redirect_uri": redirect,
            "code_verifier": verifier,
        }
        if _google_family(flow.provider):
            secret_value = (get_secret(GOOGLE_CLIENT_SECRET) or "").strip()
            if not secret_value:
                flow.fail(SECRET_MISSING)
                return
            fields["client_secret"] = secret_value
        else:
            fields["scope"] = " ".join(scopes)
        try:
            payload = post_form(token_endpoint(flow.provider, tenant), fields)
        except TokenHTTPError:
            flow.fail(reconnect_message(flow.provider))
            return
        except BriefError as exc:
            flow.fail(str(exc))
            return
        if flow.is_cancelled():
            return
        try:
            email = _store_tokens(flow.provider, payload, scopes, config_path)
        except BriefError as exc:
            flow.fail(str(exc))
            return
        flow.succeed(email)
    finally:
        waiter.close()


def _begin_device(flow, config_path, client_id, tenant, scopes, timeout, pause) -> None:
    try:
        payload = post_form(
            f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/devicecode",
            {"client_id": client_id, "scope": " ".join(scopes)},
        )
    except TokenHTTPError:
        flow.fail(reconnect_message(flow.provider))
        return
    except BriefError as exc:
        flow.fail(str(exc))
        return
    device_code = str(payload.get("device_code") or "")
    user_code = str(payload.get("user_code") or "")
    uri = str(payload.get("verification_uri") or payload.get("verification_url") or "")
    if not device_code or not user_code or not uri:
        flow.fail("Microsoft did not return a sign-in code. Try again from the wizard.")
        return
    message = str(payload.get("message") or "")
    if device_code in message or not message:
        message = f"Open {uri} and enter the code {user_code}."
    print(message)
    flow.mode = "device"
    flow.url = uri
    flow.user_code = user_code
    flow.message = message
    try:
        interval = max(int(payload.get("interval") or 5), 1)
    except (TypeError, ValueError):
        interval = 5
    try:
        expires = int(payload.get("expires_in") or timeout)
    except (TypeError, ValueError):
        expires = timeout
    thread = threading.Thread(
        target=_poll_device,
        kwargs={
            "flow": flow,
            "config_path": Path(config_path),
            "client_id": client_id,
            "tenant": tenant,
            "scopes": scopes,
            "device_code": device_code,
            "interval": interval,
            "deadline": time.monotonic() + min(max(expires, 1), timeout),
            "pause": pause,
        },
        daemon=True,
        name=f"morning-brief-oauth-{flow.provider}-device",
    )
    thread.start()


def _poll_device(
    *,
    flow: _Flow,
    config_path: Path,
    client_id: str,
    tenant: str,
    scopes: list[str],
    device_code: str,
    interval: int,
    deadline: float,
    pause,
) -> None:
    url = token_endpoint(flow.provider, tenant)
    wait = interval
    while time.monotonic() < deadline:
        if flow.is_cancelled():
            return
        try:
            payload = post_form(
                url,
                {
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    "client_id": client_id,
                    "device_code": device_code,
                },
            )
        except TokenHTTPError as exc:
            if exc.error == "authorization_pending":
                pause(wait)
                continue
            if exc.error == "slow_down":
                wait += 5
                pause(wait)
                continue
            if exc.error in {"access_denied", "authorization_declined"}:
                flow.fail("Sign-in was cancelled. Start it again from the wizard.")
                return
            flow.fail(reconnect_message(flow.provider))
            return
        except BriefError as exc:
            flow.fail(str(exc))
            return
        if flow.is_cancelled():
            return
        try:
            email = _store_tokens(flow.provider, payload, scopes, config_path)
        except BriefError as exc:
            flow.fail(str(exc))
            return
        flow.succeed(email)
        return
    if not flow.is_cancelled():
        flow.fail("Sign-in timed out. Start it again from the wizard.")


def _store_tokens(provider: str, payload: dict, scopes: list[str], config_path: Path) -> str:
    refresh = str(payload.get("refresh_token") or "").strip()
    access = str(payload.get("access_token") or "").strip()
    if not refresh or not access or len(refresh) > 4096:
        raise BriefError(reconnect_message(provider))
    set_secret(refresh_name(provider), refresh)
    granted = [part for part in str(payload.get("scope") or "").split() if part]
    if not granted:
        granted = list(scopes)
    email = email_from_id_token(str(payload.get("id_token") or ""))
    if not email and provider != AZURE:
        try:
            email = _profile_email(provider, access)
        except BriefError:
            email = ""
    if "@" not in email or any(mark in email for mark in " ,;\n\r"):
        email = ""
    try:
        save_config(Path(config_path), {"accounts": {provider: {"email": email, "scopes": granted}}})
    except BriefError:
        set_secret(refresh_name(provider), "")
        raise BriefError("Could not save the account. Press Sign in again.") from None
    clear_access_cache()
    return email


def _profile_email(provider: str, access: str) -> str:
    from morning_brief.sources.http import request_json

    if provider in {GOOGLE, GEMINI}:
        data = request_json(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access}", "Accept": "application/json"},
        )
        return str(data.get("email") or "")
    data = request_json(
        "https://graph.microsoft.com/v1.0/me?$select=mail,userPrincipalName",
        headers={"Authorization": f"Bearer {access}", "Accept": "application/json"},
    )
    return str(data.get("mail") or data.get("userPrincipalName") or "")


def _require_client(cfg: dict, provider: str, secret) -> None:
    account = _client_account(cfg, provider)
    _client_id(str(account.get("client_id") or ""), _setup_key(provider))
    if _microsoft_family(provider):
        _tenant(str(account.get("tenant") or "common"))
        return
    if not (secret(GOOGLE_CLIENT_SECRET) or "").strip():
        raise BriefError(SECRET_MISSING)


def _client_account(cfg: dict, provider: str) -> dict:
    """Client id lives on the Google or Microsoft account, including for model sign-in."""
    if provider == GEMINI:
        return _account(cfg, GOOGLE)
    if provider == AZURE:
        return _account(cfg, MICROSOFT)
    return _account(cfg, provider)


def _client_id(value: str, provider: str) -> str:
    text = (value or "").strip()
    if not text or len(text) > 200 or any(ch.isspace() for ch in text) or any(ch in text for ch in "\"'<>&"):
        raise BriefError(SETUP[provider])
    return text


def _tenant(value: str) -> str:
    import re

    text = (value or "common").strip()
    if not re.fullmatch(_TENANT, text):
        raise BriefError("Microsoft tenant must be common, organizations, consumers, or a directory id.")
    return text


def _account(cfg: dict, provider: str) -> dict:
    accounts = cfg.get("accounts") or {}
    account = accounts.get(provider) or {}
    return account if isinstance(account, dict) else {}


def _account_from_disk(config_path: Path, provider: str) -> dict:
    from morning_brief.config import load_config

    try:
        cfg = load_config(Path(config_path))
    except BriefError:
        return {}
    return _account(cfg, provider)


def _states_match(got: str, expected: str) -> bool:
    if len(got) != len(expected):
        return False
    return secrets.compare_digest(got, expected)


def _reply(handler: BaseHTTPRequestHandler, status: int, text: str) -> None:
    body = (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>Morning Brief</title></head>"
        f"<body><p>{html.escape(text)}</p></body></html>"
    ).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)
    handler.wfile.flush()


def _json_dict(raw: bytes) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _cache_key(provider: str, refresh: str) -> str:
    digest = hashlib.sha256(refresh.encode("utf-8")).hexdigest()[:16]
    return f"{provider}:{digest}"


def _cached(provider: str, refresh: str) -> str:
    key = _cache_key(provider, refresh)
    with _cache_lock:
        item = _cache.get(key)
        if not item:
            return ""
        expires, token = item
        if expires <= time.monotonic():
            _cache.pop(key, None)
            return ""
        return token


def _store_cache(provider: str, refresh: str, token: str, expires_in) -> None:
    try:
        seconds = int(expires_in or 0)
    except (TypeError, ValueError):
        seconds = 0
    if seconds <= 120 or not token:
        return
    with _cache_lock:
        _cache[_cache_key(provider, refresh)] = (time.monotonic() + seconds - 60, token)


def _drop_cache(provider: str, refresh: str) -> None:
    with _cache_lock:
        _cache.pop(_cache_key(provider, refresh), None)
