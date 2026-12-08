from pathlib import Path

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
