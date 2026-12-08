"""Decide which listings are worth a human look.

Each listing gets a score (0-100+) and a list of plain-English reasons.
Signals, strongest first:

1. Free                    - price is 0 / "Free".
2. Price cut on the card   - Marketplace shows the old price when a seller
                             lowers it (e.g. "€40€60").
3. Cheap vs similar items  - price compared with the median of listings with
                             similar titles from the same scan.
4. Under your deal price   - you set `deal_price` on a search.
5. Price dropped since the last scan (needs history, see store.py).
6. Keywords                - "must go", "moving", "job lot" push up;
                             "wanted", "broken", "for parts" push down.

GUESS: all weights and thresholds below are starting values to tune on real
results. They live in one place (WEIGHTS) so they are easy to change.
"""

from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass, field

from .parse import Listing

WEIGHTS = {
    "free": 70,
    "price_cut_per_pct": 0.9,  # 50% cut -> 45 points
    "price_cut_min_pct": 15,
    "below_similar_per_pct": 0.9,  # 60% under median -> 54 points
    "below_similar_min_pct": 30,
    "min_similar": 4,  # need this many comparable listings for a median
    "similar_cutoff": 0.6,  # how alike two titles must be (0-1)
    "under_deal_price": 30,
    # Used things normally go for 50-70% of new, so only reward bigger gaps.
    "below_new_min_pct": 55,
    "below_new_per_pct": 1.5,  # points = (pct - 50) * this: 70% under -> 30, 90% under -> 60
    "dropped_since_last_scan": 20,
    "placeholder_price": -40,
    "pending": -50,
    "sold": -100,
    "rental": -60,
    "photo_mismatch": -100,  # photo doesn't show what the search's photo_shows asks for
    "report_threshold": 35,
}

POSITIVE_KEYWORDS = {
    "must go": 12,
    "need gone": 12,
    "needs gone": 12,
    "quick sale": 10,
    "moving": 10,
    "emigrating": 12,
    "clearance": 8,
    "job lot": 10,
    "bundle": 6,
    "collection only": 4,
    "urgent": 8,
    "free": 10,
    "giveaway": 10,
    "brand new": 6,
    "bnib": 8,
    "sealed": 6,
    "unopened": 6,
    "never used": 6,
    "ono": 3,
    "offers": 3,
}
NEGATIVE_KEYWORDS = {
    "wanted": -100,
    "looking for": -100,
    "wtb": -100,
    "iso": -60,
    "swap": -20,
    "trade": -15,
    "for parts": -25,
    "broken": -25,
    "faulty": -25,
    "not working": -25,
    "spares": -15,
    "repair": -10,
    "for rent": -100,
    "to let": -100,
}

STOPWORDS = {
    "for",
    "the",
    "and",
    "with",
    "in",
    "a",
    "of",
    "to",
    "new",
    "used",
    "sale",
    "good",
    "condition",
    "great",
    "excellent",
    "x",
}
# Prices sellers type when they mean "message me": €1, €12, €123, €1234 ...
PLACEHOLDER_PRICES = {1, 12, 123, 1234, 12345, 111, 1111, 99999, 999999}


@dataclass
class Scored:
    listing: Listing
    score: float = 0
    reasons: list[str] = field(default_factory=list)
    similar_median: float | None = None
    is_new: bool = False  # not seen in any earlier scan
    first_seen: float | None = None  # when a scan first saw it (Unix time); None = unknown
    reference_price: float | None = None  # new/retail price elsewhere, if known
    reference_source: str = ""

    def add(self, points: float, reason: str) -> None:
        self.score += points
        self.reasons.append(reason)


def tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", title.lower())
    return {w for w in words if w not in STOPWORDS and len(w) > 1}


def _idf(pool: list[Listing]) -> dict[str, float]:
    """Rare words (brands, models) count more than common ones ("bike")."""
    df: dict[str, int] = {}
    for listing in pool:
        for t in tokens(listing.title):
            df[t] = df.get(t, 0) + 1
    n = len(pool)
    # +1 keeps words found in every title (usually the search term) slightly above 0.
    return {t: math.log((n + 1) / c) for t, c in df.items()}


def similarity(a: set[str], b: set[str], idf: dict[str, float]) -> float:
    """Weighted overlap: 1.0 when the shorter title's key words all appear in the other."""
    wa = sum(idf.get(t, 0) for t in a)
    wb = sum(idf.get(t, 0) for t in b)
    if not wa or not wb:
        return 0.0
    return sum(idf.get(t, 0) for t in a & b) / min(wa, wb)


def similar_median(
    target: Listing, pool: list[Listing], idf: dict[str, float] | None = None
) -> tuple[float | None, int]:
    """Median price of listings whose titles are about the same thing."""
    idf = _idf(pool) if idf is None else idf
    t = tokens(target.title)
    prices = []
    for other in pool:
        if (
            other.id == target.id
            or not other.price
            or other.price in PLACEHOLDER_PRICES
            or other.status
        ):
            continue
        if similarity(t, tokens(other.title), idf) >= WEIGHTS["similar_cutoff"]:
            prices.append(other.price)
    if len(prices) < WEIGHTS["min_similar"]:
        return None, len(prices)
    return statistics.median(prices), len(prices)


