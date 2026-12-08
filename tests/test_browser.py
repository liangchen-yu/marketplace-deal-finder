"""Browser tests against made-up pages shaped like Marketplace (tests/fixtures/marketplace).

They need Playwright and a Chromium/Chrome. They're skipped when neither is
available, so `pytest` still works on a plain install.
"""

import json
import re
import shutil
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from mpdeals import browser
from mpdeals.config import BrowserConfig, Search
from mpdeals.parse import parse_cards

FIXTURES = Path(__file__).parent / "fixtures" / "marketplace"


# ----------------------------------------------------------- no browser needed


def embedded_blobs(name: str) -> list[str]:
    html = (FIXTURES / name).read_text(encoding="utf-8")
    blobs = re.findall(r'<script type="application/json"[^>]*>(.*?)</script>', html, re.S)
    return [b for b in blobs if "marketplace_listing_title" in b]


def test_cards_from_embedded_page_data():
    cards = browser.cards_from_embedded(embedded_blobs("embedded_only.html"))
    assert [c["href"] for c in cards] == ["/marketplace/item/3001/", "/marketplace/item/3002/"]
    got = {x.id: x for x in parse_cards(cards)}
    assert (got["3001"].price, got["3001"].original_price) == (90, 150)
    assert got["3001"].title == "Dyson V11 vacuum" and got["3001"].location == "Galway"
    assert got["3002"].is_free and got["3002"].status == ["pending"]
    assert got["3002"].location == "Galway, G"


def test_cards_from_embedded_ignores_junk():
    assert browser.cards_from_embedded(["not json", "[]", '{"a": {"b": 1}}']) == []


def test_merge_prefers_dom_and_fills_gaps():
    dom = [
        {"href": "/marketplace/item/1/", "text": "€5\nLamp", "img": ""},
        {"href": "/marketplace/item/2/", "text": "", "img": ""},
    ]
    emb = [
        {
            "href": "/marketplace/item/1/",
            "title": "X",
            "price_text": "€9",
            "img": "/p/1.jpg",
            "status": ["pending"],
        },
        {"href": "/marketplace/item/2/", "title": "Chair", "price_text": "€7", "img": ""},
        {"href": "/marketplace/item/3/", "title": "Desk", "price_text": "Free", "img": ""},
    ]
    merged = browser.merge_cards(dom, emb)
    got = {x.id: x for x in parse_cards(list(merged.values()))}
    assert got["1"].title == "Lamp" and got["1"].price == 5  # screen text wins
    assert got["1"].status == ["pending"]
    assert merged["1"]["img"] == "/p/1.jpg"
    assert got["2"].title == "Chair" and got["3"].is_free


@pytest.mark.parametrize(
    "state, words",
    [
        ({"login_redirect": True}, "login page"),
        ({"login_form": True, "item_links": 0}, "login wall"),
        ({"cookie_banner": True, "item_links": 0}, "cookie"),
        ({"item_links": 0}, "changed its layout"),
        ({"item_links": 4}, ""),
    ],
)
def test_explain(state, words):
    assert words in browser.explain(state)


# ------------------------------------------------------------- with a browser


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    root = tmp_path_factory.mktemp("site")
    for f in FIXTURES.glob("*.html"):
        shutil.copy(f, root / f.name)
    (root / "photos").mkdir()
    for n in (1001, 1002, 2001, 2002, 2003, 3001, 3002):
        (root / "photos" / f"{n}.jpg").write_bytes(b"\xff\xd8\xff\xe0 fake jpeg " + str(n).encode())

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(scope="module")
def chromium():
    sync_api = pytest.importorskip("playwright.sync_api")
    p = sync_api.sync_playwright().start()
    browser_, channel = None, ""
    for ch in ("", "chrome"):
        try:
            browser_ = p.chromium.launch(headless=True, **({"channel": ch} if ch else {}))
            channel = ch
            break
        except Exception:
            continue
    if browser_ is None:
        p.stop()
        pytest.skip("no Chromium or Chrome available for Playwright")
    yield browser_, channel
    browser_.close()
    p.stop()


@pytest.fixture
def page(chromium):
    ctx = chromium[0].new_context(locale="en-IE")
    pg = ctx.new_page()
    yield pg
    ctx.close()


def cfg(**kw) -> BrowserConfig:
    base = dict(delay_seconds=(0.01, 0.02), page_timeout_seconds=2, headless=True)
    return BrowserConfig(**{**base, **kw})


