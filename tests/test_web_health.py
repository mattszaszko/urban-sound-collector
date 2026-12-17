"""GET /api/health: bearer-token device status for the all-devices overview."""

from __future__ import annotations

import os
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

try:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from fastapi.testclient import TestClient
    HAVE_CLIENT = True
except Exception:  # noqa: BLE001
    HAVE_CLIENT = False

TOKEN = "health-test-token-0123456789"
EXPECTED_KEYS = {
    "ok",
    "device_id",
    "site_label",
    "public_url",
    "version",
    "time",
    "uptime_s",
    "web_uptime_s",
    "recording",
    "disk",
    "cpu_temp_c",
    "calibration_offset_db",
    "backfill",
}


@unittest.skipUnless(HAVE_CLIENT, "httpx not installed")
class HealthEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.rec_dir = tmp / "recordings"
        self.rec_dir.mkdir()
        self._env = mock.patch.dict(
            os.environ,
            {"USC_PASSWORD": "admin-test-password", "SECRET_KEY": "k" * 32},
        )
        self._env.start()
        import web.app as webapp
        from web import auth, config

        self.webapp = webapp
        self.auth = auth
        self._patches = [
            mock.patch.object(config, "RECORDINGS_DIR", self.rec_dir),
            mock.patch.object(config, "HEALTH_TOKEN", TOKEN),
            mock.patch.object(config, "SITE_LABEL", "Site A"),
            mock.patch.object(config, "PUBLIC_URL", "https://sensor-01.blissplot.com"),
            mock.patch.object(config, "DISPLAY_DB_OFFSET", -5.4),
            # Never depend on a real collector process on the test machine.
            mock.patch("web.collector._find_collector_process", return_value=None),
        ]
        for p in self._patches:
            p.start()
        auth.LOGIN_THROTTLE.reset("testclient")

    def tearDown(self) -> None:
        self.auth.LOGIN_THROTTLE.reset("testclient")
        for p in reversed(self._patches):
            p.stop()
        self._env.stop()
        self._tmp.cleanup()

    def _get(self, token: str | None = None):
        headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
        return TestClient(self.webapp.app).get("/api/health", headers=headers)

    def test_no_token_configured_is_404(self) -> None:
        from web import config

        with mock.patch.object(config, "HEALTH_TOKEN", ""):
            self.assertEqual(self._get(TOKEN).status_code, 404)
            self.assertEqual(self._get().status_code, 404)

    def test_missing_or_bad_token_is_401(self) -> None:
        r = self._get()
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.headers.get("www-authenticate"), "Bearer")
        self.assertEqual(self._get("wrong").status_code, 401)
        # Basic auth or a bare token is not a bearer token.
        r = TestClient(self.webapp.app).get("/api/health", headers={"Authorization": TOKEN})
        self.assertEqual(r.status_code, 401)

    def test_bad_tokens_count_towards_the_ip_lockout(self) -> None:
        for _ in range(5):
            self.assertEqual(self._get("wrong").status_code, 401)
        r = self._get(TOKEN)
        self.assertEqual(r.status_code, 429)
        self.assertIn("retry-after", r.headers)

    def test_session_cookie_is_not_enough(self) -> None:
        client = TestClient(self.webapp.app)
        r = client.post(
            "/login",
            data={"password": "admin-test-password", "role": "admin"},
            follow_redirects=False,
        )
        self.assertEqual(r.status_code, 303)
        self.assertEqual(client.get("/api/health").status_code, 401)

    def test_good_token_returns_status(self) -> None:
        r = self._get(TOKEN)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        body = r.json()
        self.assertTrue(EXPECTED_KEYS.issubset(body), sorted(EXPECTED_KEYS - set(body)))
        self.assertEqual(body["site_label"], "Site A")
        self.assertEqual(body["public_url"], "https://sensor-01.blissplot.com")
        self.assertEqual(body["calibration_offset_db"], -5.4)
        self.assertEqual(
            body["recording"],
            {"running": False, "name": None, "started_at": None, "last_write_age_s": None},
        )
        self.assertGreater(body["disk"]["total_bytes"], 0)
        self.assertEqual(set(body["backfill"]), {"running", "done", "total"})

    def test_running_recording_uses_file_mtime(self) -> None:
        path = self.rec_dir / "rec.jsonl"
        path.write_text('{"dBA_spl": 50}\n', encoding="utf-8")
        os.utime(path, (path.stat().st_atime, path.stat().st_mtime - 30))
        proc = mock.Mock()
        proc.cmdline.return_value = ["python", "main.py", "-o", str(path)]
        proc.create_time.return_value = 1_700_000_000.0
        with mock.patch("web.collector._find_collector_process", return_value=proc):
            body = self._get(TOKEN).json()
        rec = body["recording"]
        self.assertTrue(rec["running"])
        self.assertEqual(rec["name"], "rec.jsonl")
        self.assertEqual(rec["started_at"], "2023-11-14T22:13:20Z")
        self.assertGreaterEqual(rec["last_write_age_s"], 29)


if __name__ == "__main__":
    unittest.main()
