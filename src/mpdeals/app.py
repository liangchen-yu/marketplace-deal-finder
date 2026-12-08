"""The mpdeals app: a search box for deals, in your browser.

`mpdeals` (no command) starts a small web server that only this computer can reach
(127.0.0.1) and opens it in your browser. Type what you're looking for: it looks on
Marketplace in your area, a few pages, one at a time, and shows the best deals
first. The settings are at /settings (`mpdeals settings` opens them directly).

Other websites open in your browser can't use it either: the page carries a secret
token that every request must send back, and requests must be addressed to
127.0.0.1 or localhost (which stops a trick called DNS rebinding).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from collections import Counter, deque
from contextlib import closing
from dataclasses import asdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config, find, settings
from .config import Search
from .photos import PhotoConfig
from .report import MIME
from .store import Store

DEFAULT_PORT = 8766
PING = b"mpdeals app"
LISTING_ID = re.compile(r"^\d{1,30}$")


class Runner:
    """Runs one mpdeals command at a time in its own process and keeps what it prints."""

    def __init__(self, base: list[str] | None = None):
        self.base = base if base is not None else [sys.executable, "-m", "mpdeals"]
        self.lines: deque[str] = deque(maxlen=400)
        self.proc: subprocess.Popen | None = None
        self.code: int | None = None
        self.info: dict = {}
        self.lock = threading.Lock()
        self.lines_lock = threading.Lock()

    def running(self) -> bool:
        return self.proc is not None and self.code is None

    def start(self, args: list[str], info: dict | None = None) -> str:
        """Start the command, or say why not."""
        with self.lock:
            if self.running():
                return "Still busy with the last search: wait for it, or stop it."
            with self.lines_lock:
                self.lines.clear()
            self.code, self.info = None, {**(info or {}), "started": time.time()}
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
            # Its own process group, so Stop can end it together with its browser.
            group = (
                {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
                if sys.platform == "win32"
                else {"start_new_session": True}
            )
            self.proc = subprocess.Popen(
                self.base + args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                **group,
            )
            threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
            return ""

    def stop(self) -> bool:
        with self.lock:
            if not self.running():
                return False
            assert self.proc is not None
            self.info["stopped"] = True
            _end_tree(self.proc)
            return True

    def _read(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        with proc.stdout:
            for line in proc.stdout:
                for part in line.rstrip("\n").split("\r"):  # progress lines use \r
                    if part.strip():
                        with self.lines_lock:
                            self.lines.append(part)
        self.code = proc.wait()

    def status(self) -> dict:
        with self.lines_lock:
            lines = list(self.lines)
        return {**self.info, "running": self.running(), "code": self.code, "lines": lines}


def _end_tree(proc: subprocess.Popen) -> None:
    """End a search and the browser it started."""
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
            )
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        pass
    with contextlib.suppress(OSError):
        proc.terminate()


class _Server(ThreadingHTTPServer):
    # On Windows, "reuse address" would let a second copy of the app quietly share
    # the port with the first; without it, the second one gets a clear "port busy".
    allow_reuse_address = sys.platform != "win32"
    daemon_threads = True


def _template(name: str, token: str) -> bytes:
    text = resources.files("mpdeals").joinpath(f"templates/{name}").read_text("utf-8")
    return text.replace("__TOKEN__", token).encode()


def make_server(
    config_path: Path, out_dir: Path, port: int = DEFAULT_PORT, runner: Runner | None = None
):
    """(server, url)"""
    token = secrets.token_urlsafe(18)
    pages = {"/": _template("app.html", token), "/settings": _template("settings.html", token)}
    runner = runner or Runner()
    out_dir = out_dir.resolve()
    lock = threading.Lock()  # one change to config.toml at a time

    def load() -> tuple[config.Config | None, str]:
        try:
            return config.load(config_path), ""
        except SystemExit as e:
            return None, str(e)

    def store(cfg) -> Store:
        return Store(cfg.data_path / "history.sqlite")

    def change(update) -> config.Config:
        """Apply update(settings as JSON) to config.toml. Raises ValueError."""
        with lock:
            cfg, problem = load()
            if cfg is None:
                raise ValueError(f"Fix your settings first (Settings, at the top): {problem}")
            data = settings.to_dict(cfg)
            update(data)
            return settings.save(config_path, data)

    def window(cfg) -> dict:
        b = cfg.browser
        return {"visible": not b.headless, "logged_out": b.mode == "logged_out"}

    def search_status() -> dict:
        st = runner.status()
        out = {
            k: st.get(k)
            for k in ("running", "code", "words", "area", "started", "stopped", "pages")
        }
        out["lines"] = st["lines"][-80:]
        if st["running"] or st["code"] is None:
            return out
        if st.get("stopped"):
            out["error"] = "Stopped."
        elif st["code"] == 0:
            try:
                out["result"] = json.loads(Path(st["result"]).read_text(encoding="utf-8"))
            except (OSError, ValueError, KeyError):
                out["error"] = "The search finished, but its results couldn't be read."
        else:
            try:
                why = Path(st["error_file"]).read_text(encoding="utf-8").strip()
            except (OSError, KeyError):
                why = ""
            out["error"] = why or "The search stopped with a problem. Details are below."
        return out

    def state() -> dict:
        cfg, problem = load()
        if cfg is None:
            return {"problem": problem, "area": "", "recent": [], "search": search_status()}
        with closing(store(cfg)) as st:
            recent = [r for r in st.recent_finds(20) if Path(r["result"]).exists()][:8]
        used = Counter(s.location for s in cfg.searches if s.location and not s.url)
        return {
            "problem": "",
            "area": cfg.area,
            "area_suggestion": used.most_common(1)[0][0] if used else "",
            "recent": [{k: r[k] for k in ("key", "words", "area", "when")} for r in recent],
            "window": window(cfg),
            "pages_per_find": cfg.browser.pages_per_find,
            "search": search_status(),
        }

    def start_search(body: dict) -> tuple[int, dict]:
        cfg, problem = load()
        if cfg is None:
            return 400, {"error": f"Fix your settings first (Settings, at the top): {problem}"}
        text = " ".join(str(body.get("words") or "").split())[:200]
        if not find.parse_words(text)[0]:
            return 400, {"error": "Type what you're looking for, like: microphone"}
        if not cfg.area:
            return 400, {"error": "Set your area first.", "need_area": True}
        if runner.running():
            busy = "Still looking for the last thing: wait for it, or stop it."
            return 409, {"error": busy, "busy": True}
        with closing(store(cfg)) as st:
            if not body.get("fresh"):
                data = find.reuse(st, text, cfg.area)
                if data:
                    return 200, {"result": data}
            try:
                pages = find.pages_allowed(cfg, st)
            except SystemExit as e:
                return 429, {"error": str(e)}
        if find.parse_words(text)[2]:
            pages = 1  # "free ...": one page, as in find.run
        error_file = cfg.data_path / "last-search-problem.txt"
        error_file.unlink(missing_ok=True)
        info = {
            "words": text,
            "area": cfg.area,
            "pages": pages,
            "result": str(find.result_path(out_dir, text, cfg.area)),
            "error_file": str(error_file),
        }
        args = ["find", "--fresh", "--no-open", "-c", str(config_path.resolve())]
        args += ["-o", str(out_dir), "--error-file", str(error_file), "--", text]
        problem = runner.start(args, info)
        if problem:
            return 409, {"error": problem, "busy": True}
        return 200, {"search": search_status()}

    def saved_results(key: str) -> tuple[int, dict]:
        cfg, problem = load()
        if cfg is None:
            return 400, {"error": problem}
        with closing(store(cfg)) as st:
            last = st.last_find(key)
        try:
            data = json.loads(Path(last[1]).read_text(encoding="utf-8")) if last else None
        except (OSError, ValueError):
            data = None
        if data is None:
            return 404, {"error": "Those results are gone. Search again."}
        return 200, {"result": data}

    def photo(listing_id: str) -> bytes | None:
        cfg, _ = load()
        if cfg is None or not LISTING_ID.match(listing_id):
            return None
        try:
            return (cfg.data_path / "images" / f"{listing_id}.jpg").read_bytes()
        except OSError:
            return None

    def config_page() -> dict:
        """The settings in the file, or the example ones if the file has a problem."""
        cfg, problem = load()
        if cfg is None:
            cfg = config.parse("", "defaults")
        meta = {
            "config_path": str(config_path.resolve()),
            "reports": str(out_dir),
            "default_labels": PhotoConfig().labels,
            "search_defaults": asdict(Search(name="")),
        }
        return {"config": settings.to_dict(cfg), "problem": problem, "meta": meta}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json", cache=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache or "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data: dict, code: int = 200) -> None:
            self._send(code, json.dumps(data).encode())

        def _allowed(self, given_token: str | None) -> bool:
            """given_token None: a page anyone on this computer may open."""
            port_ = self.server.server_address[1]
            host_ok = self.headers.get("Host", "") in (f"127.0.0.1:{port_}", f"localhost:{port_}")
            token_ok = given_token is None or secrets.compare_digest(given_token, token)
            if host_ok and token_ok:
                return True
            self._send(403, b"forbidden", "text/plain")
            return False

        def _header_token(self) -> str:
            return self.headers.get("X-Mpdeals-Token", "")

        def do_GET(self):
            url = urlparse(self.path)
            if url.path in pages:
                if self._allowed(None):
                    self._send(200, pages[url.path], "text/html; charset=utf-8")
                return
            if url.path == "/ping":
                if self._allowed(None):
                    self._send(200, PING, "text/plain")
                return
            if url.path.startswith("/img/"):
                # <img> can't send headers, so the token comes in the address.
                if not self._allowed(parse_qs(url.query).get("t", [""])[0]):
                    return
                data = photo(url.path[len("/img/") :])
                if data is None:
                    return self._send(404, b"no photo", "text/plain")
                mime = MIME.get(data[:2], "image/jpeg")
                return self._send(200, data, mime, cache="private, max-age=86400")
            if not self._allowed(self._header_token()):
                return
            if url.path == "/api/state":
                return self._json(state())
            if url.path == "/api/search":
                return self._json(search_status())
            if url.path == "/api/results":
                code, data = saved_results(parse_qs(url.query).get("key", [""])[0])
                return self._json(data, code)
            if url.path == "/api/config":
                return self._json(config_page())
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if not self._allowed(self._header_token()):
                return
            try:
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}") if n < 1_000_000 else None
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return self._json({"error": "Bad request"}, 400)
            path = urlparse(self.path).path
            if path == "/api/search":
                code, data = start_search(body)
                return self._json(data, code)
            if path == "/api/search/stop":
                return self._json({"stopped": runner.stop()})
            try:
                if path == "/api/area":
                    area = config.clean_area(body.get("area"))
                    if not area:
                        raise ValueError("Type your area, like: cork")
                    cfg = change(lambda d: d.update(area=area))
                    return self._json({"area": cfg.area})
                if path == "/api/window":
                    visible = bool(body.get("visible"))
                    cfg = change(lambda d: d["browser"].update(headless=not visible))
                    return self._json({"window": window(cfg)})
                if path == "/api/save":
                    with lock:
                        cfg = settings.save(config_path, body.get("config"))
                    saved = f"{datetime.now():%H:%M}"
                    return self._json({"config": settings.to_dict(cfg), "saved": saved})
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            if path == "/api/preview":
                return self._json({"searches": settings.preview(body.get("searches"))})
            self._send(404, b"not found", "text/plain")

    try:
        server = _Server(("127.0.0.1", port), Handler)
    except OSError as e:
        raise _Busy(port, e.strerror) from None
    server.runner = runner
    return server, f"http://127.0.0.1:{server.server_address[1]}/"


class _Busy(SystemExit):
    def __init__(self, port: int, why: str | None):
        self.port = port
        super().__init__(
            f"Port {port} is busy ({why}). Something else is using it: try another port, "
            f"for example: mpdeals --port {port + 1}"
        )


def _already_open(port: int) -> bool:
    """Is the mpdeals app itself already running on this port (another window)?"""
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never via a proxy
    try:
        with direct.open(f"http://127.0.0.1:{port}/ping", timeout=3) as r:
            return r.read() == PING
    except OSError:
        return False


def serve(
    config_path: Path,
    out_dir: Path,
    port: int = DEFAULT_PORT,
    open_browser: bool = True,
    start: str = "/",
) -> None:
    try:
        server, url = make_server(config_path, out_dir, port)
    except _Busy:
        if not _already_open(port):
            raise
        url = f"http://127.0.0.1:{port}{start}"
        print(f"mpdeals is already open in another window. Opening it: {url}")
        if open_browser:
            webbrowser.open(url)
        return
    url = url.rstrip("/") + start
    print(f"mpdeals is open in your browser: {url}")
    print("Keep this window open while you use it. Press Ctrl+C here when you're done.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nClosed mpdeals.")
    finally:
        server.runner.stop()  # a search still running ends with the app
        server.server_close()
