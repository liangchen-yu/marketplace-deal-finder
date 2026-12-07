"""Collect listing cards by driving YOUR OWN logged-in browser, slowly.

How it works:
- `mpdeals login` opens a normal Chromium window with a dedicated profile
  folder. You log in to Facebook by hand. Your password never touches this tool.
- `mpdeals scan` reopens that profile, visits each saved search URL, scrolls a
  few times with random human-like pauses, and reads the visible cards.

It reads only what you would see on screen, one page at a time, and never runs
searches in parallel. Even so, Meta's terms forbid automated collection, so
your account could be rate limited or restricted. Keep runs small and rare.
"""

from __future__ import annotations

import random
import time
from pathlib import Path
from urllib.parse import urlencode

from .config import BrowserConfig, Search

BASE = "https://www.facebook.com/marketplace"

# Runs in the page: grab every link to a listing plus the card's visible text.
COLLECT_JS = """
() => {
  const out = [];
  for (const a of document.querySelectorAll('a[href*="/marketplace/item/"]')) {
    const img = a.querySelector('img');
    out.push({href: a.getAttribute('href'), text: a.innerText || '',
              img: img ? img.src : ''});
  }
  return out;
}
"""


def search_url(s: Search) -> str:
    """Build a Marketplace URL from a saved search.

    GUESS: parameter names come from URLs Marketplace produced in 2025-26
    (query, minPrice, maxPrice, daysSinceListed, sortBy, radius). If a filter
    stops working, open Marketplace, set the filter by hand, and paste the
    resulting URL into the search's `url` field instead.
    """
    if s.url:
        return s.url
    params: dict[str, str | int] = {}
    if s.min_price is not None:
        params["minPrice"] = int(s.min_price)
    if s.max_price is not None:
        params["maxPrice"] = int(s.max_price)
    if s.days_since_listed:
        params["daysSinceListed"] = s.days_since_listed
    if s.radius_km:
        params["radius"] = s.radius_km
    params["sortBy"] = s.sort_by
    if s.query:
        params["query"] = s.query
        params["exact"] = "false"
        path = f"{BASE}/{s.location}/search/"
    elif s.category:
        path = f"{BASE}/{s.location}/{s.category}/"
    else:
        path = f"{BASE}/{s.location}/"
    return f"{path}?{urlencode(params)}"


def _pause(cfg: BrowserConfig) -> None:
    lo, hi = cfg.delay_seconds
    time.sleep(random.uniform(lo, hi))


def _context(p, cfg: BrowserConfig, headless: bool):
    profile = Path(cfg.profile_dir).expanduser()
    profile.mkdir(parents=True, exist_ok=True)
    return p.chromium.launch_persistent_context(
        str(profile),
        headless=headless,
        viewport={"width": 1280, "height": 900},
        locale="en-IE",
    )


def _playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:  # pragma: no cover
        raise SystemExit(
            "Playwright is not installed. Run:\n"
            "  pip install 'mpdeals[browser]'\n  playwright install chromium"
        ) from e
    return sync_playwright()


def login(cfg: BrowserConfig) -> None:
    with _playwright() as p:
        ctx = _context(p, cfg, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(f"{BASE}/")
        input("Log in to Facebook in the browser window, then press Enter here... ")
        ctx.close()
    print(f"Saved login in {cfg.profile_dir}")


def collect(searches: list[Search], cfg: BrowserConfig) -> dict[str, list[dict]]:
    """Return {search name: [raw card dicts]}."""
    results: dict[str, list[dict]] = {}
    with _playwright() as p:
        ctx = _context(p, cfg, headless=cfg.headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for i, s in enumerate(searches):
            if i:
                _pause(cfg)
            url = search_url(s)
            print(f"[{s.name}] {url}")
            page.goto(url, wait_until="domcontentloaded")
            _pause(cfg)
            if "login" in page.url:
                ctx.close()
                raise SystemExit("Not logged in. Run `mpdeals login` first.")
            cards: dict[str, dict] = {}
            for _ in range(cfg.max_scrolls):
                for c in page.evaluate(COLLECT_JS):
                    cards.setdefault(c["href"].split("?")[0], c)
                if len(cards) >= cfg.max_listings_per_search:
                    break
                page.mouse.wheel(0, random.randint(1800, 3200))
                _pause(cfg)
            results[s.name] = list(cards.values())[: cfg.max_listings_per_search]
            print(f"[{s.name}] {len(results[s.name])} cards")
        ctx.close()
    return results
