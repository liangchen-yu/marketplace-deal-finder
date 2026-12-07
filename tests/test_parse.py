from mpdeals.parse import parse_card, parse_cards, parse_price


def test_price_tokens():
    assert parse_price("€1,250") == (1250.0, "€")
    assert parse_price("Free") == (0.0, "€")
    assert parse_price("£3.5k") == (3500.0, "£")


def test_card_with_price_cut():
    l = parse_card({"href": "/marketplace/item/123/?ref=x", "text": "€40€60\nTrek bike\nDublin, D"})
    assert l.id == "123" and l.price == 40 and l.original_price == 60
    assert l.title == "Trek bike" and l.location == "Dublin, D"
    assert l.url == "https://www.facebook.com/marketplace/item/123/"


def test_free_card_and_dedupe():
    cards = [{"href": "/marketplace/item/9/", "text": "Free\nSofa\nDublin 8"}] * 2
    ls = parse_cards(cards)
    assert len(ls) == 1 and ls[0].is_free


def test_non_listing_link_ignored():
    assert parse_card({"href": "/marketplace/dublin/", "text": "x"}) is None


def test_card_without_price():
    l = parse_card({"href": "/marketplace/item/5/", "text": "Mystery box\nCork"})
    assert l.price is None and l.title == "Mystery box"
