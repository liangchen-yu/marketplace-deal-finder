from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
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


@dataclass
class BrowserConfig:
    profile_dir: str = "~/.mpdeals/profile"
    headless: bool = False
    max_scrolls: int = 6
    max_listings_per_search: int = 150
    delay_seconds: tuple[float, float] = (3.0, 8.0)
    min_minutes_between_runs: int = 30


@dataclass
class Config:
    searches: list[Search]
    browser: BrowserConfig = field(default_factory=BrowserConfig)
    data_dir: str = "~/.mpdeals/data"
    report_threshold: float | None = None

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        return p


def load(path: str | Path) -> Config:
    raw = tomllib.loads(Path(path).read_text())
    b = raw.get("browser", {})
    if "delay_seconds" in b:
        b["delay_seconds"] = tuple(b["delay_seconds"])
    searches = [Search(**s) for s in raw.get("search", [])]
    if not searches:
        raise SystemExit(f"{path}: add at least one [[search]] block")
    return Config(
        searches=searches,
        browser=BrowserConfig(**b),
        data_dir=raw.get("data_dir", "~/.mpdeals/data"),
        report_threshold=raw.get("report_threshold"),
    )
