"""Your settings as the app's settings page shows them, and back to config.toml.

The page (`mpdeals settings`, or Settings in the app) sends its settings as JSON.
Saving checks everything with the same rules `mpdeals scan` uses, keeps your
previous file as config.toml.bak, and writes a new config.toml with short comments.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import MISSING, asdict, fields
from datetime import datetime
from pathlib import Path

from . import config
from .config import BrowserConfig, Config, Search
from .photos import PhotoConfig
from .reference import ManualReference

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
    "headless": "true hides the browser window while it looks",
    "delay_seconds": "random pause between pages, in seconds",
    "max_pages_per_run": "saved searches: safety cap, price bands x categories add up fast",
    "pages_per_find": "search box: Marketplace pages per search",
    "max_pages_per_hour": "search box: most pages an hour, across all searches",
    "cookie_banner": '"decline" optional cookies, or "leave" the dialog alone',
}


# ------------------------------------------------------------ config <-> page


def to_dict(cfg: Config) -> dict:
    """Everything the page shows, as plain JSON."""
    browser = asdict(cfg.browser)
    browser["delay_seconds"] = list(cfg.browser.delay_seconds)
    return {
        "area": cfg.area,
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
        "area",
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
        f"# mpdeals settings, saved by the mpdeals app on {datetime.now():%Y-%m-%d %H:%M}.",
        "# Change them in the app (run `mpdeals`, then Settings) or edit this file by hand.",
        "# The previous version is kept next to it as config.toml.bak.",
        "",
    ]
    try:
        area = config.clean_area(_convert("str", data.get("area"), "area"))
    except ValueError as e:
        raise ValueError(f"Your area: {e}") from None
    out.append(_line("area", area, "your Marketplace area: the word after /marketplace/"))
    threshold = _convert("float | None", data.get("report_threshold"), "report_threshold")
    data_dir = _convert("str", data.get("data_dir"), "data_dir")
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
        "# Saved searches, for scanning on a schedule (`mpdeals scan`). location is the",
        "# word or number after /marketplace/ in the Marketplace URL, e.g. dublin.",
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
