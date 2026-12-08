from importlib import resources

import pytest

from mpdeals import config, settings


@pytest.fixture
def example(tmp_path):
    path = tmp_path / "config.toml"
    text = resources.files("mpdeals").joinpath("config.example.toml").read_text("utf-8")
    path.write_text(text, encoding="utf-8")
    return path


def test_round_trip_keeps_every_setting(example):
    before = config.load(example)
    after = config.parse(settings.to_toml(settings.to_dict(before)))
    assert after.searches == before.searches
    assert after.browser == before.browser
    assert after.references == before.references
    assert after.photos == before.photos
    assert after.ebay == before.ebay
    assert (after.data_dir, after.report_threshold) == (before.data_dir, before.report_threshold)
    assert after.area == before.area


def test_area_and_no_saved_searches(example):
    data = settings.to_dict(config.load(example))
    data.update(area="https://www.facebook.com/marketplace/cork/", searches=[])
    cfg = settings.save(example, data)
    assert cfg.area == "cork" and cfg.searches == []
    assert config.load(example).area == "cork"


def test_awkward_text_survives(example):
    data = settings.to_dict(config.load(example))
    data["searches"][0]["name"] = 'Say "free" \\ €5\nnew line'
    data["searches"][0]["query"] = "café chairs"
    data["data_dir"] = "C:\\Users\\Seán\\mpdeals data"
    data["report_threshold"] = 27.5
    data["photos"]["tagger"] = "clip"
    data["searches"][1]["photo_shows"] = ["bicycle", "sofa"]
    cfg = config.parse(settings.to_toml(data))
    assert cfg.searches[0].name == 'Say "free" \\ €5\nnew line'
    assert cfg.searches[0].query == "café chairs"
    assert cfg.data_dir == "C:\\Users\\Seán\\mpdeals data"
    assert cfg.report_threshold == 27.5
    assert cfg.searches[1].photo_shows == ["bicycle", "sofa"]


def test_page_values_are_converted(example):
    data = settings.to_dict(config.load(example))
    s = data["searches"][0]
    s.update(min_price="", max_price="250", radius_km=None, days_since_listed="7")
    s["price_bands"] = ["0", 100]
    data["browser"]["delay_seconds"] = ["2", 5]
    cfg = config.parse(settings.to_toml(data))
    got = cfg.searches[0]
    assert (got.min_price, got.max_price, got.radius_km, got.days_since_listed) == (
        None,
        250,
        None,
        7,
    )
    assert got.price_bands == [0, 100]
    assert cfg.browser.delay_seconds == (2, 5)


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda d: d["searches"][1].update(name=d["searches"][0]["name"]), "different name"),
        (lambda d: d["searches"][0].update(location="", url=""), "needs a location or a url"),
        (lambda d: d["searches"][0].update(max_price="lots"), "isn't a valid value"),
        (lambda d: d["searches"][0].update(colour="red"), "unknown setting"),
        (lambda d: d["searches"][0].update(name=""), "needs a name"),
        (lambda d: d.update(area="my town"), "Your area"),
        (lambda d: d["browser"].update(mode="sneaky"), "mode must be"),
        (lambda d: d["browser"].update(headless="yes"), "isn't a valid value"),
        (lambda d: d["references"].append({"match": "sofa", "new_price": None}), "new price"),
        (lambda d: d["ebay"].update(password="x"), "[ebay]"),
        (lambda d: d["searches"][0].update(photo_shows=["spaceship"]), "isn't in [photos] labels"),
        (lambda d: d.update(extra={}), "unknown section"),
    ],
)
def test_bad_settings_are_refused_and_file_kept(example, change, message):
    before = example.read_text(encoding="utf-8")
    data = settings.to_dict(config.load(example))
    change(data)
    with pytest.raises(ValueError, match=message.replace("[", r"\[").replace("]", r"\]")):
        settings.save(example, data)
    assert example.read_text(encoding="utf-8") == before
    assert not example.with_name("config.toml.bak").exists()


def test_save_keeps_a_backup_and_skips_empty_price_rows(example):
    before = example.read_text(encoding="utf-8")
    data = settings.to_dict(config.load(example))
    data["searches"][0]["location"] = "cork"
    data["references"].append({"match": "", "new_price": None, "source": ""})
    cfg = settings.save(example, data)
    assert cfg.searches[0].location == "cork" and len(cfg.references) == 2
    assert example.with_name("config.toml.bak").read_text(encoding="utf-8") == before
    assert config.load(example).searches[0].location == "cork"


def test_preview_lists_the_pages_each_search_loads(example):
    data = settings.to_dict(config.load(example))
    data["searches"].append({"name": "No area", "location": ""})
    got = settings.preview(data["searches"])
    assert len(got[0]["pages"]) == 4  # bands 0-50, 50-150, 150-300, 300-600
    assert got[0]["pages"][0]["url"].startswith("https://www.facebook.com/marketplace/dublin/")
    assert len(got[1]["pages"]) == 1
    assert len(got[2]["pages"]) == 6  # 2 categories x 3 bands
    assert "needs an area" in got[3]["error"]
