"""`mpdeals doctor`: check the setup and say exactly what to fix.

Plain ASCII output so it works in any Windows console.
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import sys
import tempfile
from pathlib import Path

OK, WARN, FAIL = "[ ok ]", "[warn]", "[FAIL]"


class Report:
    def __init__(self) -> None:
        self.failed = 0
        self.warned = 0

    def line(self, status: str, what: str, fix: str = "") -> None:
        print(f"{status} {what}")
        if fix:
            for ln in fix.splitlines():
                print(f"       {ln}")
        self.failed += status == FAIL
        self.warned += status == WARN


def _has(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def _pip(extra: str) -> str:
    return f'python -m pip install -e ".[{extra}]"'


def check_browser(r: Report, cfg) -> None:
    if not _has("playwright"):
        r.line(FAIL, "Playwright (browser automation) is not installed", _pip("browser"))
        return
    from playwright.sync_api import sync_playwright

    channel = cfg.browser.channel if cfg else ""
    label = f'your installed "{channel}"' if channel else "Playwright's Chromium"
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True, **({"channel": channel} if channel else {}))
            b.close()
        r.line(OK, f"Browser starts ({label})")
    except Exception as e:
        first = str(e).strip().splitlines()[0][:160] if str(e).strip() else type(e).__name__
        fix = (
            "python -m playwright install chromium\n"
            'or use Chrome/Edge you already have: set channel = "chrome" (or "msedge") '
            "under [browser]"
            if not channel
            else f'Is {channel} installed? Or remove channel = "{channel}" and run:\n'
            "python -m playwright install chromium"
        )
        r.line(FAIL, f"Browser doesn't start ({label}): {first}", fix)


def check_photos(r: Report, cfg) -> None:
    tagger = cfg.photos.tagger if cfg and cfg.photos else "none"
    if tagger == "none":
        r.line(OK, 'Photo tagging is off ([photos] tagger = "none")')
        return
    if tagger in ("clip", "probe"):
        missing = [m for m in ("open_clip", "torch", "PIL") if not _has(m)]
        if missing:
            r.line(FAIL, f'Photo tagger "{tagger}" needs {", ".join(missing)}', _pip("photos"))
        else:
            r.line(OK, f'Photo tagger "{tagger}" is installed')
        if tagger == "probe":
            probe = Path(cfg.photos.probe_path).expanduser()
            if probe.exists():
                r.line(OK, f"Your trained model is at {probe}")
            else:
                r.line(FAIL, f"No trained model at {probe}", "See learn/README.md, step 3")
    if tagger == "claude":
        if not _has("anthropic"):
            r.line(FAIL, 'Photo tagger "claude" needs the anthropic package', _pip("claude"))
        elif not (os.environ.get("ANTHROPIC_API_KEY") or shutil.which("ant")):
            r.line(
                WARN,
                "No ANTHROPIC_API_KEY set and the `ant` CLI isn't installed",
                "Sign in with `ant auth login`, or set ANTHROPIC_API_KEY",
            )
        else:
            r.line(OK, 'Photo tagger "claude" is installed')


def run(config_path: str, check_browser_start: bool = True) -> int:
    r = Report()
    print(
        f"mpdeals doctor - {platform.system()} {platform.release()}, Python "
        f"{platform.python_version()}\n"
    )

    r.line(OK, f"Python {platform.python_version()}")
    if sys.prefix == sys.base_prefix:
        r.line(
            WARN,
            "Not running inside a virtual environment",
            "Recommended: python -m venv .venv, then activate it\n"
            "(PowerShell: .venv\\Scripts\\Activate.ps1   macOS/Linux: source .venv/bin/activate)",
        )
    else:
        r.line(OK, "Running inside a virtual environment")

    try:
        "€ · £".encode(sys.stdout.encoding or "utf-8")
        r.line(OK, f"Console can show € signs ({sys.stdout.encoding})")
    except (UnicodeEncodeError, LookupError):
        r.line(
            WARN,
            f"Console encoding {sys.stdout.encoding} can't show €",
            "PowerShell: run  $env:PYTHONUTF8=1  (or use Windows Terminal)",
        )

    cfg = None
    from . import config

    if not Path(config_path).exists():
        r.line(WARN, f"No settings file at {config_path} yet", "Run: mpdeals  (it creates one)")
    else:
        try:
            cfg = config.load(config_path)
            n = len(cfg.searches)
            r.line(
                OK,
                f"{config_path} loads: area {cfg.area or '(not set)'}, {n} saved "
                f'search{"es" if n != 1 else ""}, mode = "{cfg.browser.mode}"',
            )
            if not cfg.area:
                r.line(WARN, "Your area isn't set yet", "Run: mpdeals  (it asks the first time)")
        except SystemExit as e:
            r.line(FAIL, f"{config_path} has a problem: {e}")

    if cfg:
        try:
            d = cfg.data_path
            with tempfile.NamedTemporaryFile(dir=d):
                pass
            free_gb = shutil.disk_usage(d).free / 1e9
            r.line(OK, f"Data folder is writable: {d} ({free_gb:.0f} GB free)")
            photos = len(list((d / "images").glob("*.jpg"))) if (d / "images").exists() else 0
            r.line(OK, f"{photos} saved photos")
        except OSError as e:
            r.line(FAIL, f"Can't write to the data folder: {e}", "Set data_dir in config.toml")
        if cfg.browser.mode == "logged_in":
            prof = Path(cfg.browser.profile_dir).expanduser()
            if prof.exists() and any(prof.iterdir()):
                r.line(OK, f"Logged-in browser profile exists ({prof})")
            else:
                r.line(WARN, "Logged-in mode but no saved login yet", "Run: mpdeals login")

    if check_browser_start:
        check_browser(r, cfg)
    if cfg:
        check_photos(r, cfg)
        if cfg.ebay.get("enabled"):
            from .reference import EbayLookup

            if EbayLookup.from_config(cfg.ebay) is None:
                r.line(
                    FAIL,
                    "eBay lookups are enabled but no keys are set",
                    "Add client_id/client_secret under [ebay], or set EBAY_CLIENT_ID "
                    "and EBAY_CLIENT_SECRET",
                )
            else:
                r.line(OK, "eBay keys are set")

    print()
    if r.failed:
        print(f"{r.failed} problem(s) to fix above.")
    elif r.warned:
        print("Ready to go, with a note or two above.")
    else:
        print("All good. Try: mpdeals scan")
    return 1 if r.failed else 0
