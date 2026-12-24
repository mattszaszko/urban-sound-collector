"""GET /api/health: bearer-token device status for the all-devices overview."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from core.site import save_site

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
    "wall_correction_db",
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
        self.assertIsNone(body["wall_correction_db"])
        self.assertEqual(
            body["recording"],
            {"running": False, "name": None, "started_at": None, "last_write_age_s": None},
        )
        self.assertGreater(body["disk"]["total_bytes"], 0)
        self.assertEqual(set(body["backfill"]), {"running", "done", "total"})

    def _live(self, token: str = TOKEN):
        return TestClient(self.webapp.app).get(
            "/api/live", headers={"Authorization": f"Bearer {token}"}
        )

    def test_live_needs_the_same_token(self) -> None:
        from web import config

        self.assertEqual(self._live("wrong").status_code, 401)
        with mock.patch.object(config, "HEALTH_TOKEN", ""):
            self.assertEqual(self._live().status_code, 404)

    def test_live_without_a_recording(self) -> None:
        r = self._live()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        body = r.json()
        self.assertFalse(body["recording"])
        self.assertEqual(body["points"], [])

    def test_live_has_only_time_level_and_filtered_labels(self) -> None:
        now = datetime.now(timezone.utc)

        def event(age_s: int, label: str, conf: float = 0.9) -> dict:
            return {
                "created_at": (now - timedelta(seconds=age_s)).isoformat(),
                "dBA_spl": 50.0,
                "top_label": label,
                "top_confidence": conf,
                "device_id": "secret-host",
            }

        rows = [
            event(300, "Vehicle"),  # outside the window
            event(4, "Vehicle"),
            event(3, "Vehicle", 0.05),  # too unsure
            event(2, "Toilet flush"),  # hidden in reports
            event(1, "gated", 0.0),
        ]
        path = self.rec_dir / "rec.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        with mock.patch("web.collector._active_output_path", return_value=path):
            body = self._live().json()
        self.assertTrue(body["recording"])
        self.assertEqual([p["label"] for p in body["points"]], ["Vehicle", None, None, None])
        self.assertEqual(body["points"][0]["group"], "Traffic & Transit")
        self.assertIsNone(body["points"][1]["group"])
        self.assertEqual(body["points"][0]["dba"], 44.6)  # with the calibration offset
        self.assertEqual(set(body["points"][0]), {"t", "dba", "label", "group"})

    def test_facade_recordings_get_the_wall_correction(self) -> None:
        from web import config

        now = datetime.now(timezone.utc)
        path = self.rec_dir / "rec.jsonl"
        with path.open("w", encoding="utf-8") as f:
            for age in range(3600, 0, -1):
                t = (now - timedelta(seconds=age)).isoformat()
                f.write(json.dumps({"created_at": t, "dBA_spl": 60.0}) + "\n")

        def levels() -> tuple:
            def get(url: str, token: str) -> dict:
                headers = {"Authorization": f"Bearer {token}"}
                return TestClient(self.webapp.app).get(url, headers=headers).json()

            return (
                get("/api/live", TOKEN)["points"][-1]["dba"],
                get("/api/summary", "public-token")["points"][-1]["dba"],
                get("/api/health", TOKEN)["wall_correction_db"],
            )

        site = {"address_id": "adr-ae1bdc77a318add4403d0447ab1b901c", "address_label": "Lijnmarkt 20, Utrecht",
                "lat": 52.0915, "lon": 5.1182, "side": "south-west", "floor": 2}
        with (
            mock.patch("web.collector._active_output_path", return_value=path),
            mock.patch("web.routes.health._active_output_path", return_value=path),
            mock.patch.object(config, "SUMMARY_TOKEN", "public-token"),
        ):
            self.assertEqual(levels(), (54.6, 55, None))  # no site: calibration only
            save_site(path, {**site, "mounting": "facade"})  # also while recording
            self.assertEqual(levels(), (51.6, 52, -3.0))
            save_site(path, {**site, "mounting": "free_field"})
            self.assertEqual(levels(), (54.6, 55, 0.0))

    def test_summary_has_its_own_token(self) -> None:
        from web import config

        def get(path: str, token: str):
            return TestClient(self.webapp.app).get(path, headers={"Authorization": f"Bearer {token}"})

        with mock.patch.object(config, "SUMMARY_TOKEN", ""):
            self.assertEqual(get("/api/summary", TOKEN).status_code, 404)
        with mock.patch.object(config, "SUMMARY_TOKEN", "public-token"):
            r = get("/api/summary", "public-token")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(set(r.json()), {"ok", "recording", "window_s", "delay_s", "points"})
            self.assertEqual(get("/api/summary", TOKEN).status_code, 401)
            self.assertEqual(get("/api/live", "public-token").status_code, 401)
            self.assertEqual(get("/api/health", "public-token").status_code, 401)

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
