"""Command line: setup, run, doctor, and schedule."""

from __future__ import annotations

import json
import sys

from morning_brief import __version__
from morning_brief.config import load_config, save_config
from morning_brief.errors import BriefError
from morning_brief.paths import data_home, resolve_config_path

HELP = """Morning Brief

  brief                     Open the setup wizard
  brief setup               Open the setup wizard
  brief run                 Build today's brief and send it to you
  brief run --dry-run       Write the HTML brief and do not send it
  brief run --sample        Use the built-in sample day and the offline writer
  brief run --force         Send even if today already has a brief
  brief doctor              Check settings and connections
  brief doctor --json       Same checks, as JSON
  brief doctor --offline    Skip network checks
  brief schedule on         Install the daily job for this operating system
  brief schedule off        Remove the daily job

Secrets are typed into the wizard or read from the environment.
Do not put them in config.yaml, and do not paste them into chat.

Options:
  --config PATH             Use this config file
  --output PATH             With --dry-run, write the HTML here
  --no-browser              Start the wizard without opening a browser
  --port NUMBER             Wizard port (default 8734)
"""


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        config_arg, args = _pop_option(args, "--config")
    except BriefError as exc:
        print(exc)
        return 2
    if not args:
        return _setup(config_arg, args)
    command = args[0]
    rest = args[1:]
    if command in {"-h", "--help", "help"}:
        print(HELP.strip())
        return 0
    if command in {"-V", "--version"}:
        print(f"morning-brief {__version__}")
        return 0
    try:
        if command == "setup":
            return _setup(config_arg, rest)
        if command == "run":
            return _run(config_arg, rest)
        if command == "doctor":
            return _doctor(config_arg, rest)
        if command == "schedule":
            return _schedule(config_arg, rest)
    except BriefError as exc:
        print(exc)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0
    print(HELP.strip())
    return 2


def _setup(config_arg: str | None, rest: list[str]) -> int:
    from morning_brief.wizard.server import serve

    no_browser = "--no-browser" in rest
    port_text, _rest = _pop_option(rest, "--port")
    port = int(port_text) if port_text else 8734
    path = _ensure_config(config_arg)
    try:
        serve(path, port=port, open_browser=not no_browser)
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


def _run(config_arg: str | None, rest: list[str]) -> int:
    from morning_brief.pipeline import execute, load_for_run

    output, rest = _pop_option(rest, "--output")
    dry_run = "--dry-run" in rest
    sample = "--sample" in rest
    force = "--force" in rest
    path = resolve_config_path(config_arg)
    cfg, loaded = load_for_run(path if path.exists() else None)
    if loaded is None:
        print("No config file yet. Using defaults and sample data. Run brief setup to choose your own settings.")
        sample = True
    result = execute(
        cfg,
        dry_run=dry_run,
        sample=sample,
        force=force,
        output=output,
        config_path=loaded,
    )
    print(result.message)
    if result.attention:
        return 1
    if result.status in {"sent", "dry_run", "skipped_day", "already_sent", "locked"}:
        return 0
    return 1


def _doctor(config_arg: str | None, rest: list[str]) -> int:
    from morning_brief.doctor import format_report, run_doctor
    from morning_brief.pipeline import load_for_run

    as_json = "--json" in rest
    offline = "--offline" in rest
    path = resolve_config_path(config_arg)
    cfg, loaded = load_for_run(path if path.exists() else None)
    home = data_home(loaded) if loaded else data_home()
    report = run_doctor(cfg, home=home, config_path=loaded, offline=offline)
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        print(format_report(report))
    return 0 if report["ok"] else 1


def _schedule(config_arg: str | None, rest: list[str]) -> int:
    import sys as _sys

    from morning_brief.schedule import (
        describe_fire,
        detect_platform,
        install_schedule,
        job_argv,
        remove_schedule,
    )

    if not rest or rest[0] not in {"on", "off"}:
        print("Use: brief schedule on    or    brief schedule off")
        return 2
    path = _ensure_config(config_arg)
    cfg = load_config(path)
    home = data_home(path)
    system = detect_platform()
    if rest[0] == "off":
        print(remove_schedule(platform_name=system, home=home))
        return 0
    print(install_schedule(cfg, platform_name=system, home=home, argv=job_argv(_sys.executable, path)))
    print(describe_fire(cfg))
    print("The job does not store secrets. It reads the keychain or the environment when it runs.")
    return 0


def _ensure_config(config_arg: str | None):
    from morning_brief.config import default_config, guess_timezone

    path = resolve_config_path(config_arg)
    if path.exists():
        return path
    cfg = default_config()
    cfg["timezone"] = guess_timezone()
    save_config(path, cfg)
    return path


def _pop_option(argv: list[str], name: str) -> tuple[str | None, list[str]]:
    if name not in argv:
        return None, argv
    index = argv.index(name)
    if index + 1 >= len(argv) or argv[index + 1].startswith("--"):
        raise BriefError(f"{name} needs a value.")
    value = argv[index + 1]
    return value, argv[:index] + argv[index + 2 :]
