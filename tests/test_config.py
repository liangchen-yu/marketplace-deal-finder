from pathlib import Path

import pytest

from mpdeals import config
from mpdeals.browser import search_url

EXAMPLE = Path(__file__).resolve().parent.parent / "src/mpdeals/config.example.toml"


def test_example_config_loads_and_builds_urls():
    cfg = config.load(EXAMPLE)
    urls = [search_url(s) for s in cfg.searches]
    assert urls[0].startswith("https://www.facebook.com/marketplace/dublin/search/?")
    assert "query=bike" in urls[0] and "maxPrice=600" in urls[0]
    assert urls[1].startswith("https://www.facebook.com/marketplace/dublin/free/")
    assert cfg.references[0].new_price == 900
    assert cfg.ebay["enabled"] is False


def test_pasted_url_wins():
    s = config.Search(name="x", url="https://www.facebook.com/marketplace/123/search?query=tv")
    assert search_url(s) == s.url


@pytest.mark.parametrize(
    "body, msg",
    [
        ('[[search]]\nname = "a"\nqeury = "typo"\n', "unknown setting"),
        ('[[search]]\nname = "a"\n[[search]]\nname = "a"\n', "different name"),
        ("[browser]\nheadless = true\n", "at least one"),
        ("[[search]\n", "Expected"),
    ],
)
def test_bad_configs_explain_themselves(tmp_path, body, msg):
    p = tmp_path / "c.toml"
    p.write_text(body)
    with pytest.raises(SystemExit, match=msg):
        config.load(p)


def test_missing_config_points_to_init(tmp_path):
    with pytest.raises(SystemExit, match="mpdeals init"):
        config.load(tmp_path / "nope.toml")
