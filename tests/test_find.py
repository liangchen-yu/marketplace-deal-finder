"""The search box: words, area, reusing results, the hourly limit and price ranges."""

import json
import time

import pytest

from mpdeals import browser, find
from mpdeals.cli import main
from mpdeals.config import BrowserConfig, Config, Search
from mpdeals.store import Store


def card(n: int, price: float | None, title: str = "Microphone") -> dict:
    shown = "Free" if price == 0 else f"€{price:g}"
    return {"href": f"/marketplace/item/{n}/", "text": f"{shown}\n{title} {n}\nCork", "img": ""}


def make_cfg(tmp_path, **browser_kw) -> Config:
    b = BrowserConfig(**{"delay_seconds": (0.01, 0.02), **browser_kw})
    return Config(searches=[], browser=b, data_dir=str(tmp_path / "data"), area="cork")


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "history.sqlite")
    yield s
    s.close()


# ------------------------------------------------------------------- the words


@pytest.mark.parametrize(
    "text, expected",
    [
        ("microphone", ("microphone", None, False)),
        ("  shure   sm58 ", ("shure sm58", None, False)),
        ("bike under 100", ("bike", 100.0, False)),
        ("bike under €150", ("bike", 150.0, False)),
        ("desk below 49,50 euro", ("desk", 49.5, False)),
        ("Free sofa", ("sofa", None, True)),
        ("free", ("free", None, False)),  # just "free" is the word itself
        ("under 100", ("under 100", None, False)),  # no words before the price
    ],
)
def test_parse_words(text, expected):
    assert find.parse_words(text) == expected


def test_same_search_same_key_and_file(tmp_path):
    assert find.key_for("Bike  under 100", "Cork") == find.key_for("bike under 100", "cork")
    path = find.result_path(tmp_path, "Bike under €100!", "cork")
    assert path.name == "find-cork-bike-under-100.json"


# ------------------------------------------------------------ price ranges


@pytest.mark.parametrize("x, nice", [(3.4, 3), (37, 35), (140, 150), (780, 800), (1234, 1000)])
def test_nice_edges(x, nice):
    assert browser._nice(x) == nice


def test_price_slices_split_where_the_prices_are():
    base = Search(name="mic", location="cork", query="mic")
    cards = [card(n, p) for n, p in enumerate([0, 10, 20, 30, 40, 60, 80, 120, 200, 400], 1)]
    got = browser.price_slices(base, cards, 3)
    assert [(s.min_price, s.max_price) for s in got] == [(0, 40), (40, 100), (100, None)]
    assert all(s.sort_by == "creation_time_descend" for s in got)
    assert got[0].name == "mic [0-40]" and got[2].name == "mic [100+]"
    skip = browser.price_slices(base, cards, 3, skip_free=True)
    assert skip[0].min_price == 1  # free listings have their own page


def test_price_slices_stay_inside_your_price():
    base = Search(name="mic", location="cork", query="mic", max_price=100)
    cards = [card(n, p) for n, p in enumerate([10, 20, 30, 40, 60, 80, 95, 150], 1)]
    got = browser.price_slices(base, cards, 2)
    assert got[0].min_price == 0 and got[-1].max_price == 100
    assert all(s.max_price <= 100 for s in got)


def test_no_price_slices_when_there_is_little_to_split():
    base = Search(name="mic", location="cork", query="mic")
    few = [card(n, p) for n, p in enumerate([10, 20, 30], 1)]
    many = [card(n, p) for n, p in enumerate(range(10, 200, 10), 1)]
    assert browser.price_slices(base, few, 3) == []
    assert browser.price_slices(base, many, 0) == []
    upper = browser.price_slices(base, many, 1)  # one page left: the upper half
    assert [(s.min_price, s.max_price) for s in upper] == [(100, None)]


# ----------------------------------------------------- reuse and hourly limit


def test_reuse_only_recent_results_with_listings(tmp_path, store):
    result = tmp_path / "r.json"
    result.write_text(json.dumps({"items": [{"id": "1"}], "when": time.time()}), encoding="utf-8")
    store.save_find(find.key_for("mic", "cork"), "mic", "cork", 5, str(result))
    data = find.reuse(store, "Mic", "cork")
    assert data["reused"] and data["items"] == [{"id": "1"}]
    later = time.time() + find.REUSE_MINUTES * 60 + 1
    assert find.reuse(store, "mic", "cork", now=later) is None
    assert find.reuse(store, "mic", "galway") is None
    result.write_text(json.dumps({"items": []}), encoding="utf-8")
    assert find.reuse(store, "mic", "cork") is None  # nothing last time: look again


