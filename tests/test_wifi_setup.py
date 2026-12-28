"""WiFi setup page: rendering, validation, captive-portal redirects and the connect flow."""
from __future__ import annotations

import http.client
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

from scripts.make_wifi_guide import build_guide
from wifi_setup.backend import FakeBackend, parse_points
from wifi_setup.server import SetupServer, valid_password, valid_ssid
from wifi_setup.texts import TEXTS, pick_language


class RecordingBackend(FakeBackend):
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.broken = False

    def networks(self):
        if self.broken:
            raise RuntimeError("no scan")
        return super().networks()

    def connect(self, ssid: str, password: str) -> None:
        self.calls.append((ssid, password))


class WifiSetupLogicTests(unittest.TestCase):
    def test_languages_have_the_same_texts(self) -> None:
        self.assertEqual(TEXTS["nl"].keys(), TEXTS["en"].keys())

    def test_pick_language(self) -> None:
        self.assertEqual(pick_language(None, "en-GB,en;q=0.9,nl;q=0.8"), "en")
        self.assertEqual(pick_language(None, "de-DE,en;q=0.5,nl;q=0.8"), "nl")
        self.assertEqual(pick_language(None, "de-DE"), "nl")
        self.assertEqual(pick_language(None, None), "nl")
        self.assertEqual(pick_language("en", "nl"), "en")
        self.assertEqual(pick_language("xx", "en"), "en")

    def test_validation(self) -> None:
        self.assertTrue(valid_ssid("Café Noord"))
        for bad in ("", "  ", "a" * 33, "é" * 17, "a\nb"):
            self.assertFalse(valid_ssid(bad), bad)
        self.assertTrue(valid_password("p&ss <w>ord'"))
        self.assertTrue(valid_password("aF" * 32))
        for bad in ("short", "x" * 64, "a" * 65, "wachtwoordé"):
            self.assertFalse(valid_password(bad), bad)

    def test_points_strongest_first_without_duplicates(self) -> None:
        networks = parse_points([
            {"ssid": "Weak", "strength": "10", "security": "encrypted"},
            {"ssid": "Home", "strength": "30", "security": "encrypted"},
            {"ssid": "Home", "strength": "100.0", "security": "encrypted"},
            {"ssid": "", "strength": "90", "security": "encrypted"},
            {"ssid": "Open", "strength": "55", "security": "unencrypted"},
        ])
        self.assertEqual([(n.ssid, n.secured, n.level) for n in networks],
                         [("Home", True, 4), ("Open", False, 3), ("Weak", True, 1)])


