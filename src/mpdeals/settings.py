"""Change your settings in a page in your browser instead of editing config.toml.

`mpdeals settings` starts a small web server that only your own computer can reach
(127.0.0.1) and opens a page with your searches, area, prices and the other
settings. Saving checks everything with the same rules `mpdeals scan` uses, keeps
your previous file as config.toml.bak, and writes a new config.toml. The page can
also start a scan, open the latest report, and show the Marketplace page each
search will load, so you can check the area and filters on Facebook yourself.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from dataclasses import MISSING, asdict, fields
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path

from . import config
from .config import BrowserConfig, Config, Search
from .photos import PhotoConfig
from .reference import ManualReference

DEFAULT_PORT = 8766
EBAY_DEFAULTS = {
    "enabled": False,
    "client_id": "",
    "client_secret": "",
    "marketplace": "EBAY_IE",
    "max_lookups": 40,
}
# Written in this order; anything else in a search is left at its default.
SEARCH_ORDER = [
    "name",
    "location",
    "query",
    "category",
    "categories",
    "min_price",
    "max_price",
    "deal_price",
    "price_bands",
    "radius_km",
    "days_since_listed",
    "photo_shows",
    "url",
    "sort_by",
]
BROWSER_NOTES = {
    "mode": '"logged_out" (no account) or "logged_in" (run `mpdeals login` once)',
    "channel": '"" = Playwright\'s browser, "chrome" or "msedge" = the one you installed',
    "headless": "true hides the browser window while it scans",
    "delay_seconds": "random pause between pages, in seconds",
    "max_pages_per_run": "safety cap: price bands x categories add up fast",
    "cookie_banner": '"decline" optional cookies, or "leave" the dialog alone',
}


# ------------------------------------------------------------ config <-> page


def to_dict(cfg: Config) -> dict:
    """Everything the page shows, as plain JSON."""
    browser = asdict(cfg.browser)
    browser["delay_seconds"] = list(cfg.browser.delay_seconds)
    return {
        "report_threshold": cfg.report_threshold,
        "data_dir": cfg.data_dir,
        "browser": browser,
        "searches": [asdict(s) for s in cfg.searches],
        "references": [asdict(r) for r in cfg.references],
        "ebay": {**EBAY_DEFAULTS, **cfg.ebay},
        "photos": asdict(cfg.photos or PhotoConfig()),
    }


def _default(f):
    return f.default_factory() if f.default is MISSING else f.default  # type: ignore[misc]


def _convert(kind, value, where: str):
    """A value from the page, as the type the setting needs."""
    if not isinstance(kind, str):  # a type object when its module has no __future__ import
        kind = kind.__name__ if isinstance(kind, type) else str(kind)
    blank = value is None or (isinstance(value, str) and not value.strip())
    try:
        if kind == "str":
            return "" if value is None else str(value).strip()
        if kind == "bool":
            if not isinstance(value, bool):
                raise ValueError
            return value
        if kind in ("float | None", "int | None"):
            if blank:
                return None
            return float(value) if kind.startswith("float") else int(value)
        if kind == "int":
            return int(value)
        if kind == "float":
            return float(value)
        if kind == "list[float]":
            return [float(x) for x in value]
        if kind == "list[str]":
            return [str(x).strip() for x in value if str(x).strip()]
        if kind == "tuple[float, float]":
            lo, hi = value
            return (float(lo), float(hi))
    except (TypeError, ValueError):
        raise ValueError(f"{where}: {value!r} isn't a valid value") from None
    raise ValueError(f"{where}: can't be set here")


def _build(cls, data: dict, where: str):
    """A settings dataclass from the page's values, checking names and types."""
    if not isinstance(data, dict):
        raise ValueError(f"{where}: expected a group of settings")
    known = {f.name: f for f in fields(cls)}
    unknown = set(data) - set(known)
    if unknown:
        raise ValueError(f"{where}: unknown setting(s) {', '.join(sorted(unknown))}")
    values = {
        name: _convert(known[name].type, value, f"{where} {name}") for name, value in data.items()
    }
    try:
        return cls(**values)
    except TypeError:
        needed = [
            f.name for f in fields(cls) if f.default is MISSING and f.default_factory is MISSING
        ]
        raise ValueError(f"{where}: needs {', '.join(needed)}") from None


def _toml(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(int(value)) if float(value).is_integer() else repr(float(value))
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_toml(x) for x in value) + "]"
    # A JSON string is a valid TOML basic string, except that TOML wants DEL escaped.
    return json.dumps(str(value), ensure_ascii=False).replace("\x7f", "\\u007f")


def _line(key: str, value, note: str = "") -> str:
    text = f"{key} = {_toml(value)}"
    return f"{text:<40} # {note}" if note else text


