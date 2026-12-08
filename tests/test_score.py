import json
from importlib import resources

from mpdeals.parse import Listing, parse_cards
from mpdeals.score import finds, score_all


def L(i, title, price, orig=None, search="s"):
    return Listing(id=str(i), url="", title=title, price=price, original_price=orig, search=search)


def pool():
    return [L(i, "Trek road bike", p) for i, p in enumerate([400, 420, 450, 480, 500])]


def by_id(scored):
    return {s.listing.id: s for s in scored}


def test_cheap_vs_similar_scores_high():
    s = by_id(score_all(pool() + [L(99, "Trek road bike", 150)]))["99"]
    assert s.score >= 35 and any("below the median" in r for r in s.reasons)


def test_normal_price_not_a_find():
    assert not finds(score_all(pool()))


def test_free_and_price_cut():
    s = by_id(score_all([L(1, "Sofa", 0), L(2, "Lamp", 20, orig=60)]))
    assert s["1"].score >= 35
    assert any("cut the price 67%" in r for r in s["2"].reasons)


def test_placeholder_and_wanted_penalised():
    s = by_id(score_all(pool() + [L(7, "Trek road bike", 1), L(8, "WANTED Trek road bike", 100)]))
    assert s["7"].score < 0 and s["8"].score < 35


def test_deal_price_and_history():
    s = by_id(score_all([L(1, "Desk", 40)], {"s": 50}, {"1": 70}))["1"]
    assert any("deal price" in r for r in s.reasons)
    assert any("since the last scan" in r for r in s.reasons)


def test_sample_snapshot_finds():
    sample = resources.files("mpdeals").joinpath("sample_snapshot.json")
    data = json.loads(sample.read_text(encoding="utf-8"))
    listings = [x for n, c in data["cards"].items() for x in parse_cards(c, n)]
    titles = {s.listing.title for s in finds(score_all(listings, data["deal_prices"]))}
    assert "Trek road bike - moving, must go" in titles
    assert "Giant mountain bike medium frame" in titles
    assert "WANTED road bike" not in titles
    assert "Specialized hybrid bike message for price" not in titles
