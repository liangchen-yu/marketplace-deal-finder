"""mpdeals: find listings on Facebook Marketplace worth checking by hand.

  mpdeals login  -c config.toml      log in once in a real browser window
  mpdeals scan   -c config.toml      run your saved searches and write a report
  mpdeals rescore SNAPSHOT.json      re-score a saved scan (no browser)
  mpdeals demo                       score the bundled sample data
"""

from __future__ import annotations

import argparse
import json
import time
import webbrowser
from datetime import datetime
from importlib import resources
from pathlib import Path

from . import report, score
from .parse import parse_cards


def _score_and_report(raw: dict[str, list[dict]], deal_prices: dict, out_dir: Path,
                      threshold: float | None, store=None, open_html: bool = False) -> None:
    listings = []
    for name, cards in raw.items():
        listings += parse_cards(cards, search=name)

    previous = store.previous([l.id for l in listings]) if store else {}
    scored = score.score_all(listings, deal_prices,
                             {k: v[0] for k, v in previous.items() if v[0] is not None})
    for s in scored:
        s.is_new = bool(store) and s.listing.id not in previous
    found = score.finds(scored, threshold)
    if store:
        store.update(listings)

    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / f"finds-{stamp}.html"
    report.write_html(found, len(listings), html_path)
    report.write_csv(found, out_dir / f"finds-{stamp}.csv")
    print(report.terminal(found, len(listings)))
    print(f"\nReport: {html_path}")
    if open_html:
        webbrowser.open(html_path.resolve().as_uri())


def cmd_login(args) -> None:
    from . import browser, config
    browser.login(config.load(args.config).browser)


def cmd_scan(args) -> None:
    from . import browser, config
    from .store import Store

    cfg = config.load(args.config)
    store = Store(cfg.data_path / "history.sqlite")
    last = store.last_run()
    wait = cfg.browser.min_minutes_between_runs * 60
    if last and time.time() - last < wait and not args.force:
        mins = (wait - (time.time() - last)) / 60
        raise SystemExit(f"Last scan was recent. Try again in {mins:.0f} min (or --force).")
    store.mark_run()

    searches = [s for s in cfg.searches if not args.only or s.name in args.only]
    raw = browser.collect(searches, cfg.browser)
    snap = cfg.data_path / f"snapshot-{datetime.now():%Y%m%d-%H%M}.json"
    snap.write_text(json.dumps({"deal_prices": {s.name: s.deal_price for s in searches},
                                "cards": raw}, indent=1))
    print(f"Saved raw cards to {snap}")
    _score_and_report(raw, {s.name: s.deal_price for s in searches},
                      Path(args.out), cfg.report_threshold, store, not args.no_open)


def cmd_rescore(args) -> None:
    data = json.loads(Path(args.snapshot).read_text())
    _score_and_report(data["cards"], data.get("deal_prices", {}), Path(args.out),
                      args.threshold, open_html=not args.no_open)


def cmd_demo(args) -> None:
    sample = resources.files("mpdeals").joinpath("sample_snapshot.json").read_text()
    data = json.loads(sample)
    _score_and_report(data["cards"], data.get("deal_prices", {}), Path(args.out),
                      args.threshold, open_html=not args.no_open)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="mpdeals", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, needs_config=False):
        if needs_config:
            p.add_argument("-c", "--config", default="config.toml")
        p.add_argument("-o", "--out", default="reports")
        p.add_argument("--threshold", type=float, default=None,
                       help=f"minimum score to report (default {score.WEIGHTS['report_threshold']})")
        p.add_argument("--no-open", action="store_true", help="don't open the HTML report")
        return p

    common(sub.add_parser("login", help="log in once"), True).set_defaults(fn=cmd_login)
    p = common(sub.add_parser("scan", help="run saved searches"), True)
    p.add_argument("--only", nargs="*", help="run only these search names")
    p.add_argument("--force", action="store_true", help="ignore the minimum gap between runs")
    p.set_defaults(fn=cmd_scan)
    p = common(sub.add_parser("rescore", help="re-score a saved snapshot"))
    p.add_argument("snapshot")
    p.set_defaults(fn=cmd_rescore)
    common(sub.add_parser("demo", help="score bundled sample data")).set_defaults(fn=cmd_demo)

    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
