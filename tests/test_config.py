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
        ('area = "my town"\n', "isn't a Marketplace area"),
        ("[[search]\n", "Expected"),
    ],
)
def test_bad_configs_explain_themselves(tmp_path, body, msg):
    p = tmp_path / "c.toml"
    p.write_text(body, encoding="utf-8")
    with pytest.raises(SystemExit, match=msg):
        config.load(p)


def test_saved_searches_are_optional(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('area = "Cork"\n[browser]\nheadless = true\n', encoding="utf-8")
    cfg = config.load(p)
    assert cfg.searches == [] and cfg.area == "cork" and cfg.browser.headless


@pytest.mark.parametrize(
    "typed, area",
    [
        ("cork", "cork"),
        ("  Dublin ", "dublin"),
        ("https://www.facebook.com/marketplace/galway/", "galway"),
        ("https://www.facebook.com/marketplace/106078429431815/search?query=tv", "106078429431815"),
        ("", ""),
    ],
)
def test_area_from_what_people_type(typed, area):
    assert config.clean_area(typed) == area


@pytest.mark.parametrize(
    "typed", ["new york", "https://www.facebook.com/marketplace/item/123/", "cork!"]
)
def test_area_mistakes_are_explained(typed):
    with pytest.raises(ValueError, match="after /marketplace/"):
        config.clean_area(typed)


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
    p.write_text('[browser]\nmode = "sneaky"\n[[search]]\nname = "a"\n', encoding="utf-8")
    with pytest.raises(SystemExit, match="mode must be"):
        config.load(p)


def test_photo_shows_must_be_a_known_label(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text(
        '[photos]\ntagger = "clip"\n[[search]]\nname = "a"\nphoto_shows = ["unicorn"]\n',
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="unicorn"):
        config.load(p)
    p.write_text(
        '[photos]\ntagger = "clip"\n[[search]]\nname = "a"\nphoto_shows = ["bicycle"]\n',
        encoding="utf-8",
    )
    assert config.load(p).searches[0].photo_shows == ["bicycle"]


def test_notepad_bom_and_windows_path_hint(tmp_path):
    p = tmp_path / "c.toml"
    p.write_bytes(b'\xef\xbb\xbf[[search]]\nname = "a"\n')
    assert config.load(p).searches[0].name == "a"
    p.write_text('[[search]]\nname = "a"\nurl = "C:\\Users\\me"\n', encoding="utf-8")
    with pytest.raises(SystemExit, match="forward slashes"):
        config.load(p)


def test_doctor_reports_without_crashing(tmp_path, capsys):
    from mpdeals import doctor

    doctor.run(str(tmp_path / "missing.toml"), check_browser_start=False)
    out = capsys.readouterr().out
    assert "No settings file" in out and "Run: mpdeals  (it creates one)" in out
    p = tmp_path / "c.toml"
    p.write_text(
        f'data_dir = "{tmp_path.as_posix()}/data"\n[[search]]\nname = "a"\n', encoding="utf-8"
    )
    assert doctor.run(str(p), check_browser_start=False) == 0
    out = capsys.readouterr().out
    assert "1 saved search," in out and "[FAIL]" not in out
    assert "area isn't set" in out