def test_hourly_limit(tmp_path, store):
    cfg = make_cfg(tmp_path, pages_per_find=5, max_pages_per_hour=12)
    assert find.pages_allowed(cfg, store) == 5
    store.save_find("k", "a", "cork", 5, "x")
    store.save_find("k", "b", "cork", 5, "x")
    assert find.pages_allowed(cfg, store) == 2  # only 2 left this hour
    store.save_find("k", "c", "cork", 2, "x")
    with pytest.raises(SystemExit, match=r"stops at 12 an hour: try again in about 60 min"):
        find.pages_allowed(cfg, store)
    assert find.pages_allowed(cfg, store, now=time.time() + 3601) == 5


# ------------------------------------------------------------ a whole search


@pytest.fixture
def fake_browser(monkeypatch):
    """find_cards without a browser: records what it was asked for."""
    calls = []

    def fake(base, cfg, pages, image_dir=None, debug_dir=None, log=None, page=None):
        calls.append((base, pages))
        log += [{"slice": base.name, "url": "u", "status": "ok", "listings": 3, "note": ""}]
        log += [{"slice": f"{base.name} [free]", "url": "u", "status": "ok", "listings": 1}]
        return list(FAKE_CARDS)

    monkeypatch.setattr(browser, "find_cards", fake)
    return calls


FAKE_CARDS = [card(1, 0, "Microphone stand"), card(2, 40), card(3, 45), card(4, 50), card(5, 9)]


def test_search_scores_saves_and_reuses(tmp_path, fake_browser, capsys):
    cfg, out = make_cfg(tmp_path), tmp_path / "reports"
    data = find.run(cfg, "microphone", "", out)
    assert data["words"] == "microphone" and data["area"] == "cork"
    scores = [i["score"] for i in data["items"]]
    assert len(scores) == 5 and scores == sorted(scores, reverse=True)  # best first
    free = next(i for i in data["items"] if i["price"] == 0)
    assert free["score"] >= data["threshold"] and data["problem"] == ""
    assert [p["slice"] for p in data["pages"]] == ["microphone", "microphone [free]"]
    assert (out / "find-cork-microphone.json").exists()
    assert (out / "find-cork-microphone.html").exists()
    assert not (out / "latest.html").exists()  # that stays your saved searches' report
    base, pages = fake_browser[0]
    assert (base.query, base.location, base.sort_by, pages) == (
        "microphone",
        "cork",
        "creation_time_descend",
        5,
    )
    assert "A browser window opens" in capsys.readouterr().out

    again = find.run(cfg, "Microphone", "", out)
    assert again["reused"] and len(fake_browser) == 1
    assert "You searched this" in capsys.readouterr().out
    find.run(cfg, "microphone", "", out, fresh=True)
    assert len(fake_browser) == 2


def test_free_and_price_words(tmp_path, fake_browser):
    cfg = make_cfg(tmp_path)
    find.run(cfg, "free sofa", "", tmp_path)
    find.run(cfg, "desk under 80", "", tmp_path)
    (free, free_pages), (desk, _) = fake_browser
    assert (free.query, free.max_price, free_pages) == ("sofa", 0, 1)
    assert (desk.query, desk.max_price) == ("desk", 80)


def test_nothing_found_says_why(tmp_path, monkeypatch):
    def walled(base, cfg, pages, image_dir=None, debug_dir=None, log=None, page=None):
        log.append({"slice": base.name, "status": "login_wall", "listings": 0, "note": "x"})
        return []

    monkeypatch.setattr(browser, "find_cards", walled)
    data = find.run(make_cfg(tmp_path, headless=True), "microphone", "", tmp_path)
    assert data["items"] == [] and "login message" in data["problem"]
    assert "window" in data["problem"]  # hidden window: suggest showing it