def scan(page, site, name, tmp_path=None, **kw):
    s = Search(name=name, url=f"{site}/{name}")
    return browser.scan_slice(page, s, cfg(**kw), debug_dir=tmp_path)


def test_normal_page(page, site, tmp_path):
    res = scan(page, site, "normal.html")
    assert res.status == "ok" and sorted(res.cards) == ["1001", "1002", "1003"]
    got = {x.id: x for x in parse_cards(list(res.cards.values()))}
    assert (got["1001"].price, got["1001"].original_price) == (120, 200)
    assert got["1001"].title == "Trek road bike" and got["1001"].location == "Dublin, D"
    assert got["1002"].is_free
    assert got["1003"].price == 1250 and got["1003"].status == ["just listed"]
    saved = browser.save_images(page, res.cards, tmp_path / "img")
    assert saved == 2  # 1003 only had a lazy-load placeholder
    assert (tmp_path / "img" / "1001.jpg").read_bytes().endswith(b"1001")
    assert not list(tmp_path.glob("*.png"))  # no debug snapshot when all is well


def test_aria_and_alt_fallbacks(page, site):
    res = scan(page, site, "aria_only.html")
    got = {x.id: x for x in parse_cards(list(res.cards.values()))}
    assert (got["2001"].title, got["2001"].price, got["2001"].location) == (
        "Oak dining table",
        80,
        "Cork",
    )
    assert got["2002"].is_free and got["2002"].title == "Armchair"
    assert (got["2003"].title, got["2003"].price) == ("Desk lamp", 15)


def test_embedded_data_fallback(page, site):
    res = scan(page, site, "embedded_only.html")
    assert sorted(res.cards) == ["3001", "3002"]
    assert res.cards["3001"]["img"].endswith("/photos/3001.jpg")


def test_login_wall_logged_out_reads_visible_cards(page, site):
    res = scan(page, site, "login_wall.html")
    assert sorted(res.cards) == ["4001", "4002"]
    assert "login wall" in res.note


def test_login_wall_logged_in_stops(page, site):
    res = scan(page, site, "login_wall.html", mode="logged_in")
    assert res.status == "login_wall" and not res.cards


def test_login_redirect(page, site, tmp_path):
    res = scan(page, site, "login/", tmp_path)
    assert res.status == "login_wall" and "login page" in res.note
    assert res.debug_file


def test_cookie_banner_is_declined_never_accepted(page, site):
    res = scan(page, site, "cookie_banner.html")
    assert page.evaluate("window.choice") == "decline"
    assert sorted(res.cards) == ["5001"]


def test_cookie_banner_left_alone(page, site, tmp_path):
    res = scan(page, site, "cookie_banner.html", tmp_path, cookie_banner="leave")
    assert page.evaluate("window.choice") is None
    assert res.status == "empty" and "cookie" in res.note


def test_empty_page_saves_debug_snapshot(page, site, tmp_path):
    res = scan(page, site, "empty.html", tmp_path)
    assert res.status == "empty" and "layout" in res.note
    png = Path(res.debug_file)
    assert png.exists() and png.with_suffix(".html").exists()
    assert json.loads(png.with_suffix(".json").read_text(encoding="utf-8"))["item_links"] == 0


def test_collect_merges_slices_and_logs(page, site, tmp_path):
    searches = [
        Search(name="A", url=f"{site}/normal.html"),
        Search(name="B", url=f"{site}/aria_only.html"),
        Search(name="C", url=f"{site}/empty.html"),
    ]
    log: list[dict] = []
    out = browser.collect(
        searches,
        cfg(),
        image_dir=tmp_path / "img",
        debug_dir=tmp_path / "debug",
        log=log,
        page=page,
    )
    assert {k: len(v) for k, v in out.items()} == {"A": 3, "B": 3, "C": 0}
    assert [entry["status"] for entry in log] == ["ok", "ok", "empty"]
    assert len(list((tmp_path / "img").glob("*.jpg"))) == 5


def test_collect_respects_page_cap(page, site, capsys):
    searches = [Search(name=f"S{i}", url=f"{site}/normal.html") for i in range(3)]
    out = browser.collect(searches, cfg(max_pages_per_run=2), page=page)
    assert [len(v) for v in out.values()] == [3, 3, 0]
    assert "skips 1" in capsys.readouterr().out
