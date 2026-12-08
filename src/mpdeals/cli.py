"""mpdeals: find Facebook Marketplace listings worth checking by hand.

mpdeals                      open the app: type what you want, see the best deals
mpdeals find microphone      the same in this window ("free sofa", "bike under 100")
mpdeals settings             open the app's settings page
mpdeals doctor               check your setup and say what to fix
mpdeals init                 create config.toml to edit by hand
mpdeals scan                 run your saved searches and write a report
mpdeals open                 open the latest report again
mpdeals watch --every 120    scan every 2 hours while this window is open
mpdeals schedule --every 120 print the command to scan on a schedule (Task Scheduler/cron)
mpdeals rescore SNAPSHOT     re-score a saved scan (no browser)
mpdeals demo                 try it on bundled sample data
mpdeals login                logged-in mode only: log in once by hand
mpdeals tag                  tag saved photos with your [photos] tagger
mpdeals label                label saved photos (to train your own model)
mpdeals dataset              export those labels as a training dataset
mpdeals evaluate             measure the photo tagger against your labels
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
TASK_NAME = "mpdeals scan"  # the Windows Task Scheduler entry `mpdeals schedule` suggests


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
    open_if_new: bool = False,
    json_path: Path | None = None,
    meta: dict | None = None,
) -> list:
    """Parse, tag, score and write the report. Returns the finds.
    With json_path (the search box), the results go there and next to it as .html,
    and latest.html is left to your saved searches."""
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
    notes: list[str] = []
    if cfg is not None and cfg.photos is not None:
        tags = _photo_tags(listings, cfg, store, notes)
        for x in listings:
            x.photo_tags = tags.get(x.id, x.photo_tags)
        photo_shows = {s.name: s.photo_shows for s in cfg.searches if s.photo_shows}
    scored = score.score_all(
        listings, deal_prices, last_prices, _references(cfg, listings, store), photo_shows
    )
    now = time.time()
    for s in scored:
        s.is_new = store is not None and s.listing.id not in previous
        if s.listing.id in previous:
            s.first_seen = previous[s.listing.id][1]
        elif store is not None:
            s.first_seen = now  # demo/rescore have no history, so no age to show
    t = score.WEIGHTS["report_threshold"] if threshold is None else threshold
    found = score.finds(scored, t)
    if store:
        store.update(listings)

    out_dir.mkdir(parents=True, exist_ok=True)
    if json_path is not None:
        meta = {**(meta or {}), "notes": [*(meta or {}).get("notes", []), *notes]}
        report.write_json(scored, len(listings), t, json_path, **meta)
        html_path = json_path.with_suffix(".html")
        report.write_html(scored, len(listings), t, html_path)
        print(report.terminal(found, len(listings)))
        print(f"\nResults: {html_path}")
        if open_html:
            webbrowser.open(html_path.resolve().as_uri())
        return found

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    html_path = out_dir / f"finds-{stamp}.html"
    report.write_html(scored, len(listings), t, html_path)
    report.write_csv(found, out_dir / f"finds-{stamp}.csv")
    latest = out_dir / "latest.html"  # always the newest report: bookmark this one
    latest.write_bytes(html_path.read_bytes())
    print(report.terminal(found, len(listings)))
    print(f"\nReport: {html_path}\n(also saved as {latest})")
    new_finds = [s for s in found if s.is_new]
    if open_html or (open_if_new and new_finds):
        webbrowser.open(latest.resolve().as_uri())
    return found


def _photo_tags(listings, cfg, store, notes: list[str]) -> dict[str, list[str]]:
    """What each photo shows, if a photo tagger is set up. It's optional: when it can't
    run (not installed, no model, no API key...), the search goes on without it."""
    from .photos import tag_listings

    try:
        tags = tag_listings(listings, cfg.photos, store)
    except (Exception, SystemExit) as e:
        why = " ".join(str(e).split()) or type(e).__name__
        note = (
            f"Photo recognition was skipped ({why}). Everything else works without it, "
            "or turn it off under Settings > Advanced > Photos."
        )
        print(f"Note: {note}")
        notes.append(note)
        return {x.id: list(x.photo_tags) for x in listings if x.photo_tags}
    if store and cfg.photos.tagger != "none":
        store.save_listing_tags(tags, cfg.photos.tagger)
    return tags


def cmd_init(args) -> None:
    dest = Path(args.config)
    if dest.exists() and not args.force:
        raise SystemExit(f"{dest} already exists (use --force to overwrite).")
    example = resources.files("mpdeals").joinpath("config.example.toml").read_text("utf-8")
    dest.write_text(example, encoding="utf-8")
    print(f"Wrote {dest}. Set your area and searches in it, then run `mpdeals scan`.")


def _ensure_config(path: Path) -> None:
    """First run: a config.toml with the defaults and no saved searches."""
    if path.exists():
        return
    from . import config, settings

    settings.save(path, settings.to_dict(config.parse("", path.name)))
    print(f"Created {path} for your settings.")


def cmd_app(args, start: str = "/") -> None:
    from . import app

    path = Path(args.config)
    _ensure_config(path)
    app.serve(path, Path(args.out), args.port, not args.no_open, start=start)


def cmd_settings(args) -> None:
    cmd_app(args, start="/settings")


def cmd_find(args) -> None:
    from . import config, find, settings

    path = Path(args.config)
    _ensure_config(path)
    try:
        cfg = config.load(path)
        area = config.clean_area(args.area) if args.area else cfg.area
        if area and not cfg.area:  # remember it, so next time the words are enough
            cfg = settings.save(path, {**settings.to_dict(cfg), "area": area})
            print(f"Saved your area ({area}) in {path}.")
        find.run(
            cfg,
            " ".join(args.words),
            area,
            Path(args.out),
            fresh=args.fresh,
            open_html=not args.no_open,
        )
    except ValueError as e:
        _why(args, str(e))
        raise SystemExit(str(e)) from None
    except SystemExit as e:
        if e.code not in (None, 0):
            _why(args, e.code if isinstance(e.code, str) else f"exit code {e.code}")
        raise
    except Exception as e:
        _why(args, f"Something went wrong: {e}")
        raise


def _why(args, message: str) -> None:
    """The app reads why a search failed from --error-file."""
    if args.error_file:
        Path(args.error_file).write_text(message, encoding="utf-8")


def cmd_login(args) -> None:
    from . import browser, config

    browser.login(config.load(args.config).browser)


def run_scan(
    cfg,
    out: Path,
    threshold: float | None = None,
    only: list[str] | None = None,
    force: bool = False,
    debug: bool = False,
    open_html: bool = True,
    open_if_new: bool = False,
) -> list:
    from . import browser
    from .store import Store

    if not cfg.searches:
        raise SystemExit(
            "You have no saved searches. To look for something, run `mpdeals` and type it "
            "in the box (or: mpdeals find microphone). Saved searches are for scanning on a "
            "schedule: add them in the app under Settings > Advanced."
        )
    searches = [s for s in cfg.searches if not only or s.name in only]
    if not searches:
        names = ", ".join(s.name for s in cfg.searches)
        raise SystemExit(f"No search matches --only. Your searches: {names}")

    store = Store(cfg.data_path / "history.sqlite")
    last = store.last_run()
    wait = cfg.browser.min_minutes_between_runs * 60
    grace = 60  # a scheduled run may start a few seconds early; don't refuse it for that
    if last and time.time() - last < wait - grace and not force:
        ago = max(1, round((time.time() - last) / 60))
        left = max(1, round((wait - (time.time() - last)) / 60))
        raise SystemExit(
            f"Your saved searches were scanned {ago} min ago. To go easy on Facebook, scans "
            f"are {cfg.browser.min_minutes_between_runs} min apart: try again in {left} min "
            "(or add --force)."
        )
    store.mark_run()

    log: list[dict] = []
    raw = browser.collect(
        searches,
        cfg.browser,
        image_dir=cfg.data_path / "images",
        debug_dir=cfg.data_path / "debug",
        always_debug=debug,
        log=log,
    )
    deal_prices = {s.name: s.deal_price for s in searches}
    snap = cfg.data_path / f"snapshot-{datetime.now():%Y%m%d-%H%M%S}.json"
    snap.write_text(
        json.dumps({"deal_prices": deal_prices, "pages": log, "cards": raw}, indent=1),
        encoding="utf-8",
    )
    print(f"Saved raw cards to {snap}")
    if threshold is None:
        threshold = cfg.report_threshold
    return _score_and_report(
        raw, deal_prices, out, threshold, store, open_html, cfg, open_if_new=open_if_new
    )


def cmd_scan(args) -> None:
    from . import config

    cfg = config.load(args.config)
    run_scan(
        cfg,
        Path(args.out),
        args.threshold,
        args.only,
        args.force,
        args.debug,
        open_html=not args.no_open,
    )


def cmd_open(args) -> None:
    latest = Path(args.out) / "latest.html"
    if not latest.exists():
        raise SystemExit(f"No report at {latest} yet. Run `mpdeals scan` (or `mpdeals demo`).")
    webbrowser.open(latest.resolve().as_uri())
    print(f"Opened {latest}")


def _quiet_hours(spec: str) -> tuple[int, int] | None:
    """ "23-7" -> (23, 7): 23:00 to 06:59. Empty -> None (never quiet)."""
    if not spec:
        return None
    try:
        start, end = (int(x) for x in spec.split("-"))
    except ValueError:
        start = end = -1
    if not (0 <= start <= 23 and 0 <= end <= 23) or start == end:
        raise SystemExit(f'--quiet-hours: use two different hours 0-23, like "23-7" (got {spec!r})')
    return start, end


def _in_quiet_hours(spec: str, hour: int) -> bool:
    quiet = _quiet_hours(spec)
    if quiet is None:
        return False
    start, end = quiet
    return start <= hour < end if start < end else hour >= start or hour < end


def cmd_watch(args) -> None:
    import random

    from . import config

    cfg = config.load(args.config)
    _quiet_hours(args.quiet_hours)  # a typo should fail now, not at the first run
    shortest = cfg.browser.min_minutes_between_runs
    every = max(args.every, shortest)
    if every != args.every:
        print(f"Using every {every} min (min_minutes_between_runs in config.toml).")
    print(f"Scanning every ~{every} min. Leave this window open; Ctrl+C to stop.")
    while True:
        if _in_quiet_hours(args.quiet_hours, datetime.now().hour):
            print(f"{datetime.now():%H:%M} quiet hours ({args.quiet_hours}), skipping this run")
        else:
            print(f"\n=== {datetime.now():%Y-%m-%d %H:%M} ===")
            try:
                found = run_scan(
                    cfg,
                    Path(args.out),
                    args.threshold,
                    force=True,
                    open_html=False,
                    open_if_new=not args.no_open,
                )
                new = sum(1 for s in found if s.is_new)
                print(f"{new} new find{'s' if new != 1 else ''} this run.")
            except SystemExit as e:  # a bad run shouldn't end the watch
                print(f"Run failed: {e}")
            except Exception as e:  # noqa: BLE001
                print(f"Run failed unexpectedly: {type(e).__name__}: {e}")
        # +/-10% jitter so runs don't land at the same minute every time, but never
        # sooner than min_minutes_between_runs
        wait = max(every * 60 * random.uniform(0.9, 1.1), shortest * 60)
        print(f"Next run around {datetime.fromtimestamp(time.time() + wait):%H:%M}.")
        time.sleep(wait)


def _ps(value) -> str:
    """Quote for PowerShell: single quotes keep the text as-is ('' is one quote)."""
    return "'" + str(value).replace("'", "''") + "'"


def _cron_times(every: int) -> tuple[str, int]:
    """cron can only split an hour or a day evenly: the nearest schedule it can do."""
    if every < 60 and 60 % every == 0:
        return f"*/{every} * * * *", every
    hours = max(1, round(every / 60))
    if hours < 24:
        return f"0 */{hours} * * *", hours * 60
    return "0 9 * * *", 24 * 60


def schedule_command(config_path: Path, out: Path, every: int, system: str) -> str:
    """The command(s) that run `mpdeals scan` every `every` minutes. Only printed, never run."""
    python = Path(sys.executable)
    args = f'-m mpdeals scan --no-open -c "{config_path}" -o "{out}" --log "{out / "scan.log"}"'
    if system == "Windows":
        return "\n".join(
            [
                f"$action = New-ScheduledTaskAction -Execute {_ps(python)} "
                f"-Argument {_ps(args)} -WorkingDirectory {_ps(config_path.parent)}",
                "$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) "
                f"-RepetitionInterval (New-TimeSpan -Minutes {every})",
                "$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable "
                "-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
                "-ExecutionTimeLimit (New-TimeSpan -Hours 1)",
                f"Register-ScheduledTask -TaskName {_ps(TASK_NAME)} -Action $action "
                "-Trigger $trigger -Settings $settings",
            ]
        )
    cron, _ = _cron_times(every)
    return f'{cron} cd "{config_path.parent}" && "{python}" {args}'


def cmd_schedule(args) -> None:
    import platform

    from . import config

    cfg = config.load(args.config)  # make sure it loads before scheduling it
    every = max(args.every, cfg.browser.min_minutes_between_runs)
    if every != args.every:
        print(f"Using every {every} min (min_minutes_between_runs in config.toml).")
    system = platform.system()
    out = Path(args.out).resolve()
    cmd = schedule_command(Path(args.config).resolve(), out, every, system)
    if system == "Windows":
        print(f"To scan every {every} min in the background, paste these lines into PowerShell:\n")
        print(cmd)
        print(
            f"\nA browser window opens while each scan runs (set headless = true under"
            f" [browser] to hide it). Scans only run while you're logged in to Windows."
            f"\nReports: {out / 'latest.html'}   Log: {out / 'scan.log'}"
            f"\nCheck it:  Get-ScheduledTask -TaskName {_ps(TASK_NAME)}"
            f"\nRemove it: Unregister-ScheduledTask -TaskName {_ps(TASK_NAME)} -Confirm:$false"
        )
    else:
        _, real = _cron_times(every)
        if real != every:
            print(f"(cron can't repeat every {every} min exactly; this runs every {real} min.)")
        print("Add this line with `crontab -e` to scan on a schedule:\n")
        print(cmd)
        print(
            "\ncron has no screen, so set headless = true under [browser] in config.toml."
            f"\nReports: {out / 'latest.html'}   Log: {out / 'scan.log'}"
        )
    print("\nNothing was changed on your computer; this only prints the command.")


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


def _saved_photos(store, image_dir: Path) -> list:
    """A listing for every saved photo from earlier scans, newest first."""
    from .parse import Listing

    return [
        Listing(id=i, url="", title=t, price=None, image_file=str(image_dir / f"{i}.jpg"))
        for i, t in store.seen_titles()
        if (image_dir / f"{i}.jpg").exists()
    ]


def _need_tagger(cfg) -> None:
    if cfg.photos.tagger == "none":
        raise SystemExit(
            'No photo tagger chosen. Set tagger = "clip" (free, runs on your computer) under '
            "[photos] in config.toml. See the README's photo section."
        )


def cmd_tag(args) -> None:
    from collections import Counter

    from . import config, photos
    from .store import Store

    cfg = config.load(args.config)
    _need_tagger(cfg)
    store = Store(cfg.data_path / "history.sqlite")
    listings = _saved_photos(store, cfg.data_path / "images")
    if not listings:
        raise SystemExit("No saved photos yet. Run `mpdeals scan` first (with save_images on).")
    paid = cfg.photos.tagger == "claude"
    cfg.photos.max_photos = args.max or (cfg.photos.max_photos if paid else len(listings))
    if paid and not args.yes:
        n = min(len(listings), cfg.photos.max_photos)
        raise SystemExit(
            f"This can send up to {n} photos to Anthropic's API, billed per photo (photos "
            "tagged before are skipped). Add --yes to go ahead, or --max 20 to try a few."
        )
    tags = photos.tag_listings(listings, cfg.photos, store)
    store.save_listing_tags(tags, cfg.photos.tagger)
    counts = Counter(t[0] if t else "(not sure)" for t in tags.values())
    print(f"\n{'best guess':<24}{'photos':>7}")
    for tag, n in counts.most_common():
        print(f"{tag:<24}{n:>7}")
    print(f"\n{len(tags)} of {len(listings)} saved photos tagged with {cfg.photos.tagger}.")
    print("The label page (`mpdeals label`) now starts from these guesses.")


def cmd_evaluate(args) -> None:
    from . import config, evaluate, labeling, photos
    from .store import Store

    cfg = config.load(args.config)
    _need_tagger(cfg)
    image_dir = cfg.data_path / "images"
    rows = [
        (i, lbl)
        for i, lbl, _ in Store(cfg.data_path / "history.sqlite").all_labels()
        if lbl != labeling.SKIP and (image_dir / f"{i}.jpg").exists()
    ]
    what = "all your labelled photos"
    if cfg.photos.tagger == "probe":  # it learned from the train photos: test on the rest
        rows = [r for r in rows if labeling.split_of(r[0], args.val) == "val"]
        what = f"your validation photos (the {args.val:.0%} the probe didn't learn from)"
    if args.limit:
        rows = rows[: args.limit]
    if not rows:
        raise SystemExit("No labelled photos to test. Label some with `mpdeals label` first.")
    if cfg.photos.tagger == "claude" and not args.yes:
        raise SystemExit(
            f"This sends {len(rows)} photos to Anthropic's API, billed per photo. "
            "Add --yes to go ahead, or --limit 20 to try a few first."
        )
    tagger = photos.make_tagger(cfg.photos)
    pairs = []
    for start in range(0, len(rows), photos.BATCH):
        chunk = rows[start : start + photos.BATCH]
        rankings = tagger.rank_batch([(image_dir / f"{i}.jpg").read_bytes() for i, _ in chunk])
        pairs += [(lbl, r) for (_, lbl), r in zip(chunk, rankings, strict=True)]
        print(f"  tested {min(start + photos.BATCH, len(rows))}/{len(rows)} photos", end="\r")
    print(" " * 40, end="\r")
    result = evaluate.score(pairs, tagger.labels, cfg.photos.min_confidence)
    title = f'Photo tagger "{cfg.photos.tagger}" on {what}'
    print(evaluate.format_result(result, title, cfg.photos.min_confidence))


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

    for name, help_, fn in (
        ("app", "open the app: a search box for deals in your area (the default)", cmd_app),
        ("settings", "open the app's settings page", cmd_settings),
    ):
        p = add(name, help_, fn, config=True)
        p.add_argument("-o", "--out", default="reports", help="results folder (default: reports)")
        p.add_argument("--port", type=int, default=8766, help="local port (default 8766)")
        p.add_argument("--no-open", action="store_true", help="don't open the page in a browser")
    p = add(
        "find",
        'look for something in your area and show the best deals ("free sofa", "bike under 100")',
        cmd_find,
        config=True,
    )
    p.add_argument("words", nargs="+", help="what you're looking for")
    p.add_argument("--area", help="your Marketplace area, e.g. cork (saved the first time)")
    p.add_argument("-o", "--out", default="reports", help="results folder (default: reports)")
    p.add_argument("--fresh", action="store_true", help="look again even if you just did")
    p.add_argument("--no-open", action="store_true", help="don't open the results in a browser")
    p.add_argument("--error-file", help=argparse.SUPPRESS)  # how the app learns what went wrong
    p = add("doctor", "check your setup and say what to fix", cmd_doctor, config=True)
    p.add_argument("--no-browser", action="store_true", help="skip the browser start check")
    p = add("init", "create a config.toml to edit by hand", cmd_init, config=True)
    p.add_argument("--force", action="store_true", help="overwrite an existing file")
    add("login", "logged-in mode only: log in to Facebook once by hand", cmd_login, config=True)
    p = add(
        "scan", "run your saved searches and write a report", cmd_scan, config=True, output=True
    )
    p.add_argument("--only", nargs="+", metavar="NAME", help="run only these searches")
    p.add_argument("--force", action="store_true", help="skip the wait between runs")
    p.add_argument("--debug", action="store_true", help="save a snapshot of every page")
    p.add_argument("--log", metavar="FILE", help="also append everything printed to this file")
    p = add("open", "open the latest report again", cmd_open)
    p.add_argument("-o", "--out", default="reports", help="reports folder (default: reports)")
    p = add(
        "watch",
        "scan every so often while this window stays open",
        cmd_watch,
        config=True,
        output=True,
    )
    p.add_argument("--every", type=int, default=120, metavar="MIN", help="minutes (default 120)")
    p.add_argument(
        "--quiet-hours", default="", metavar="23-7", help="don't scan between these hours"
    )
    p.add_argument("--log", metavar="FILE", help="also append everything printed to this file")
    p = add("schedule", "print the command to scan on a schedule", cmd_schedule, config=True)
    p.add_argument("--every", type=int, default=120, metavar="MIN", help="minutes (default 120)")
    p.add_argument("-o", "--out", default="reports", help="reports folder (default: reports)")
    p = add("rescore", "re-score a saved snapshot without the browser", cmd_rescore, output=True)
    p.add_argument("snapshot", help="a snapshot-*.json file from an earlier scan")
    p.add_argument(
        "-c", "--config", default=None, help="also apply reference prices from this config"
    )
    add("demo", "try it on bundled sample data", cmd_demo, output=True)
    p = add("tag", "tag saved photos with your [photos] tagger", cmd_tag, config=True)
    p.add_argument("--max", type=int, default=0, metavar="N", help="tag at most N photos")
    p.add_argument("--yes", action="store_true", help="claude tagger: OK to send photos")
    p = add("label", "label your saved photos in a local web page", cmd_label, config=True)
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-open", action="store_true", help="don't open the page in a browser")
    p = add("dataset", "export labelled photos as a training dataset", cmd_dataset, config=True)
    p.add_argument("-o", "--out", default="dataset", help="output folder (default: dataset)")
    p.add_argument("--val", type=float, default=0.2, help="share kept for testing (0.2)")
    p = add("evaluate", "measure the photo tagger against your labels", cmd_evaluate, config=True)
    p.add_argument(
        "--val", type=float, default=0.2, help="probe only: same --val as `mpdeals dataset`"
    )
    p.add_argument("--limit", type=int, default=0, metavar="N", help="test only N photos")
    p.add_argument("--yes", action="store_true", help="claude tagger: OK to send photos")
    return ap


class _Tee:
    """Write to the console and a log file at once."""

    def __init__(self, *streams):
        self.streams = [x for x in streams if x is not None]

    def write(self, text: str) -> int:
        for x in self.streams:
            x.write(text)
        return len(text)

    def flush(self) -> None:
        for x in self.streams:
            with contextlib.suppress(OSError, ValueError):
                x.flush()

    def isatty(self) -> bool:
        return False

    @property
    def encoding(self) -> str:
        return getattr(self.streams[0], "encoding", None) or "utf-8" if self.streams else "utf-8"


def main(argv: list[str] | None = None) -> None:
    # Never crash on a € sign in an old Windows console or a redirected output file.
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    args = build_parser().parse_args(argv or ["app"])  # just `mpdeals`: open the app
    log_path = getattr(args, "log", None)
    if not log_path:
        try:
            args.fn(args)
        except KeyboardInterrupt:
            raise SystemExit("\nStopped.") from None
        return
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
    out, err = sys.stdout, sys.stderr
    with open(log_path, "a", encoding="utf-8", errors="replace") as log:
        log.write(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S} mpdeals {args.cmd} ===\n")
        sys.stdout, sys.stderr = _Tee(out, log), _Tee(err, log)
        try:
            args.fn(args)
        except KeyboardInterrupt:
            raise SystemExit("\nStopped.") from None
        except SystemExit as e:
            if e.code not in (None, 0):
                print(e.code if isinstance(e.code, str) else f"exit code {e.code}", file=log)
            raise
        except Exception:
            import traceback

            traceback.print_exc(file=log)
            raise
        finally:
            sys.stdout, sys.stderr = out, err


if __name__ == "__main__":
    main()
