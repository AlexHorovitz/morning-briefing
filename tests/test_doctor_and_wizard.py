import json
import threading
from pathlib import Path
from urllib.request import Request, urlopen

from morning_brief.cli import main
from morning_brief.config import default_config, save_config
from morning_brief.doctor import run_doctor
from morning_brief.wizard.server import WizardServer


def test_doctor_json_is_plain_about_sample_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("MORNING_BRIEF_HOME", str(tmp_path))
    cfg = default_config()
    cfg["timezone"] = "UTC"
    path = tmp_path / "config.yaml"
    save_config(path, cfg)
    code = main(["--config", str(path), "doctor", "--json", "--offline"])
    assert code == 0
    report = run_doctor(cfg, home=tmp_path, config_path=path, offline=True)
    assert report["ok"] is True
    assert report["ready_to_send"] is False
    assert any(check["id"] == "llm" or check["id"] == "connections" for check in report["checks"])
    rendered = json.dumps(report)
    assert "sk-" not in rendered


def test_cli_dry_run_writes_html(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MORNING_BRIEF_HOME", str(tmp_path))
    output = tmp_path / "brief.html"
    code = main(["run", "--dry-run", "--sample", "--output", str(output)])
    assert code == 0
    html = output.read_text(encoding="utf-8")
    assert "Practices for today" in html
    assert "max-width:620px" in html
    assert "—" not in html
    captured = capsys.readouterr()
    assert "Dry run wrote" in captured.out


def test_wizard_preview_and_secret_round_trip(tmp_path, monkeypatch):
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
    cfg = default_config()
    cfg["timezone"] = "UTC"
    path = tmp_path / "config.yaml"
    save_config(path, cfg)
    server = WizardServer(("127.0.0.1", 0), path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        base = f"http://127.0.0.1:{port}"
        page = urlopen(base + "/", timeout=5).read().decode()
        assert "AI model" in page
        secret = "sk-test-value-not-real"
        request = Request(
            base + "/api/secret",
            data=json.dumps({"name": "BRIEF_LLM_API_KEY", "value": secret}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        saved = json.loads(urlopen(request, timeout=5).read().decode())
        assert saved["stored"] == "keyring"
        assert secret not in json.dumps(saved)
        bootstrap = json.loads(urlopen(base + "/api/bootstrap", timeout=5).read().decode())
        assert bootstrap["secrets"]["BRIEF_LLM_API_KEY"] == "keyring"
        assert secret not in json.dumps(bootstrap)
        preview = json.loads(
            urlopen(
                Request(base + "/api/preview", data=b"{}", headers={"Content-Type": "application/json"}, method="POST"),
                timeout=10,
            ).read().decode()
        )
        assert "Yesterday" in preview["html"]
        assert "Design review" in preview["html"]
        assert secret not in path.read_text(encoding="utf-8")
    finally:
        server.shutdown()
        server.server_close()
