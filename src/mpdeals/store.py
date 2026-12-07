"""Remember listings between scans so we can say "new" and "price dropped"."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from .parse import Listing

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen (
  id TEXT PRIMARY KEY,
  title TEXT,
  first_seen REAL,
  last_seen REAL,
  last_price REAL
);
CREATE TABLE IF NOT EXISTS runs (started REAL);
CREATE TABLE IF NOT EXISTS reference_cache (query TEXT PRIMARY KEY, price REAL, fetched REAL);
"""


class Store:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def last_run(self) -> float | None:
        row = self.db.execute("SELECT max(started) FROM runs").fetchone()
        return row[0] if row else None

    def mark_run(self) -> None:
        self.db.execute("INSERT INTO runs VALUES (?)", (time.time(),))
        self.db.commit()

    def previous(self, ids: list[str]) -> dict[str, tuple[float | None, float]]:
        """{id: (last_price, first_seen)} for listings seen before."""
        if not ids:
            return {}
        q = ",".join("?" * len(ids))
        rows = self.db.execute(
            f"SELECT id, last_price, first_seen FROM seen WHERE id IN ({q})", ids
        )
        return {r[0]: (r[1], r[2]) for r in rows}

    def update(self, listings: list[Listing]) -> None:
        now = time.time()
        self.db.executemany(
            """INSERT INTO seen VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET last_seen=excluded.last_seen,
                 last_price=excluded.last_price, title=excluded.title""",
            [(x.id, x.title, now, now, x.price) for x in listings],
        )
        self.db.commit()

    def cached_reference(self, query: str, max_age: float) -> float | None:
        row = self.db.execute(
            "SELECT price, fetched FROM reference_cache WHERE query = ?", (query,)
        ).fetchone()
        if row and time.time() - row[1] < max_age:
            return row[0]
        return None

    def save_reference(self, query: str, price: float) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO reference_cache VALUES (?, ?, ?)", (query, price, time.time())
        )
        self.db.commit()
