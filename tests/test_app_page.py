"""The app page in a real (headless) browser: area, search, progress, results.

Searches run tests/fake_find.py: the real `mpdeals find`, with made-up listings
instead of Marketplace. Skipped when Playwright or a Chromium/Chrome isn't available.
"""

import sys
import threading
from pathlib import Path

import pytest

from mpdeals import app, config

FAKE_FIND = Path(__file__).parent / "fake_find.py"


@pytest.fixture
def served(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_DELAY", "0.05")
    path = tmp_path / "config.toml"
    data = (tmp_path / "data").as_posix()
    path.write_text(f"data_dir = '{data}'\n", encoding="utf-8")
    runner = app.Runner([sys.executable, str(FAKE_FIND)])
    srv, url = app.make_server(path, tmp_path / "reports", 0, runner=runner)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield path, url
    runner.stop()
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def page(chromium):
    ctx = chromium[0].new_context()
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    yield pg
    ctx.close()


def set_area(page, area="cork"):
    page.wait_for_selector("#first:not([hidden])")
    page.fill("#first-area", area)
    page.click("#first-form button")
    page.wait_for_selector(f"#area-line b:has-text('{area}')")


def search(page, words):
    page.fill("#words", words)
    page.press("#words", "Enter")


def test_first_search(served, page):
    path, url = served
    page.goto(url)
    set_area(page)
    assert config.load(path).area == "cork"
    search(page, "microphone")
    page.wait_for_selector("#results:not([hidden])", timeout=20_000)
    assert "good deal" in page.text_content("#h-results")
    assert "near cork" in page.text_content("#h-results")
    deals = page.locator(".card").count()
    assert 1 <= deals < 6
    page.click("#show-all")
    assert page.locator(".card").count() == 6
    page.check("#free")
    assert page.locator(".card").count() == 1
    assert "FREE" in page.text_content(".card .price")
    page.click("#how summary")
    assert page.locator("#how-body li").count() == 5
    page.wait_for_selector("#recent button:has-text('microphone')")
    assert page.errors == []


def test_progress_explains_the_browser_window(served, page, monkeypatch):
    path, url = served
    monkeypatch.setenv("FAKE_DELAY", "0.6")
    page.goto(url)
    set_area(page)
    search(page, "desk under 80")
    page.wait_for_selector("#progress:not([hidden])")
    assert "Looking for “desk under 80” near cork" in page.text_content("#h-progress")
    page.wait_for_function("document.getElementById('step').textContent.includes('Page')")
    assert page.is_visible("#window-note")
    assert page.is_disabled("#go") and page.text_content("#go") == "Looking…"
    page.click("#hide-window")
    page.wait_for_selector("#window-note:has-text('without a window')")
    assert config.load(path).browser.headless
    page.wait_for_selector("#results:not([hidden])", timeout=20_000)
    assert page.is_hidden("#progress")
    assert page.is_enabled("#go") and page.text_content("#go") == "Find deals"
    assert page.errors == []


def test_problems_are_shown_plainly(served, page):
    _, url = served
    page.goto(url)
    set_area(page)
    search(page, "boom")
    page.wait_for_selector("#error:not([hidden])", timeout=20_000)
    assert "window was closed" in page.text_content("#error-text")
    search(page, "")
    page.wait_for_selector("#msg:has-text('Type what you')")
    assert page.errors == []


def test_results_come_back_after_a_reload_and_from_recent(served, page):
    _, url = served
    page.goto(url)
    set_area(page)
    search(page, "microphone")
    page.wait_for_selector("#results:not([hidden])", timeout=20_000)
    page.reload()
    page.wait_for_selector("#results:not([hidden])")  # the last search, shown again
    assert page.input_value("#words") == "microphone"
    page.evaluate("document.getElementById('results').hidden = true")
    page.click("#recent button:has-text('microphone')")
    page.wait_for_selector("#results:not([hidden])")
    search(page, "microphone")  # again within 10 minutes: no new search
    page.wait_for_selector("#when button:has-text('Look again now')")
    assert page.errors == []


def test_change_area(served, page):
    path, url = served
    page.goto(url)
    set_area(page)
    page.click("#change-area")
    page.fill("#area-input", "galway")
    page.click("#area-form button[type=submit]")
    page.wait_for_selector("#area-line b:has-text('galway')")
    assert config.load(path).area == "galway"
    assert page.errors == []


def test_photo_add_on_missing_is_only_a_note(served, page, monkeypatch):
    path, url = served
    monkeypatch.setenv("FAKE_NO_TAGGER", "1")
    path.write_text(path.read_text(encoding="utf-8") + "[photos]\ntagger = 'clip'\n", "utf-8")
    page.goto(url)
    set_area(page)
    search(page, "microphone")
    page.wait_for_selector("#results:not([hidden])", timeout=20_000)
    assert "Photo recognition was skipped" in page.text_content("#notes")
    assert page.is_hidden("#error")
    assert page.errors == []


def dark_on_light(rgb: str) -> bool:
    r, g, b = (int(x) for x in rgb[rgb.index("(") + 1 : rgb.index(")")].split(",")[:3])
    return r + g + b < 200


def test_readable_with_a_dark_system_theme(served, chromium):
    _, url = served
    ctx = chromium[0].new_context(color_scheme="dark")
    pg = ctx.new_page()
    pg.goto(url)
    pg.wait_for_selector("#first:not([hidden])")
    # Some browsers or add-ons paint the page white whatever it asks for: the text
    # has to stay dark either way.
    pg.add_style_tag(content="html, body { background: #fff !important; }")
    for sel in ("h1", ".brand", "#first h2", "#msg"):
        assert dark_on_light(pg.eval_on_selector(sel, "e => getComputedStyle(e).color")), sel
    ctx.close()
