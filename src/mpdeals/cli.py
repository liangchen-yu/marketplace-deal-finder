"""mpdeals: find Facebook Marketplace listings worth checking by hand.

mpdeals init                 create config.toml to edit
mpdeals login                log in once in a real browser window
mpdeals scan                 run your saved searches and write a report
mpdeals rescore SNAPSHOT     re-score a saved scan (no browser)
mpdeals demo                 try it on bundled sample data
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time
import webbrowser
from datetime import datetime
from importlib import resources
from pathlib import Path

from . import __version__, report, score
from .parse import parse_cards

ISSUES = "https://github.com/liangchen-yu/marketplace-deal-finder/issues"


def _references(cfg, listings, store=None) -> dict:
    """New/retail prices: your own [[reference]] rules first, then eBay if set up."""
    if cfg is None:
        return {}
    from .reference import EbayLookup, manual_lookup

    refs = manual_lookup(listings, cfg.references)
    ebay = EbayLookup.from_config(cfg.ebay, cache=store)
    if ebay:
        print(f"Looking up new prices on eBay ({cfg.ebay.get('marketplace', 'EBAY_IE')})...")
        refs.update(ebay.lookup(listings, skip=set(refs)))
        print(f"  {ebay.calls} eBay searches, {len(refs)} listings with a new price")
    return refs


def _score_and_report(
    raw: dict[str, list[dict]],
    deal_prices: dict,
    out_dir: Path,
    threshold: float | None,
    store=None,
    open_html: bool = False,
    cfg=None,
) -> None:
    listings = []
    for name, cards in raw.items():
        parsed = parse_cards(cards, search=name)
        if cards and not parsed:
            print(
                f"Warning: [{name}] had {len(cards)} cards but none could be read. "
                f"Marketplace may have changed its layout; please open an issue: {ISSUES}"
            )
        listings += parsed

    previous = store.previous([x.id for x in listings]) if store else {}
    last_prices = {k: v[0] for k, v in previous.items() if v[0] is not None}
    photo_shows = {}
    if cfg is not None and cfg.photos is not None:
        from .photos import tag_listings

        tags = tag_listings(listings, cfg.photos, store)
        if store and cfg.photos.tagger != "none":
            store.save_listing_tags(tags, cfg.photos.tagger)
        for x in listings:
            x.photo_tags = tags.get(x.id, x.photo_tags)
        photo_shows = {s.name: s.photo_shows for s in cfg.searches if s.photo_shows}
    scored = score.score_all(
        listings, deal_prices, last_prices, _references(cfg, listings, store), photo_shows
    )
    for s in scored:
        s.is_new = store is not None and s.listing.id not in previous
    t = score.WEIGHTS["report_threshold"] if threshold is None else threshold
    found = score.finds(scored, t)
    if store:
        store.update(listings)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / f"finds-{stamp}.html"
    report.write_html(scored, len(listings), t, html_path)
    report.write_csv(found, out_dir / f"finds-{stamp}.csv")
    print(report.terminal(found, len(listings)))
    print(f"\nReport: {html_path}")
    if open_html:
        webbrowser.open(html_path.resolve().as_uri())


def cmd_init(args) -> None:
    dest = Path(args.config)
    if dest.exists() and not args.force:
        raise SystemExit(f"{dest} already exists (use --force to overwrite).")
    example = resources.files("mpdeals").joinpath("config.example.toml").read_text("utf-8")
    dest.write_text(example, encoding="utf-8")
    print(f"Wrote {dest}. Set your area and searches in it, then run `mpdeals scan`.")


def cmd_login(args) -> None:
    from . import browser, config

    browser.login(config.load(args.config).browser)


def cmd_scan(args) -> None:
    from . import browser, config
    from .store import Store

    cfg = config.load(args.config)
    searches = [s for s in cfg.searches if not args.only or s.name in args.only]
    if not searches:
        names = ", ".join(s.name for s in cfg.searches)
        raise SystemExit(f"No search matches --only. Your searches: {names}")

    store = Store(cfg.data_path / "history.sqlite")
    last = store.last_run()
    wait = cfg.browser.min_minutes_between_runs * 60
    if last and time.time() - last < wait and not args.force:
        mins = (wait - (time.time() - last)) / 60
        raise SystemExit(f"Last scan was recent. Try again in {mins:.0f} min (or --force).")
    store.mark_run()

    log: list[dict] = []
    raw = browser.collect(
        searches,
        cfg.browser,
        image_dir=cfg.data_path / "images",
        debug_dir=cfg.data_path / "debug",
        always_debug=args.debug,
        log=log,
    )
    deal_prices = {s.name: s.deal_price for s in searches}
    snap = cfg.data_path / f"snapshot-{datetime.now():%Y%m%d-%H%M%S}.json"
    snap.write_text(
        json.dumps({"deal_prices": deal_prices, "pages": log, "cards": raw}, indent=1),
        encoding="utf-8",
    )
    print(f"Saved raw cards to {snap}")
    threshold = args.threshold if args.threshold is not None else cfg.report_threshold
    _score_and_report(raw, deal_prices, Path(args.out), threshold, store, not args.no_open, cfg)


def cmd_rescore(args) -> None:
    path = Path(args.snapshot)
    if not path.exists():
        raise SystemExit(f"No such snapshot: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    cfg = None
    if args.config:
        from . import config

        cfg = config.load(args.config)
    _score_and_report(
        data["cards"],
        data.get("deal_prices", {}),
        Path(args.out),
        args.threshold,
        open_html=not args.no_open,
        cfg=cfg,
    )


def cmd_demo(args) -> None:
    sample = resources.files("mpdeals").joinpath("sample_snapshot.json").read_text("utf-8")
    data = json.loads(sample)
    from .config import Config
    from .reference import ManualReference

    # Show the "under the new price" check with a made-up reference price.
    cfg = Config(searches=[], references=[ManualReference("trek road bike", 900, "Trek RRP")])
    print("Scoring bundled sample data (made up, not real listings).\n")
    _score_and_report(
        data["cards"],
        data.get("deal_prices", {}),
        Path(args.out),
        args.threshold,
        open_html=not args.no_open,
        cfg=cfg,
    )


def cmd_label(args) -> None:
    from . import config, labeling

    cfg = config.load(args.config)
    image_dir = cfg.data_path / "images"
    store_path = cfg.data_path / "history.sqlite"
    from .store import Store

    n = len(labeling.items(Store(store_path), image_dir))
    if not n:
        raise SystemExit("No saved photos yet. Run `mpdeals scan` first (with save_images on).")
    labeling.serve(store_path, image_dir, cfg.photos.labels, args.port, not args.no_open)


def cmd_dataset(args) -> None:
    from . import config, labeling
    from .store import Store

    cfg = config.load(args.config)
    counts = labeling.export(
        Store(cfg.data_path / "history.sqlite"), cfg.data_path / "images", Path(args.out), args.val
    )
    if not counts:
        raise SystemExit("No labels yet. Run `mpdeals label` first.")
    labels = sorted({lbl for _, lbl in counts})
    print(f"{'category':<24}{'train':>7}{'val':>7}")
    for lbl in labels:
        tr, va = counts[("train", lbl)], counts[("val", lbl)]
        warn = "   <- needs more (aim for 20+)" if tr < 10 else ""
        print(f"{lbl:<24}{tr:>7}{va:>7}{warn}")
    print(f"\nWrote {args.out}/. Next: learn/README.md")


def cmd_doctor(args) -> None:
    from . import doctor

    raise SystemExit(doctor.run(args.config, check_browser_start=not args.no_browser))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="mpdeals", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--version", action="version", version=f"mpdeals {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def add(name: str, help: str, fn, config=False, output=False):
        p = sub.add_parser(name, help=help, description=help)
        if config:
            p.add_argument(
                "-c", "--config", default="config.toml", help="settings file (default: config.toml)"
            )
        if output:
            p.add_argument(
                "-o", "--out", default="reports", help="folder for reports (default: reports)"
            )
            p.add_argument(
                "--threshold",
                type=float,
                default=None,
                help="minimum score to count as a find "
                f"(default {score.WEIGHTS['report_threshold']})",
            )
            p.add_argument(
                "--no-open", action="store_true", help="don't open the report in a browser"
            )
        p.set_defaults(fn=fn)
        return p

    p = add("doctor", "check your setup and say what to fix", cmd_doctor, config=True)
    p.add_argument("--no-browser", action="store_true", help="skip the browser start check")
    p = add("init", "create a config.toml to edit", cmd_init, config=True)
    p.add_argument("--force", action="store_true", help="overwrite an existing file")
    add("login", "logged-in mode only: log in to Facebook once by hand", cmd_login, config=True)
    p = add(
        "scan", "run your saved searches and write a report", cmd_scan, config=True, output=True
    )
    p.add_argument("--only", nargs="+", metavar="NAME", help="run only these searches")
    p.add_argument("--force", action="store_true", help="skip the wait between runs")
    p.add_argument("--debug", action="store_true", help="save a snapshot of every page")
    p = add("rescore", "re-score a saved snapshot without the browser", cmd_rescore, output=True)
    p.add_argument("snapshot", help="a snapshot-*.json file from an earlier scan")
    p.add_argument(
        "-c", "--config", default=None, help="also apply reference prices from this config"
    )
    add("demo", "try it on bundled sample data", cmd_demo, output=True)
    p = add("label", "label your saved photos in a local web page", cmd_label, config=True)
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-open", action="store_true", help="don't open the page in a browser")
    p = add("dataset", "export labelled photos as a training dataset", cmd_dataset, config=True)
    p.add_argument("-o", "--out", default="dataset", help="output folder (default: dataset)")
    p.add_argument("--val", type=float, default=0.2, help="share kept for testing (0.2)")
    return ap


def main(argv: list[str] | None = None) -> None:
    # Never crash on a € sign in an old Windows console or a redirected output file.
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    try:
        args.fn(args)
    except KeyboardInterrupt:
        raise SystemExit("\nStopped.") from None


if __name__ == "__main__":
    main()
