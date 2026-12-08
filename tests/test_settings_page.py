"""The settings page in a real (headless) browser: edit, save, see mistakes, scan.

Skipped when Playwright or a Chromium/Chrome isn't available.
"""

import sys
import threading
from importlib import resources

import pytest

from mpdeals import config, settings


@pytest.fixture
def app(tmp_path):
    path = tmp_path / "config.toml"
    text = resources.files("mpdeals").joinpath("config.example.toml").read_text("utf-8")
    path.write_text(text, encoding="utf-8")
    runner = settings.ScanRunner([sys.executable, "-c", "print('[Bikes Dublin] 12 listings')"])
    srv, url = settings.make_server(path, tmp_path / "reports", 0, runner=runner)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield path, url
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def page(chromium):
    ctx = chromium[0].new_context()
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("dialog", lambda d: d.accept())
    yield pg
    ctx.close()


def status_is(pg, start):
    pg.wait_for_function(
        "s => document.getElementById('status').textContent.startsWith(s)", arg=start
    )


def test_change_area_and_add_a_search(app, page):
    path, url = app
    page.goto(url)
    page.wait_for_selector(".search")
    page.wait_for_function("document.getElementById('pages-total').textContent.includes('11')")
    page.fill('[data-path="searches.0.location"]', "cork")
    page.click("text=+ Add a search")
    page.fill('[data-path="searches.3.name"]', "Free sofas")
    page.fill('[data-path="searches.3.category"]', "free")
    page.select_option('[data-path="photos.tagger"]', "clip")
    page.click('[data-key="photo-3"] summary')
    page.click('.search[data-i="3"] .chips label:has-text("sofa")')
    page.click("#save")
    status_is(page, "Saved")
    cfg = config.load(path)
    assert cfg.searches[0].location == "cork"
    assert (cfg.searches[3].name, cfg.searches[3].category) == ("Free sofas", "free")
    assert cfg.searches[3].photo_shows == ["sofa"] and cfg.photos.tagger == "clip"
    links = page.locator('[data-pages="0"] a')
    assert links.first.get_attribute("href").startswith(
        "https://www.facebook.com/marketplace/cork/"
    )
    assert page.errors == []


def test_mistakes_are_shown_and_nothing_is_saved(app, page):
    path, url = app
    before = path.read_text(encoding="utf-8")
    page.goto(url)
    page.wait_for_selector(".search")
    page.fill('[data-path="searches.0.price_bands"]', "0, 50, lots")
    page.click("#save")
    status_is(page, "Fix the fields marked in red")
    page.fill('[data-path="searches.0.price_bands"]', "0, 50")
    page.fill('[data-path="searches.1.name"]', "Bikes Dublin")  # same name twice
    page.click("#save")
    status_is(page, "config.toml: each [[search]] needs a different name")
    assert path.read_text(encoding="utf-8") == before
    assert page.errors == []


def test_scan_now_shows_the_output(app, page):
    _, url = app
    page.goto(url)
    page.wait_for_selector(".search")
    page.click("#scan")
    status_is(page, "Scan finished")
    assert "[Bikes Dublin] 12 listings" in page.text_content("#log")
    page.click("#open-report")
    status_is(page, "No report yet")
    assert page.errors == []
