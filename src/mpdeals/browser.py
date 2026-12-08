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

How listings are found, most reliable first (so a Facebook redesign degrades
gracefully instead of silently returning nothing):
1. links to /marketplace/item/<id>/ and the text inside them
2. the same links' aria-label / photo alt text, if the text is empty
3. listing data Facebook already embedded in the page (JSON in <script> tags)
When a page yields nothing, a screenshot and the page HTML are saved to
<data_dir>/debug/ with a hint about why (login wall, cookie banner, layout change).
"""

from __future__ import annotations

import contextlib
import json
import math
import random
import re
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlparse

from .config import BrowserConfig, Search

BASE = "https://www.facebook.com/marketplace"
ITEM_LINK = 'a[href*="/marketplace/item/"], a[href*="/commerce/listing/"]'

# Runs in the page: every link to a listing, its visible text, aria-label and photo.
COLLECT_JS = """
(selector) => {
  const out = [];
  for (const a of document.querySelectorAll(selector)) {
    const img = a.querySelector('img');
    let src = '';
    if (img) {
      src = img.currentSrc || img.src || img.getAttribute('data-src') || '';
      if (!src && img.srcset) src = img.srcset.split(',')[0].trim().split(' ')[0];
      if (src.startsWith('data:')) src = '';  // lazy-load placeholder, not the photo
    }
    out.push({
      href: a.getAttribute('href') || '',
      text: a.innerText || '',
      aria: a.getAttribute('aria-label') || '',
      alt: img ? (img.getAttribute('alt') || '') : '',
      img: src,
    });
  }
  return out;
}
"""

# Runs in the page: JSON blobs Facebook embedded that mention listings.
EMBEDDED_JS = """
() => [...document.querySelectorAll('script[type="application/json"]')]
  .map((s) => s.textContent || '')
  .filter((t) => t.includes('marketplace_listing_title'))
  .slice(0, 50)
