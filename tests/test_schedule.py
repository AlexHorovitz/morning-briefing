from morning_brief.config import default_config
from morning_brief.schedule import (
    CommandResult,
    fire_time,
    install_schedule,
    remove_schedule,
    render_plist,
)


def test_fire_time_is_eight_minutes_before_send_and_does_not_cross_midnight():
    assert fire_time("07:45", 8) == (7, 37)
    assert fire_time("00:05", 8) == (0, 0)


def test_cron_install_and_remove_keep_other_lines(tmp_path):
    calls = []

    def runner(args, input_text=None):
        calls.append((list(args), input_text))
        if args[:2] == ["crontab", "-l"]:
            if len(calls) == 1:
                return CommandResult(0, "0 3 * * * echo keep\n", "")
            text = calls[-2][1] or ""
            return CommandResult(0, text, "")
        return CommandResult(0, "", "")

    cfg = default_config()
    cfg["send_time"] = "07:45"
    cfg["days"] = ["mon", "tue", "wed", "thu", "fri"]
    message = install_schedule(
        cfg,
        platform_name="linux",
        home=tmp_path,
        argv=["/usr/bin/python3", "-m", "morning_brief", "run"],
        runner=runner,
    )
    installed = calls[1][1]
    assert "37 7 * * 1,2,3,4,5" in installed
    assert "# morning-brief" in installed
    assert "echo keep" in installed
    assert "MORNING_BRIEF_HOME=" in installed
    assert "sk-" not in installed
    assert "password" not in installed.lower()
    assert "cron" in message.lower()
    remove_schedule(platform_name="linux", home=tmp_path, runner=runner)
    removed = [call for call in calls if call[0][:1] == ["crontab"] and call[1] is not None][-1][1]
    assert "echo keep" in removed
    assert "# morning-brief" not in removed


def test_launchd_plist_has_weekday_and_no_secrets(tmp_path):
    calls = []

    def runner(args, input_text=None):
        calls.append(list(args))
        return CommandResult(0, "", "")

    cfg = default_config()
    cfg["days"] = ["mon"]
    agents = tmp_path / "LaunchAgents"
    install_schedule(
        cfg,
        platform_name="macos",
        home=tmp_path,
        argv=["/usr/bin/python3", "-m", "morning_brief", "run"],
        runner=runner,
        launch_agents=agents,
        uid=501,
    )
    plist = (agents / "com.morningbrief.daily.plist").read_text(encoding="utf-8")
    assert "<key>Weekday</key><integer>1</integer>" in plist
    assert "<integer>7</integer>" in plist
    assert "<integer>37</integer>" in plist
    assert "MORNING_BRIEF_HOME" in plist
    assert "sk-" not in plist
    assert "password" not in plist.lower()
    assert any(call[:2] == ["launchctl", "bootstrap"] for call in calls)
    text = render_plist(["/usr/bin/python3", "-m", "morning_brief", "run"], tmp_path, 7, 37, ["sun"])
    assert "<key>Weekday</key><integer>0</integer>" in text


def test_windows_task_uses_weekly_days(tmp_path):
    calls = []

    def runner(args, input_text=None):
        calls.append(list(args))
        return CommandResult(0, "", "")

    cfg = default_config()
    cfg["days"] = ["mon", "wed"]
    install_schedule(
        cfg,
        platform_name="windows",
        home=tmp_path,
        argv=[r"C:\Python\python.exe", "-m", "morning_brief", "run"],
        runner=runner,
    )
    args = calls[0]
    assert args[:4] == ["schtasks", "/Create", "/TN", "Morning Brief"]
    assert "WEEKLY" in args
    assert "MON,WED" in args
    assert "07:37" in args
    joined = " ".join(args)
    assert "sk-" not in joined
    assert "password" not in joined.lower()