def photo_median(target: Listing, pool: list[Listing]) -> tuple[float | None, int]:
    tag = target.photo_tags[0]
    prices = [
        o.price
        for o in pool
        if o.id != target.id
        and o.price
        and o.price not in PLACEHOLDER_PRICES
        and not o.status
        and o.photo_tags[:1] == [tag]
    ]
    if len(prices) < WEIGHTS["min_similar"]:
        return None, len(prices)
    return statistics.median(prices), len(prices)


def keyword_hits(text: str, table: dict[str, int]) -> list[tuple[str, int]]:
    text = f" {text.lower()} "
    hits = []
    for kw, pts in table.items():
        if re.search(rf"(?<![a-z]){re.escape(kw)}(?![a-z])", text):
            hits.append((kw, pts))
    return hits


def score_listing(
    listing: Listing,
    pool: list[Listing],
    deal_price: float | None = None,
    previous_price: float | None = None,
    idf: dict[str, float] | None = None,
    reference=None,  # reference.Reference: new/retail price elsewhere
    photo_shows: list[str] | None = None,
) -> Scored:
    s = Scored(listing)
    p = listing.price
    cur = listing.currency
    tags = listing.photo_tags

    if photo_shows:
        if not tags:
            s.reasons.append("photo not checked")
        elif not set(tags) & set(photo_shows):
            s.add(
                WEIGHTS["photo_mismatch"],
                f"photo looks like {' / '.join(tags)}, not {' / '.join(photo_shows)}",
            )

    for st in listing.status:
        if st in ("pending", "sold", "rental"):
            s.add(
                WEIGHTS[st],
                {
                    "pending": "marked pending",
                    "sold": "already sold",
                    "rental": "rental, not a sale",
                }[st],
            )

    if p is None:
        s.reasons.append("no price shown")
    elif p == 0:
        s.add(WEIGHTS["free"], "Free")
    elif p in PLACEHOLDER_PRICES:
        s.add(WEIGHTS["placeholder_price"], f"{cur}{p:g} looks like a placeholder price")

    if p and listing.original_price:
        pct = 100 * (1 - p / listing.original_price)
        if pct >= WEIGHTS["price_cut_min_pct"]:
            was = listing.original_price
            s.add(
                pct * WEIGHTS["price_cut_per_pct"],
                f"Seller cut the price {pct:.0f}% ({cur}{was:g} to {cur}{p:g})",
            )

    if p and p not in PLACEHOLDER_PRICES:
        med, n = similar_median(listing, pool, idf)
        what = "similar listings"
        if med is None and tags and tags[0] != "other":
            # Vague title ("selling, collection only")? Compare with listings whose
            # photo shows the same thing instead.
            med, n = photo_median(listing, pool)
            what = f'listings whose photos also show "{tags[0]}"'
        s.similar_median = med
        if med:
            pct = 100 * (1 - p / med)
            if pct >= WEIGHTS["below_similar_min_pct"]:
                s.add(
                    pct * WEIGHTS["below_similar_per_pct"],
                    f"{pct:.0f}% below the median of {n} {what} ({cur}{med:g})",
                )

    if p and reference and reference.price > p:
        pct = 100 * (1 - p / reference.price)
        s.reference_price = reference.price
        s.reference_source = reference.source
        if pct >= WEIGHTS["below_new_min_pct"]:
            s.add(
                (pct - 50) * WEIGHTS["below_new_per_pct"],
                f"{pct:.0f}% under the new price ({cur}{reference.price:,.0f}, {reference.source})",
            )
        else:
            s.reasons.append(
                f"{pct:.0f}% under new ({cur}{reference.price:,.0f}, {reference.source})"
            )

    if p is not None and deal_price is not None and 0 < p <= deal_price:
        s.add(WEIGHTS["under_deal_price"], f"Under your deal price of {cur}{deal_price:g}")

    if p is not None and previous_price and p < previous_price:
        s.add(
            WEIGHTS["dropped_since_last_scan"],
            f"Dropped from {cur}{previous_price:g} since the last scan",
        )

    text = " ".join([listing.title, *listing.extra])
    for kw, pts in keyword_hits(text, POSITIVE_KEYWORDS):
        if kw == "free" and p == 0:
            continue
        s.add(pts, f'says "{kw}"')
    for kw, pts in keyword_hits(text, NEGATIVE_KEYWORDS):
        s.add(pts, f'says "{kw}"')

    s.score = round(s.score, 1)
    return s


def score_all(
    listings: list[Listing],
    deal_prices: dict[str, float | None] | None = None,
    previous_prices: dict[str, float] | None = None,
    references: dict | None = None,  # {listing id: reference.Reference}
    photo_shows: dict[str, list[str]] | None = None,  # {search name: wanted photo tags}
) -> list[Scored]:
    references = references or {}
    photo_shows = photo_shows or {}
    deal_prices = deal_prices or {}
    previous_prices = previous_prices or {}
    by_search: dict[str, list[Listing]] = {}
    for lst in listings:
        by_search.setdefault(lst.search, []).append(lst)
    out = []
    for search, pool in by_search.items():
        idf = _idf(pool)
        for lst in pool:
            out.append(
                score_listing(
                    lst,
                    pool,
                    deal_prices.get(search),
                    previous_prices.get(lst.id),
                    idf,
                    references.get(lst.id),
                    photo_shows.get(search),
                )
            )
    out.sort(key=lambda s: s.score, reverse=True)
    return out


def finds(scored: list[Scored], threshold: float | None = None) -> list[Scored]:
    t = WEIGHTS["report_threshold"] if threshold is None else threshold
    return [s for s in scored if s.score >= t]
