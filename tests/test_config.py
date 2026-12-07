from pathlib import Path

from mpdeals import config
from mpdeals.browser import search_url

ROOT = Path(__file__).resolve().parent.parent


def test_example_config_loads_and_builds_urls():
    cfg = config.load(ROOT / "config.example.toml")
    urls = [search_url(s) for s in cfg.searches]
    assert urls[0].startswith("https://www.facebook.com/marketplace/dublin/search/?")
    assert "query=bike" in urls[0] and "maxPrice=600" in urls[0]
    assert urls[1].startswith("https://www.facebook.com/marketplace/dublin/free/")


def test_pasted_url_wins():
    s = config.Search(name="x", url="https://www.facebook.com/marketplace/123/search?query=tv")
    assert search_url(s) == s.url