"""

# Runs in the page: what kind of page is this?
STATE_JS = """
(selector) => {
  const q = (s) => document.querySelector(s);
  const dialogs = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"]')];
  const dialogText = dialogs.map((d) => d.innerText || '').join(' ').toLowerCase();
  return {
    title: document.title,
    item_links: document.querySelectorAll(selector).length,
    login_form: !!q('[role="dialog"] input[name="email"], [role="dialog"] input[name="pass"]')
                || !!q('form[action*="login"] input[name="pass"]'),
    cookie_banner: /cookie/.test(dialogText) && /(allow|decline|essential|accept)/.test(dialogText),
    text_sample: (document.body ? document.body.innerText : '').slice(0, 300),
  };
}
"""

# Buttons that DECLINE optional cookies in Facebook's EU consent dialog. We never
# click "allow all". GUESS: English wording as of 2026.
DECLINE_COOKIES = re.compile(
    r"^(decline optional cookies|only allow essential cookies|reject optional cookies"
    r"|decline all|reject all)$",
    re.IGNORECASE,
)
ITEM_ID = re.compile(r"/(?:marketplace/item|commerce/listing)/(\d+)")
LOGIN_PATH = re.compile(r"^/(login|checkpoint)(/|\.php|$)")
MAX_IMAGE_BYTES = 600_000


@dataclass
class SliceResult:
    name: str
    url: str
    cards: dict[str, dict] = field(default_factory=dict)
    status: str = "ok"  # ok | empty | login_wall | timeout | error | blocked
    note: str = ""
    debug_file: str = ""


# --------------------------------------------------------------------------- URLs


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


def _band_label(lo, hi) -> str:
    return f"{lo:g}-{hi:g}" if hi is not None else f"{lo:g}+"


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
                slice_ = replace(
                    s,
                    name=f"{s.name} [{' '.join(parts)}]",
                    category=cat,
                    min_price=lo,
                    max_price=hi,
                    sort_by="creation_time_descend",
                    price_bands=[],
                    categories=[],
                )
                out.append((s.name, slice_))
    return out


# ------------------------------------------------------------- reading the page


def _get(d: dict, *path, default=None):
    for key in path:
        if not isinstance(d, dict):
            return default
        d = d.get(key)
    return d if d is not None else default


def _walk(node, found: list[dict], depth: int = 0) -> None:
    if depth > 60:
        return
    if isinstance(node, dict):
        if "marketplace_listing_title" in node and node.get("id"):
            found.append(node)
        for v in node.values():
            if isinstance(v, dict | list):
                _walk(v, found, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _walk(v, found, depth + 1)


def cards_from_embedded(blobs: list[str]) -> list[dict]:
    """Listing cards from the JSON Facebook embeds in the page.

    GUESS: field names (marketplace_listing_title, listing_price.formatted_amount,
    strikethrough_price, location.reverse_geocode, primary_listing_photo, is_sold,
    is_pending) match what Marketplace pages carried in 2025-26. Unknown fields
    are skipped, so a change here means fewer fallback cards, not a crash.
    """
    nodes: list[dict] = []
    for blob in blobs:
        try:
            _walk(json.loads(blob), nodes)
        except (ValueError, RecursionError):
            continue
    cards = []
    for n in nodes:
        listing_id = str(n.get("id", ""))
        if not listing_id.isdigit():
            continue
        price = _get(n, "listing_price", "formatted_amount", default="")
        old = _get(n, "strikethrough_price", "formatted_amount", default="")
        geo = _get(n, "location", "reverse_geocode", default={}) or {}
        city = _get(geo, "city_page", "display_name") or ", ".join(
            x for x in (geo.get("city"), geo.get("state")) if x
        )
        status = [s for s, flag in (("sold", "is_sold"), ("pending", "is_pending")) if n.get(flag)]
        cards.append(
            {
                "href": f"/marketplace/item/{listing_id}/",
                "title": n.get("custom_title") or n.get("marketplace_listing_title") or "",
                "price_text": f"{price}{old}" if old and old != price else price,
                "location": city or "",
                "img": _get(n, "primary_listing_photo", "image", "uri", default="")
                or _get(n, "primary_listing_photo", "listing_image", "uri", default=""),
                "status": status,
                "source": "embedded",
            }
        )
    return cards


def merge_cards(dom: list[dict], embedded: list[dict]) -> dict[str, dict]:
    """DOM cards win (they're what's on screen); embedded data fills gaps."""
    out: dict[str, dict] = {}
    for c in dom:
        m = ITEM_ID.search(c.get("href", ""))
        if m:
            out.setdefault(m.group(1), c)
    for c in embedded:
        m = ITEM_ID.search(c["href"])
        if not m:
            continue
        have = out.get(m.group(1))
        if have is None:
            out[m.group(1)] = c
        else:
            if not (have.get("text") or "").strip():
                have.update({k: c[k] for k in ("title", "price_text", "location") if c.get(k)})
            if not have.get("img") and c.get("img"):
                have["img"] = c["img"]
            if c.get("status"):
                have["status"] = sorted(set(have.get("status", [])) | set(c["status"]))
    return out


def page_state(page) -> dict:
    state = page.evaluate(STATE_JS, ITEM_LINK)
    state["url"] = page.url
    state["login_redirect"] = bool(LOGIN_PATH.match(urlparse(page.url).path))
    return state


def read_cards(page) -> dict[str, dict]:
    dom = page.evaluate(COLLECT_JS, ITEM_LINK)
    try:
        blobs = page.evaluate(EMBEDDED_JS)
    except Exception:
        blobs = []
    return merge_cards(dom, cards_from_embedded(blobs))


def decline_cookie_banner(page) -> bool:
    """Click "Decline optional cookies" if Facebook's EU consent dialog is up.
    Never accepts; returns True if a decline button was clicked."""
    for b in page.query_selector_all('[role="dialog"] [role="button"], [role="dialog"] button'):
        label = ((b.inner_text() or "") or (b.get_attribute("aria-label") or "")).strip()
        if DECLINE_COOKIES.match(label):
            b.click()
            page.wait_for_timeout(800)
            return True
    return False


def wait_for_listings(page, timeout_ms: int) -> None:
    """Wait until listing links, a login form or a cookie dialog appear (or time out)."""
    js = """(selector) => document.querySelector(selector)
        || document.querySelector('input[name="pass"]')
        || document.querySelector('[role="dialog"]')"""
    with contextlib.suppress(Exception):  # timing out is fine: page_state() explains it
        page.wait_for_function(js, arg=ITEM_LINK, timeout=timeout_ms)


def explain(state: dict) -> str:
    if state.get("login_redirect"):
        return "Facebook sent the browser to its login page."
    if state.get("login_form") and not state.get("item_links"):
        return "A login wall covers the page and no listings were visible."
    if state.get("cookie_banner") and not state.get("item_links"):
        return "A cookie consent dialog is showing and no listings were visible."
    if not state.get("item_links"):
        return (
            "No listing links found. Marketplace may have changed its layout, the area "
            "or filters may match nothing, or Facebook served a different page."
        )
    return ""


def save_debug(page, debug_dir: Path, name: str, state: dict) -> str:
    """Screenshot + HTML + state, for figuring out what Facebook showed. Kept locally.
    In logged-in mode these can include your name: don't post them publicly."""
    debug_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "page"
    base = debug_dir / f"{datetime.now():%Y%m%d-%H%M%S}-{slug}"
    with contextlib.suppress(Exception):
        page.screenshot(path=str(base.with_suffix(".png")), full_page=False)
    with contextlib.suppress(Exception):
        base.with_suffix(".html").write_text(page.content(), encoding="utf-8")
    base.with_suffix(".json").write_text(json.dumps(state, indent=1), encoding="utf-8")
    return str(base.with_suffix(".png"))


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
        if not m:
            continue
        dest = image_dir / f"{m.group(1)}.jpg"
        if not dest.exists():
            if not src.startswith("http"):
                continue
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


