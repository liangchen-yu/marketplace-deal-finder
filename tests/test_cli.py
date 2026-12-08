from pathlib import Path

import pytest

from mpdeals.cli import main


def test_demo_writes_reports(tmp_path, capsys):
    main(["demo", "--no-open", "-o", str(tmp_path)])
    out = capsys.readouterr().out
    assert "finds out of 44 listings" in out
    assert "under the new price" in out  # the made-up Trek reference
    html = next(tmp_path.glob("*.html")).read_text(encoding="utf-8")
    assert '"items"' in html and "</script>" in html
    assert next(tmp_path.glob("*.csv")).read_text(encoding="utf-8-sig").startswith("score,")


def test_init_creates_config_once(tmp_path, capsys):
    cfg = tmp_path / "config.toml"
    main(["init", "-c", str(cfg)])
    assert "[[search]]" in cfg.read_text(encoding="utf-8")
    try:
        main(["init", "-c", str(cfg)])
    except SystemExit as e:
        assert "already exists" in str(e)
    else:
        raise AssertionError("expected refusal")


def test_html_escapes_script_breakout(tmp_path):
    import json

    snap = tmp_path / "s.json"
    snap.write_text(
        json.dumps(
            {
                "cards": {
                    "x": [
                        {
                            "href": "/marketplace/item/1/",
                            "text": "Free\n</script><script>alert(1)</script>",
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    main(["rescore", str(snap), "--no-open", "-o", str(tmp_path)])
    html = next(Path(tmp_path).glob("*.html")).read_text(encoding="utf-8")
    assert "</script><script>alert" not in html


def test_saved_photo_is_embedded_and_demo_has_pictures(tmp_path):
    import json

    photo = tmp_path / "555.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0fakejpeg")
    snap = tmp_path / "s.json"
    snap.write_text(
        json.dumps(
            {
                "cards": {
                    "x": [
                        {
                            "href": "/marketplace/item/555/",
                            "text": "Free\nChair\nCork",
                            "img": "https://scontent.example/expired.jpg",
                            "img_file": str(photo),
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    main(["rescore", str(snap), "--no-open", "-o", str(out)])
    html = next(out.glob("*.html")).read_text(encoding="utf-8")
    assert "data:image/jpeg;base64," in html and "expired.jpg" not in html

    demo = tmp_path / "demo"
    main(["demo", "--no-open", "-o", str(demo)])
    assert html.count("data:image") == 1
    assert next(demo.glob("*.html")).read_text(encoding="utf-8").count("data:image/svg+xml") >= 10


def test_demo_also_writes_latest_and_open_opens_it(tmp_path, monkeypatch, capsys):
    import json

    import mpdeals.cli as cli

    opened = []
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    try:
        main(["open", "-o", str(tmp_path)])
    except SystemExit as e:
        assert "No report" in str(e)
    else:
        raise AssertionError("expected 'no report yet'")

    main(["demo", "--no-open", "-o", str(tmp_path)])
    latest = tmp_path / "latest.html"
    stamped = next(p for p in tmp_path.glob("finds-*.html"))
    assert latest.read_bytes() == stamped.read_bytes()
    data = latest.read_text(encoding="utf-8").split('type="application/json">')[1]
    items = json.loads(data.split("</script>")[0].replace("<\\/", "</"))["items"]
    assert all("first_seen" in i for i in items)
    assert all(i["first_seen"] is None for i in items)  # demo has no history: no age shown
    assert not opened

    main(["open", "-o", str(tmp_path)])
    assert opened == [latest.resolve().as_uri()]


def test_quiet_hours():
    from mpdeals.cli import _in_quiet_hours

    assert not _in_quiet_hours("", 3)
    assert _in_quiet_hours("23-7", 23) and _in_quiet_hours("23-7", 0) and _in_quiet_hours("23-7", 6)
    assert not _in_quiet_hours("23-7", 7) and not _in_quiet_hours("23-7", 12)
    assert _in_quiet_hours("1-5", 3) and not _in_quiet_hours("1-5", 5)
    for bad in ("23:00-07:00", "7", "25-3", "5-5", "night"):
        with pytest.raises(SystemExit, match="quiet-hours"):
            _in_quiet_hours(bad, 3)


def test_schedule_command_windows_quotes_paths():
    from mpdeals.cli import schedule_command

    cmd = schedule_command(
        Path("C:/Users/Seán O'Brien/deals/config.toml"),
        Path("C:/Users/Seán O'Brien/deals/reports"),
        90,
        "Windows",
    )
    lines = cmd.splitlines()
    assert len(lines) == 4
    assert lines[0].startswith("$action = New-ScheduledTaskAction -Execute '")
    assert "O''Brien" in lines[0] and "O'Brien" not in lines[0].replace("O''Brien", "")
    assert "-m mpdeals scan --no-open" in lines[0] and "--log" in lines[0]
    assert "-WorkingDirectory 'C:" in lines[0]
    assert "-RepetitionInterval (New-TimeSpan -Minutes 90)" in lines[1]
    assert lines[3].startswith("Register-ScheduledTask -TaskName 'mpdeals scan'")


def test_schedule_command_cron():
    from mpdeals.cli import _cron_times, schedule_command

    assert _cron_times(30) == ("*/30 * * * *", 30)
    assert _cron_times(45) == ("0 */1 * * *", 60)  # cron can't do every 45 min evenly
    assert _cron_times(120) == ("0 */2 * * *", 120)
    assert _cron_times(90)[1] in (60, 120)
    assert _cron_times(2000) == ("0 9 * * *", 1440)
    d = Path("/home/me/d")
    line = schedule_command(d / "config.toml", d / "reports", 120, "Linux")
    assert line.startswith(f'0 */2 * * * cd "{d}" && "')  # str(d): \\ on Windows
    assert f'-m mpdeals scan --no-open -c "{d / "config.toml"}"' in line


def test_schedule_prints_but_changes_nothing(tmp_path, capsys):
    cfg = tmp_path / "config.toml"
    main(["init", "-c", str(cfg)])
    main(["schedule", "-c", str(cfg), "--every", "10"])
    out = capsys.readouterr().out
    assert "Using every 30 min" in out  # min_minutes_between_runs wins
    assert "Nothing was changed" in out


def test_watch_runs_then_stops_cleanly(tmp_path, monkeypatch, capsys):
    import mpdeals.cli as cli

    cfg = tmp_path / "config.toml"
    main(["init", "-c", str(cfg)])
    calls = []

    def fake_scan(*args, **kwargs):
        calls.append(kwargs)
        return []

    def stop(seconds):
        assert 30 * 60 <= seconds <= 30 * 60 * 1.1  # never sooner than the 30 min minimum
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run_scan", fake_scan)
    monkeypatch.setattr(cli.time, "sleep", stop)
    try:
        main(["watch", "-c", str(cfg), "--every", "5", "-o", str(tmp_path)])
    except SystemExit as e:
        assert "Stopped" in str(e)
    assert calls == [{"force": True, "open_html": False, "open_if_new": True}]
    assert "0 new finds this run" in capsys.readouterr().out


def test_log_option_keeps_errors(tmp_path, capsys):
    log = tmp_path / "logs" / "scan.log"
    try:
        main(["scan", "-c", str(tmp_path / "missing.toml"), "--log", str(log)])
    except SystemExit as e:
        assert "No config" in str(e)
    text = log.read_text(encoding="utf-8")
    assert "mpdeals scan ===" in text and "No config" in text
    import sys

    assert type(sys.stdout).__name__ != "_Tee"  # streams restored
