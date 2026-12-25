#!/usr/bin/env python3
"""Dependency-free live-reloading static server for this site.

Usage:
    python server.py
    python server.py --port 8080 --host 0.0.0.0
    python server.py --no-open --no-reload

The server watches the site directory and refreshes connected browsers over
Server-Sent Events whenever a file changes. No third-party packages required.
"""

from __future__ import annotations

import argparse
import errno
import html
import mimetypes
import os
import queue
import re
import socket
import sys
import threading
import time
import webbrowser
from email.utils import formatdate
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

VERSION = "1.0"
DEFAULT_PORT = 5500
DEFAULT_INTERVAL = 0.45

_IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    "__pycache__",
    "node_modules",
}
_ALLOWED_HIDDEN_DIRS = {".well-known"}
_IGNORED_SUFFIXES = (".swp", ".swx", ".tmp", ".temp", "~")

_MIME_OVERRIDES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".wasm": "application/wasm",
    ".xml": "application/xml; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".pdf": "application/pdf",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}

_LIVE_CLIENT = """\
(() => {
  if (window.__liveReload) return;
  window.__liveReload = true;
  const source = new EventSource("/__live_reload");
  source.onmessage = (event) => {
    if (event.data === "reload") location.reload();
  };
})();
"""

_LIVE_TAG = b'<script src="/__live_reload.js" defer></script>'
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def mime_for(path: Path) -> str:
    override = _MIME_OVERRIDES.get(path.suffix.lower())
    if override:
        return override
    guessed, _encoding = mimetypes.guess_type(path.name)
    if guessed:
        if guessed.startswith("text/") and "charset" not in guessed:
            return f"{guessed}; charset=utf-8"
        return guessed
    return "application/octet-stream"


def inject_live_reload(body: bytes) -> bytes:
    """Insert the reload client before </body> without touching the source file."""
    index = body.lower().rfind(b"</body>")
    if index < 0:
        return body + b"\n" + _LIVE_TAG + b"\n"
    return body[:index] + _LIVE_TAG + body[index:]


def format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def parse_range(header: str, size: int) -> tuple[int, int] | None:
    """Return an inclusive (start, end) for a single HTTP byte range."""
    match = _RANGE_RE.match(header.strip())
    if not match:
        return None

    start_text, end_text = match.groups()
    if not start_text and not end_text:
        return None

    if not start_text:
        suffix = int(end_text)
        if suffix <= 0:
            return None
        start = max(0, size - suffix)
        end = size - 1
    else:
        start = int(start_text)
        end = int(end_text) if end_text else size - 1

    if size == 0 or start >= size or start > end:
        return None
    return start, min(end, size - 1)


class ReloadHub:
    """Fan out one reload event to every connected browser."""

    def __init__(self) -> None:
        self._clients: set[queue.Queue[str]] = set()
        self._lock = threading.Lock()

    def subscribe(self) -> queue.Queue[str]:
        client: queue.Queue[str] = queue.Queue(maxsize=8)
        with self._lock:
            self._clients.add(client)
        return client

    def unsubscribe(self, client: queue.Queue[str]) -> None:
        with self._lock:
            self._clients.discard(client)

    def publish(self) -> None:
        with self._lock:
            clients = list(self._clients)
        for client in clients:
            try:
                client.put_nowait("reload")
            except queue.Full:
                pass


class FileWatcher(threading.Thread):
    """Poll mtimes/sizes recursively. Simple, portable and dependency-free."""

    def __init__(
        self,
        root: Path,
        hub: ReloadHub,
        interval: float,
        ignore_paths: set[Path],
    ) -> None:
        super().__init__(name="live-reload-watcher", daemon=True)
        self.root = root
        self.hub = hub
        self.interval = interval
        self.ignore_paths = ignore_paths
        self._stop_event = threading.Event()

    def _snapshot(self) -> dict[str, tuple[int, int]]:
        state: dict[str, tuple[int, int]] = {}
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [
                name
                for name in dirs
                if not name.startswith(".") and name not in _IGNORED_DIRS
            ]
            base_path = Path(base)
            for name in files:
                if name.startswith(".") or name.endswith(_IGNORED_SUFFIXES):
                    continue
                path = base_path / name
                if path in self.ignore_paths:
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                state[str(path)] = (stat.st_mtime_ns, stat.st_size)
        return state

    def run(self) -> None:
        previous = self._snapshot()
        while not self._stop_event.wait(self.interval):
            current = self._snapshot()
            if current != previous:
                previous = current
                self.hub.publish()

    def stop(self) -> None:
        self._stop_event.set()
        self.join(timeout=2)


