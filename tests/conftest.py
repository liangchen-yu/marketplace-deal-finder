import pytest


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A made-up home folder, for tests whose settings keep data in ~/.mpdeals."""
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("USERPROFILE", str(path))  # what ~ means on Windows
    return path


@pytest.fixture(scope="module")
def chromium():
    """A headless browser for the browser tests: Playwright's Chromium, else installed
    Chrome. Tests that use it are skipped when neither is available."""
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
