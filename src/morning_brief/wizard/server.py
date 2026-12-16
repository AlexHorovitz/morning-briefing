"""Local web wizard. Bind address is loopback, and secrets are never echoed."""

from __future__ import annotations

import json
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from morning_brief import __version__
from morning_brief.config import guess_timezone, load_config, save_config
from morning_brief.doctor import run_doctor
from morning_brief.errors import BriefError
from morning_brief.paths import archive_dir, data_home, display_path, log_file, state_dir
from morning_brief.pipeline import build_brief, execute, local_now
from morning_brief.runlog import tail
from morning_brief.schedule import (
    describe_fire,
    detect_platform,
    install_schedule,
    job_argv,
    remove_schedule,
    schedule_installed,
)
from morning_brief.secrets import get_secret, set_secret, status_map

STATIC = Path(__file__).resolve().parent / "static"
MAX_BODY = 256_000
_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/static/app.css": ("app.css", "text/css; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


class WizardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, config_path: Path):
        self.config_path = Path(config_path)
        self.oauth_sessions = {}
        self.headless = False
        super().__init__(address, WizardHandler)


class WizardHandler(BaseHTTPRequestHandler):
    server_version = "MorningBrief"
    protocol_version = "HTTP/1.0"

    def do_GET(self):
        if not self._local():
            self._json(403, {"ok": False, "error": "The wizard is only available on this computer."})
            return
        path = urlparse(self.path).path
        if path in _FILES:
            self._static(*_FILES[path])
            return
        if path == "/api/bootstrap":
            self._bootstrap()
            return
        if path == "/api/doctor":
            self._doctor()
            return
        if path == "/api/logs":
            self._logs()
            return
        if path == "/api/history":
            self._history()
            return
        if path == "/api/archive":
            self._archive()
            return
        if path == "/api/models":
            try:
                self._models_get()
            except BriefError as exc:
                self._json(400, {"ok": False, "error": str(exc)})
            except Exception:
                self._json(500, {"ok": False, "error": "Something went wrong. Run brief doctor for details."})
            return
        if path == "/api/oauth/status":
            try:
                self._oauth_status()
            except BriefError as exc:
                self._json(400, {"ok": False, "error": str(exc)})
            except Exception:
                self._json(500, {"ok": False, "error": "Something went wrong. Run brief doctor for details."})
            return
        self._json(404, {"ok": False, "error": "Not found."})

    def do_POST(self):
        if not self._local():
            self._json(403, {"ok": False, "error": "The wizard is only available on this computer."})
            return
        path = urlparse(self.path).path
        try:
            body = self._body()
        except BriefError as exc:
            self._json(400, {"ok": False, "error": str(exc)})
            return
        routes = {
            "/api/config": self._save_config,
            "/api/secret": self._save_secret,
            "/api/test/llm": self._test_llm,
            "/api/models": self._models,
            "/api/test/source": self._test_source,
            "/api/preview": self._preview,
            "/api/send-test": self._send_test,
            "/api/run": self._run,
            "/api/schedule": self._schedule,
            "/api/oauth/start": self._oauth_start,
            "/api/oauth/signout": self._oauth_signout,
            "/api/open": self._open_link,
        }
        handler = routes.get(path)
        if handler is None:
            self._json(404, {"ok": False, "error": "Not found."})
            return
        try:
            handler(body)
        except BriefError as exc:
            self._json(400, {"ok": False, "error": str(exc)})
        except Exception:
            self._json(500, {"ok": False, "error": "Something went wrong. Run brief doctor for details."})

    def log_message(self, fmt, *args):
        return

    def _local(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0].strip("[]").lower()
        if host not in {"127.0.0.1", "localhost", "::1"}:
            return False
        origin = self.headers.get("Origin")
        if origin and not origin.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]")):
            return False
        return True

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise BriefError("That request is too large.")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError as exc:
            raise BriefError("The request was not valid JSON.") from exc
        if not isinstance(data, dict):
            raise BriefError("The request must be a JSON object.")
        return data

    def _config(self) -> dict:
        return load_config(self.server.config_path)

    def _home(self) -> Path:
        return data_home(self.server.config_path)

    def _bootstrap(self):
        cfg = self._config()
        self._json(
            200,
            {
                "ok": True,
                "version": __version__,
                "config": cfg,
                "secrets": status_map(),
                "timezone_guess": guess_timezone(),
                "config_path": display_path(self.server.config_path),
                "home": str(self._home()),
                "scheduled": _safe_scheduled(self._home()),
                "schedule_text": describe_fire(cfg),
            },
        )

    def _save_config(self, body: dict):
        incoming = body.get("config")
        if not isinstance(incoming, dict):
            raise BriefError("Send the settings as a config object.")
        saved = save_config(self.server.config_path, incoming)
        self._json(200, {"ok": True, "config": saved})

    def _save_secret(self, body: dict):
        name = str(body.get("name") or "")
        value = str(body.get("value") or "")
        if len(value) > 8000:
            raise BriefError("That value is too long.")
        where = set_secret(name, value.strip())
        self._json(200, {"ok": True, "name": name, "stored": where})

    def _test_llm(self, _body: dict):
        from morning_brief.llm import test_model

        summary = test_model(self._config(), secret=get_secret)
        self._json(200, {"ok": True, "message": summary})

    def _models(self, _body: dict):
        self._models_get()

    def _models_get(self):
        from morning_brief.llm import catalog_models

        query = parse_qs(urlparse(self.path).query)
        provider = (query.get("provider") or [""])[0].strip()
        base_url = (query.get("base_url") or [""])[0].strip()
        auth = (query.get("auth") or [""])[0].strip()
        azure_endpoint = (query.get("azure_endpoint") or [""])[0].strip()
        azure_deployment = (query.get("azure_deployment") or [""])[0].strip()
        typed_key = (self.headers.get("X-Brief-Key") or "").strip()
        if len(typed_key) > 8000 or len(azure_endpoint) > 500 or len(azure_deployment) > 80:
            raise BriefError("That value is too long.")
        result = catalog_models(
            self._config(),
            secret=get_secret,
            provider=provider or None,
            base_url=base_url or None,
            api_key=typed_key or None,
            auth=auth or None,
            azure_endpoint=azure_endpoint or None,
            azure_deployment=azure_deployment or None,
        )
        self._json(200, result)

    def _test_source(self, body: dict):
        from morning_brief.sources.gather import test_source

        name = str(body.get("source") or "")
        cfg = self._config()
        message = test_source(name, cfg, local_now(cfg), get_secret)
        self._json(200, {"ok": True, "message": message})

    def _preview(self, body: dict):
        cfg = self._config()
        sample = bool(body.get("sample"))
        built = build_brief(cfg, sample=sample, home=self._home())
        how = []
        if built.used_sample_sources:
            how.append("Built from sample data.")
        else:
            how.append("Built from the connected sources.")
        if built.used_composer:
            how.append("The offline writer produced the text.")
        else:
            how.append("The configured model produced the text.")
        self._json(200, {"ok": True, "html": built.html, "subject": built.subject, "message": " ".join(how)})

    def _send_test(self, _body: dict):
        from morning_brief.delivery import send_message
        from morning_brief.runlog import log_event

        cfg = self._config()
        built = build_brief(cfg, home=self._home())
        send_message(cfg, built.subject, built.html, built.text, secret=get_secret)
        log_event(log_file(cfg, self._home()), "info", "test send ok")
        self._json(200, {"ok": True, "message": "Sent a test brief to your address. It does not count as today's daily send."})

    def _run(self, body: dict):
        cfg = self._config()
        result = execute(
            cfg,
            dry_run=bool(body.get("dry_run")),
            sample=bool(body.get("sample")),
            force=bool(body.get("force")),
            config_path=self.server.config_path,
        )
        self._json(
            200,
            {
                "ok": result.status in {"sent", "dry_run", "skipped_day", "already_sent"} and not result.attention,
                "status": result.status,
                "message": result.message,
                "path": result.path,
            },
        )

    def _open_link(self, body: dict):
        from morning_brief.providers import console_url

        url = console_url(str(body.get("id") or ""))
        opened = False
        if not self.server.headless:
            try:
                opened = bool(webbrowser.open(url))
            except Exception:
                opened = False
        self._json(200, {"ok": True, "opened": opened, "url": url})

    def _oauth_start(self, body: dict):
        from morning_brief.oauth import begin_sign_in, normalize_provider

        provider = normalize_provider(str(body.get("provider") or ""))
        result = begin_sign_in(
            provider,
            self._config(),
            self.server.config_path,
            headless=bool(self.server.headless),
            sessions=self.server.oauth_sessions,
        )
        self._json(200, result)

    def _oauth_signout(self, body: dict):
        from morning_brief.oauth import normalize_provider, sign_out

        provider = normalize_provider(str(body.get("provider") or ""))
        result = sign_out(provider, self.server.config_path, self.server.oauth_sessions)
        self._json(200, result)

    def _oauth_status(self):
        from morning_brief.oauth import normalize_provider, status_for

        query = parse_qs(urlparse(self.path).query)
        provider = normalize_provider((query.get("provider") or [""])[0])
        payload = status_for(provider, self._config(), get_secret, self.server.oauth_sessions)
        self._json(200, payload)

    def _schedule(self, body: dict):
        import sys

        action = body.get("action")
        home = self._home()
        system = detect_platform()
        if action == "on":
            message = install_schedule(
                self._config(),
                platform_name=system,
                home=home,
                argv=job_argv(sys.executable, self.server.config_path),
            )
            message = message + " " + describe_fire(self._config())
        elif action == "off":
            message = remove_schedule(platform_name=system, home=home)
        else:
            raise BriefError("Choose on or off.")
        self._json(200, {"ok": True, "message": message, "scheduled": _safe_scheduled(home)})

    def _doctor(self):
        cfg = self._config()
        report = run_doctor(cfg, home=self._home(), config_path=self.server.config_path, offline=False)
        self._json(200, report)

    def _logs(self):
        cfg = self._config()
        self._json(200, {"ok": True, "lines": tail(log_file(cfg, self._home()), 60)})

    def _history(self):
        home = self._home()
        cfg = self._config()
        runs = []
        state = state_dir(home)
        if state.exists():
            for path in sorted(state.glob("sent-*")):
                runs.append({"name": path.name, "bytes": path.stat().st_size})
        archives = []
        folder = archive_dir(cfg, home)
        if folder.exists():
            for path in sorted(folder.glob("brief-*.html")):
                archives.append({"name": path.name, "bytes": path.stat().st_size})
        self._json(200, {"ok": True, "runs": runs, "archives": archives})

    def _archive(self):
        name = (parse_qs(urlparse(self.path).query).get("name") or [""])[0]
        if not name.startswith("brief-") or not name.endswith(".html") or "/" in name or ".." in name:
            raise_safe = BriefError("That archive name is not allowed.")
            self._json(400, {"ok": False, "error": str(raise_safe)})
            return
        folder = archive_dir(self._config(), self._home()).resolve()
        path = (folder / name).resolve()
        if path.parent != folder or not path.exists():
            self._json(404, {"ok": False, "error": "That copy was not found."})
            return
        body = path.read_bytes()
        self._bytes(200, body, "text/html; charset=utf-8")

    def _static(self, name: str, content_type: str):
        path = STATIC / name
        if not path.exists():
            self._json(404, {"ok": False, "error": "Missing wizard file."})
            return
        self._bytes(200, path.read_bytes(), content_type)

    def _json(self, status: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self._bytes(status, body, "application/json; charset=utf-8")

    def _bytes(self, status: int, body: bytes, content_type: str):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)


def serve(config_path: Path, port: int = 8734, open_browser: bool = True) -> None:
    config_path = Path(config_path)
    bound = None
    last_error = None
    attempts = [port] if port == 0 else list(range(port, port + 20))
    if port == 0:
        attempts = [0]
    for candidate in attempts:
        try:
            bound = WizardServer(("127.0.0.1", candidate), config_path)
            break
        except OSError as exc:
            last_error = exc
    if bound is None:
        raise BriefError(f"Could not open a localhost port for the wizard ({last_error}).")
    bound.headless = not open_browser
    host, actual = bound.server_address[:2]
    url = f"http://{host}:{actual}"
    print("Morning Brief wizard")
    print(f"Open this on this computer: {url}")
    print("The page is only available on this machine.")
    print("Press Ctrl+C to stop.")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        bound.serve_forever()
    finally:
        bound.server_close()


def _safe_scheduled(home: Path) -> bool:
    try:
        return schedule_installed(platform_name=detect_platform(), home=home)
    except Exception:
        return False
