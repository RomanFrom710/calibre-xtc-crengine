"""Ephemeral localhost HTTP server + Qt WebEngine host for crengine-ng WASM.

Uses 127.0.0.1:0 with a one-time cryptographic token so Chromium treats the
origin as a secure context (enabling WebAssembly.instantiateStreaming) and
exchanges EPUBs, fonts, and 8-bit grayscale frames as raw binary buffers.
"""

from __future__ import annotations

import json
import mimetypes
import secrets
import shutil
import sys
import tempfile
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from PIL import Image

from .resource_loader import list_resources, read_resource_bytes

_FONT_SUFFIXES: tuple[str, ...] = (".ttf", ".otf", ".ttc")


class _BridgeState:
    """Thread-safe shared state between the HTTP server and Qt thread."""

    def __init__(self, token: str) -> None:
        self.token = token
        self.ready_event = threading.Event()
        self.ready_payload: dict[str, Any] = {}
        self.registered_fonts: dict[str, Path] = {}
        self.registered_epubs: dict[str, Path] = {}
        self._lock = threading.Lock()
        self._on_signal: Callable[[], None] | None = None
        self._next_id = 1
        self._pending: dict[str, tuple[threading.Event, dict[str, Any]]] = {}

    def set_on_signal(self, cb: Callable[[], None] | None) -> None:
        with self._lock:
            self._on_signal = cb

    def _notify(self) -> None:
        with self._lock:
            cb = self._on_signal
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def mark_ready(self, payload: dict[str, Any]) -> None:
        with self._lock:
            self.ready_payload = payload
            self.ready_event.set()
        self._notify()

    def alloc_cmd(self) -> tuple[str, threading.Event]:
        with self._lock:
            cmd_id = str(self._next_id)
            self._next_id += 1
            ev = threading.Event()
            self._pending[cmd_id] = (ev, {})
            return cmd_id, ev

    def resolve_cmd(self, cmd_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            entry = self._pending.get(cmd_id)
            if entry is not None:
                ev, store = entry
                store.update(payload)
                ev.set()
        self._notify()

    def pop_result(self, cmd_id: str) -> dict[str, Any]:
        with self._lock:
            entry = self._pending.pop(cmd_id, None)
            return entry[1] if entry is not None else {}


def _guess_mime(name: str, default: str = "application/octet-stream") -> str:
    if name.endswith(".wasm"):
        return "application/wasm"
    if name.endswith(".js"):
        return "application/javascript; charset=utf-8"
    if name.endswith(".css"):
        return "text/css; charset=utf-8"
    return mimetypes.guess_type(name)[0] or default


def _make_handler(state: _BridgeState) -> type[BaseHTTPRequestHandler]:
    class BridgeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send_bytes(
            self,
            status: int,
            data: bytes,
            content_type: str = "application/octet-stream",
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, status: int, obj: Any) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8")

        def _check_token(self) -> bool:
            return self.headers.get("X-XTC-Token", "") == state.token

        def _send_resource(self, rel_path: str, content_type: str | None = None) -> None:
            try:
                data = read_resource_bytes(rel_path)
            except FileNotFoundError:
                self._send_bytes(404, b"Not found", "text/plain")
                return
            self._send_bytes(200, data, content_type or _guess_mime(rel_path))

        def _send_file(self, path: Path, content_type: str | None = None) -> None:
            if not path.is_file():
                self._send_bytes(404, b"Not found", "text/plain")
                return
            data = path.read_bytes()
            self._send_bytes(200, data, content_type or _guess_mime(path.name))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            # Initial static shell assets are loaded directly by <script> tags.
            if path in ("/", "/bridge.html"):
                self._send_resource("bridge.html", "text/html; charset=utf-8")
                return
            if path == "/bridge.js":
                self._send_resource("bridge.js", "application/javascript; charset=utf-8")
                return
            if path.startswith("/wasm/"):
                rel = Path(unquote(path[len("/wasm/") :])).name
                self._send_resource(f"wasm/{rel}")
                return

            if not self._check_token():
                self._send_bytes(403, b"Forbidden", "text/plain")
                return

            if path == "/assets/css/epub.css":
                self._send_resource("css/epub.css", "text/css; charset=utf-8")
                return
            if path == "/assets/hyph/list":
                self._send_json(200, list_resources("hyph", (".pattern",)))
                return
            if path.startswith("/assets/hyph/"):
                name = Path(unquote(path[len("/assets/hyph/") :])).name
                self._send_resource(f"hyph/{name}", "application/octet-stream")
                return
            if path == "/assets/fonts/list":
                self._send_json(200, list_resources("fonts", _FONT_SUFFIXES))
                return
            if path.startswith("/assets/fonts/"):
                name = Path(unquote(path[len("/assets/fonts/") :])).name
                self._send_resource(f"fonts/{name}", "application/octet-stream")
                return
            if path.startswith("/font/"):
                key = unquote(path[len("/font/") :])
                font_path = state.registered_fonts.get(key)
                if font_path is None:
                    self._send_bytes(404, b"Font not registered", "text/plain")
                    return
                self._send_file(font_path, "application/octet-stream")
                return
            if path.startswith("/epub/"):
                key = unquote(path[len("/epub/") :])
                epub_path = state.registered_epubs.get(key)
                if epub_path is None:
                    self._send_bytes(404, b"EPUB not registered", "text/plain")
                    return
                self._send_file(epub_path, "application/epub+zip")
                return

            self._send_bytes(404, b"Not found", "text/plain")

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_token():
                self._send_bytes(403, b"Forbidden", "text/plain")
                return

            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length > 0 else b""
            path = urlparse(self.path).path

            if path == "/ready":
                try:
                    ready_payload = json.loads(body.decode("utf-8")) if body else {}
                except Exception as exc:
                    ready_payload = {"error": str(exc)}
                state.mark_ready(ready_payload)
                self._send_json(200, {"ok": True})
                return

            if path.startswith("/result/"):
                cmd_id = path[len("/result/") :]
                try:
                    payload = json.loads(body.decode("utf-8")) if body else {}
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}
                state.resolve_cmd(cmd_id, payload)
                self._send_json(200, {"ok": True})
                return

            if path.startswith("/frame/"):
                cmd_id = path[len("/frame/") :]
                width = int(self.headers.get("X-Page-Width", "0"))
                height = int(self.headers.get("X-Page-Height", "0"))
                state.resolve_cmd(
                    cmd_id,
                    {"ok": True, "width": width, "height": height, "data": body},
                )
                self._send_json(200, {"ok": True})
                return

            self._send_bytes(404, b"Not found", "text/plain")

    return BridgeHandler


