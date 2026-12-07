from pathlib import Path

from mpdeals.cli import main


def test_demo_writes_reports(tmp_path, capsys):
    main(["demo", "--no-open", "-o", str(tmp_path)])
    out = capsys.readouterr().out
    assert "finds out of 43 listings" in out
    assert "under the new price" in out  # the made-up Trek reference
    html = next(tmp_path.glob("*.html")).read_text()
    assert '"items"' in html and "</script>" in html
    assert next(tmp_path.glob("*.csv")).read_text().startswith("score,")


def test_init_creates_config_once(tmp_path, capsys):
    cfg = tmp_path / "config.toml"
    main(["init", "-c", str(cfg)])
    assert "[[search]]" in cfg.read_text()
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
        )
    )
    main(["rescore", str(snap), "--no-open", "-o", str(tmp_path)])
    html = next(Path(tmp_path).glob("*.html")).read_text()
    assert "</script><script>alert" not in html
