"""Tests for startup secret checks, login lockout, client IP and Secure cookies."""

from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock

from web import auth


def _request(host: str, headers: dict[str, str] | None = None, scheme: str = "http") -> MagicMock:
    req = MagicMock()
    req.client.host = host
    req.headers = {k.lower(): v for k, v in (headers or {}).items()}
    req.url.scheme = scheme
    return req


class _EnvCase(unittest.TestCase):
    KEYS = ("USC_PASSWORD", "SECRET_KEY", auth.ALLOW_DEFAULTS_ENV)

    def setUp(self) -> None:
        self._saved = {k: os.environ.get(k) for k in self.KEYS}

    def tearDown(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class StartupSecretTests(_EnvCase):
    def test_defaults_refused(self) -> None:
        os.environ["USC_PASSWORD"] = auth.DEFAULT_ADMIN_PASSWORD
        os.environ["SECRET_KEY"] = auth.DEFAULT_SECRET_KEY
        os.environ.pop(auth.ALLOW_DEFAULTS_ENV, None)
        self.assertEqual(len(auth.insecure_settings()), 2)
        with self.assertRaises(RuntimeError):
            auth.check_startup_secrets()

    def test_short_secret_refused(self) -> None:
        os.environ["USC_PASSWORD"] = "a-real-password"
        os.environ["SECRET_KEY"] = "short"
        self.assertEqual(len(auth.insecure_settings()), 1)

    def test_proper_settings_pass(self) -> None:
        os.environ["USC_PASSWORD"] = "a-real-password"
        os.environ["SECRET_KEY"] = "x" * 32
        auth.check_startup_secrets()

    def test_local_dev_override(self) -> None:
        os.environ["USC_PASSWORD"] = auth.DEFAULT_ADMIN_PASSWORD
        os.environ[auth.ALLOW_DEFAULTS_ENV] = "1"
        auth.check_startup_secrets()


class ClientIpTests(unittest.TestCase):
    def test_cloudflare_header_trusted_from_tunnel(self) -> None:
        req = _request("127.0.0.1", {"CF-Connecting-IP": "203.0.113.9"})
        self.assertEqual(auth.client_ip(req), "203.0.113.9")

    def test_cloudflare_header_ignored_from_lan(self) -> None:
        req = _request("192.168.178.20", {"CF-Connecting-IP": "203.0.113.9"})
        self.assertEqual(auth.client_ip(req), "192.168.178.20")

    def test_https_detection(self) -> None:
        self.assertTrue(auth.request_is_https(_request("127.0.0.1", {"X-Forwarded-Proto": "https"})))
        self.assertTrue(auth.request_is_https(_request("::1", {"CF-Visitor": '{"scheme": "https"}'})))
        self.assertFalse(auth.request_is_https(_request("192.168.178.20", {"X-Forwarded-Proto": "https"})))
        self.assertFalse(auth.request_is_https(_request("192.168.178.20")))


class LoginThrottleTests(unittest.TestCase):
    def test_locks_after_five_and_expires(self) -> None:
        t = auth.LoginThrottle(max_failures=5, window_s=900)
        for i in range(4):
            t.record_failure("ip", now=100.0 + i)
        self.assertEqual(t.retry_after("ip", now=105.0), 0)
        t.record_failure("ip", now=105.0)
        self.assertGreater(t.retry_after("ip", now=106.0), 0)
        self.assertEqual(t.retry_after("ip", now=100.0 + 901), 0)

    def test_reset_and_isolation(self) -> None:
        t = auth.LoginThrottle(max_failures=2, window_s=900)
        t.record_failure("a", now=1.0)
        t.record_failure("a", now=2.0)
        self.assertGreater(t.retry_after("a", now=3.0), 0)
        self.assertEqual(t.retry_after("b", now=3.0), 0)
        t.reset("a")
        self.assertEqual(t.retry_after("a", now=3.0), 0)


try:  # Route tests need httpx (requirements-dev.txt); skip gracefully without it.
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from fastapi.testclient import TestClient
    HAVE_CLIENT = True
except Exception:  # noqa: BLE001
    HAVE_CLIENT = False


@unittest.skipUnless(HAVE_CLIENT, "httpx not installed")
class LoginRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        import web.app as webapp
        from web import auth as auth_mod

        self.webapp = webapp
        auth_mod.LOGIN_THROTTLE.reset("203.0.113.50")
        auth_mod.LOGIN_THROTTLE.reset("127.0.0.1")
        self.client = TestClient(webapp.app, client=("127.0.0.1", 50000))

    def _post(self, password: str, **headers: str):
        return self.client.post(
            "/login",
            data={"password": password, "role": "admin"},
            headers=headers,
            follow_redirects=False,
        )

    def test_lockout_after_repeated_failures(self) -> None:
        hdr = {"CF-Connecting-IP": "203.0.113.50"}
        for _ in range(5):
            self.assertEqual(self._post("wrong", **hdr).status_code, 200)
        locked = self._post(auth.admin_password(), **hdr)
        self.assertEqual(locked.status_code, 429)
        self.assertIn("Retry-After", locked.headers)
        # A different visitor is unaffected.
        ok = self._post(auth.admin_password(), **{"CF-Connecting-IP": "203.0.113.51"})
        self.assertEqual(ok.status_code, 303)

    def test_cookie_secure_only_over_https(self) -> None:
        plain = self._post(auth.admin_password())
        self.assertNotIn("secure", plain.headers["set-cookie"].lower())
        tunnel = self._post(auth.admin_password(), **{"X-Forwarded-Proto": "https"})
        self.assertIn("secure", tunnel.headers["set-cookie"].lower())


if __name__ == "__main__":
    unittest.main()