class WifiSetupServerTests(unittest.TestCase):
    portal_url = "/"

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.attempt = Path(folder.name) / "last-attempt"
        self.backend = RecordingBackend()
        self.server = SetupServer(("127.0.0.1", 0), self.backend, self.attempt,
                                  portal_url=self.portal_url, connect_delay_s=0.05)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method: str, path: str, form: dict | None = None, headers: dict | None = None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        self.addCleanup(connection.close)
        sent = dict(headers or {})
        if form is not None:
            sent["Content-Type"] = "application/x-www-form-urlencoded"
        connection.request(method, path, urlencode(form) if form is not None else None, sent)
        response = connection.getresponse()
        return response, response.read().decode("utf-8", "replace")

    def wait_for_calls(self) -> None:
        deadline = time.monotonic() + 3
        while not self.backend.calls and time.monotonic() < deadline:
            time.sleep(0.01)

    def test_list_escapes_network_names(self) -> None:
        response, body = self.request("GET", "/", headers={"Accept-Language": "en"})
        self.assertEqual(response.status, 200)
        self.assertIn("Choose your WiFi", body)
        self.assertIn("Ziggo4829173", body)
        self.assertNotIn("<b>Noord", body)
        self.assertIn("&lt;b&gt;Noord", body)
        self.assertNotIn("https://", body)  # a phone on this network has no internet

    def test_scan_failure_still_offers_manual_entry(self) -> None:
        self.backend.broken = True
        with self.assertLogs("blissplot.wifi", "ERROR"):
            response, body = self.request("GET", "/?lang=en")
        self.assertEqual(response.status, 200)
        self.assertIn(TEXTS["en"]["other"].replace("'", "&#x27;"), body)

    def test_connect_passes_password_and_remembers_only_the_name(self) -> None:
        response, body = self.request("POST", "/connect", {"ssid": "Home & Co", "password": "geheim&123", "lang": "nl"})
        self.assertEqual(response.status, 200)
        self.assertIn("blissplot-123", body)
        self.assertNotIn("geheim", body)
        self.wait_for_calls()
        self.assertEqual(self.backend.calls, [("Home & Co", "geheim&123")])
        self.assertEqual(self.attempt.read_text(encoding="utf-8"), "Home & Co")
        _, body = self.request("GET", "/?lang=en")
        self.assertIn("connect to Home &amp; Co. Check the password", body)

    def test_double_tap_connects_once(self) -> None:
        for _ in range(2):
            self.server.start_connect("Home", "password1")
        self.wait_for_calls()
        time.sleep(0.15)
        self.assertEqual(len(self.backend.calls), 1)

    def test_open_network_sends_no_password(self) -> None:
        self.request("POST", "/connect", {"ssid": "Open", "open": "1", "password": "leftover1"})
        self.wait_for_calls()
        self.assertEqual(self.backend.calls, [("Open", "")])

    def test_bad_input_is_refused_without_echoing_the_password(self) -> None:
        response, body = self.request("POST", "/connect", {"ssid": "Home", "password": "kort", "lang": "nl"})
        self.assertEqual(response.status, 422)
        self.assertIn(TEXTS["nl"]["error_password"], body)
        self.assertNotIn("kort", body)
        response, _ = self.request("POST", "/connect", {"ssid": "", "password": "longenough"})
        self.assertEqual(response.status, 422)
        response, _ = self.request("POST", "/connect", {"ssid": "x" * 5000})
        self.assertEqual(response.status, 400)
        time.sleep(0.1)
        self.assertEqual(self.backend.calls, [])

    def test_static_files_are_served_and_nothing_else(self) -> None:
        for path in ("/static/style.css", "/static/page.js", "/static/logo.svg",
                     "/static/fonts/plus-jakarta-sans.woff2", "/static/fonts/pacifico-wordmark.woff2"):
            response, _ = self.request("GET", path)
            self.assertEqual(response.status, 200, path)
        response, _ = self.request("GET", "/static/../server.py")
        self.assertEqual(response.status, 302)


class CaptivePortalTests(WifiSetupServerTests):
    """The same server with the real portal address, as on the Pi."""

    portal_url = "http://10.41.0.1/"

    def request(self, method, path, form=None, headers=None):
        return super().request(method, path, form, {"Host": "10.41.0.1", **(headers or {})})

    def test_phone_internet_checks_lead_to_the_setup_page(self) -> None:
        for host, path in (("captive.apple.com", "/hotspot-detect.html"),
                           ("connectivitycheck.gstatic.com", "/generate_204"),
                           ("captive.apple.com", "/")):
            response, _ = self.request("GET", path, headers={"Host": host})
            self.assertEqual(response.status, 302, path)
            self.assertEqual(response.headers["Location"], "http://10.41.0.1/")


class WifiGuideTests(unittest.TestCase):
    def test_guide_is_self_contained_and_in_both_languages(self) -> None:
        page = build_guide("blissplot-4821", "k7mpx3w9ta")
        for text in ("blissplot-4821", "k7mpx3w9ta", 'lang="nl"', 'lang="en"', "<svg"):
            self.assertIn(text, page)
        self.assertNotIn("https://", page)

    def test_guide_refuses_unsafe_names(self) -> None:
        with self.assertRaises(ValueError):
            build_guide("a;b", "k7mpx3w9ta")
        with self.assertRaises(ValueError):
            build_guide("blissplot-4821", "short")


if __name__ == "__main__":
    unittest.main()