# ------------------------------------------------------------------ the browser


def _pause(cfg: BrowserConfig, scale: float = 1.0) -> None:
    lo, hi = cfg.delay_seconds
    time.sleep(random.uniform(lo, hi) * scale)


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


def _playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:  # pragma: no cover
        raise SystemExit(
            "Playwright is not installed. Run:\n"
            '  pip install -e ".[browser]"\n'
            "  python -m playwright install chromium\n"
            '(or set channel = "chrome" under [browser] to use your installed Chrome)'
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


def scan_slice(
    page,
    s: Search,
    cfg: BrowserConfig,
    debug_dir: Path | None = None,
    always_debug: bool = False,
) -> SliceResult:
    """Load one search page and read its listings. Never scrolls in logged-out mode."""
    url = search_url(s)
    res = SliceResult(s.name, url)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=cfg.page_timeout_seconds * 1000)
    except Exception as e:
        res.status, res.note = "timeout", f"page didn't load: {str(e).splitlines()[0]}"
        return res
    wait_for_listings(page, cfg.page_timeout_seconds * 1000)
    state = page_state(page)
    if state["cookie_banner"] and cfg.cookie_banner == "decline" and decline_cookie_banner(page):
        wait_for_listings(page, 5000)
        state = page_state(page)
    _pause(cfg, 0.5)  # let photos on screen finish loading

    if state["login_redirect"]:
        res.status = "login_wall"
    elif cfg.mode == "logged_out":
        res.cards = read_cards(page)  # first screen only, as it is
        if state["login_form"]:
            res.status = "login_wall" if not res.cards else "ok"
            res.note = "login wall appeared (expected when logged out); read what was visible"
    else:
        if state["login_form"]:
            res.status = "login_wall"
        else:
            for _ in range(cfg.max_scrolls):
                res.cards.update({k: v for k, v in read_cards(page).items() if k not in res.cards})
                if len(res.cards) >= cfg.max_listings_per_search:
                    break
                page.mouse.wheel(0, random.randint(1800, 3200))
                _pause(cfg)
                if page_state(page)["login_form"]:
                    break

    if res.status == "ok" and not res.cards:
        res.status = "empty"
    if not res.cards and not res.note:
        res.note = explain(state)
    if debug_dir is not None and (always_debug or not res.cards):
        res.debug_file = save_debug(page, debug_dir, s.name, state)
    return res


def _run_slices(page, slices, cfg, results, image_dir, debug_dir, always_debug, log) -> None:
    walls = 0
    for i, (parent, s) in enumerate(slices):
        if i:
            _pause(cfg)
        res = scan_slice(page, s, cfg, debug_dir, always_debug)
        if res.status == "timeout":  # one retry, after a longer pause
            _pause(cfg, 2)
            res = scan_slice(page, s, cfg, debug_dir, always_debug)
        photos = save_images(page, res.cards, image_dir) if cfg.save_images else 0
        for k, c in res.cards.items():
            results[parent].setdefault(k, c)
        line = f"[{s.name}] {len(res.cards)} listings, {photos} new photos"
        if res.status != "ok" or res.note:
            line += f"  ({res.status}: {res.note})" if res.note else f"  ({res.status})"
        print(line)
        if res.debug_file:
            print(f"    debug snapshot: {res.debug_file}")
        if log is not None:
            log.append(
                {
                    "slice": s.name,
                    "url": res.url,
                    "status": res.status,
                    "listings": len(res.cards),
                    "note": res.note,
                }
            )
        walls += res.status == "login_wall"
        if cfg.mode == "logged_in" and res.status == "login_wall":
            raise SystemExit("Not logged in (or Facebook wants a check). Run `mpdeals login`.")
        if cfg.mode == "logged_out" and walls >= 3 and not any(results.values()):
            print("Facebook is asking for a login before showing anything. Stopping early.")
            return


def _nice(x: float) -> float:
    """Round a price to a tidy edge: 37 -> 35, 140 -> 150, 780 -> 800."""
    if x < 10:
        return float(max(1, round(x)))
    step = 10 ** math.floor(math.log10(x)) / 2
    return round(x / step) * step