def to_toml(data: dict) -> str:
    """The page's settings as a config.toml, with short comments."""
    if not isinstance(data, dict):
        raise ValueError("Expected the settings as a JSON object")
    unknown = set(data) - {
        "report_threshold",
        "data_dir",
        "browser",
        "searches",
        "references",
        "ebay",
        "photos",
    }
    if unknown:
        raise ValueError(f"unknown section(s) {', '.join(sorted(unknown))}")
    out = [
        f"# mpdeals settings, saved by `mpdeals settings` on {datetime.now():%Y-%m-%d %H:%M}.",
        "# Change them there (it opens a page in your browser) or edit this file by hand.",
        "# The previous version is kept next to it as config.toml.bak.",
    ]
    threshold = _convert("float | None", data.get("report_threshold"), "report_threshold")
    data_dir = _convert("str", data.get("data_dir"), "data_dir")
    if threshold is not None or (data_dir and data_dir != Config.data_dir):
        out.append("")
    if threshold is not None:
        out.append(_line("report_threshold", threshold, "minimum score to count as a find"))
    if data_dir and data_dir != Config.data_dir:
        out.append(_line("data_dir", data_dir, "history, photos and snapshots"))

    b = _build(BrowserConfig, data.get("browser") or {}, "[browser]")
    out += ["", "# How it scans.", "[browser]"]
    for f in fields(BrowserConfig):
        out.append(_line(f.name, getattr(b, f.name), BROWSER_NOTES.get(f.name, "")))

    searches = data.get("searches") or []
    if not isinstance(searches, list):
        raise ValueError("searches: expected a list")
    out += [
        "",
        "# Your searches. location is the word or number after /marketplace/ in the",
        "# Marketplace URL when you pick your area, e.g. dublin.",
    ]
    search_fields = {f.name: f for f in fields(Search)}
    for i, raw in enumerate(searches):
        s = _build(Search, raw, f"search #{i + 1}")
        if not s.name:
            raise ValueError(f"search #{i + 1} needs a name")
        out += ["", "[[search]]"]
        for name in SEARCH_ORDER:
            value = getattr(s, name)
            if name in ("name", "location") or value != _default(search_fields[name]):
                out.append(_line(name, value))

    refs = []
    for i, raw in enumerate(data.get("references") or []):
        if isinstance(raw, dict) and not any(str(v or "").strip() for v in raw.values()):
            continue  # an empty row the page added
        r = _build(ManualReference, raw, f"new price #{i + 1}")
        if not r.match:
            raise ValueError(f"new price #{i + 1}: say which titles it's for (match)")
        refs.append(r)
    if refs:
        out += ["", "# What things cost new. Every word in match must be in the title."]
    for n, r in enumerate(refs):
        out += [""] if n else []
        out += ["[[reference]]", _line("match", r.match), _line("new_price", r.new_price)]
        out.append(_line("source", r.source or ManualReference.source))

    ebay = data.get("ebay") or {}
    if not isinstance(ebay, dict) or set(ebay) - set(EBAY_DEFAULTS):
        raise ValueError(f"[ebay]: only {', '.join(EBAY_DEFAULTS)} can be set")
    ebay = {**EBAY_DEFAULTS, **ebay}
    out += ["", "# New prices from eBay (optional): free keys at developer.ebay.com", "[ebay]"]
    out.append(_line("enabled", _convert("bool", ebay["enabled"], "[ebay] enabled")))
    for key in ("client_id", "client_secret"):
        value = _convert("str", ebay[key], f"[ebay] {key}")
        if value:
            out.append(_line(key, value))
    out.append(_line("marketplace", _convert("str", ebay["marketplace"], "[ebay] marketplace")))
    out.append(_line("max_lookups", _convert("int", ebay["max_lookups"], "[ebay] max_lookups")))

    p = _build(PhotoConfig, data.get("photos") or {}, "[photos]")
    out += [
        "",
        '# Recognise what each photo shows: "none", "clip", "probe" or "claude".',
        "[photos]",
    ]
    for f in fields(PhotoConfig):
        value = getattr(p, f.name)
        if f.name == "tagger" or value != _default(f):
            out.append(_line(f.name, value))
    return "\n".join(out) + "\n"


def save(path: Path, data: dict) -> Config:
    """Check the page's settings and write them. Raises ValueError with a plain message."""
    text = to_toml(data)
    try:
        cfg = config.parse(text, path.name)
    except SystemExit as e:
        raise ValueError(str(e)) from None
    if path.exists():
        shutil.copyfile(path, path.with_name(path.name + ".bak"))
    path.write_text(text, encoding="utf-8")
    return cfg


def preview(searches: list) -> list[dict]:
    """The Marketplace pages each search loads per scan, so you can check them yourself."""
    from .browser import expand, search_url

    out = []
    for i, raw in enumerate(searches if isinstance(searches, list) else []):
        try:
            s = _build(Search, raw, f"search #{i + 1}")
            if not (s.url or s.location):
                raise ValueError("needs an area (location) or a Marketplace URL")
            pages = [{"name": x.name, "url": search_url(x)} for _, x in expand([s])]
            out.append({"pages": pages})
        except ValueError as e:
            out.append({"pages": [], "error": str(e)})
    return out


# ------------------------------------------------------------------ scanning


