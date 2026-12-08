import pytest

from mpdeals.parse import parse_card, parse_cards, parse_price


def test_price_tokens():
    assert parse_price("€1,250") == (1250.0, "€")
    assert parse_price("Free") == (0.0, "€")
    assert parse_price("£3.5k") == (3500.0, "£")


def test_card_with_price_cut():
    x = parse_card({"href": "/marketplace/item/123/?ref=x", "text": "€40€60\nTrek bike\nDublin, D"})
    assert x.id == "123" and x.price == 40 and x.original_price == 60
    assert x.title == "Trek bike" and x.location == "Dublin, D"
    assert x.url == "https://www.facebook.com/marketplace/item/123/"


def test_free_card_and_dedupe():
    cards = [{"href": "/marketplace/item/9/", "text": "Free\nSofa\nDublin 8"}] * 2
    ls = parse_cards(cards)
    assert len(ls) == 1 and ls[0].is_free


def test_non_listing_link_ignored():
    assert parse_card({"href": "/marketplace/dublin/", "text": "x"}) is None


def test_card_without_price():
    x = parse_card({"href": "/marketplace/item/5/", "text": "Mystery box\nCork"})
    assert x.price is None and x.title == "Mystery box"


def test_badges_are_stripped_and_kept_as_status():
    x = parse_card({"href": "/marketplace/item/7/", "text": "Just listed\n€30\nDesk\nCork"})
    assert x.price == 30 and x.title == "Desk" and x.location == "Cork"
    y = parse_card({"href": "/marketplace/item/8/", "text": "€30\nDesk\nCork\nPending"})
    assert y.status == ["pending"] and y.title == "Desk"


def test_rental_and_spaced_price_cut():
    x = parse_card({"href": "/marketplace/item/9/", "text": "€1,200 / month\n2 bed apartment"})
    assert x.price == 1200 and "rental" in x.status
    y = parse_card({"href": "/marketplace/item/10/", "text": "€40 €60\nLamp"})
    assert (y.price, y.original_price) == (40, 60)


@pytest.mark.parametrize(
    "text, price, original, title, location",
    [
        ("€40€60\nTrek bike\nDublin", 40, 60, "Trek bike", "Dublin"),
        ("€1,200\nSofa", 1200, None, "Sofa", ""),
        ("€1.200\nSofa", 1200, None, "Sofa", ""),
        ("1 200 €\nSofa", 1200, None, "Sofa", ""),
        ("1 200 €\nSofa", 1200, None, "Sofa", ""),
        ("€12.50\nLamp", 12.5, None, "Lamp", ""),
        ("€12,50\nLamp", 12.5, None, "Lamp", ""),
        ("€3.5k\nCar", 3500, None, "Car", ""),
        ("€120\nKildare bike\nKildare", 120, None, "Kildare bike", "Kildare"),  # not "€120K"
        ("£45\nBelfast table\nBelfast", 45, None, "Belfast table", "Belfast"),
        ("FREE\nBox of books", 0, None, "Box of books", ""),
        ("Free delivery sofa\n€30", 30, None, "Free delivery sofa", ""),  # "free" in a title
        ("Trek road bike, €120, Dublin, D", 120, None, "Trek road bike", "Dublin"),
        ("Sofa · Free · Dublin 8", 0, None, "Sofa", "Dublin 8"),
    ],
)
def test_price_and_layout_variants(text, price, original, title, location):
    x = parse_card({"href": "/marketplace/item/1/", "text": text})
    assert (x.price, x.original_price, x.title, x.location) == (price, original, title, location)


def test_aria_and_alt_fallback_and_structured_cards():
    x = parse_card({"href": "/marketplace/item/1/", "text": "", "aria": "Desk · €20 · Cork"})
    assert (x.title, x.price, x.location) == ("Desk", 20, "Cork")
    y = parse_card({"href": "/marketplace/item/2/", "text": "", "alt": "Lamp, €5, Cork"})
    assert (y.title, y.price) == ("Lamp", 5)
    z = parse_card(
        {
            "href": "/marketplace/item/3/",
            "title": "Bed",
            "price_text": "€50€80",
            "location": "Sligo",
            "status": ["pending"],
        }
    )
    assert (z.title, z.price, z.original_price, z.location, z.status) == (
        "Bed",
        50,
        80,
        "Sligo",
        ["pending"],
    )
    assert parse_card({"href": "/commerce/listing/77/", "text": "€5\nPan"}).id == "77"
    assert parse_card({"href": "/marketplace/item/4/", "text": "", "aria": ""}) is None
