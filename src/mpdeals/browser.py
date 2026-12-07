"""Collect listing cards from Marketplace in a real browser, slowly.

Two modes (`[browser] mode` in config.toml):

- "logged_out" (default): a fresh browser with no Facebook account. Facebook
  shows the first screen of results to visitors and then asks you to log in.
  We read that first screen only, never scroll into or dismiss the login wall,
  and get coverage by splitting each search into narrow slices (price bands,
  newest first) that are each small enough to fit on one screen.
- "logged_in": your own account, logged in once by hand with `mpdeals login`.
  Scrolls a few times per search, so it sees more, but your account carries
  the risk of being rate limited or restricted.

Both read only what is on screen, one page at a time, never in parallel.
Meta's terms forbid automated collection either way; keep runs small and rare.
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import replace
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
    let src = '';
    if (img) {
      src = img.currentSrc || img.src || img.getAttribute('data-src') || '';
      if (!src && img.srcset) src = img.srcset.split(',')[0].trim().split(' ')[0];
      if (src.startsWith('data:')) src = '';  // lazy-load placeholder, not the photo
    }
    out.push({href: a.getAttribute('href'), text: a.innerText || '', img: src});
  }
  return out;
}
"""
ITEM_ID = re.compile(r"/marketplace/item/(\d+)")
MAX_IMAGE_BYTES = 600_000


def save_images(page, cards: dict[str, dict], image_dir: Path | None) -> int:
    """Keep a copy of each listing photo. Facebook photo links expire after a while,
    so without this, older reports lose their pictures. The browser has usually
    loaded these already, so this is a cheap request to the same image server."""
    if image_dir is None:
        return 0
    image_dir.mkdir(parents=True, exist_ok=True)
    saved = 0
    for c in cards.values():
        m = ITEM_ID.search(c.get("href", ""))
        src = c.get("img", "")
        if not m or not src.startswith("http"):
            continue
        dest = image_dir / f"{m.group(1)}.jpg"
        if not dest.exists():
            try:
                r = page.request.get(src, timeout=15_000)
                body = r.body() if r.ok else b""
            except Exception:
                body = b""
            if not body or len(body) > MAX_IMAGE_BYTES:
                continue
            dest.write_bytes(body)
            saved += 1
        c["img_file"] = str(dest)
    return saved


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
    """Logged in: your saved profile. Logged out: a throwaway browser with no cookies."""
    opts = {"viewport": {"width": 1280, "height": 900}, "locale": "en-IE"}
    launch = {"headless": headless}
    if cfg.channel:  # e.g. "chrome" or "msedge": use the browser you already have
        launch["channel"] = cfg.channel
    if cfg.mode == "logged_out":
        browser = p.chromium.launch(**launch)
        ctx = browser.new_context(**opts)
        ctx.on("close", lambda _: browser.close())
        return ctx
    profile = Path(cfg.profile_dir).expanduser()
    profile.mkdir(parents=True, exist_ok=True)
    return p.chromium.launch_persistent_context(str(profile), **launch, **opts)


def _bands(s: Search) -> list[tuple[float | None, float | None]]:
    if not s.price_bands:
        return [(s.min_price, s.max_price)]
    lo_cap = s.min_price or 0
    edges = sorted({e for e in s.price_bands if e > lo_cap} | {lo_cap})
    if s.max_price is not None:
        edges = [e for e in edges if e < s.max_price] + [s.max_price]
    else:
        edges.append(None)
    return list(zip(edges, edges[1:], strict=False))


def expand(searches: list[Search]) -> list[tuple[str, Search]]:
    """Split each search into narrow slices: one per category and price band.

    `price_bands = [0, 20, 50, 100]` becomes 0-20, 20-50, 50-100 and 100+
    (capped by max_price); `categories = ["furniture", "electronics"]` repeats
    that for each category. Each slice is sorted newest first, so one screen of
    it shows the most recent listings in that narrow range.
    Returns (parent search name, slice) pairs; results are merged per parent.
    """
    out = []
    for s in searches:
        if s.url or not (s.price_bands or s.categories):
            out.append((s.name, s))
            continue
        for cat in s.categories or [s.category]:
            for lo, hi in _bands(s):
                parts = [p for p in (cat, _band_label(lo, hi) if s.price_bands else "") if p]
                out.append(
                    (
                        s.name,
                        replace(
                            s,
                            name=f"{s.name} [{' '.join(parts)}]",
                            category=cat,
                            min_price=lo,
                            max_price=hi,
                            sort_by="creation_time_descend",
                            price_bands=[],
                            categories=[],
                        ),
                    )
                )
    return out


def _band_label(lo, hi) -> str:
    return f"{lo:g}-{hi:g}" if hi is not None else f"{lo:g}+"


def _login_wall(page) -> bool:
    """True if Facebook sent us to its login page or put a login dialog over the results.
    We only detect it so we can stop; we never close or hide it."""
    if "/login" in page.url:
        return True
    return bool(
        page.evaluate(
            """() => !!document.querySelector('[role="dialog"] input[name="email"], '
             + '[role="dialog"] input[name="pass"]')"""
        )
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
    if cfg.mode == "logged_out":
        raise SystemExit(
            'Your config uses mode = "logged_out", which needs no login. To use your own\n'
            'account instead, set mode = "logged_in" under [browser] and run this again.'
        )
    with _playwright() as p:
        ctx = _context(p, cfg, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(f"{BASE}/")
        input("Log in to Facebook in the browser window, then press Enter here... ")
        ctx.close()
    print(f"Saved login in {cfg.profile_dir}")


def _read_cards(page, into: dict[str, dict]) -> None:
    for c in page.evaluate(COLLECT_JS):
        into.setdefault(c["href"].split("?")[0], c)


def collect(
    searches: list[Search], cfg: BrowserConfig, image_dir: Path | None = None
) -> dict[str, list[dict]]:
    """Return {search name: [raw card dicts]}. Photos are saved to image_dir if given."""
    logged_out = cfg.mode == "logged_out"
    slices = expand(searches)
    results: dict[str, dict[str, dict]] = {s.name: {} for s in searches}
    walled = 0
    with _playwright() as p:
        ctx = _context(p, cfg, headless=cfg.headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for i, (parent, s) in enumerate(slices):
            if i:
                _pause(cfg)
            url = search_url(s)
            print(f"[{s.name}] {url}")
            page.goto(url, wait_until="domcontentloaded")
            _pause(cfg)
            cards: dict[str, dict] = {}
            if logged_out:
                # First screen only. If a login wall is already up, take what is
                # visible behind it (nothing, if Facebook redirected) and move on.
                if "/login" not in page.url:
                    _read_cards(page, cards)
                if _login_wall(page):
                    walled += 1
            else:
                if _login_wall(page):
                    ctx.close()
                    raise SystemExit("Not logged in. Run `mpdeals login` first.")
                for _ in range(cfg.max_scrolls):
                    _read_cards(page, cards)
                    if len(cards) >= cfg.max_listings_per_search:
                        break
                    page.mouse.wheel(0, random.randint(1800, 3200))
                    _pause(cfg)
            photos = save_images(page, cards, image_dir) if cfg.save_images else 0
            for k, c in cards.items():
                results[parent].setdefault(k, c)
            print(f"[{s.name}] {len(cards)} cards, {photos} new photos")
        ctx.close()
    if logged_out and walled and not any(results.values()):
        print(
            "Facebook asked for a login before showing any listings. Try again later, "
            'or switch to mode = "logged_in" in config.toml.'
        )
    return {k: list(v.values())[: cfg.max_listings_per_search * 4] for k, v in results.items()}
