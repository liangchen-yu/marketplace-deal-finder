"""What would this cost new, or bought somewhere else?

Two sources, both optional:

1. Your own reference prices in config.toml. Reliable, but you type them in:

       [[reference]]
       match = "trek road bike"   # every word must appear in the title
       new_price = 900
       source = "Trek.ie RRP"     # shown in the report

2. eBay's official Browse API: median price of NEW items matching the title.
   Needs a free eBay developer account (https://developer.ebay.com); put the
   keys in [ebay] in config.toml or in EBAY_CLIENT_ID / EBAY_CLIENT_SECRET.
   Titles on Marketplace are messy, so treat these as rough ballparks.

GUESS: the eBay endpoint, scope and EBAY_IE marketplace id follow eBay's docs
as of late 2026 and have not been tested with a live key yet.
"""

from __future__ import annotations

import base64
import json
import os
import re
import statistics
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .parse import Listing
from .score import STOPWORDS


@dataclass
class Reference:
    price: float
    source: str


@dataclass
class ManualReference:
    match: str
    new_price: float
    source: str = "your reference price"

    def matches(self, title: str) -> bool:
        words = re.findall(r"[a-z0-9]+", self.match.lower())
        have = set(re.findall(r"[a-z0-9]+", title.lower()))
        return bool(words) and all(w in have for w in words)


def manual_lookup(listings: list[Listing], refs: list[ManualReference]) -> dict[str, Reference]:
    """Most specific match wins (the rule with the most words)."""
    ordered = sorted(refs, key=lambda r: len(r.match.split()), reverse=True)
    out = {}
    for x in listings:
        for r in ordered:
            if r.matches(x.title):
                out[x.id] = Reference(r.new_price, r.source)
                break
    return out


def search_query(title: str, max_words: int = 6) -> str:
    """Strip filler ("moving, must go!") so the eBay search is about the product."""
    noise = {
        "must",
        "go",
        "gone",
        "moving",
        "quick",
        "urgent",
        "ono",
        "collection",
        "only",
        "offers",
        "need",
        "needs",
        "sale",
        "selling",
        "bargain",
        "cheap",
        "price",
        "dublin",
        "cork",
        "galway",
        "limerick",
    }
    words = [
        w
        for w in re.findall(r"[A-Za-z0-9]+", title)
        if w.lower() not in noise and w.lower() not in STOPWORDS
    ]
    return " ".join(words[:max_words])


class EbayLookup:
    TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
    SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
    SCOPE = "https://api.ebay.com/oauth/api_scope"
    CACHE_DAYS = 7

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        marketplace: str = "EBAY_IE",
        cache=None,
        max_lookups: int = 40,
        min_results: int = 3,
    ):
        self.client_id = client_id
        self.client_secret = client_secret
        self.marketplace = marketplace
        self.cache = cache  # a Store, or None
        self.max_lookups = max_lookups
        self.min_results = min_results
        self._token: str | None = None
        self.calls = 0

    @classmethod
    def from_config(cls, ebay: dict, cache=None) -> EbayLookup | None:
        cid = ebay.get("client_id") or os.environ.get("EBAY_CLIENT_ID")
        secret = ebay.get("client_secret") or os.environ.get("EBAY_CLIENT_SECRET")
        if not (cid and secret) or ebay.get("enabled") is False:
            return None
        return cls(
            cid, secret, ebay.get("marketplace", "EBAY_IE"), cache, ebay.get("max_lookups", 40)
        )

    def _get_token(self) -> str:
        if self._token:
            return self._token
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        body = urllib.parse.urlencode(
            {"grant_type": "client_credentials", "scope": self.SCOPE}
        ).encode()
        req = urllib.request.Request(
            self.TOKEN_URL,
            data=body,
            headers={
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        with urllib.request.urlopen(req, timeout=20) as r:
            self._token = json.load(r)["access_token"]
        return self._token

    def _search_new(self, query: str) -> list[float]:
        params = urllib.parse.urlencode({"q": query, "filter": "conditions:{NEW}", "limit": 20})
        req = urllib.request.Request(
            f"{self.SEARCH_URL}?{params}",
            headers={
                "Authorization": f"Bearer {self._get_token()}",
                "X-EBAY-C-MARKETPLACE-ID": self.marketplace,
            },
        )
        self.calls += 1
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.load(r)
        prices = []
        for item in data.get("itemSummaries", []):
            p = item.get("price", {})
            try:
                prices.append(float(p["value"]))
            except (KeyError, ValueError):
                continue
        return prices

    def median_new_price(self, query: str) -> float | None:
        if self.cache:
            hit = self.cache.cached_reference(query, self.CACHE_DAYS * 86400)
            if hit is not None:
                return hit if hit > 0 else None
        prices = self._search_new(query)
        med = statistics.median(prices) if len(prices) >= self.min_results else None
        if self.cache:
            self.cache.save_reference(query, med or 0.0)
        return med

    def lookup(self, listings: list[Listing], skip: set[str] = frozenset()) -> dict[str, Reference]:
        """Look up the priciest listings first; cheap items rarely matter."""
        todo = [
            x for x in listings if x.id not in skip and x.price and x.price >= 15 and not x.status
        ]
        todo.sort(key=lambda x: x.price or 0, reverse=True)
        out = {}
        for x in todo:
            if self.calls >= self.max_lookups:
                break
            q = search_query(x.title)
            if len(q) < 4:
                continue
            try:
                med = self.median_new_price(q)
            except Exception as e:  # network, auth, quota: skip, don't break the scan
                print(f"eBay lookup failed ({e}); continuing without it.")
                break
            if med:
                out[x.id] = Reference(med, f'eBay new, median for "{q}"')
            time.sleep(0.2)
        return out
