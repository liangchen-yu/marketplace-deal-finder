"""Write results as an interactive HTML page, a CSV, and a terminal summary."""

from __future__ import annotations

import base64
import csv
import json
from datetime import datetime
from importlib import resources
from pathlib import Path

from .score import Scored

MIME = {b"\xff\xd8": "image/jpeg", b"\x89P": "image/png", b"RI": "image/webp", b"GI": "image/gif"}


def picture(listing) -> str:
    """Best picture for the report: the saved copy (embedded, so it never expires and
    the report works offline), else Facebook's link, else nothing."""
    if listing.image_file:
        p = Path(listing.image_file)
        try:
            data = p.read_bytes()
        except OSError:
            data = b""
        if data:
            mime = MIME.get(data[:2], "image/jpeg")
            return f"data:{mime};base64,{base64.b64encode(data).decode()}"
    return listing.image


def _price_text(s: Scored) -> str:
    listing = s.listing
    if listing.price is None:
        return "?"
    if listing.price == 0:
        return "FREE"
    return f"{listing.currency}{listing.price:,.0f}"


def _when(t: float | None) -> str:
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M") if t else ""


def terminal(found: list[Scored], total: int) -> str:
    lines = [f"{len(found)} finds out of {total} listings"]
    for s in found:
        new = "  [new]" if s.is_new else ""
        lines += [
            "",
            f"{s.score:5.0f}  {_price_text(s):>8}  {s.listing.title[:60]}{new}",
            f"       {'; '.join(s.reasons)}",
            f"       {s.listing.url}",
        ]
    return "\n".join(lines)


def write_csv(found: list[Scored], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:  # -sig: Excel reads € right
        w = csv.writer(f)
        w.writerow(
            [
                "score",
                "price",
                "original_price",
                "currency",
                "title",
                "location",
                "search",
                "new",
                "first_seen",
                "new_price_elsewhere",
                "reasons",
                "url",
            ]
        )
        for s in found:
            x = s.listing
            w.writerow(
                [
                    s.score,
                    x.price,
                    x.original_price,
                    x.currency,
                    x.title,
                    x.location,
                    x.search,
                    s.is_new,
                    _when(s.first_seen),
                    s.reference_price,
                    "; ".join(s.reasons),
                    x.url,
                ]
            )


def write_html(scored: list[Scored], total: int, threshold: float, path: Path) -> None:
    """Every listing with a positive score goes in; the page hides those under `threshold`
    until you drag the slider down."""
    items = []
    for s in scored:
        if s.score <= 0:
            continue
        x = s.listing
        items.append(
            {
                "score": s.score,
                "price": x.price,
                "original_price": x.original_price,
                "currency": x.currency,
                "title": x.title,
                "location": x.location,
                "search": x.search,
                "url": x.url,
                "image": picture(x),
                "reasons": s.reasons,
                "is_new": s.is_new,
                "first_seen": s.first_seen,
                "reference_price": s.reference_price,
                "reference_source": s.reference_source,
                "photo_tags": x.photo_tags,
                "id": x.id,
            }
        )
    n_finds = sum(1 for i in items if i["score"] >= threshold)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    # "</" can't appear inside a <script> block, so escape it.
    data = json.dumps({"threshold": threshold, "items": items}).replace("</", "<\\/")
    template = resources.files("mpdeals").joinpath("templates/report.html").read_text("utf-8")
    page = (
        template.replace("__STAMP__", stamp)
        .replace("__SUMMARY__", f"{n_finds} worth a look out of {total} listings · {stamp}")
        .replace("__DATA__", data)
    )
    path.write_text(page, encoding="utf-8")