class WasmBridgeServer:
    """In-process localhost HTTP server hosting WASM assets and binary endpoints."""

    def __init__(self) -> None:
        self.token = secrets.token_hex(24)
        self.state = _BridgeState(self.token)
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="xtc-wasm-bridge-http",
            daemon=True,
        )

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/bridge.html?token={self.token}"

    def start(self) -> None:
        self._thread.start()

    def register_font(self, path: Path) -> str:
        key = f"f_{len(self.state.registered_fonts)}_{path.name}"
        self.state.registered_fonts[key] = path
        return key

    def register_epub(self, path: Path) -> str:
        key = f"e_{len(self.state.registered_epubs)}_{path.name}"
        self.state.registered_epubs[key] = path
        return key

    def close(self) -> None:
        try:
            self._server.shutdown()
        except Exception:
            pass
        try:
            self._server.server_close()
        except Exception:
            pass


def _import_qt_webengine() -> tuple[Any, ...]:
    """Import Qt Core & WebEngine classes from Calibre's qt shim or PyQt6."""
    try:
        from qt.core import QApplication, QEventLoop, QObject, QTimer, QUrl, pyqtSignal
        from qt.webengine import QWebEnginePage, QWebEngineProfile, QWebEngineSettings

        return (
            QApplication,
            QEventLoop,
            QObject,
            QTimer,
            QUrl,
            pyqtSignal,
            QWebEnginePage,
            QWebEngineProfile,
            QWebEngineSettings,
        )
    except ImportError:
        from PyQt6.QtCore import QEventLoop, QObject, QTimer, QUrl, pyqtSignal
        from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
        from PyQt6.QtWidgets import QApplication

        return (
            QApplication,
            QEventLoop,
            QObject,
            QTimer,
            QUrl,
            pyqtSignal,
            QWebEnginePage,
            QWebEngineProfile,
            QWebEngineSettings,
        )


