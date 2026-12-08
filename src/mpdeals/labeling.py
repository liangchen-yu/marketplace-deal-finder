"""Label your saved photos, then export them as a dataset to train your own model.

`mpdeals label` starts a small web page on your own computer (127.0.0.1 only,
nothing is shared) showing one saved photo at a time with the tagger's guess.
Press Enter if the guess is right, or click the right category. Labels go into
the same history database as everything else.

`mpdeals dataset` copies every labelled photo into a folder layout that almost
every ML tool understands ("ImageFolder"):

    dataset/
      train/bicycle/123.jpg      <- 80%: the model learns from these
      train/sofa/456.jpg
      val/bicycle/789.jpg        <- 20%: kept aside to test it honestly
      labels.csv

See learn/README.md for what to do with it.
"""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import threading
import webbrowser
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path

from .store import Store

SKIP = "_skip"  # "not a useful photo" (screenshot, text only, blurry...)


def items(store: Store, image_dir: Path) -> list[dict]:
    return [x for x in store.photos_to_label() if (image_dir / f"{x['id']}.jpg").exists()]


def serve(
    store_path: Path,
    image_dir: Path,
    labels: list[str],
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    page = resources.files("mpdeals").joinpath("templates/label.html").read_text("utf-8")
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/":
                return self._send(200, page.encode(), "text/html; charset=utf-8")
            if self.path == "/api/items":
                with lock:
                    data = {"labels": labels, "items": items(Store(store_path), image_dir)}
                return self._send(200, json.dumps(data).encode(), "application/json")
            if self.path.startswith("/img/"):
                listing_id = self.path[5:]
                if listing_id.isdigit():
                    f = image_dir / f"{listing_id}.jpg"
                    if f.exists():
                        return self._send(200, f.read_bytes(), "image/jpeg")
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path != "/api/label":
                return self._send(404, b"not found", "text/plain")
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
            listing_id, label = str(body.get("id", "")), str(body.get("label", ""))
            if not listing_id.isdigit() or (label not in labels and label != SKIP):
                return self._send(400, b"bad label", "text/plain")
            with lock:
                Store(store_path).save_label(listing_id, label, str(body.get("guess", "")))
            self._send(200, b"{}", "application/json")

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"Labelling page: {url}  (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nSaved. Run `mpdeals dataset` when you have enough labels.")
    finally:
        server.server_close()


def split_of(listing_id: str, val_share: float) -> str:
    """Same photo always lands in the same split, so results are comparable run to run."""
    h = int(hashlib.sha1(listing_id.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return "val" if h < val_share else "train"


def export(store: Store, image_dir: Path, out: Path, val_share: float = 0.2) -> Counter:
    if out.exists():
        shutil.rmtree(out)
    counts: Counter = Counter()
    rows = []
    for listing_id, label, guess in store.all_labels():
        src = image_dir / f"{listing_id}.jpg"
        if label == SKIP or not src.exists():
            continue
        split = split_of(listing_id, val_share)
        dest = out / split / label.replace("/", "-")
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest / src.name)
        counts[(split, label)] += 1
        rows.append([listing_id, label, guess, split])
    out.mkdir(parents=True, exist_ok=True)
    with (out / "labels.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "label", "tagger_guess", "split"])
        w.writerows(rows)
    return counts
