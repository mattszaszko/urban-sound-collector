"""The sensor's WiFi setup page. Replaces Comitup's own web page.

On the Pi: started by comitup-web.service (scripts/install_wifi_setup.sh adds the override).
On a PC:   python -m wifi_setup.server --fake     then open http://127.0.0.1:8090

Only the standard library plus python3-dbus, so it doesn't depend on the app's venv.
Passwords are passed to Comitup and never logged or written by this page.
"""
from __future__ import annotations

import argparse
import logging
import string
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import pages
from .backend import Backend, ComitupBackend, FakeBackend
from .texts import TEXTS, pick_language

log = logging.getLogger("blissplot.wifi")

STATIC = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
    "/static/page.js": ("page.js", "text/javascript; charset=utf-8"),
    "/static/logo.svg": ("logo.svg", "image/svg+xml"),
    "/static/fonts/plus-jakarta-sans.woff2": ("fonts/plus-jakarta-sans.woff2", "font/woff2"),
    "/static/fonts/pacifico-wordmark.woff2": ("fonts/pacifico-wordmark.woff2", "font/woff2"),
}
PORTAL_URL = "http://10.41.0.1/"   # the sensor's address on its own network
MAX_BODY = 4096
CONNECT_DELAY_S = 2.0   # Comitup stops this page when it connects: let the answer reach the phone first


def valid_ssid(ssid: str) -> bool:
    return bool(ssid.strip()) and len(ssid.encode()) <= 32 and ssid.isprintable()


def valid_password(password: str) -> bool:
    """WPA: 8-63 printable ASCII characters, or the 64-digit hex key."""
    if len(password) == 64:
        return all(c in string.hexdigits for c in password)
    return 8 <= len(password) <= 63 and all(" " <= c <= "~" for c in password)


class SetupServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], backend: Backend, attempt_file: Path,
                 portal_url: str = PORTAL_URL, connect_delay_s: float = CONNECT_DELAY_S) -> None:
        super().__init__(address, Handler)
        self.backend = backend
        self.attempt_file = attempt_file
        self.portal_url = portal_url
        self.connect_delay_s = connect_delay_s
        self.connecting = threading.Lock()

    def failed_ssid(self) -> str:
        """The network of the last attempt. The state-change hook deletes the file on success."""
        try:
            return self.attempt_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return ""

    def start_connect(self, ssid: str, password: str) -> None:
        """Connect shortly after the response is sent. A second tap while waiting is ignored."""
        if not self.connecting.acquire(blocking=False):
            return
        threading.Timer(self.connect_delay_s, self._connect, (ssid, password)).start()

    def _connect(self, ssid: str, password: str) -> None:
        try:
            try:
                self.attempt_file.write_text(ssid, encoding="utf-8")
            except OSError:
                log.warning("Could not remember the attempt", exc_info=True)
            self.backend.connect(ssid, password)
        except Exception as exc:  # never log the traceback: D-Bus errors could repeat arguments
            log.error("Connecting failed to start (%s)", type(exc).__name__)
        finally:
            self.connecting.release()


class Handler(BaseHTTPRequestHandler):
    server: SetupServer
    server_version = "blissplot"
    sys_version = ""
    timeout = 15

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        query = self._first(url.query)
        lang = pick_language(query.get("lang"), self.headers.get("Accept-Language"))
        if url.path in STATIC_FILES:
            self._static(*STATIC_FILES[url.path])
        elif url.path == "/" and self._is_probe():
            self._redirect()
        elif url.path == "/":
            self._html(pages.choose_page(lang, self._networks(), self.server.failed_ssid()))
        elif url.path == "/password":
            ssid = query.get("ssid", "")
            if ssid and not valid_ssid(ssid):
                self._redirect()
            else:
                self._html(pages.password_page(lang, ssid, query.get("open") == "1", manual=not ssid))
        else:
            # Phones ask for a known address to test for internet; the redirect opens the setup page.
            self._redirect()

    do_HEAD = do_GET

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if urlsplit(self.path).path != "/connect" or not 0 <= length <= MAX_BODY:
            self.close_connection = True
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        form = self._first(self.rfile.read(length).decode("utf-8", "replace"))
        lang = pick_language(form.get("lang"), self.headers.get("Accept-Language"))
        ssid, password = form.get("ssid", ""), form.get("password", "")
        is_open, manual = form.get("open") == "1", form.get("manual") == "1"
        error = ""
        if not valid_ssid(ssid):
            error, manual = "error_ssid", True
        elif not is_open and not valid_password(password):
            error = "error_password"
        if error:
            page = pages.password_page(lang, ssid, is_open, manual, TEXTS[lang][error])
            self._html(page, HTTPStatus.UNPROCESSABLE_ENTITY)
            return
        try:
            ap_name = self.server.backend.ap_name()
        except Exception:
            log.exception("Comitup is not answering")
            page = pages.password_page(lang, ssid, is_open, manual, TEXTS[lang]["error_connect"])
            self._html(page, HTTPStatus.SERVICE_UNAVAILABLE)
            return
        self._html(pages.connecting_page(lang, ssid, ap_name))
        self.server.start_connect(ssid, "" if is_open else password)

    # helpers

    def _is_probe(self) -> bool:
        """A phone asking another site's front page (all names lead here on the setup network)."""
        host = self.headers.get("Host", "")
        portal = urlsplit(self.server.portal_url).netloc
        return bool(portal) and host.split(":")[0] != portal

    def _networks(self):
        try:
            return self.server.backend.networks()
        except Exception:
            log.exception("Scan failed")
            return None

    @staticmethod
    def _first(encoded: str) -> dict[str, str]:
        return {key: values[0] for key, values in parse_qs(encoded, keep_blank_values=True).items()}

    def _redirect(self) -> None:
        self._send(HTTPStatus.FOUND, b"", {"Location": self.server.portal_url})

    def _static(self, name: str, content_type: str) -> None:
        self._send(HTTPStatus.OK, (STATIC / name).read_bytes(), {"Content-Type": content_type})

    def _html(self, page: str, status: HTTPStatus = HTTPStatus.OK) -> None:
        self._send(status, page.encode(), {
            "Content-Type": "text/html; charset=utf-8",
            "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; "
                                       "img-src 'self'; font-src 'self'; form-action 'self'; "
                                       "base-uri 'none'; frame-ancestors 'none'",
        })

    def _send(self, status: HTTPStatus, body: bytes, headers: dict[str, str]) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        """No access log: addresses contain network names."""


def main() -> None:
    parser = argparse.ArgumentParser(description="blissplot WiFi setup page")
    parser.add_argument("--fake", action="store_true", help="design mode on a PC, without Comitup")
    parser.add_argument("--port", type=int, help="default 80, or 8090 with --fake")
    parser.add_argument("--attempt-file", type=Path, default=Path("/run/blissplot-wifi/last-attempt"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.fake:
        import tempfile

        attempt = Path(tempfile.mkdtemp(prefix="blissplot-wifi-")) / "last-attempt"
        server = SetupServer(("127.0.0.1", args.port or 8090), FakeBackend(), attempt, portal_url="/")
    else:
        server = SetupServer(("0.0.0.0", args.port or 80), ComitupBackend(), args.attempt_file)
    log.info("WiFi setup page on port %d", server.server_address[1])
    server.serve_forever()


if __name__ == "__main__":
    main()
