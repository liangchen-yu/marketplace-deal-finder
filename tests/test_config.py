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


def test_price_bands_and_categories_expand_into_slices():
    from mpdeals.browser import expand

    s = config.Search(name="Bikes", query="bike", max_price=300, price_bands=[0, 50, 150])
    slices = expand([s])
    assert [(x.min_price, x.max_price) for _, x in slices] == [(0, 50), (50, 150), (150, 300)]
    assert all(parent == "Bikes" for parent, _ in slices)
    assert all(x.sort_by == "creation_time_descend" for _, x in slices)
    assert "minPrice=50" in search_url(slices[1][1]) and "maxPrice=150" in search_url(slices[1][1])

    open_ended = expand([config.Search(name="x", min_price=20, price_bands=[0, 10, 100])])
    assert [(x.min_price, x.max_price) for _, x in open_ended] == [(20, 100), (100, None)]

    cats = expand(
        [
            config.Search(
                name="c", categories=["furniture", "electronics"], max_price=80, price_bands=[0, 30]
            )
        ]
    )
    assert len(cats) == 4
    assert "/marketplace/dublin/electronics/" in search_url(cats[-1][1])


def test_example_defaults_to_logged_out_and_mode_is_checked(tmp_path):
    assert config.load(EXAMPLE).browser.mode == "logged_out"
    p = tmp_path / "c.toml"
    p.write_text('[browser]\nmode = "sneaky"\n[[search]]\nname = "a"\n')
    with pytest.raises(SystemExit, match="mode must be"):
        config.load(p)


def test_photo_shows_must_be_a_known_label(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[photos]\ntagger = "clip"\n[[search]]\nname = "a"\nphoto_shows = ["unicorn"]\n')
    with pytest.raises(SystemExit, match="unicorn"):
        config.load(p)
    p.write_text('[photos]\ntagger = "clip"\n[[search]]\nname = "a"\nphoto_shows = ["bicycle"]\n')
    assert config.load(p).searches[0].photo_shows == ["bicycle"]
