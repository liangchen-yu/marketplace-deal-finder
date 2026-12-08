"""Remember listings between scans so we can say "new" and "price dropped"."""

from __future__ import annotations

import json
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
CREATE TABLE IF NOT EXISTS photo_tags (key TEXT PRIMARY KEY, tags TEXT);
CREATE TABLE IF NOT EXISTS listing_tags (id TEXT PRIMARY KEY, tags TEXT, tagger TEXT);
CREATE TABLE IF NOT EXISTS labels (id TEXT PRIMARY KEY, label TEXT, guess TEXT, labelled REAL);
CREATE TABLE IF NOT EXISTS reference_cache (query TEXT PRIMARY KEY, price REAL, fetched REAL);
CREATE TABLE IF NOT EXISTS finds (key TEXT, words TEXT, area TEXT, started REAL, pages INTEGER,
                                  result TEXT);
"""


class Store:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path, timeout=15)  # a search may be writing at the same time
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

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

    def cached_tags(self, key: str) -> list[str] | None:
        row = self.db.execute("SELECT tags FROM photo_tags WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_tags(self, key: str, tags: list[str]) -> None:
        self.db.execute("INSERT OR REPLACE INTO photo_tags VALUES (?, ?)", (key, json.dumps(tags)))
        self.db.commit()

    # --- for the labelling page and dataset export -------------------------

    def save_listing_tags(self, tags: dict[str, list[str]], tagger: str) -> None:
        self.db.executemany(
            "INSERT OR REPLACE INTO listing_tags VALUES (?, ?, ?)",
            [(k, json.dumps(v), tagger) for k, v in tags.items()],
        )
        self.db.commit()

    def photos_to_label(self) -> list[dict]:
        rows = self.db.execute("""
            SELECT s.id, s.title, t.tags, l.label FROM seen s
            LEFT JOIN listing_tags t ON t.id = s.id
            LEFT JOIN labels l ON l.id = s.id
            ORDER BY s.first_seen DESC""")
        return [
            {
                "id": r[0],
                "title": r[1] or "",
                "guess": (json.loads(r[2]) if r[2] else [])[:1],
                "label": r[3],
            }
            for r in rows
        ]

    def save_label(self, listing_id: str, label: str, guess: str = "") -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO labels VALUES (?, ?, ?, ?)",
            (listing_id, label, guess, time.time()),
        )
        self.db.commit()

    def seen_titles(self) -> list[tuple[str, str]]:
        """(id, title) of every listing any scan has seen, newest first."""
        rows = self.db.execute("SELECT id, title FROM seen ORDER BY first_seen DESC")
        return [(r[0], r[1] or "") for r in rows]

    # --- the search box (`mpdeals find`) ----------------------------------

    def save_find(self, key: str, words: str, area: str, pages: int, result: str) -> None:
        self.db.execute(
            "INSERT INTO finds VALUES (?, ?, ?, ?, ?, ?)",
            (key, words, area, time.time(), pages, result),
        )
        self.db.commit()

    def last_find(self, key: str) -> tuple[float, str] | None:
        """(when, result file) of the latest search with this key."""
        row = self.db.execute(
            "SELECT started, result FROM finds WHERE key = ? ORDER BY started DESC LIMIT 1", (key,)
        ).fetchone()
        return (row[0], row[1]) if row else None

    def pages_since(self, since: float) -> int:
        row = self.db.execute("SELECT sum(pages) FROM finds WHERE started >= ?", (since,))
        return row.fetchone()[0] or 0

    def oldest_find_since(self, since: float) -> float | None:
        row = self.db.execute("SELECT min(started) FROM finds WHERE started >= ?", (since,))
        return row.fetchone()[0]

    def recent_finds(self, limit: int = 8) -> list[dict]:
        rows = self.db.execute(
            """SELECT key, words, area, max(started), result FROM finds
               GROUP BY key ORDER BY max(started) DESC LIMIT ?""",
            (limit,),
        )
        return [
            {"key": r[0], "words": r[1], "area": r[2], "when": r[3], "result": r[4]} for r in rows
        ]

    def all_labels(self) -> list[tuple[str, str, str]]:
        return list(self.db.execute("SELECT id, label, guess FROM labels ORDER BY id"))