def price_slices(
    base: Search, cards: list[dict], bands: int, skip_free: bool = False
) -> list[Search]:
    """Up to `bands` narrow price ranges, split where the prices seen so far fall.

    Logged out, Facebook shows only the first screen of each search. A search for
    "microphone" between €35 and €80, newest first, shows a different first screen
    than one between €80 and €150, so together they show far more listings.
    skip_free: free listings have their own page, so the lowest range starts at €1."""
    from .parse import parse_cards

    if bands < 1:
        return []
    lo, hi = base.min_price or 0, base.max_price
    if skip_free and lo == 0:
        lo = 1
    prices = sorted(
        x.price
        for x in parse_cards(cards)
        if x.price is not None and x.price > max(lo, 1) and (hi is None or x.price < hi)
    )
    if len(prices) < 6:  # a handful of listings: the first screen already showed them all
        return []
    if bands == 1:  # one page left: the upper half of the prices seen
        cut = _nice(prices[len(prices) // 2])
        edges = [cut, hi] if lo < cut and (hi is None or cut < hi) else []
    else:
        cuts = sorted({_nice(prices[len(prices) * k // bands]) for k in range(1, bands)})
        edges = [lo] + [c for c in cuts if lo < c and (hi is None or c < hi)] + [hi]
    return [
        replace(
            base,
            name=f"{base.name} [{_band_label(a, b)}]",
            min_price=a,
            max_price=b,
            sort_by="creation_time_descend",
        )
        for a, b in zip(edges, edges[1:], strict=False)
    ]


def find_cards(
    base: Search,
    cfg: BrowserConfig,
    pages: int = 5,
    image_dir: Path | None = None,
    debug_dir: Path | None = None,
    log: list[dict] | None = None,
    page=None,
) -> list[dict]:
    """The search box: the newest listings for some words, the free ones, then narrow
    price ranges worked out from what those showed. One browser, one page at a time."""
    first = [(base.name, base)]
    if pages > 1 and (base.min_price or 0) == 0:
        # GUESS: maxPrice=0 is how Marketplace's own "Free" price filter looks in the URL.
        free = replace(base, name=f"{base.name} [free]", min_price=None, max_price=0)
        first.append((base.name, free))
    results: dict[str, dict[str, dict]] = {base.name: {}}
    print(f"Looking at up to {pages} pages on Marketplace...", flush=True)

    def run(pg) -> None:
        _run_slices(pg, first, cfg, results, image_dir, debug_dir, False, log)
        seen = list(results[base.name].values())
        more = price_slices(base, seen, pages - len(first), skip_free=len(first) > 1)
        if more:
            _pause(cfg)
            _run_slices(
                pg, [(base.name, s) for s in more], cfg, results, image_dir, debug_dir, False, log
            )

    if page is not None:
        run(page)
    else:
        with _playwright() as p:
            ctx = _context(p, cfg, headless=cfg.headless)
            try:
                run(ctx.pages[0] if ctx.pages else ctx.new_page())
            finally:
                ctx.close()
    return list(results[base.name].values())


def collect(
    searches: list[Search],
    cfg: BrowserConfig,
    image_dir: Path | None = None,
    debug_dir: Path | None = None,
    always_debug: bool = False,
    log: list[dict] | None = None,
    page=None,
) -> dict[str, list[dict]]:
    """Return {search name: [raw card dicts]}. Photos are saved to image_dir if given.
    Per-page results are appended to `log` if given. Pass `page` to use a browser page
    you already have (tests do this); otherwise a browser is started and closed."""
    slices = expand(searches)
    if len(slices) > cfg.max_pages_per_run:
        skipped = len(slices) - cfg.max_pages_per_run
        print(
            f"Your searches add up to {len(slices)} pages; this run loads the first "
            f"{cfg.max_pages_per_run} (max_pages_per_run) and skips {skipped}. Use fewer "
            "price_bands/categories, or raise the limit if you're sure."
        )
        slices = slices[: cfg.max_pages_per_run]
    results: dict[str, dict[str, dict]] = {s.name: {} for s in searches}
    if page is not None:
        _run_slices(page, slices, cfg, results, image_dir, debug_dir, always_debug, log)
    else:
        with _playwright() as p:
            ctx = _context(p, cfg, headless=cfg.headless)
            try:
                pg = ctx.pages[0] if ctx.pages else ctx.new_page()
                _run_slices(pg, slices, cfg, results, image_dir, debug_dir, always_debug, log)
            finally:
                ctx.close()
    if not any(results.values()):
        hint = (
            "Try again later, check the debug snapshots, or switch to "
            'mode = "logged_in" in config.toml.'
            if cfg.mode == "logged_out"
            else "Check the debug snapshots."
        )
        print(f"No listings found in any search. {hint}")
    cap = cfg.max_listings_per_search * 4
    return {k: list(v.values())[:cap] for k, v in results.items()}