class LiveHandler(BaseHTTPRequestHandler):
    server_version = f"CzealoLive/{VERSION}"
    protocol_version = "HTTP/1.1"

    root: Path = Path(".").resolve()
    hub: ReloadHub | None = None
    live_reload: bool = True

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        self._handle(send_body=True)

    def do_HEAD(self) -> None:  # noqa: N802 - stdlib naming
        self._handle(send_body=False)

    def log_message(self, fmt: str, *args: object) -> None:
        if self.path.startswith("/__live_reload"):
            return
        try:
            sys.stderr.write(f"[{time.strftime('%H:%M:%S')}] {fmt % args}\n")
            sys.stderr.flush()
        except (OSError, ValueError):
            # A detached/closed stderr must never take the whole server down.
            pass

    def _handle(self, send_body: bool) -> None:
        parsed = urlsplit(self.path)

        if parsed.path == "/__live_reload":
            self._serve_events()
            return
        if parsed.path == "/__live_reload.js":
            self._serve_live_client(send_body)
            return

        raw_path = unquote(parsed.path, errors="replace")
        if "\x00" in raw_path:
            self.send_error(HTTPStatus.BAD_REQUEST)
            return

        relative = raw_path.lstrip("/")
        try:
            target = (self.root / relative).resolve()
            target.relative_to(self.root)
        except (OSError, ValueError):
            self.send_error(HTTPStatus.FORBIDDEN)
            return

        parts = target.relative_to(self.root).parts
        ignored_dirs = {name.casefold() for name in _IGNORED_DIRS}
        for part in parts:
            folded = part.casefold()
            if folded in ignored_dirs:
                self._send_404(send_body)
                return
            if part.startswith(".") and folded not in _ALLOWED_HIDDEN_DIRS:
                self._send_404(send_body)
                return

        if target.is_dir():
            if not raw_path.endswith("/"):
                location = quote(raw_path, safe="/") + "/"
                if parsed.query:
                    location += "?" + parsed.query
                self._redirect(location)
                return

            for index_name in ("index.html", "index.htm"):
                index = target / index_name
                if index.is_file():
                    self._send_file(index, send_body)
                    return
            self._send_listing(target, raw_path, send_body)
            return

        if raw_path.endswith("/") or not target.is_file():
            self._send_404(send_body)
            return

        self._send_file(target, send_body)

    def _redirect(self, location: str) -> None:
        self.send_response(HTTPStatus.MOVED_PERMANENTLY)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _send_body(
        self,
        body: bytes,
        content_type: str,
        send_body: bool,
        status: HTTPStatus = HTTPStatus.OK,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if send_body and body:
            self.wfile.write(body)

    def _send_404(self, send_body: bool) -> None:
        """返回站点根目录的 404.html，状态码保持 404，
        与 GitHub Pages 对不存在路径的处理保持一致。
        """
        page = self.root / "404.html"
        try:
            body = page.read_bytes()
        except OSError:
            # 没有 404.html 时退回标准错误页，避免 404 处理自身再出错。
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if self.live_reload:
            body = inject_live_reload(body)
        self._send_body(
            body,
            "text/html; charset=utf-8",
            send_body,
            HTTPStatus.NOT_FOUND,
        )

    def _send_file(self, path: Path, send_body: bool) -> None:
        content_type = mime_for(path)
        if content_type.startswith("text/html") and self.live_reload:
            try:
                body = path.read_bytes()
            except OSError:
                self._send_404(send_body)
                return
            self._send_body(inject_live_reload(body), content_type, send_body)
            return

        try:
            stat = path.stat()
        except OSError:
            self._send_404(send_body)
            return

        size = stat.st_size
        start, end = 0, size - 1
        status = HTTPStatus.OK
        range_header = self.headers.get("Range")

        if range_header and size > 0 and "," not in range_header:
            parsed_range = parse_range(range_header, size)
            if parsed_range is None:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            start, end = parsed_range
            status = HTTPStatus.PARTIAL_CONTENT

        length = max(0, end - start + 1) if size else 0
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Last-Modified", formatdate(stat.st_mtime, usegmt=True))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()

        if not send_body or length == 0:
            return

        try:
            with path.open("rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def _serve_live_client(self, send_body: bool) -> None:
        if not self.live_reload:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        self._send_body(
            _LIVE_CLIENT.encode("utf-8"),
            "text/javascript; charset=utf-8",
            send_body,
        )

    def _serve_events(self) -> None:
        if not self.live_reload or self.hub is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        client = self.hub.subscribe()
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b"retry: 500\n\n")
            self.wfile.flush()

            while True:
                try:
                    event = client.get(timeout=12)
                except queue.Empty:
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(f"data: {event}\n\n".encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.hub.unsubscribe(client)
            self.close_connection = True

    def _send_listing(self, directory: Path, url_path: str, send_body: bool) -> None:
        entries = []
        try:
            children = list(directory.iterdir())
        except OSError:
            self._send_404(send_body)
            return

        for child in children:
            if child.name.startswith(".") or child.name in _IGNORED_DIRS:
                continue
            try:
                stat = child.stat()
            except OSError:
                continue
            entries.append((child, child.is_dir(), stat))

        entries.sort(key=lambda item: (not item[1], item[0].name.lower()))
        parent_link = ""
        if directory != self.root:
            parent_link = '<li class="parent"><a href="../">../</a></li>'

        rows = []
        for child, is_dir, stat in entries:
            display = child.name + ("/" if is_dir else "")
            href = quote(child.name, safe="") + ("/" if is_dir else "")
            kind = "dir" if is_dir else "file"
            meta = "" if is_dir else format_size(stat.st_size)
            modified = time.strftime("%Y-%m-%d %H:%M", time.localtime(stat.st_mtime))
            rows.append(
                f'<li class="{kind}"><a href="{href}">{html.escape(display)}</a>'
                f'<span class="meta">{html.escape(meta)}</span>'
                f'<span class="meta">{html.escape(modified)}</span></li>'
            )

        path_label = html.escape(url_path)
        page = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<title>Index of {path_label}</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 40px 24px; background: #0b0f0c; color: #b9f5cc;
         font: 14px/1.7 ui-monospace, SFMono-Regular, Consolas, monospace; }}
  main {{ max-width: 920px; margin: 0 auto; }}
  h1 {{ margin: 0 0 6px; font-size: 18px; color: #42ff87; font-weight: 600; }}
  p {{ margin: 0 0 24px; color: #5f8f6d; }}
  ul {{ margin: 0; padding: 0; list-style: none; border-top: 1px solid #1c2a20; }}
  li {{ display: grid; grid-template-columns: minmax(0, 1fr) 90px 140px;
         gap: 16px; align-items: baseline; padding: 9px 4px;
         border-bottom: 1px solid #131d16; }}
  a {{ color: #b9f5cc; text-decoration: none; overflow-wrap: anywhere; }}
  a:hover {{ color: #42ff87; }}
  .dir a {{ color: #42ff87; }}
  .meta {{ color: #52705b; font-size: 12px; text-align: right; white-space: nowrap; }}
  .parent a {{ color: #6da47c; }}
  @media (max-width: 560px) {{ li {{ grid-template-columns: 1fr auto; }} li .meta:last-child {{ display: none; }} }}
</style>
</head>
<body>
<main>
  <h1>Index of {path_label}</h1>
  <p>czealo.github.io &middot; local development server</p>
  <ul>
    {parent_link}
    {''.join(rows) if rows else '<li><span>empty directory</span></li>'}
  </ul>
</main>
</body>
</html>
"""
        data = page.encode("utf-8")
        if self.live_reload:
            data = inject_live_reload(data)
        self._send_body(data, "text/html; charset=utf-8", send_body)


def lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def open_browser(url: str) -> None:
    try:
        webbrowser.open(url, new=2)
    except Exception:
        pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Dependency-free static server with live browser reload.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("-p", "--port", type=int, default=DEFAULT_PORT,
                        help="TCP port")
    parser.add_argument("-H", "--host", default="127.0.0.1",
                        help="bind address; use 0.0.0.0 for LAN access")
    parser.add_argument("-r", "--root", type=Path, default=None,
                        help="site directory (default: this script's directory)")
    parser.add_argument("--no-open", "--no-browser", action="store_true",
                        dest="no_open", help="do not open a browser")
    parser.add_argument("--no-reload", action="store_true",
                        dest="no_reload", help="serve static files without live reload")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL,
                        help="file polling interval in seconds")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not 1 <= args.port <= 65535:
        print("error: port must be between 1 and 65535", file=sys.stderr)
        return 2
    if args.interval < 0.1:
        print("error: interval must be at least 0.1 seconds", file=sys.stderr)
        return 2

    root = (args.root or Path(__file__).resolve().parent).resolve()
    if not root.is_dir():
        print(f"error: directory does not exist: {root}", file=sys.stderr)
        return 2

    hub = None if args.no_reload else ReloadHub()
    handler = type(
        "ConfiguredLiveHandler",
        (LiveHandler,),
        {
            "root": root,
            "hub": hub,
            "live_reload": not args.no_reload,
        },
    )

    try:
        httpd = ThreadingHTTPServer((args.host, args.port), handler)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE or "10048" in str(exc):
            print(
                f"error: port {args.port} is already in use. "
                f"Try: python {Path(__file__).name} --port {args.port + 1}",
                file=sys.stderr,
            )
        else:
            print(f"error: cannot bind {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 1

    httpd.daemon_threads = True
    watcher = None
    if hub is not None:
        watcher = FileWatcher(
            root=root,
            hub=hub,
            interval=args.interval,
            ignore_paths={Path(__file__).resolve()},
        )
        watcher.start()

    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    url = f"http://{display_host}:{httpd.server_port}/"
    print()
    print(f"  {root.name}  ·  live server")
    print(f"  root    {root}")
    print(f"  local   {url}")
    if args.host in ("0.0.0.0", "::"):
        print(f"  network http://{lan_ip()}:{httpd.server_port}/")
    print(f"  reload  {'on  · watching for changes' if hub else 'off'}")
    print("  stop    Ctrl+C")
    print()

    if not args.no_open:
        timer = threading.Timer(0.35, open_browser, args=(url,))
        timer.daemon = True
        timer.start()

    try:
        httpd.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n  stopped")
    finally:
        if watcher is not None:
            watcher.stop()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