class ScanRunner:
    """Runs `mpdeals scan` in its own process and keeps what it prints."""

    def __init__(self, command: list[str]):
        self.command = command
        self.lines: deque[str] = deque(maxlen=500)
        self.proc: subprocess.Popen | None = None
        self.code: int | None = None
        self.started: float | None = None
        self.lock = threading.Lock()
        self.lines_lock = threading.Lock()

    def running(self) -> bool:
        return self.proc is not None and self.code is None

    def start(self) -> str:
        with self.lock:
            if self.running():
                return "A scan is already running."
            with self.lines_lock:
                self.lines.clear()
            self.code, self.started = None, time.time()
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
            self.proc = subprocess.Popen(
                self.command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
            threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
            return ""

    def _read(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            for part in line.rstrip("\n").split("\r"):  # progress lines use \r
                if part.strip():
                    with self.lines_lock:
                        self.lines.append(part)
        self.code = proc.wait()

    def status(self) -> dict:
        with self.lines_lock:
            lines = list(self.lines)
        return {"running": self.running(), "code": self.code, "lines": lines}


# -------------------------------------------------------------------- server


class _Server(ThreadingHTTPServer):
    # On Windows, "reuse address" would let a second copy of this page quietly share
    # the port with the first; without it, the second one gets a clear "port busy".
    allow_reuse_address = sys.platform != "win32"


def make_server(config_path: Path, out_dir: Path, port: int = DEFAULT_PORT, runner=None):
    """(server, url). Nothing outside this computer can reach it, and other websites
    open in your browser can't use it: every request must carry this page's token."""
    token = secrets.token_urlsafe(18)
    template = resources.files("mpdeals").joinpath("templates/settings.html").read_text("utf-8")
    page = template.replace("__TOKEN__", token)
    runner = runner or ScanRunner(
        [
            sys.executable,
            "-m",
            "mpdeals",
            "scan",
            "--no-open",
            "-c",
            str(config_path.resolve()),
            "-o",
            str(out_dir.resolve()),
        ]
    )
    lock = threading.Lock()

    def current() -> dict:
        """The settings in the file, or the example ones if the file has a problem."""
        try:
            return {"config": to_dict(config.load(config_path)), "problem": ""}
        except SystemExit as e:
            example = resources.files("mpdeals").joinpath("config.example.toml")
            cfg = config.parse(example.read_text("utf-8"), "example")
            return {"config": to_dict(cfg), "problem": str(e)}

    def meta() -> dict:
        return {
            "config_path": str(config_path.resolve()),
            "reports": str(out_dir.resolve()),
            "default_labels": PhotoConfig().labels,
            "search_defaults": asdict(Search(name="")),
        }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data: dict, code: int = 200) -> None:
            self._send(code, json.dumps(data).encode())

        def _allowed(self, need_token: bool) -> bool:
            # The Host check stops other websites reaching this server through a DNS
            # trick; the token stops them sending it requests from your browser.
            port_ = self.server.server_address[1]
            host_ok = self.headers.get("Host", "") in (f"127.0.0.1:{port_}", f"localhost:{port_}")
            token_ok = secrets.compare_digest(self.headers.get("X-Mpdeals-Token", ""), token)
            if host_ok and (token_ok or not need_token):
                return True
            self._send(403, b"forbidden", "text/plain")
            return False

        def do_GET(self):
            if self.path == "/":
                if self._allowed(need_token=False):
                    self._send(200, page.encode(), "text/html; charset=utf-8")
                return
            if not self._allowed(need_token=True):
                return
            if self.path == "/api/config":
                with lock:
                    return self._json({**current(), "meta": meta()})
            if self.path == "/api/scan":
                return self._json(runner.status())
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if not self._allowed(need_token=True):
                return
            try:
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}") if n < 1_000_000 else None
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return self._json({"error": "Bad request"}, 400)
            if self.path == "/api/save":
                try:
                    with lock:
                        cfg = save(config_path, body.get("config"))
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                return self._json({"config": to_dict(cfg), "saved": f"{datetime.now():%H:%M}"})
            if self.path == "/api/preview":
                return self._json({"searches": preview(body.get("searches"))})
            if self.path == "/api/scan":
                problem = runner.start()
                return self._json({"error": problem} if problem else runner.status())
            if self.path == "/api/open-report":
                latest = out_dir / "latest.html"
                if not latest.exists():
                    return self._json({"error": "No report yet. Run a scan first."}, 404)
                webbrowser.open(latest.resolve().as_uri())
                return self._json({"opened": str(latest)})
            self._send(404, b"not found", "text/plain")

    try:
        server = _Server(("127.0.0.1", port), Handler)
    except OSError as e:
        raise SystemExit(
            f"Port {port} is busy ({e.strerror}). Is the settings page already open "
            f"in another window? Or use another port: mpdeals settings --port {port + 1}"
        ) from None
    return server, f"http://127.0.0.1:{server.server_address[1]}/"


def serve(config_path: Path, out_dir: Path, port: int = DEFAULT_PORT, open_browser=True):
    server, url = make_server(config_path, out_dir, port)
    print(f"Settings page: {url}")
    print("Keep this window open while you use it; press Ctrl+C here when you're done.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nClosed the settings page.")
    finally:
        server.server_close()
