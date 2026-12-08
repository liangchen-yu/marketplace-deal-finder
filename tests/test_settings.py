import http.client
import json
import sys
import threading
import time
from importlib import resources

import pytest

from mpdeals import config, settings
from mpdeals.cli import main


@pytest.fixture
def example(tmp_path):
    path = tmp_path / "config.toml"
    text = resources.files("mpdeals").joinpath("config.example.toml").read_text("utf-8")
    path.write_text(text, encoding="utf-8")
    return path


def test_round_trip_keeps_every_setting(example):
    before = config.load(example)
    after = config.parse(settings.to_toml(settings.to_dict(before)))
    assert after.searches == before.searches
    assert after.browser == before.browser
    assert after.references == before.references
    assert after.photos == before.photos
    assert after.ebay == before.ebay
    assert (after.data_dir, after.report_threshold) == (before.data_dir, before.report_threshold)


def test_awkward_text_survives(example):
    data = settings.to_dict(config.load(example))
    data["searches"][0]["name"] = 'Say "free" \\ €5\nnew line'
    data["searches"][0]["query"] = "café chairs"
    data["data_dir"] = "C:\\Users\\Seán\\mpdeals data"
    data["report_threshold"] = 27.5
    data["photos"]["tagger"] = "clip"
    data["searches"][1]["photo_shows"] = ["bicycle", "sofa"]
    cfg = config.parse(settings.to_toml(data))
    assert cfg.searches[0].name == 'Say "free" \\ €5\nnew line'
    assert cfg.searches[0].query == "café chairs"
    assert cfg.data_dir == "C:\\Users\\Seán\\mpdeals data"
    assert cfg.report_threshold == 27.5
    assert cfg.searches[1].photo_shows == ["bicycle", "sofa"]


def test_page_values_are_converted(example):
    data = settings.to_dict(config.load(example))
    s = data["searches"][0]
    s.update(min_price="", max_price="250", radius_km=None, days_since_listed="7")
    s["price_bands"] = ["0", 100]
    data["browser"]["delay_seconds"] = ["2", 5]
    cfg = config.parse(settings.to_toml(data))
    got = cfg.searches[0]
    assert (got.min_price, got.max_price, got.radius_km, got.days_since_listed) == (
        None,
        250,
        None,
        7,
    )
    assert got.price_bands == [0, 100]
    assert cfg.browser.delay_seconds == (2, 5)


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda d: d["searches"][1].update(name=d["searches"][0]["name"]), "different name"),
        (lambda d: d["searches"][0].update(location="", url=""), "needs a location or a url"),
        (lambda d: d["searches"][0].update(max_price="lots"), "isn't a valid value"),
        (lambda d: d["searches"][0].update(colour="red"), "unknown setting"),
        (lambda d: d["searches"][0].update(name=""), "needs a name"),
        (lambda d: d.update(searches=[]), "at least one"),
        (lambda d: d["browser"].update(mode="sneaky"), "mode must be"),
        (lambda d: d["browser"].update(headless="yes"), "isn't a valid value"),
        (lambda d: d["references"].append({"match": "sofa", "new_price": None}), "new price"),
        (lambda d: d["ebay"].update(password="x"), "[ebay]"),
        (lambda d: d["searches"][0].update(photo_shows=["spaceship"]), "isn't in [photos] labels"),
        (lambda d: d.update(extra={}), "unknown section"),
    ],
)
def test_bad_settings_are_refused_and_file_kept(example, change, message):
    before = example.read_text(encoding="utf-8")
    data = settings.to_dict(config.load(example))
    change(data)
    with pytest.raises(ValueError, match=message.replace("[", r"\[").replace("]", r"\]")):
        settings.save(example, data)
    assert example.read_text(encoding="utf-8") == before
    assert not example.with_name("config.toml.bak").exists()


def test_save_keeps_a_backup_and_skips_empty_price_rows(example):
    before = example.read_text(encoding="utf-8")
    data = settings.to_dict(config.load(example))
    data["searches"][0]["location"] = "cork"
    data["references"].append({"match": "", "new_price": None, "source": ""})
    cfg = settings.save(example, data)
    assert cfg.searches[0].location == "cork" and len(cfg.references) == 2
    assert example.with_name("config.toml.bak").read_text(encoding="utf-8") == before
    assert config.load(example).searches[0].location == "cork"


