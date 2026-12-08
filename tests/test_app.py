"""The app's server: the search box, your area, results, photos and settings."""

import http.client
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from mpdeals import app, config, find
from mpdeals.cli import main
from mpdeals.store import Store

FAKE_FIND = Path(__file__).parent / "fake_find.py"


def write_config(path: Path, area: str = "cork", extra: str = "") -> Path:
    data = (path.parent / "data").as_posix()
    path.write_text(f"area = '{area}'\ndata_dir = '{data}'\n{extra}", encoding="utf-8")
    return path


@pytest.fixture
def cfg_path(tmp_path):
    return write_config(tmp_path / "config.toml")


@pytest.fixture
def server(cfg_path, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_DELAY", "0.05")
    runner = app.Runner([sys.executable, str(FAKE_FIND)])
    srv, url = app.make_server(cfg_path, tmp_path / "reports", 0, runner=runner)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def call(path, body=None, token=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        headers = {"X-Mpdeals-Token": call.token if token is None else token}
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
            return r.status, raw

    status, html = call("/", token="")
    call.token = html.decode().split('const TOKEN = "')[1].split('"')[0]
    call.port, call.runner = port, runner
    yield call
    runner.stop()
    srv.shutdown()
    srv.server_close()


def wait_for(call) -> dict:
    for _ in range(200):
        _, st = call("/api/search")
        if not st["running"]:
            return st
        time.sleep(0.05)
    raise AssertionError("the search never finished")


def test_pages_need_this_computer_and_the_token(server):
    assert server("/", token="")[0] == 200
    assert server("/settings", token="")[0] == 200
    assert server("/ping", token="") == (200, app.PING)
    assert server("/api/state", token="")[0] == 403
    assert server("/api/state", token="wrong")[0] == 403
    assert server("/api/search", {"words": "x"}, token="")[0] == 403
    assert server("/api/state", host="evil.example:80")[0] == 403
    assert server("/", token="", host="evil.example:80")[0] == 403
    assert server("/nothing")[0] == 404


def test_first_run_asks_for_the_area(server, cfg_path):
    write_config(cfg_path, area="", extra="[[search]]\nname = 'Bikes'\nlocation = 'dublin'\n")
    status, st = server("/api/state")
    assert status == 200 and st["area"] == "" and st["area_suggestion"] == "dublin"
    status, r = server("/api/search", {"words": "microphone"})
    assert status == 400 and r["need_area"]
    status, r = server("/api/area", {"area": "my town"})
    assert status == 400 and "after /marketplace/" in r["error"]
    status, r = server("/api/area", {"area": "https://www.facebook.com/marketplace/cork/"})
    assert status == 200 and r["area"] == "cork"
    assert config.load(cfg_path).area == "cork"
    assert config.load(cfg_path).searches[0].name == "Bikes"  # the rest is kept


def test_search_shows_progress_then_results(server, tmp_path):
    assert server("/api/search", {"words": "  "})[0] == 400
    status, r = server("/api/search", {"words": "microphone"})
    assert status == 200 and r["search"]["running"] and r["search"]["words"] == "microphone"
    assert server("/api/search", {"words": "bike"})[0] == 409  # one at a time
    st = wait_for(server)
    assert st["code"] == 0 and "Looking at up to 5 pages on Marketplace..." in st["lines"]
    result = st["result"]
    assert result["words"] == "microphone" and result["area"] == "cork"
    assert len(result["items"]) == 6 and len(result["pages"]) == 5
    assert any(i["price"] == 0 and i["score"] >= result["threshold"] for i in result["items"])
    assert (tmp_path / "reports" / "find-cork-microphone.json").exists()

    _, state = server("/api/state")
    assert [r["words"] for r in state["recent"]] == ["microphone"]
    assert state["search"]["result"]["words"] == "microphone"  # shown again on reload

    status, again = server("/api/search", {"words": "Microphone"})  # within 10 min
    assert status == 200 and again["result"]["reused"] and not server.runner.running()
    status, saved = server(f"/api/results?key={state['recent'][0]['key']}")
    assert status == 200 and saved["result"]["words"] == "microphone"
    assert server("/api/results?key=nope")[0] == 404

    status, r = server("/api/search", {"words": "microphone", "fresh": True})
    assert status == 200 and r["search"]["running"]
    assert wait_for(server)["code"] == 0


def test_a_missing_photo_add_on_is_a_quiet_note(server, cfg_path, monkeypatch):
    monkeypatch.setenv("FAKE_NO_TAGGER", "1")
    write_config(cfg_path, extra="[photos]\ntagger = 'clip'\n")
    server("/api/search", {"words": "microphone"})
    st = wait_for(server)
    assert st["code"] == 0 and len(st["result"]["items"]) == 6
    assert "Photo recognition was skipped" in st["result"]["notes"][0]


def test_free_words_look_at_one_page(server):
    server("/api/search", {"words": "free sofa"})
    st = wait_for(server)
    assert st["pages"] == 1 and len(st["result"]["pages"]) == 1


def test_a_failed_search_says_why(server):
    server("/api/search", {"words": "boom"})
    st = wait_for(server)
    assert st["code"] != 0 and "window was closed" in st["error"]
    assert "result" not in st


def test_stop(server, monkeypatch):
    monkeypatch.setenv("FAKE_DELAY", "5")
    server("/api/search", {"words": "slow thing"})
    time.sleep(0.5)
    assert server("/api/search/stop", {}) == (200, {"stopped": True})
    st = wait_for(server)
    assert st["error"] == "Stopped." and "result" not in st
    assert server("/api/search/stop", {}) == (200, {"stopped": False})


def test_hourly_limit_is_explained(server, cfg_path):
    cfg = config.load(cfg_path)
    s = Store(cfg.data_path / "history.sqlite")
    s.save_find("k", "x", "cork", cfg.browser.max_pages_per_hour, "x")
    s.close()
    status, r = server("/api/search", {"words": "microphone"})
    assert status == 429 and "an hour" in r["error"]


def test_photos_need_the_token_too(server, cfg_path):
    images = config.load(cfg_path).data_path / "images"
    images.mkdir(parents=True)
    (images / "123.jpg").write_bytes(b"\xff\xd8\xff\xe0 a photo")
    t = server.token
    assert server(f"/img/123?t={t}") == (200, b"\xff\xd8\xff\xe0 a photo")
    assert server("/img/123?t=wrong")[0] == 403
    assert server("/img/123")[0] == 403
    assert server(f"/img/..%2Fconfig?t={t}")[0] == 404
    assert server(f"/img/999?t={t}")[0] == 404


def test_window_switch(server, cfg_path):
    status, r = server("/api/window", {"visible": False})
    assert status == 200 and r["window"] == {"visible": False, "logged_out": True}
    assert config.load(cfg_path).browser.headless
    server("/api/window", {"visible": True})
    assert not config.load(cfg_path).browser.headless


# ------------------------------------------------------------ the settings page


def test_settings_load_save_and_explain_mistakes(server, cfg_path):
    status, data = server("/api/config")
    assert status == 200 and data["problem"] == "" and data["config"]["area"] == "cork"
    assert "bicycle" in data["meta"]["default_labels"]
    cfg = data["config"]
    cfg["searches"] = [{"name": "Bikes", "location": "galway", "query": "bike"}]
    status, saved = server("/api/save", {"config": cfg})
    assert status == 200 and saved["config"]["searches"][0]["location"] == "galway"
    assert config.load(cfg_path).searches[0].query == "bike"
    cfg["searches"].append({"name": "Bikes", "location": "cork"})
    status, bad = server("/api/save", {"config": cfg})
    assert status == 400 and "different name" in bad["error"]
    assert server("/api/save", {"config": "nonsense"})[0] == 400
    status, got = server("/api/preview", {"searches": cfg["searches"]})
    assert status == 200 and len(got["searches"]) == 2


def test_broken_settings_file(server, cfg_path):
    cfg_path.write_text("area = cork\n", encoding="utf-8")  # no quotes
    status, st = server("/api/state")
    assert status == 200 and st["problem"]
    status, data = server("/api/config")
    assert data["problem"] and data["config"]["searches"] == []  # starts from the defaults
    status, r = server("/api/search", {"words": "mic"})
    assert status == 400 and "Fix your settings" in r["error"]


# --------------------------------------------------------------- the commands


def test_mpdeals_alone_opens_the_app(tmp_path, home, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(app, "serve", lambda *a, **kw: calls.append((a, kw)))
    monkeypatch.chdir(tmp_path)
    main([])
    assert calls[0][0][0] == Path("config.toml") and calls[0][1] == {"start": "/"}
    cfg = config.load(tmp_path / "config.toml")
    assert cfg.searches == [] and cfg.area == ""  # fresh settings, no example searches
    assert "Created" in capsys.readouterr().out
    main(["settings", "--no-open", "--port", "9999"])
    assert calls[1][0][2:] == (9999, False) and calls[1][1] == {"start": "/settings"}


def test_second_copy_opens_the_first(server, cfg_path, tmp_path, monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(app.webbrowser, "open", opened.append)
    app.serve(cfg_path, tmp_path, server.port, start="/settings")
    assert opened == [f"http://127.0.0.1:{server.port}/settings"]
    assert "already open" in capsys.readouterr().out


def test_port_used_by_something_else(cfg_path, tmp_path):
    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"something else")

        def log_message(self, *a):
            pass

    other = ThreadingHTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        with pytest.raises(SystemExit, match="busy"):
            app.serve(cfg_path, tmp_path, other.server_address[1], open_browser=False)
    finally:
        other.shutdown()
        other.server_close()


def test_results_file_name_matches_the_app(tmp_path):
    # The app finds a search's results where `mpdeals find` writes them.
    assert find.result_path(tmp_path, "free sofa", "cork").name == "find-cork-free-sofa.json"
