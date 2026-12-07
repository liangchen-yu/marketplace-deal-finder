"""Turn raw listing cards (link + visible text) into structured listings.

The browser step only grabs each card's link and its visible text, because
Marketplace's CSS class names are obfuscated and change often. A card's text
usually looks like this (one item per line):

    €40€60          <- current price, then the old price if the seller cut it
    Trek road bike  <- title
    Dublin, D       <- location
    12K km          <- (cars only) mileage

GUESS: this layout is based on how Marketplace cards looked in public
scrapers in 2025-26. If Meta changes it, only this file needs fixing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict

PRICE_TOKEN = re.compile(
    r"(free|gratis|[€£$]\s?\d[\d,]*(?:\.\d+)?\s?[kK]?|\d[\d,]*(?:\.\d+)?\s?(?:eur|euro|€))",
    re.IGNORECASE,
)
ITEM_ID = re.compile(r"/marketplace/item/(\d+)")


@dataclass
class Listing:
    id: str
    url: str
    title: str
    price: float | None  # None = could not read a price
    original_price: float | None = None  # set when the card shows a cut price
    currency: str = "€"
    location: str = ""
    image: str = ""
    search: str = ""  # name of the saved search that found it
    extra: list[str] = field(default_factory=list)

    @property
    def is_free(self) -> bool:
        return self.price == 0

    def to_dict(self) -> dict:
        return asdict(self)


def parse_price(token: str) -> tuple[float | None, str]:
    t = token.strip().lower()
    if t in ("free", "gratis"):
        return 0.0, "€"
    currency = "€"
    for sym in "€£$":
        if sym in t:
            currency = sym
    num = re.sub(r"[^\d.,k]", "", t)
    mult = 1000 if num.endswith("k") else 1
    num = num.rstrip("k").replace(",", "")
    try:
        return float(num) * mult, currency
    except ValueError:
        return None, currency


def parse_card(card: dict, search: str = "") -> Listing | None:
    """card = {"href": ..., "text": ..., "img": ...} as collected in the browser."""
    href = card.get("href", "")
    m = ITEM_ID.search(href)
    if not m:
        return None
    item_id = m.group(1)
    lines = [ln.strip() for ln in card.get("text", "").splitlines() if ln.strip()]
    if not lines:
        return None

    price = original = None
    currency = "€"
    rest = lines
    tokens = PRICE_TOKEN.findall(lines[0])
    if tokens:
        price, currency = parse_price(tokens[0])
        if len(tokens) > 1:
            original, _ = parse_price(tokens[1])
            if original is not None and price is not None and original <= price:
                original = None  # not a price cut, ignore
        rest = lines[1:]

    title = rest[0] if rest else ""
    location = rest[1] if len(rest) > 1 else ""
    return Listing(
        id=item_id,
        url=f"https://www.facebook.com/marketplace/item/{item_id}/",
        title=title,
        price=price,
        original_price=original,
        currency=currency,
        location=location,
        image=card.get("img", ""),
        search=search,
        extra=rest[2:],
    )


def parse_cards(cards: list[dict], search: str = "") -> list[Listing]:
    seen: dict[str, Listing] = {}
    for card in cards:
        listing = parse_card(card, search)
        if listing and listing.id not in seen:
            seen[listing.id] = listing
    return list(seen.values())
