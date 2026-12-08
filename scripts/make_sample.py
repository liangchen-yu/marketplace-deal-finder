"""Regenerate src/mpdeals/sample_snapshot.json (made-up demo data).

Pictures are simple generated drawings, not real listing photos.
Run: python scripts/make_sample.py
"""

import base64
import json
import random
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "src/mpdeals/sample_snapshot.json"
random.seed(7)

# (word in title, drawing, photo tag the demo pretends a tagger gave it)
ICONS = [
    ("bike", "🚲", "bicycle"),
    ("sofa", "🛋️", "sofa"),
    ("boxes", "📦", "boxes"),
    ("soil", "🪴", "plant"),
    ("desk", "🪑", "desk"),
    ("books", "📚", "books"),
    ("clothes", "👕", "clothes"),
]
PALETTE = [
    ("#dbe9f6", "#a9c8e8"),
    ("#f6e7d8", "#e8c39e"),
    ("#e3f1e0", "#b5d8ad"),
    ("#f1e3f3", "#d4b0d9"),
    ("#f5f0d6", "#e2d38f"),
]


def picture(title: str, what: str | None = None) -> str:
    key = (what or title).lower()
    icon = next((i for k, i, _ in ICONS if k in key), "🏷️")
    a, b = PALETTE[sum(map(ord, title)) % len(PALETTE)]
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{a}"/>'
        f'<stop offset="1" stop-color="{b}"/></linearGradient></defs>'
        '<rect width="400" height="300" fill="url(#g)"/>'
        f'<text x="200" y="185" font-size="120" text-anchor="middle">{icon}</text>'
        '<text x="392" y="290" font-size="13" text-anchor="end" fill="#0006" '
        'font-family="sans-serif">sample</text></svg>'
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


cards: dict[str, list[dict]] = {"Bikes Dublin": [], "Free stuff Dublin": []}
n = 1000


def card(price, title, loc="Dublin, D", photo_of=None):
    """photo_of: what the picture shows when the title doesn't say."""
    global n
    n += 1
    key = (photo_of or title).lower()
    return {
        "href": f"/marketplace/item/{n}/?ref=search",
        "text": f"{price}\n{title}\n{loc}",
        "img": picture(title, photo_of),
        "photo_tags": [t for k, _, t in ICONS if k in key][:1],
    }


bikes = [
    ("Trek road bike", 450),
    ("Giant mountain bike", 380),
    ("Raleigh kids bike", 60),
    ("Specialized hybrid bike", 400),
    ("Carrera road bike", 220),
    ("Boardman road bike", 500),
]
for t, base in bikes:
    for _ in range(5):
        p = int(base * random.uniform(0.8, 1.25))
        loc = random.choice(["Dublin, D", "Swords, D", "Bray, WW"])
        cards["Bikes Dublin"].append(card(f"€{p}", t, loc))
cards["Bikes Dublin"] += [
    card("€120", "Trek road bike - moving, must go"),
    card("€150€380", "Giant mountain bike medium frame"),
    card("Free", "Old kids bike, needs tyres"),
    card("€1", "Specialized hybrid bike message for price"),
    card("€50", "WANTED road bike"),
    card("€90", "Carrera road bike for parts"),
    card("€70", "Raleigh kids bike 20 inch"),
    # Title says nothing useful; only the photo shows it's a bike.
    card("€60", "Selling as pictured, collection only", "Clontarf, D", photo_of="bike"),
]
for t in [
    "Sofa, collection only",
    "Moving boxes",
    "Garden soil",
    "IKEA desk",
    "Box of books",
    "Toddler clothes bundle",
]:
    cards["Free stuff Dublin"].append(
        card("Free", t, random.choice(["Dublin 8", "Dublin 15", "Dún Laoghaire"]))
    )

OUT.write_text(
    json.dumps(
        {
            "_note": "Made-up data for `mpdeals demo`. Not real listings; pictures are drawings "
            "and photo_tags are pretend tagger output.",
            "deal_prices": {"Bikes Dublin": 100, "Free stuff Dublin": None},
            "cards": cards,
        },
        indent=1,
        ensure_ascii=False,
    ),
    encoding="utf-8",
)
print(f"Wrote {OUT}")