class CrengineWasmSession:
    """Synchronous Python facade over crengine-ng WASM running in Qt WebEngine."""

    def __init__(self, log: Any = None, timeout: float = 60.0) -> None:
        self.log = log
        self.timeout = timeout
        self._server = WasmBridgeServer()
        self._profile_dir: Path | None = None
        self._profile: Any = None
        self._page: Any = None
        self._qapp: Any = None
        self._notifier: Any = None
        self._qt_event_loop_cls: Any = None
        self._qt_timer_cls: Any = None
        self.available_faces: list[str] = []
        self.available_dicts: list[dict[str, Any]] = []
        self._started = False
        self._closed = False

    def start(self) -> None:
        if self._started:
            return
        (
            QApplication,
            QEventLoop,
            QObject,
            QTimer,
            QUrl,
            pyqtSignal,
            QWebEnginePage,
            QWebEngineProfile,
            QWebEngineSettings,
        ) = _import_qt_webengine()
        app = QApplication.instance()
        if app is None:
            raise RuntimeError(
                "Qt QApplication must be initialized before starting CrengineWasmSession"
            )
        self._qapp = app
        self._qt_event_loop_cls = QEventLoop
        self._qt_timer_cls = QTimer

        class _EventNotifier(QObject):
            signaled = pyqtSignal()

        self._notifier = _EventNotifier()
        self._server.state.set_on_signal(self._notifier.signaled.emit)
        self._server.start()

        # Isolate every session's Chromium cache/storage directory so parallel workers
        # and the GUI preview never contend on Calibre's shared cache_dir()/qwe/dp path.
        self._profile_dir = Path(tempfile.mkdtemp(prefix="calibre_xtc_qwe_"))
        cache_dir_path = self._profile_dir / "c"
        storage_dir_path = self._profile_dir / "sp"
        cache_dir_path.mkdir(parents=True, exist_ok=True)
        storage_dir_path.mkdir(parents=True, exist_ok=True)

        self._profile = QWebEngineProfile()
        self._profile.setCachePath(str(cache_dir_path))
        self._profile.setPersistentStoragePath(str(storage_dir_path))
        try:
            self._profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
            self._profile.setPersistentCookiesPolicy(
                QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies
            )
        except Exception:
            pass

        log_ref = self.log

        class _LoggingWebEnginePage(QWebEnginePage):
            def javaScriptConsoleMessage(  # noqa: N802
                self,
                level: Any,
                message: str,
                line_number: int,
                source_id: str,
            ) -> None:
                msg = f"[CREngine JS {source_id}:{line_number}] {message}"
                if log_ref is not None and hasattr(log_ref, "debug"):
                    log_ref.debug(msg)
                else:
                    print(msg, file=sys.stderr)

        self._page = _LoggingWebEnginePage(self._profile)
        settings = self._page.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False
        )
        settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False
        )

        self._page.load(QUrl(self._server.url))
        self._wait_for_event(self._server.state.ready_event, "CREngine WASM initialization")

        payload = self._server.state.ready_payload
        if payload.get("error"):
            raise RuntimeError(f"CREngine WASM failed to initialize: {payload['error']}")
        self.available_faces = list(payload.get("faces", []))
        self.available_dicts = list(payload.get("dicts", []))
        self._started = True
        if self.log is not None:
            self.log.debug(
                f"CREngine WASM ready: {len(self.available_faces)} font face(s), "
                f"{len(self.available_dicts)} hyphenation entries"
            )

    def _wait_for_event(self, event: threading.Event, description: str) -> None:
        if event.is_set():
            return
        if self._closed:
            raise RuntimeError("CREngine WASM session was closed")

        QEventLoop = self._qt_event_loop_cls
        QTimer = self._qt_timer_cls
        loop = QEventLoop()

        def on_wake() -> None:
            if event.is_set() or self._closed:
                loop.quit()

        notifier = self._notifier
        if notifier is not None:
            notifier.signaled.connect(on_wake)

        fallback_timer = QTimer()
        fallback_timer.setInterval(100)
        fallback_timer.timeout.connect(on_wake)
        fallback_timer.start()

        timeout_timer = QTimer()
        timeout_timer.setSingleShot(True)
        timeout_timer.timeout.connect(loop.quit)
        timeout_timer.start(max(1, int(self.timeout * 1000)))

        try:
            # Re-check after connecting signal to avoid a lost wakeup race.
            if not event.is_set() and not self._closed:
                loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        finally:
            fallback_timer.stop()
            timeout_timer.stop()
            if notifier is not None:
                try:
                    notifier.signaled.disconnect(on_wake)
                except Exception:
                    pass

        if self._closed:
            raise RuntimeError("CREngine WASM session was closed")
        if not event.is_set():
            raise TimeoutError(f"Timed out waiting for {description}")

    def _call(self, op: str, **kwargs: Any) -> dict[str, Any]:
        if not self._started:
            self.start()
        cmd_id, ev = self._server.state.alloc_cmd()
        payload = {"id": cmd_id, "op": op, **kwargs}
        js = f"window.__xtcBridgeExec && window.__xtcBridgeExec({json.dumps(payload)});"
        self._page.runJavaScript(js)
        self._wait_for_event(ev, f"command {op!r}")
        res = self._server.state.pop_result(cmd_id)
        if not res.get("ok", False):
            raise RuntimeError(f"CREngine WASM {op} failed: {res.get('error', 'unknown error')}")
        return res

    def register_font(self, font_path: str | Path, filename: str | None = None) -> list[str]:
        path = Path(font_path)
        key = self._server.register_font(path)
        res = self._call("register_font", key=key, filename=filename or path.name)
        self.available_faces = list(res.get("faces", self.available_faces))
        return self.available_faces

    def load_epub(
        self,
        epub_path: str | Path,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        key = self._server.register_epub(Path(epub_path))
        return self._call("load_epub", key=key, settings=settings or {})

    def apply_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        return self._call("apply_settings", settings=settings)

    def find_pages_by_class(self, classes: list[str] | tuple[str, ...]) -> list[int]:
        res = self._call("find_pages_by_class", classes=",".join(classes))
        return [int(p) for p in (res.get("pages") or [])]

    def render_page_gray8(self, page_index: int) -> Image.Image:
        res = self._call("render_page", pageIndex=int(page_index))
        width = int(res["width"])
        height = int(res["height"])
        data = res["data"]
        if len(data) != width * height:
            raise RuntimeError(
                f"Unexpected frame size: got {len(data)} bytes for {width}x{height}"
            )
        return Image.frombytes("L", (width, height), data)

    def render_page_processed(
        self,
        page_index: int,
        *,
        bits: int,
        dither_mode: str = "floyd-steinberg",
        dither_strength: float = 0.7,
        dark_mode: bool = False,
    ) -> Image.Image:
        res = self._call(
            "render_page",
            pageIndex=int(page_index),
            bits=int(bits),
            ditherMode=str(dither_mode),
            ditherStrength=float(dither_strength),
            darkMode=bool(dark_mode),
        )
        width = int(res["width"])
        height = int(res["height"])
        data = res["data"]
        if len(data) != width * height:
            raise RuntimeError(
                f"Unexpected frame size: got {len(data)} bytes for {width}x{height}"
            )
        return Image.frombytes("L", (width, height), data)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._server.state.set_on_signal(None)
        if self._notifier is not None:
            try:
                self._notifier.signaled.emit()
            except Exception:
                pass
        try:
            self._server.close()
        finally:
            def _flush_deferred_deletes() -> None:
                try:
                    try:
                        from qt.core import QCoreApplication, QEvent
                    except ImportError:
                        from PyQt6.QtCore import QCoreApplication, QEvent

                    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    if self._qapp is not None:
                        self._qapp.processEvents()
                except Exception:
                    pass

            if self._page is not None:
                page = self._page
                self._page = None
                try:
                    page.deleteLater()
                except Exception:
                    pass
                del page
                _flush_deferred_deletes()
            if self._profile is not None:
                profile = self._profile
                self._profile = None
                try:
                    profile.deleteLater()
                except Exception:
                    pass
                del profile
                _flush_deferred_deletes()
            if self._notifier is not None:
                notifier = self._notifier
                self._notifier = None
                try:
                    notifier.deleteLater()
                except Exception:
                    pass
                del notifier
                _flush_deferred_deletes()
            if self._profile_dir is not None:
                profile_dir = self._profile_dir
                self._profile_dir = None
                shutil.rmtree(profile_dir, ignore_errors=True)

    def __enter__(self) -> CrengineWasmSession:
        self.start()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()
