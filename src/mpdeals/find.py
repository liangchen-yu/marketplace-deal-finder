"""The search box: type what you want, get the best deals for it in your area.

`mpdeals` (the app) or `mpdeals find microphone` looks at a few Marketplace pages for
those words, newest first: the newest listings, the free ones, then a few price
ranges worked out from what it saw. Every listing is scored against the others
(free, a price cut, well below similar listings, under what it costs new) and the
best come first. Searching the same words again within a few minutes shows those
results again instead of asking Facebook again, and a gentle hourly page limit
keeps it from hammering Marketplace.

You can add a price or "free" in plain words: "microphone under 100", "free sofa".
"""

from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

from .config import Config, Search, clean_area

REUSE_MINUTES = 10  # same words again within this: show the last results

_UNDER = re.compile(
    r"^(?P<words>.*?)\s*(?:under|below|less than|max|up to|<)\s*€?\s*(?P<price>\d+(?:[.,]\d+)?)"
    r"\s*(?:€|eur|euro|euros)?$",
    re.IGNORECASE,
)
WINDOW_NOTE = (
    "A browser window opens while it looks. Facebook asks visitors to log in: you don't "
    "need to, so leave that window alone. mpdeals reads the listings Facebook already "
    "shows, then closes the window by itself."
)
NEED_AREA = (
    "Set your area first, for example: mpdeals find microphone --area cork "
    "(it's the word after /marketplace/ in the address when you pick your area)."
)


def parse_words(text: str) -> tuple[str, float | None, bool]:
    """ "mic under 100" -> ("mic", 100.0, False); "free sofa" -> ("sofa", None, True)."""
    words = " ".join(str(text).split())
    free = False
    m = re.match(r"(?i)^free\s+(.+)$", words)
    if m:
        free, words = True, m.group(1)
    max_price = None
    m = _UNDER.match(words)
    if m and m.group("words").strip():
        words, max_price = m.group("words").strip(), float(m.group("price").replace(",", "."))
    return words, max_price, free


def key_for(text: str, area: str) -> str:
    return f"{area.strip().lower()}|{' '.join(text.lower().split())}"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "search"


def result_path(out_dir: Path, text: str, area: str) -> Path:
    return out_dir / f"find-{slug(area)}-{slug(text)}.json"


def reuse(store, text: str, area: str, now: float | None = None) -> dict | None:
    """The results of the same search from the last few minutes, if there were any."""
    now = time.time() if now is None else now
    last = store.last_find(key_for(text, area))
    if not last or now - last[0] >= REUSE_MINUTES * 60:
        return None
    try:
        data = json.loads(Path(last[1]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not data.get("items"):  # nothing last time: worth asking again
        return None
    data["reused"] = True
    return data


def pages_allowed(cfg: Config, store, now: float | None = None) -> int:
    """Pages this search may load: pages_per_find, fewer near the hourly limit.
    At the limit, SystemExit says how long to wait."""
    now = time.time() if now is None else now
    cap = cfg.browser.max_pages_per_hour
    used = store.pages_since(now - 3600)
    if used >= cap:
        oldest = store.oldest_find_since(now - 3600) or now
        wait = max(1, math.ceil((oldest + 3600 - now) / 60))
        raise SystemExit(
            f"You've looked at {used} Marketplace pages in the last hour. To go easy on "
            f"Facebook, mpdeals stops at {cap} an hour: try again in about {wait} min."
        )
    return max(1, min(cfg.browser.pages_per_find, cap - used))


def run(
    cfg: Config,
    text: str,
    area: str,
    out_dir: Path,
    store=None,
    fresh: bool = False,
    open_html: bool = False,
) -> dict:
    """Search, score and save. Returns the results (also saved as JSON and HTML)."""
    from . import browser
    from .store import Store

    words, max_price, free = parse_words(text)
    if not words:
        raise SystemExit("Type what you're looking for, for example: microphone")
    try:
        area = clean_area(area or cfg.area)
    except ValueError as e:
        raise SystemExit(str(e)) from None
    if not area:
        raise SystemExit(NEED_AREA)
    text = " ".join(text.split())
    store = store or Store(cfg.data_path / "history.sqlite")
    if not fresh:
        data = reuse(store, text, area)
        if data:
            ago = max(1, round((time.time() - data.get("when", time.time())) / 60))
            print(
                f"You searched this {ago} min ago, so here are those results again (Facebook "
                "wasn't asked again). For a new look now: add --fresh."
            )
            return data

    pages = pages_allowed(cfg, store)
    if free:
        pages = 1  # the free listings are one page: there are no price ranges to split
    base = Search(
        name=words,
        location=area,
        query=words,
        max_price=0 if free else max_price,
        sort_by="creation_time_descend",
    )
    if cfg.browser.mode == "logged_out" and not cfg.browser.headless:
        print(WINDOW_NOTE)
    log: list[dict] = []
    try:
        cards = browser.find_cards(
            base,
            cfg.browser,
            pages,
            image_dir=cfg.data_path / "images" if cfg.browser.save_images else None,
            debug_dir=cfg.data_path / "debug",
            log=log,
        )
    except SystemExit:
        raise
    except Exception as e:
        if "closed" in str(e).lower():
            raise SystemExit(
                "The browser window was closed before the search finished. Search again "
                "and leave that window alone: it closes by itself when it's done."
            ) from None
        raise
    snapshot = cfg.data_path / f"snapshot-find-{time.strftime('%Y%m%d-%H%M%S')}.json"
    snapshot.write_text(
        json.dumps({"deal_prices": {}, "pages": log, "cards": {words: cards}}, indent=1),
        encoding="utf-8",
    )

    from .cli import _score_and_report

    out_dir.mkdir(parents=True, exist_ok=True)
    out = result_path(out_dir, text, area)
    meta = {
        "words": text,
        "area": area,
        "when": time.time(),
        "pages": log,
        "headless": cfg.browser.headless,
        "problem": "" if cards else why_empty(log, cfg.browser.headless),
    }
    _score_and_report(
        {words: cards},
        {},
        out_dir,
        cfg.report_threshold,
        store,
        open_html=open_html,
        cfg=cfg,
        json_path=out,
        meta=meta,
    )
    store.save_find(key_for(text, area), text, area, len(log), str(out))
    return json.loads(out.read_text(encoding="utf-8"))


def why_empty(log: list[dict], headless: bool = False) -> str:
    """Why a search found nothing, in a sentence."""
    if any(x.get("status") == "login_wall" for x in log):
        text = (
            "Facebook showed its login message without any listings this time. That "
            "happens now and then without an account: try again in a while."
        )
        if headless:
            text += " Showing the browser window while it looks may help."
        return text
    if any(x.get("status") == "timeout" for x in log):
        return "Marketplace didn't load in time. Check your internet connection and try again."
    if log and all(x.get("status") == "empty" for x in log):
        return (
            "Marketplace showed no listings for these words in your area. Try other "
            "words, or check your area is right."
        )
    notes = [x.get("note", "") for x in log if x.get("note")]
    return notes[0] if notes else "Marketplace showed no listings for these words in your area."
