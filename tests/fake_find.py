"""Stands in for `python -m mpdeals find` in the app tests: the real command, with
made-up listings instead of a browser on Marketplace.

FAKE_DELAY (seconds per page) slows it down; searching for "boom" fails the way a
closed browser window does. FAKE_NO_TAGGER=1 saves photos but makes the photo
tagger fail the way it does when its add-on isn't installed."""

import os
import sys
import time

from mpdeals import browser, cli, photos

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
    cards = [
        {"href": f"/marketplace/item/{i}/", "text": f"{price}\n{title}\nCork", "img": ""}
        for i, price, title in LISTINGS
    ]
    if os.environ.get("FAKE_NO_TAGGER") and image_dir is not None:
        image_dir.mkdir(parents=True, exist_ok=True)
        for c, (i, _, _) in zip(cards, LISTINGS, strict=True):
            (image_dir / f"{i}.jpg").write_bytes(b"\xff\xd8\xff\xe0 not really a photo")
            c["img_file"] = str(image_dir / f"{i}.jpg")
    return cards


def tagger_not_installed(cfg):
    raise SystemExit(
        'The local photo tagger isn\'t installed. Run:\n  python -m pip install -e ".[photos]"'
    )


browser.find_cards = fake_find_cards
if os.environ.get("FAKE_NO_TAGGER"):
    photos.make_tagger = tagger_not_installed
cli.main(sys.argv[1:])