def test_preview_lists_the_pages_each_search_loads(example):
    data = settings.to_dict(config.load(example))
    data["searches"].append({"name": "No area", "location": ""})
    got = settings.preview(data["searches"])
    assert len(got[0]["pages"]) == 4  # bands 0-50, 50-150, 150-300, 300-600
    assert got[0]["pages"][0]["url"].startswith("https://www.facebook.com/marketplace/dublin/")
    assert len(got[1]["pages"]) == 1
    assert len(got[2]["pages"]) == 6  # 2 categories x 3 bands
    assert "needs an area" in got[3]["error"]


# ------------------------------------------------------------------- the server


@pytest.fixture
def server(example, tmp_path):
    runner = settings.ScanRunner([sys.executable, "-c", "print('scanning');print('3 finds')"])
    srv, url = settings.make_server(example, tmp_path / "reports", 0, runner=runner)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    page = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    page.request("GET", "/")
    html = page.getresponse().read().decode()
    token = html.split('const TOKEN = "')[1].split('"')[0]

    def call(path, body=None, token=token, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
        headers = {"X-Mpdeals-Token": token} if token else {}
        if host:
            headers["Host"] = host
        if body is None:
            conn.request("GET", path, headers=headers)
        else:
            headers["Content-Type"] = "application/json"
            conn.request("POST", path, json.dumps(body), headers)
        r = conn.getresponse()
        raw = r.read()
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, raw.decode()

    yield call
    srv.shutdown()
    srv.server_close()


def test_server_needs_its_token_and_its_own_host(server):
    assert server("/api/config", token="")[0] == 403
    assert server("/api/config", token="wrong")[0] == 403
    assert server("/api/save", {"config": {}}, token="")[0] == 403
    assert server("/api/config", host="evil.example:80")[0] == 403
    status, data = server("/api/config")
    assert status == 200 and data["config"]["searches"][0]["name"] == "Bikes Dublin"
    assert data["problem"] == "" and "bicycle" in data["meta"]["default_labels"]


def test_server_saves_and_explains_mistakes(server, example):
    _, data = server("/api/config")
    cfg = data["config"]
    cfg["searches"][0]["location"] = "galway"
    status, saved = server("/api/save", {"config": cfg})
    assert status == 200 and saved["config"]["searches"][0]["location"] == "galway"
    assert config.load(example).searches[0].location == "galway"
    cfg["searches"][1]["name"] = cfg["searches"][0]["name"]
    status, bad = server("/api/save", {"config": cfg})
    assert status == 400 and "different name" in bad["error"]
    assert server("/api/save", {"config": "nonsense"})[0] == 400


def test_server_preview_scan_and_report(server, tmp_path, monkeypatch):
    _, data = server("/api/config")
    status, got = server("/api/preview", {"searches": data["config"]["searches"]})
    assert status == 200 and len(got["searches"]) == 3

    status, started = server("/api/scan", {})
    assert status == 200
    for _ in range(100):
        _, st = server("/api/scan")
        if not st["running"]:
            break
        time.sleep(0.05)
    assert st["code"] == 0 and st["lines"] == ["scanning", "3 finds"]

    status, err = server("/api/open-report", {})
    assert status == 404 and "No report yet" in err["error"]
    opened = []
    monkeypatch.setattr(settings.webbrowser, "open", opened.append)
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports" / "latest.html").write_text("<p>report</p>", encoding="utf-8")
    assert server("/api/open-report", {})[0] == 200
    assert opened and opened[0].endswith("latest.html")


def test_broken_config_opens_with_example_settings(server, example):
    example.write_text('[[search]]\nname = "x"\nlocation = dublin\n', encoding="utf-8")
    status, data = server("/api/config")
    assert status == 200 and "problem" in data and data["problem"]
    assert data["config"]["searches"][0]["name"] == "Bikes Dublin"


def test_settings_command_creates_config(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(settings, "serve", lambda *a: calls.append(a))
    path = tmp_path / "new" / "config.toml"
    path.parent.mkdir()
    main(["settings", "-c", str(path), "--no-open", "--port", "9999"])
    assert config.load(path).searches  # the example, ready to change on the page
    assert len(calls) == 1 and calls[0][0] == path and calls[0][2:] == (9999, False)
    assert "Created" in capsys.readouterr().out


def test_busy_port_has_a_clear_message(example, tmp_path):
    srv, _ = settings.make_server(example, tmp_path, 0)
    try:
        with pytest.raises(SystemExit, match="busy"):
            settings.make_server(example, tmp_path, srv.server_address[1])
    finally:
        srv.server_close()
