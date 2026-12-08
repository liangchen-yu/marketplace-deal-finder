from mpdeals.parse import Listing
from mpdeals.reference import EbayLookup, ManualReference, Reference, manual_lookup, search_query
from mpdeals.score import score_all


def L(i, title, price):
    return Listing(id=str(i), url="", title=title, price=price, search="s")


def test_manual_most_specific_rule_wins():
    refs = [ManualReference("iphone", 500), ManualReference("iphone 13 pro", 900, "Apple")]
    got = manual_lookup(
        [L(1, "iPhone 13 Pro 128GB", 300), L(2, "iPhone 11", 100), L(3, "Samsung", 50)], refs
    )
    assert got["1"].price == 900 and got["2"].price == 500 and "3" not in got


def test_far_under_new_price_scores_and_shows_source():
    s = score_all([L(1, "Dyson V11", 90)], references={"1": Reference(450, "Argos")})[0]
    assert s.score >= 35 and s.reference_price == 450
    assert any("80% under the new price" in r and "Argos" in r for r in s.reasons)


def test_normal_used_discount_is_info_only():
    s = score_all([L(1, "Dyson V11", 270)], references={"1": Reference(450, "Argos")})[0]
    assert s.score == 0 and any("under new" in r for r in s.reasons)


def test_search_query_drops_filler():
    assert search_query("Trek road bike - moving, must go!!") == "Trek road bike"


class FakeEbay(EbayLookup):
    def _search_new(self, query):
        self.calls += 1
        return {"Dyson V11": [400, 450, 500]}.get(query, [])


def test_ebay_lookup_uses_median_and_respects_limits():
    eb = FakeEbay("id", "secret", max_lookups=2)
    listings = [
        L(1, "Dyson V11", 100),
        L(2, "Mystery thing", 50),
        L(3, "Old sock", 2),
        L(4, "Another", 40),
    ]
    got = eb.lookup(listings)
    assert got["1"].price == 450 and "eBay" in got["1"].source
    assert eb.calls == 2  # cap reached; the €2 item is never looked up


def test_ebay_disabled_without_keys(monkeypatch):
    monkeypatch.delenv("EBAY_CLIENT_ID", raising=False)
    monkeypatch.delenv("EBAY_CLIENT_SECRET", raising=False)
    assert EbayLookup.from_config({}) is None
    assert (
        EbayLookup.from_config({"client_id": "a", "client_secret": "b", "enabled": False}) is None
    )
