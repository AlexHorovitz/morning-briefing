"""Install and remove a daily run: launchd, cron, or Task Scheduler.

The job runs a few minutes before send_time. It does not contain secrets.
"""

from __future__ import annotations

import platform
import shlex
import subprocess
import xml.sax.saxutils
from dataclasses import dataclass
from pathlib import Path

from morning_brief.config import DAYS
from morning_brief.errors import BriefError

LABEL = "com.morningbrief.daily"
MARKER = "# morning-brief"
TASK_NAME = "Morning Brief"

_LAUNCHD_WEEKDAY = {"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, "sun": 0}
_CRON_DOW = {"mon": "1", "tue": "2", "wed": "3", "thu": "4", "fri": "5", "sat": "6", "sun": "0"}
_WINDOWS_DAY = {
    "mon": "MON",
    "tue": "TUE",
    "wed": "WED",
    "thu": "THU",
    "fri": "FRI",
    "sat": "SAT",
    "sun": "SUN",
}


@dataclass
class CommandResult:
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""


def detect_platform(name: str | None = None) -> str:
    system = (name or platform.system()).lower()
    if system == "darwin":
        return "macos"
    if system == "windows":
        return "windows"
    return "linux"


def fire_time(send_time: str, lead_minutes: int) -> tuple[int, int]:
    hour, minute = (int(part) for part in send_time.split(":"))
    total = hour * 60 + minute - max(int(lead_minutes or 0), 0)
    if total < 0:
        total = 0
    return divmod(total, 60)


def job_argv(python: str, config_path: Path | None = None) -> list[str]:
    argv = [python, "-m", "morning_brief", "run"]
    if config_path is not None:
        argv.extend(["--config", str(config_path)])
    return argv


def install_schedule(
    cfg: dict,
    *,
    platform_name: str,
    home: Path,
    argv: list[str],
    runner=None,
    launch_agents: Path | None = None,
    uid: int | None = None,
) -> str:
    runner = runner or _default_runner
    hour, minute = fire_time(cfg.get("send_time") or "07:45", int(cfg.get("schedule_lead_minutes") or 8))
    days = [day for day in DAYS if day in set(cfg.get("days") or DAYS)]
    if not days:
        raise BriefError("Choose at least one day before turning the schedule on.")
    home.mkdir(parents=True, exist_ok=True)
    if platform_name == "macos":
        return _install_launchd(home, argv, hour, minute, days, runner, launch_agents, uid)
    if platform_name == "windows":
        return _install_windows(argv, hour, minute, days, runner, home)
    return _install_cron(home, argv, hour, minute, days, runner)


def remove_schedule(
    *,
    platform_name: str,
    home: Path,
    runner=None,
    launch_agents: Path | None = None,
    uid: int | None = None,
) -> str:
    runner = runner or _default_runner
    if platform_name == "macos":
        return _remove_launchd(home, runner, launch_agents, uid)
    if platform_name == "windows":
        result = runner(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"])
        if result.returncode != 0 and "cannot find" not in (result.stderr or "").lower():
            raise BriefError("Task Scheduler could not remove the Morning Brief task.")
        return "Removed the Morning Brief task from Task Scheduler."
    return _remove_cron(runner)


def schedule_installed(
    *,
    platform_name: str,
    home: Path,
    runner=None,
    launch_agents: Path | None = None,
) -> bool:
    runner = runner or _default_runner
    if platform_name == "macos":
        folder = launch_agents or (Path.home() / "Library" / "LaunchAgents")
        return (folder / f"{LABEL}.plist").exists()
    if platform_name == "windows":
        result = runner(["schtasks", "/Query", "/TN", TASK_NAME])
        return result.returncode == 0
    result = runner(["crontab", "-l"])
    text = result.stdout or ""
    return result.returncode == 0 and MARKER in text


def describe_fire(cfg: dict) -> str:
    hour, minute = fire_time(cfg.get("send_time") or "07:45", int(cfg.get("schedule_lead_minutes") or 8))
    send = cfg.get("send_time") or "07:45"
    lead = int(cfg.get("schedule_lead_minutes") or 8)
    days = ", ".join(day.capitalize() for day in DAYS if day in set(cfg.get("days") or []))
    return (
        f"The job runs at {hour:02d}:{minute:02d} local time, "
        f"{lead} minutes before the {send} send time, on {days}."
    )


def render_plist(argv: list[str], home: Path, hour: int, minute: int, days: list[str]) -> str:
    arguments = "\n".join(f"    <string>{_xml(part)}</string>" for part in argv)
    if len(days) >= 7:
        intervals = (
            "    <dict>\n"
            f"      <key>Hour</key><integer>{hour}</integer>\n"
            f"      <key>Minute</key><integer>{minute}</integer>\n"
            "    </dict>"
        )
    else:
        blocks = []
        for day in days:
            blocks.append(
                "    <dict>\n"
                f"      <key>Weekday</key><integer>{_LAUNCHD_WEEKDAY[day]}</integer>\n"
                f"      <key>Hour</key><integer>{hour}</integer>\n"
                f"      <key>Minute</key><integer>{minute}</integer>\n"
                "    </dict>"
            )
        intervals = "\n".join(blocks)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        "<plist version=\"1.0\"><dict>\n"
        f"  <key>Label</key><string>{LABEL}</string>\n"
        "  <key>ProgramArguments</key>\n"
        "  <array>\n"
        f"{arguments}\n"
        "  </array>\n"
        "  <key>StartCalendarInterval</key>\n"
        "  <array>\n"
        f"{intervals}\n"
        "  </array>\n"
        "  <key>EnvironmentVariables</key>\n"
        "  <dict>\n"
        f"    <key>MORNING_BRIEF_HOME</key><string>{_xml(str(home))}</string>\n"
        "  </dict>\n"
        f"  <key>StandardOutPath</key><string>{_xml(str(home / 'launchd.out.log'))}</string>\n"
        f"  <key>StandardErrorPath</key><string>{_xml(str(home / 'launchd.err.log'))}</string>\n"
        "</dict></plist>\n"
    )


def render_cron(home: Path, argv: list[str], hour: int, minute: int, days: list[str]) -> str:
    if len(days) >= 7:
        dow = "*"
    else:
        dow = ",".join(_CRON_DOW[day] for day in days)
    command = " ".join(shlex.quote(part) for part in argv)
    home_quoted = shlex.quote(str(home))
    return f"{minute} {hour} * * {dow} MORNING_BRIEF_HOME={home_quoted} {command} {MARKER}"


def _install_cron(home, argv, hour, minute, days, runner) -> str:
    listed = runner(["crontab", "-l"])
    existing = listed.stdout if listed.returncode == 0 else ""
    if listed.returncode != 0:
        err = (listed.stderr or "").lower()
        if err and "no crontab" not in err and "can't open" not in err:
            raise BriefError("Could not read the current crontab.")
    kept = [line for line in existing.splitlines() if line.strip() and MARKER not in line]
    kept.append(render_cron(home, argv, hour, minute, days))
    written = runner(["crontab", "-"], input_text="\n".join(kept) + "\n")
    if written.returncode != 0:
        raise BriefError("Could not install the cron job.")
    return "Turned on a cron job. " + _clock_phrase(hour, minute)


def _remove_cron(runner) -> str:
    listed = runner(["crontab", "-l"])
    if listed.returncode != 0:
        return "No cron job was installed."
    kept = [line for line in (listed.stdout or "").splitlines() if MARKER not in line and line.strip()]
    payload = ("\n".join(kept) + "\n") if kept else ""
    if payload:
        written = runner(["crontab", "-"], input_text=payload)
    else:
        written = runner(["crontab", "-r"])
        if written.returncode != 0:
            written = runner(["crontab", "-"], input_text="\n")
    if written.returncode != 0:
        raise BriefError("Could not remove the cron job.")
    return "Turned off the cron job."


def _install_launchd(home, argv, hour, minute, days, runner, launch_agents, uid) -> str:
    folder = launch_agents or (Path.home() / "Library" / "LaunchAgents")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{LABEL}.plist"
    path.write_text(render_plist(argv, home, hour, minute, days), encoding="utf-8")
    user_id = os_getuid() if uid is None else uid
    domain = f"gui/{user_id}"
    runner(["launchctl", "bootout", f"{domain}/{LABEL}"])
    loaded = runner(["launchctl", "bootstrap", domain, str(path)])
    if loaded.returncode != 0:
        loaded = runner(["launchctl", "load", str(path)])
    if loaded.returncode != 0:
        raise BriefError(f"Wrote {path}, but launchctl could not load it.")
    return f"Turned on a launchd agent at {path}. " + _clock_phrase(hour, minute)


def _remove_launchd(home, runner, launch_agents, uid) -> str:
    folder = launch_agents or (Path.home() / "Library" / "LaunchAgents")
    path = folder / f"{LABEL}.plist"
    user_id = os_getuid() if uid is None else uid
    runner(["launchctl", "bootout", f"gui/{user_id}/{LABEL}"])
    runner(["launchctl", "unload", str(path)])
    if path.exists():
        path.unlink()
    return "Turned off the launchd agent."


def _install_windows(argv, hour, minute, days, runner, home) -> str:
    tr = _windows_command(argv)
    clock = f"{hour:02d}:{minute:02d}"
    if len(days) >= 7:
        args = ["schtasks", "/Create", "/TN", TASK_NAME, "/SC", "DAILY", "/ST", clock, "/TR", tr, "/F"]
    else:
        day_list = ",".join(_WINDOWS_DAY[day] for day in days)
        args = [
            "schtasks",
            "/Create",
            "/TN",
            TASK_NAME,
            "/SC",
            "WEEKLY",
            "/D",
            day_list,
            "/ST",
            clock,
            "/TR",
            tr,
            "/F",
        ]
    result = runner(args)
    if result.returncode != 0:
        raise BriefError("Task Scheduler could not create the Morning Brief task.")
    note = home / "scheduler.txt"
    note.write_text("Windows Task Scheduler task: Morning Brief\n" + " ".join(args) + "\n", encoding="utf-8")
    return "Turned on a Task Scheduler job. " + _clock_phrase(hour, minute)


def _windows_command(argv: list[str]) -> str:
    parts = []
    for part in argv:
        if any(char in part for char in ' \t"'):
            parts.append('"' + part.replace('"', r"\"") + '"')
        else:
            parts.append(part)
    return " ".join(parts)


def _clock_phrase(hour: int, minute: int) -> str:
    return f"It runs at {hour:02d}:{minute:02d} local time."


def _xml(value: str) -> str:
    return xml.sax.saxutils.escape(value)


def _default_runner(args: list[str], input_text: str | None = None) -> CommandResult:
    completed = subprocess.run(
        args,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
    )
    return CommandResult(completed.returncode, completed.stdout or "", completed.stderr or "")


def os_getuid() -> int:
    import os

    return os.getuid() if hasattr(os, "getuid") else 0
