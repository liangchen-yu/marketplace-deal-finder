from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path


@dataclass
class Search:
    name: str
    location: str = "dublin"  # the slug or number in a Marketplace URL
    query: str = ""
    category: str = ""  # e.g. "free", "vehicles", "electronics"
    min_price: float | None = None
    max_price: float | None = None
    deal_price: float | None = None  # anything at or under this gets a boost
    radius_km: int | None = None
    days_since_listed: int | None = None
    sort_by: str = "creation_time_descend"
    url: str = ""  # paste a full Marketplace URL to override all of the above
    # Split into narrow price slices, e.g. [0, 25, 50, 100, 250]. Used mostly in
    # logged-out mode, where only the first screen of each search is visible.
    price_bands: list[float] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)  # run once per category
    # Only keep listings whose PHOTO shows one of these (needs [photos] tagger).
    # Catches items whose title and category don't say what they are.
    photo_shows: list[str] = field(default_factory=list)


@dataclass
class BrowserConfig:
    mode: str = "logged_out"  # or "logged_in" (your own account, sees more)
    channel: str = ""  # "chrome" / "msedge" to use an installed browser instead of Playwright's
    profile_dir: str = "~/.mpdeals/profile"
    headless: bool = False
    max_scrolls: int = 6
    max_listings_per_search: int = 150
    delay_seconds: tuple[float, float] = (3.0, 8.0)
    min_minutes_between_runs: int = 30
    save_images: bool = True  # keep listing photos so old reports still show them
    page_timeout_seconds: int = 20
    max_pages_per_run: int = 30  # cap on page loads per scan (slices add up fast)
    pages_per_find: int = 5  # `mpdeals find`/the search box: newest, free, then price slices
    max_pages_per_hour: int = 60  # search box: a gentle limit across all your searches
    cookie_banner: str = "decline"  # EU cookie dialog: "decline" optional cookies, or "leave" it


@dataclass
class Config:
    searches: list[Search]
    browser: BrowserConfig = field(default_factory=BrowserConfig)
    references: list = field(default_factory=list)  # reference.ManualReference
    ebay: dict = field(default_factory=dict)
    photos: object = None  # photos.PhotoConfig
    data_dir: str = "~/.mpdeals/data"
    report_threshold: float | None = None
    area: str = ""  # your Marketplace area for the search box, e.g. "cork"

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        return p


_AREA = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
# Words after /marketplace/ that are pages, not areas.
_NOT_AREAS = {"item", "category", "search", "you", "inbox", "create", "saved", "notifications"}


def clean_area(text) -> str:
    """Your Marketplace area as it appears in the address, e.g. "cork" or a long number.
    Also takes a whole Marketplace address pasted in. Raises ValueError, plainly worded."""
    area = str(text or "").strip()
    m = re.search(r"/marketplace/([^/?#]+)", area)
    if m:
        area = m.group(1)
    area = area.strip().strip("/").lower()
    if area and (area in _NOT_AREAS or not _AREA.match(area)):
        raise ValueError(
            f'"{str(text).strip()}" isn\'t a Marketplace area. Pick your area on Marketplace, '
            "then use the word after /marketplace/ in the address, like cork."
        )
    return area


def _build(cls, data: dict, where: str):
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise SystemExit(
            f"{where}: unknown setting(s) {', '.join(sorted(unknown))}. "
            f"Allowed: {', '.join(sorted(known))}"
        )
    return cls(**data)


def load(path: str | Path) -> Config:
    path = Path(path)
    if not path.exists():
        raise SystemExit(f"No config at {path}. Run `mpdeals` (or `mpdeals init`) to create one.")
    return parse(path.read_text(encoding="utf-8-sig"), path)  # -sig: Notepad may add a BOM


def parse(text: str, path: str | Path = "config.toml") -> Config:
    """Settings from TOML text. Any problem raises SystemExit with a plain message."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        hint = ""
        if "\\" in text:
            hint = (
                '\nWindows paths: use forward slashes ("C:/Users/me/...") or single quotes '
                "('C:\\Users\\me\\...')."
            )
        raise SystemExit(f"{path}: {e}{hint}") from e
    b = dict(raw.get("browser", {}))
    if "delay_seconds" in b:
        lo, hi = b["delay_seconds"]
        if not 0 < lo <= hi:
            raise SystemExit(f"{path}: delay_seconds must be [low, high] with 0 < low <= high")
        b["delay_seconds"] = (float(lo), float(hi))
    if b.get("mode", "logged_out") not in ("logged_out", "logged_in"):
        raise SystemExit(f'{path}: [browser] mode must be "logged_out" or "logged_in"')
    if b.get("cookie_banner", "decline") not in ("decline", "leave"):
        raise SystemExit(f'{path}: [browser] cookie_banner must be "decline" or "leave"')
    searches = [
        _build(Search, s, f"{path} [[search]] #{i + 1}")
        for i, s in enumerate(raw.get("search", []))
    ]
    names = [s.name for s in searches]
    if len(set(names)) != len(names):
        raise SystemExit(f"{path}: each [[search]] needs a different name")
    for s in searches:
        if s.price_bands and any(b < 0 for b in s.price_bands):
            raise SystemExit(f"{path}: search '{s.name}' has a negative price band")
        if not (s.url or s.location):
            raise SystemExit(f"{path}: search '{s.name}' needs a location or a url")
    from .photos import PhotoConfig
    from .reference import ManualReference

    photos = _build(PhotoConfig, dict(raw.get("photos", {})), f"{path} [photos]")
    if photos.tagger not in ("none", "clip", "probe", "claude"):
        raise SystemExit(f'{path}: [photos] tagger must be "none", "clip", "probe" or "claude"')
    for s in searches:
        unknown = set(s.photo_shows) - set(photos.labels)
        if unknown:
            raise SystemExit(
                f"{path}: search '{s.name}' photo_shows {sorted(unknown)} isn't in [photos] labels"
            )

    references = [
        _build(ManualReference, r, f"{path} [[reference]] #{i + 1}")
        for i, r in enumerate(raw.get("reference", []))
    ]
    try:
        area = clean_area(raw.get("area", ""))
    except ValueError as e:
        raise SystemExit(f"{path}: area: {e}") from None
    return Config(
        searches=searches,
        references=references,
        ebay=dict(raw.get("ebay", {})),
        photos=photos,
        browser=_build(BrowserConfig, b, f"{path} [browser]"),
        data_dir=raw.get("data_dir", "~/.mpdeals/data"),
        report_threshold=raw.get("report_threshold"),
        area=area,
    )
