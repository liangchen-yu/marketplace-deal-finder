"""Stands in for `python -m mpdeals find` in the app tests: the real command, with
made-up listings instead of a browser on Marketplace.

FAKE_DELAY (seconds per page) slows it down; searching for "boom" fails the way a
closed browser window does."""

import os
import sys
import time

from mpdeals import browser, cli

LISTINGS = [
    ("101", "Free", "Microphone stand"),
    ("102", "€40", "Shure SM58 microphone"),
    ("103", "€45", "Rode microphone"),
    ("104", "€50", "USB microphone"),
    ("105", "€55", "Condenser microphone"),
    ("106", "€8", "Microphone, works fine"),
]


def fake_find_cards(base, cfg, pages, image_dir=None, debug_dir=None, log=None, page=None):
    print(f"Looking at up to {pages} pages on Marketplace...", flush=True)
    if base.query == "boom":
        raise RuntimeError("Target page, context or browser has been closed")
    for n in range(pages):
        time.sleep(float(os.environ.get("FAKE_DELAY", "0.05")))
        name = base.name if n == 0 else f"{base.name} [{n * 10}-{n * 10 + 10}]"
        print(f"[{name}] {len(LISTINGS)} listings, 0 new photos", flush=True)
        log.append({"slice": name, "url": "https://example.com/", "status": "ok", "listings": 6})
    return [
        {"href": f"/marketplace/item/{i}/", "text": f"{price}\n{title}\nCork", "img": ""}
        for i, price, title in LISTINGS
    ]


browser.find_cards = fake_find_cards
cli.main(sys.argv[1:])
