"""The settings page in a real (headless) browser: the simple part, Advanced, mistakes.

Skipped when Playwright or a Chromium/Chrome isn't available.
"""

import threading
from importlib import resources

import pytest

from mpdeals import app, config


@pytest.fixture
def served(tmp_path, home):
    path = tmp_path / "config.toml"
    text = resources.files("mpdeals").joinpath("config.example.toml").read_text("utf-8")
    path.write_text(text, encoding="utf-8")
    srv, url = app.make_server(path, tmp_path / "reports", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield path, url + "settings"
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


def test_the_few_settings_up_front(served, page):
    path, url = served
    page.goto(url)
    page.wait_for_selector('[data-path="area"]')
    assert not page.is_visible(".search")  # saved searches wait under Advanced
    page.fill('[data-path="area"]', "https://www.facebook.com/marketplace/cork/")
    page.select_option('[data-path="browser.pages_per_find"]', "3")
    page.uncheck("text=Show the browser window while it looks")
    page.click("#save")
    status_is(page, "Saved")
    cfg = config.load(path)
    assert (cfg.area, cfg.browser.pages_per_find, cfg.browser.headless) == ("cork", 3, True)
    assert len(cfg.searches) == 3  # untouched
    page.click("text=← Back to search")
    page.wait_for_selector("#words")
    assert page.errors == []


def test_saved_searches_under_advanced(served, page):
    path, url = served
    page.goto(url)
    page.click("details.advanced > summary")
    page.wait_for_function("document.getElementById('pages-total').textContent.includes('11')")
    page.fill('[data-path="searches.0.location"]', "cork")
    page.click("text=+ Add a saved search")
    page.fill('[data-path="searches.3.name"]', "Free sofas")
    page.fill('[data-path="searches.3.category"]', "free")
    page.select_option('[data-path="photos.tagger"]', "clip")
    page.click('[data-key="photo-3"] summary')
    page.click('.search[data-i="3"] .chips label:has-text("sofa")')
    for i in (2, 1):  # remove two, leaving the first and the new one
        page.click(f'.search[data-i="{i}"] [data-act="remove-search"]')
    page.click("#save")
    status_is(page, "Saved")
    cfg = config.load(path)
    assert [s.name for s in cfg.searches] == ["Bikes Dublin", "Free sofas"]
    assert cfg.searches[0].location == "cork" and cfg.searches[1].category == "free"
    assert cfg.searches[1].photo_shows == ["sofa"] and cfg.photos.tagger == "clip"
    assert page.locator("details.advanced").get_attribute("open") is not None  # stays open
    links = page.locator('[data-pages="0"] a')
    assert links.first.get_attribute("href").startswith(
        "https://www.facebook.com/marketplace/cork/"
    )
    assert page.errors == []


def test_mistakes_are_shown_and_nothing_is_saved(served, page):
    path, url = served
    before = path.read_text(encoding="utf-8")
    page.goto(url)
    page.fill('[data-path="area"]', "my town")
    page.click("#save")
    status_is(page, "Your area:")
    page.fill('[data-path="area"]', "cork")
    page.click("details.advanced > summary")
    page.fill('[data-path="searches.0.price_bands"]', "0, 50, lots")
    page.click("#save")
    status_is(page, "Fix the fields marked in red")
    page.fill('[data-path="searches.0.price_bands"]', "0, 50")
    page.fill('[data-path="searches.1.name"]', "Bikes Dublin")  # same name twice
    page.click("#save")
    status_is(page, "config.toml: each [[search]] needs a different name")
    assert path.read_text(encoding="utf-8") == before
    assert page.errors == []