def test_photo_tagger_problems_never_stop_a_search(tmp_path, monkeypatch):
    from mpdeals import photos

    def with_photos(base, cfg, pages, image_dir=None, debug_dir=None, log=None, page=None):
        image_dir.mkdir(parents=True, exist_ok=True)
        cards = [dict(c) for c in FAKE_CARDS]
        for c in cards:
            n = c["href"].split("/")[-2]
            (image_dir / f"{n}.jpg").write_bytes(b"\xff\xd8\xff\xe0 photo")
            c["img_file"] = str(image_dir / f"{n}.jpg")
        log.append({"slice": base.name, "status": "ok", "listings": len(cards)})
        return cards

    def not_installed(cfg):
        raise SystemExit("The local photo tagger isn't installed. Run:\n  pip install x")

    monkeypatch.setattr(browser, "find_cards", with_photos)
    monkeypatch.setattr(photos, "make_tagger", not_installed)
    cfg = make_cfg(tmp_path)
    cfg.photos = photos.PhotoConfig(tagger="clip")
    data = find.run(cfg, "microphone", "", tmp_path)
    assert len(data["items"]) == 5
    assert data["notes"] == [
        "Photo recognition was skipped (The local photo tagger isn't installed. Run: pip "
        "install x). Everything else works without it, or turn it off under Settings > "
        "Advanced > Photos."
    ]


def test_closed_window_is_explained(tmp_path, monkeypatch):
    def closed(*a, **kw):
        raise RuntimeError("Target page, context or browser has been closed")

    monkeypatch.setattr(browser, "find_cards", closed)
    with pytest.raises(SystemExit, match="window was closed"):
        find.run(make_cfg(tmp_path), "microphone", "", tmp_path)


def test_area_is_needed(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg.area = ""
    with pytest.raises(SystemExit, match="--area cork"):
        find.run(cfg, "microphone", "", tmp_path)
    with pytest.raises(SystemExit, match="Type what you're looking for"):
        find.run(cfg, "   ", "cork", tmp_path)


@pytest.mark.parametrize(
    "log, words",
    [
        ([{"status": "timeout"}], "didn't load"),
        ([{"status": "empty"}, {"status": "empty"}], "Try other words"),
        ([], "no listings"),
    ],
)
def test_why_empty(log, words):
    assert words in find.why_empty(log)


# ---------------------------------------------------------------- the command


def test_find_command_saves_your_area_once(tmp_path, home, fake_browser, capsys):
    cfg_path = tmp_path / "config.toml"
    args = ["find", "-c", str(cfg_path), "-o", str(tmp_path / "out"), "--no-open"]
    main([*args, "--area", "Cork", "microphone"])
    out = capsys.readouterr().out
    assert "Created" in out and "Saved your area (cork)" in out
    assert 'area = "cork"' in cfg_path.read_text(encoding="utf-8")
    assert list((home / ".mpdeals" / "data").glob("snapshot-find-*.json"))
    main([*args, "--area", "galway", "--", "bike", "under", "50"])  # one-off, not saved
    assert fake_browser[-1][0].location == "galway"
    assert 'area = "cork"' in cfg_path.read_text(encoding="utf-8")


def test_find_command_writes_why_for_the_app(tmp_path, home):
    why = tmp_path / "why.txt"
    cfg_path = tmp_path / "config.toml"
    with pytest.raises(SystemExit, match="Set your area"):
        main(["find", "-c", str(cfg_path), "--error-file", str(why), "microphone"])
    assert "Set your area" in why.read_text(encoding="utf-8")
    with pytest.raises(SystemExit):
        main(["find", "-c", str(cfg_path), "--error-file", str(why), "--area", "a b", "mic"])
    assert "isn't a Marketplace area" in why.read_text(encoding="utf-8")


# -------------------------------------------------- saved searches, plainly


def test_scan_without_saved_searches_points_to_the_box(tmp_path):
    from mpdeals.cli import run_scan

    with pytest.raises(SystemExit, match="type it in the box"):
        run_scan(make_cfg(tmp_path), tmp_path)


def test_scan_cooldown_says_when(tmp_path):
    from mpdeals.cli import run_scan

    cfg = make_cfg(tmp_path)
    cfg.searches = [Search(name="Bikes", query="bike")]
    s = Store(cfg.data_path / "history.sqlite")
    s.mark_run()
    s.close()
    with pytest.raises(SystemExit, match=r"scanned 1 min ago.*try again in 30 min"):
        run_scan(cfg, tmp_path)
