"""Turn raw listing cards (link + visible text) into structured listings.

The browser step grabs each card's link and its visible text, because
Marketplace's CSS class names are obfuscated and change often. A card's text
usually looks like this (one item per line):

    €40€60          <- current price, then the old price if the seller cut it
    Trek road bike  <- title
    Dublin, D       <- location
    12K km          <- (cars only) mileage

Fallbacks, for when Facebook changes the page:
- no visible text: use the link's aria-label or the photo's alt text
- everything on one line ("Trek road bike, €120, Dublin"): split it up
- cards built from the data embedded in the page (see browser.py) arrive with
  `title`, `price_text` and `location` already separated

GUESS: the layout is based on how Marketplace cards looked in 2025-26.
If Meta changes it, this file and COLLECT_JS in browser.py are what to fix;
tests/fixtures/marketplace/ has example pages to test against.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

# 1 250 (space-separated thousands) | 1,250.50 / 1.250 / 12,50 | 7
_SP = "[\u00a0\u202f ]"  # space, no-break space, narrow no-break space
_NUM = rf"\d{{1,3}}(?:{_SP}\d{{3}})+(?!\d)|\d[\d,.]*\d|\d"
_K = r"(?:\s?[kK](?![a-zA-Z]))?"
PRICE_TOKEN = re.compile(
    rf"(\bfree\b|\bgratis\b|[€£$]\s?(?:{_NUM}){_K}|(?:{_NUM}){_K}\s?(?:eur\b|euro\b|€|£))",
    re.IGNORECASE,
)
WORD_PRICES = {"free", "gratis"}
ITEM_ID = re.compile(r"/(?:marketplace/item|commerce/listing)/(\d+)")
# Badge lines Marketplace adds to some cards. GUESS: English UI wording.
STATUS_LINES = {
    "just listed",
    "pending",
    "sold",
    "sponsored",
    "shipping available",
    "ships to you",
    "new",
    "free shipping",
    "price dropped",
    "new listing",
}
RENTAL = re.compile(r"/\s*(month|mo|week|wk|night|day)\b|per (month|week)", re.IGNORECASE)
SEPARATORS = re.compile(r"\s*(?:·|•|\||,\s(?=[A-Z€£$0-9]))\s*")


@dataclass
class Listing:
    id: str
    url: str
    title: str
    price: float | None  # None = could not read a price
    original_price: float | None = None  # set when the card shows a cut price
    currency: str = "€"
    location: str = ""
    image: str = ""  # photo link from Facebook (expires after a while)
    image_file: str = ""  # local copy saved at scan time, if any
    search: str = ""  # name of the saved search that found it
    extra: list[str] = field(default_factory=list)
    status: list[str] = field(default_factory=list)  # e.g. ["pending"], ["rental"]
    photo_tags: list[str] = field(default_factory=list)  # what the photo shows, best first

    @property
    def is_free(self) -> bool:
        return self.price == 0

    def to_dict(self) -> dict:
        return asdict(self)


def _number(num: str) -> float | None:
    """Read 1,250 / 1.250 / 1 250 / 12.50 / 12,50 the way a person would."""
    num = re.sub(_SP, "", num)
    if not num:
        return None
    if "," in num and "." in num:
        # whichever comes last is the decimal mark: 1,250.50 or 1.250,50
        if num.rfind(",") > num.rfind("."):
            num = num.replace(".", "").replace(",", ".")
        else:
            num = num.replace(",", "")
    elif "," in num:
        head, _, tail = num.rpartition(",")
        num = num.replace(",", "") if len(tail) == 3 else f"{head.replace(',', '')}.{tail}"
    elif "." in num:
        head, _, tail = num.rpartition(".")
        if len(tail) == 3 or num.count(".") > 1:  # 1.250 or 1.250.000 = thousands
            num = num.replace(".", "")
    try:
        return float(num)
    except ValueError:
        return None


def parse_price(token: str) -> tuple[float | None, str]:
    t = token.strip().lower()
    if t in ("free", "gratis"):
        return 0.0, "€"
    currency = "€"
    for sym in "€£$":
        if sym in t:
            currency = sym
    mult = 1
    if t.rstrip().endswith("k"):
        mult, t = 1000, t.rstrip()[:-1]
    value = _number(re.sub(r"[^\d.,\u00a0\u202f ]", "", t).strip())
    return (value * mult if value is not None else None), currency


def _price_line(line: str) -> tuple[float | None, float | None, str, str] | None:
    """If the line holds a price ("€40€60", "Free"), return (price, original, currency,
    leftover text). Leftover is non-empty when price and other details share one line."""
    tokens = PRICE_TOKEN.findall(line)
    money = [t for t in tokens if t.strip().lower() not in WORD_PRICES]
    if not money:
        # "Free" counts only when it stands alone ("Free", "Sofa · Free · Dublin"),
        # not inside a title like "Free delivery sofa".
        parts = [p.strip().lower() for p in SEPARATORS.split(line)]
        if not any(p in WORD_PRICES for p in parts):
            return None
        tokens = ["free"]
    else:
        tokens = money
    price, currency = parse_price(tokens[0])
    original = None
    if len(tokens) > 1:
        original, _ = parse_price(tokens[1])
        if original is not None and price is not None and original <= price:
            original = None  # not a price cut, ignore
    if money:
        leftover = PRICE_TOKEN.sub(lambda m: " " if m.group(0) in money else m.group(0), line)
    else:
        leftover = " · ".join(
            p for p in SEPARATORS.split(line) if p.strip().lower() not in WORD_PRICES
        )
    leftover = RENTAL.sub(" ", leftover)
    leftover = re.sub(r"^[\s,·•|/-]+|[\s,·•|/-]+$", "", leftover)
    leftover = re.sub(r"\s*([,·•|])\s*(?:[,·•|]\s*)+", r"\1 ", leftover)
    return price, original, currency, leftover


def card_lines(card: dict) -> list[str]:
    text = card.get("text") or ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        # Fallback: some layouts put the details only in aria-label or the photo's alt.
        for key in ("aria", "alt"):
            if card.get(key):
                lines = [card[key].strip()]
                break
    return lines


def parse_card(card: dict, search: str = "") -> Listing | None:
    """card = {"href", "text", "img", ...} as collected in the browser, or a card built
    from embedded page data with "title", "price_text", "location"."""
    m = ITEM_ID.search(card.get("href", ""))
    if not m:
        return None
    item_id = m.group(1)
    status: list[str] = list(card.get("status", []))

    if card.get("title"):  # structured card (from embedded page data)
        lines = [card.get("price_text", ""), card["title"], card.get("location", "")]
        lines = [ln for ln in lines if ln]
    else:
        lines = card_lines(card)
    status += [ln.lower() for ln in lines if ln.lower() in STATUS_LINES]
    lines = [ln for ln in lines if ln.lower() not in STATUS_LINES]
    if not lines:
        return None

    price = original = None
    currency = "€"
    rest = lines
    # The price is normally the first line; look at the first two in case of a stray badge.
    for i, line in enumerate(lines[:2]):
        found = _price_line(line)
        if not found:
            continue
        price, original, currency, leftover = found
        if RENTAL.search(line):
            status.append("rental")
        rest = lines[:i] + lines[i + 1 :]
        if leftover:  # one-line card: "Trek road bike, €120, Dublin"
            rest = [p for p in SEPARATORS.split(leftover) if p] + rest
        break

    if len(rest) == 1 and price is None:
        # "Trek road bike · Dublin" with no price at all
        rest = [p for p in SEPARATORS.split(rest[0]) if p]

    title = rest[0] if rest else ""
    location = rest[1] if len(rest) > 1 else ""
    if not title:
        return None
    return Listing(
        id=item_id,
        url=f"https://www.facebook.com/marketplace/item/{item_id}/",
        title=title,
        price=price,
        original_price=original,
        currency=currency,
        location=location,
        image=card.get("img", ""),
        image_file=card.get("img_file", ""),
        search=search,
        extra=rest[2:],
        status=list(dict.fromkeys(status)),
        photo_tags=list(card.get("photo_tags", [])),
    )


def parse_cards(cards: list[dict], search: str = "") -> list[Listing]:
    seen: dict[str, Listing] = {}
    for card in cards:
        listing = parse_card(card, search)
        if listing and listing.id not in seen:
            seen[listing.id] = listing
    return list(seen.values())
