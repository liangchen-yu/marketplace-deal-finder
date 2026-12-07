"""Write finds as an HTML page you can click through, plus CSV and terminal output."""

from __future__ import annotations

import csv
import html
from datetime import datetime
from pathlib import Path

from .score import Scored


def _price(s: Scored) -> str:
    l = s.listing
    if l.price is None:
        return "?"
    if l.price == 0:
        return "FREE"
    out = f"{l.currency}{l.price:,.0f}"
    if l.original_price:
        out += f" <s>{l.currency}{l.original_price:,.0f}</s>"
    return out


def terminal(finds: list[Scored], total: int) -> str:
    lines = [f"{len(finds)} finds out of {total} listings\n"]
    for s in finds:
        l = s.listing
        price = "FREE" if l.price == 0 else ("?" if l.price is None else f"{l.currency}{l.price:g}")
        new = " NEW" if getattr(s, "is_new", False) else ""
        lines.append(f"{s.score:5.0f}  {price:>8}  {l.title[:50]}{new}")
        lines.append(f"       {'; '.join(s.reasons)}")
        lines.append(f"       {l.url}")
    return "\n".join(lines)


def write_csv(finds: list[Scored], path: Path) -> None:
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["score", "price", "original_price", "title", "location",
                    "search", "reasons", "url"])
        for s in finds:
            l = s.listing
            w.writerow([s.score, l.price, l.original_price, l.title, l.location,
                        l.search, "; ".join(s.reasons), l.url])


def write_html(finds: list[Scored], total: int, path: Path) -> None:
    cards = []
    for s in finds:
        l = s.listing
        e = html.escape
        img = f'<img src="{e(l.image)}" loading="lazy">' if l.image else '<div class="noimg"></div>'
        new = '<span class="new">new</span>' if getattr(s, "is_new", False) else ""
        reasons = "".join(f"<li>{e(r)}</li>" for r in s.reasons)
        cards.append(f"""
<a class="card" href="{e(l.url)}" target="_blank" rel="noopener">
  {img}
  <div class="body">
    <div class="top"><span class="price">{_price(s)}</span><span class="score">{s.score:.0f}</span></div>
    <div class="title">{e(l.title)} {new}</div>
    <div class="meta">{e(l.location)} · {e(l.search)}</div>
    <ul>{reasons}</ul>
  </div>
</a>""")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    path.write_text(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Marketplace finds {stamp}</title>
<style>
body {{ font: 15px/1.4 system-ui, sans-serif; margin: 24px; background: #f6f6f4; color: #222; }}
h1 {{ font-size: 20px; margin: 0 0 4px; }} p.sub {{ color: #666; margin: 0 0 20px; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 16px; }}
.card {{ background: #fff; border-radius: 10px; overflow: hidden; text-decoration: none; color: inherit;
        box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
.card:hover {{ box-shadow: 0 3px 10px rgba(0,0,0,.15); }}
.card img, .noimg {{ width: 100%; height: 180px; object-fit: cover; background: #ddd; display: block; }}
.body {{ padding: 10px 12px 12px; }}
.top {{ display: flex; justify-content: space-between; align-items: center; }}
.price {{ font-weight: 700; font-size: 17px; }} .price s {{ color: #999; font-weight: 400; font-size: 13px; }}
.score {{ background: #1f6f43; color: #fff; border-radius: 12px; padding: 1px 9px; font-size: 13px; }}
.title {{ margin: 4px 0 2px; }} .meta {{ color: #777; font-size: 13px; }}
.new {{ background: #e8a317; color: #fff; border-radius: 4px; padding: 0 5px; font-size: 11px; }}
ul {{ margin: 8px 0 0; padding-left: 18px; font-size: 13px; color: #444; }}
</style></head><body>
<h1>Marketplace finds</h1>
<p class="sub">{len(finds)} worth a look out of {total} listings · {stamp}</p>
<div class="grid">{''.join(cards)}</div>
</body></html>
""")
