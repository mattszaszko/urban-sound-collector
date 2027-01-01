"""Route-level tests for the web API: roles, reports, Inspect, labels, delete."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
import unittest
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

try:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from fastapi.testclient import TestClient
    HAVE_CLIENT = True
except Exception:  # noqa: BLE001
    HAVE_CLIENT = False

SITE = {
    "address_id": "adr-ae1bdc77a318add4403d0447ab1b901c",
    "address_label": "Lijnmarkt 20, 3511KH Utrecht",
    "lat": 52.0915,
    "lon": 5.1182,
    "side": "south-west",
    "floor": 2,
    "mounting": "facade",
}
ADMIN_PW = "admin-test-password"
VIEWER_PW = "viewer-test-password"


def _recording(path: Path, n: int = 600) -> None:
    t0 = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    with path.open("w", encoding="utf-8") as f:
        for i in range(n):
            dba = 70.0 if i % 60 < 8 else 50.0
            f.write(
                json.dumps(
                    {
                        "device_id": "pi-test",
                        "created_at": (t0 + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                        "dBA_spl": dba,
                        "LAFmax_dB": dba + 2,
                        "top_label": "Vehicle",
                        "top_confidence": 0.6,
                        "yamnet_preprocess": {"gated": False},
                    }
                )
                + "\n"
            )


@unittest.skipUnless(HAVE_CLIENT, "httpx not installed")
class WebApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.rec_dir = tmp / "recordings"
        self.rec_dir.mkdir()
        self._env = mock.patch.dict(
            os.environ,
            {
                "USC_PASSWORD": ADMIN_PW,
                "USC_VIEWER_PASSWORD": VIEWER_PW,
                "SECRET_KEY": "k" * 32,
                "USC_LABEL_SETTINGS_PATH": str(tmp / "label_settings.json"),
            },
        )
        self._env.start()
        import web.app as webapp
        from core.overview_cache import OverviewStore
        from web import auth, config, recordings

        self.webapp = webapp
        self.recordings = recordings
        self._patches = [
            mock.patch.object(config, "RECORDINGS_DIR", self.rec_dir),
            mock.patch.object(config, "VIEWER_PASSWORD", VIEWER_PW),
            mock.patch.object(recordings, "OVERVIEW_STORE", OverviewStore()),
        ]
        for p in self._patches:
            p.start()
        auth.LOGIN_THROTTLE.reset("testclient")
        from core.report.votes import clear_label_map_cache

        clear_label_map_cache()
        self.name = "rec.jsonl"
        _recording(self.rec_dir / self.name)

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._env.stop()
        self._tmp.cleanup()

    def _client(self, role: str | None) -> TestClient:
        client = TestClient(self.webapp.app)
        if role:
            pw = ADMIN_PW if role == "admin" else VIEWER_PW
            r = client.post("/login", data={"password": pw, "role": role}, follow_redirects=False)
            self.assertEqual(r.status_code, 303, r.text[:200])
        return client

    # ── access control ───────────────────────────────────────────────
    def test_anonymous_is_refused(self) -> None:
        c = self._client(None)
        self.assertEqual(c.get("/api/labels").status_code, 401)
        self.assertEqual(c.get(f"/api/recordings/{self.name}/overview").status_code, 401)
        r = c.get("/data", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/login", r.headers["location"])

    def test_viewer_is_read_only(self) -> None:
        c = self._client("viewer")
        labels = c.get("/api/labels").json()
        self.assertFalse(labels["editable"])
        self.assertEqual(c.put("/api/labels", json={"labels": {}}).status_code, 403)
        r = c.post("/api/recordings/delete", data={"filename": self.name}, follow_redirects=False)
        self.assertIn("viewer_readonly", r.headers["location"])
        self.assertTrue((self.rec_dir / self.name).exists())

    def test_admin_can_save_labels(self) -> None:
        c = self._client("admin")
        r = c.put("/api/labels", json={"labels": {"Car": {"category": "ignore"}}})
        self.assertEqual(r.status_code, 200)
        car = next(x for x in c.get("/api/labels").json()["labels"] if x["label"] == "Car")
        self.assertEqual(car["category"], "ignore")
        bad = c.put("/api/labels", json={"labels": {"Car": {"category": "Nope"}}})
        self.assertEqual(bad.status_code, 400)

    # ── downloads ──
    def _download_while_growing(self, name: str, headers: list[tuple[bytes, bytes]]):
        """Download ``name`` while data is appended right after the headers go out."""
        from starlette.requests import Request

        from web.routes import recordings as routes

        path = self.rec_dir / name
        scope = {"type": "http", "method": "GET", "path": "/", "query_string": b"", "headers": headers}
        sent: list[dict] = []

        async def receive() -> dict:
            # The browser stays connected. Newer Starlette keeps asking, so never answer at once.
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        async def send(message: dict) -> None:
            sent.append(message)
            if message["type"] == "http.response.start":
                with path.open("ab") as f:
                    f.write(b"x" * 200_000)

        async def run() -> None:
            with mock.patch.object(routes, "is_authenticated", return_value=True):
                response = await routes.download_recording(name, Request(scope))
            await response(scope, receive, send)

        asyncio.run(run())
        bodies = sent[1:]
        self.assertEqual([m["more_body"] for m in bodies], [True] * (len(bodies) - 1) + [False])
        return sent[0]["status"], dict(sent[0]["headers"]), b"".join(m["body"] for m in bodies)

    def test_download_of_growing_recording_matches_content_length(self) -> None:
        (self.rec_dir / "rec.wav").write_bytes(b"w" * 100_000)
        cases = [
            (self.name, [], 200, 0),
            ("rec.wav", [], 200, 0),
            (self.name, [(b"range", b"bytes=10-")], 206, 10),
            # Resuming after the file grew: stale If-Range restarts the full download.
            (self.name, [(b"range", b"bytes=10-"), (b"if-range", b'"old"')], 200, 0),
        ]
        for name, headers, status, start in cases:
            with self.subTest(name=name, headers=headers):
                before = (self.rec_dir / name).read_bytes()
                got_status, got_headers, body = self._download_while_growing(name, headers)
                self.assertEqual(got_status, status)
                self.assertEqual(int(got_headers[b"content-length"]), len(body))
                self.assertTrue(body == before[start:], "body is not the file as it was at the start")

    # ── report streaming ─────────────────────────────────────────────
    def test_report_streams_to_done(self) -> None:
        c = self._client("viewer")
        r = c.post("/api/recordings/report", json={"files": [self.name]})
        lines = [json.loads(x) for x in r.text.splitlines() if x.strip()]
        self.assertEqual(lines[0]["stage"], "start")
        self.assertEqual(lines[-1]["stage"], "done", lines[-1])
        report = lines[-1]["report"]
        self.assertIn("zone_a", report)
        self.assertGreater(report["zone_c"]["sound_events"]["total"], 0)

    def test_report_rejects_unknown_file(self) -> None:
        c = self._client("viewer")
        r = c.post("/api/recordings/report", json={"files": ["missing.jsonl"]})
        last = [json.loads(x) for x in r.text.splitlines() if x.strip()][-1]
        self.assertEqual(last.get("code"), "not_found")

    # ── Inspect ──────────────────────────────────────────────────────
    def test_overview_and_window(self) -> None:
        c = self._client("viewer")
        ov = c.get(f"/api/recordings/{self.name}/overview").json()
        self.assertTrue(ov["ok"])
        self.assertEqual(ov["summary"]["chunks"], 600)
        t = ov["summary"]["started_at"]
        win = c.get(f"/api/recordings/{self.name}/overview/series", params={"t": t}).json()
        self.assertTrue(win["ok"])
        self.assertGreater(len(win["points"]), 0)

    def test_inspect_and_selection_l90_use_the_wall_correction(self) -> None:
        from core.site import save_site

        c = self._client("viewer")
        t = "2026-11-30T12:00:10.000Z"

        def levels() -> tuple[dict, list[float]]:
            ov = c.get(f"/api/recordings/{self.name}/overview").json()
            win = c.get(f"/api/recordings/{self.name}/overview/series", params={"t": t}).json()
            return ov, [p["dba"] for p in win["points"]]

        before, before_pts = levels()
        l90_before = self.recordings._selection_l90_from_overviews([self.rec_dir / self.name], 0.0)
        self.assertEqual(before["mounting_correction_db"], 0.0)
        save_site(self.rec_dir / self.name, SITE)  # façade
        after, after_pts = levels()
        self.assertEqual(after["mounting_correction_db"], -3.0)
        self.assertEqual(after["display_db_offset"], 0.0)
        self.assertEqual(after["summary"]["loudness"]["dba_median"], before["summary"]["loudness"]["dba_median"] - 3.0)
        self.assertEqual(after_pts, [round(v - 3.0, 1) for v in before_pts])
        l90_after = self.recordings._selection_l90_from_overviews([self.rec_dir / self.name], 0.0)
        self.assertAlmostEqual(l90_after, l90_before - 3.0, places=6)
        # Free-standing: no correction.
        save_site(self.rec_dir / self.name, {**SITE, "mounting": "free_field"})
        free, _ = levels()
        self.assertEqual(free["mounting_correction_db"], 0.0)
        self.assertEqual(free["summary"]["loudness"]["dba_median"], before["summary"]["loudness"]["dba_median"])

    def test_large_overview_builds_in_background(self) -> None:
        c = self._client("viewer")
        with mock.patch.object(self.recordings, "OVERVIEW_BACKGROUND_BYTES", 10):
            first = c.get(f"/api/recordings/{self.name}/overview").json()
            self.assertTrue(first.get("building"), first)
            for _ in range(100):
                if not self.recordings._overview_jobs:
                    break
                time.sleep(0.05)
        ready = c.get(f"/api/recordings/{self.name}/overview").json()
        self.assertTrue(ready["ok"])

    def test_path_traversal_rejected(self) -> None:
        c = self._client("admin")
        r = c.get("/api/recordings/..%2F..%2Fetc%2Fpasswd.jsonl/overview")
        self.assertIn(r.status_code, (400, 404))

    # ── pages and static assets ──────────────────────────────────────
    def test_pages_render_and_assets_load(self) -> None:
        import re

        c = self._client("admin")
        pages = [
            "/record", "/data", "/settings/system", "/settings/recording", "/settings/ml",
            "/settings/data", "/settings/labels", f"/analyze/{self.name}",
            f"/report?recordings={self.name}",
        ]
        assets: set[str] = set()
        for page in pages:
            r = c.get(page)
            self.assertEqual(r.status_code, 200, page)
            self.assertIn("window.NOISERISK_PAGE", r.text, page)
            assets.update(re.findall(r'(?:src|href)="(/(?:static|assets)/[^"?]+)', r.text))
        self.assertIn("/assets/app.js", assets)
        self.assertTrue(any(a.endswith(".css") for a in assets))
        for asset in sorted(assets):
            self.assertEqual(c.get(asset).status_code, 200, asset)

    def test_tab_title_starts_with_the_sensor_name(self) -> None:
        from web import config

        url = "https://sensor-01.blissplot.com"
        with mock.patch.object(config, "PUBLIC_URL", url), mock.patch.dict(os.environ, {"PUBLIC_URL": url}):
            c = self._client("admin")
            for page, title in {
                "/data": "Data",
                "/settings/ml": "ML Settings",
                f"/analyze/{self.name}": "Inspect",
                "/help/dasm-bake": "How DASM prompts work",
            }.items():
                text = c.get(page).text
                self.assertIn(f"<title>Sensor 01 · {title}</title>", text)
                self.assertIn("/static/brand/sensor-icon.svg", text)
            login = TestClient(self.webapp.app).get("/login").text
            self.assertIn("<title>Sensor 01 · Sign in</title>", login)

    def test_sensor_name(self) -> None:
        from core.host_identity import sensor_name

        self.assertEqual(sensor_name("https://sensor-12.blissplot.com/"), "Sensor 12")
        self.assertEqual(sensor_name("", "raspberrypi"), "raspberrypi")
        self.assertEqual(sensor_name("http://192.168.1.5:8080", "pi-b"), "pi-b")
        self.assertEqual(sensor_name("http://localhost:8080"), "Sensor")

    # ── delete ───────────────────────────────────────────────────────
    def test_admin_delete_removes_caches(self) -> None:
        c = self._client("admin")
        c.get(f"/api/recordings/{self.name}/overview")  # builds .overview.json
        c.post("/api/recordings/report", json={"files": [self.name]})  # builds .report.json
        self.assertTrue((self.rec_dir / "rec.overview.json").exists())
        self.assertTrue((self.rec_dir / "rec.report.json").exists())
        c.post("/api/recordings/site", json={"files": [self.name], "site": SITE})  # .site.json
        self.assertTrue((self.rec_dir / "rec.site.json").exists())
        r = c.post("/api/recordings/delete", data={"filename": self.name}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(list(self.rec_dir.iterdir()), [])

    # ── site ("where was the device?") ───────────────────────────────
    def test_admin_sets_and_clears_site(self) -> None:
        second = "rec2.jsonl"
        _recording(self.rec_dir / second, n=120)
        c = self._client("admin")
        r = c.post("/api/recordings/site", json={"files": [self.name, second], "site": SITE})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["updated"], [self.name, second])
        saved = json.loads((self.rec_dir / "rec2.site.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["address_id"], SITE["address_id"])
        self.assertIn("Lijnmarkt 20 · SW · 2nd floor", c.get("/data").text)
        # The report header names the shared site.
        r = c.post("/api/recordings/report", json={"files": [self.name, second]})
        last = [json.loads(x) for x in r.text.splitlines() if x.strip()][-1]
        self.assertIn("Lijnmarkt 20, 3511KH Utrecht", json.dumps(last["report"]))
        # Façade site: −3 dB wall correction on both recordings, stated in the report.
        self.assertEqual(
            last["report"]["meta"]["mounting_correction"], {"db": -3.0, "recordings": 2, "total": 2}
        )
        r = c.post("/api/recordings/site", json={"files": [second], "site": None})
        self.assertEqual(r.status_code, 200)
        self.assertFalse((self.rec_dir / "rec2.site.json").exists())
        self.assertTrue((self.rec_dir / "rec.site.json").exists())

    def test_site_is_checked_before_writing(self) -> None:
        c = self._client("admin")
        r = c.post("/api/recordings/site", json={"files": [self.name], "site": {**SITE, "side": "up"}})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"], "site_invalid")
        r = c.post("/api/recordings/site", json={"files": [self.name, "missing.jsonl"], "site": SITE})
        self.assertEqual(r.status_code, 404)
        self.assertFalse((self.rec_dir / "rec.site.json").exists())

    def test_viewer_cannot_set_site(self) -> None:
        c = self._client("viewer")
        r = c.post("/api/recordings/site", json={"files": [self.name], "site": SITE})
        self.assertEqual(r.status_code, 403)
        self.assertFalse((self.rec_dir / "rec.site.json").exists())

    # ── map export (download) ────────────────────────────────────────
    def _preview(self, c: TestClient, files: list[str] | None = None) -> dict:
        r = c.post("/api/measurements/preview", json={"files": files or []})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["cache-control"], "no-store")
        lines = [json.loads(x) for x in r.text.splitlines() if x.strip()]
        self.assertEqual(lines[0]["stage"], "start")
        return lines[-1]

    def test_admin_downloads_one_site_as_json(self) -> None:
        c = self._client("admin")
        c.post("/api/recordings/site", json={"files": [self.name], "site": SITE})
        preview = self._preview(c)
        self.assertEqual(preview["stage"], "done")
        self.assertEqual((preview["exportable"], preview["refused"]), (1, 0))
        file_name = f"lijnmarkt-20-utrecht_{SITE['address_id']}.measurement.json"
        self.assertEqual(preview["file_name"], file_name)
        self.assertEqual(preview["sites"][0]["address_label"], SITE["address_label"])
        self.assertEqual(preview["sites"][0]["recordings"], [self.name])
        self.assertEqual(preview["sites"][0]["file_name"], file_name)
        r = c.post("/api/measurements/download", json={})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(r.headers["content-disposition"], f'attachment; filename="{file_name}"')
        doc = r.json()
        self.assertEqual(doc["format"], "noiserisk.measurement/1")
        self.assertEqual(doc["device"]["mounting_correction_db"], -3.0)
        self.assertFalse(doc["site"]["publish"])
        # Built in memory: nothing written next to the recordings.
        self.assertEqual(list(self.rec_dir.glob("*.measurement.json")), [])

    def test_several_sites_download_as_one_zip(self) -> None:
        import io
        import zipfile

        _recording(self.rec_dir / "rec2.jsonl", n=120)
        c = self._client("admin")
        c.post("/api/recordings/site", json={"files": [self.name], "site": SITE})
        # Same street and number, another address: never merged, one file each.
        c.post("/api/recordings/site", json={"files": ["rec2.jsonl"], "site": {**SITE, "address_id": "adr-two"}})
        preview = self._preview(c)
        self.assertEqual(preview["exportable"], 2)
        self.assertRegex(preview["file_name"], r"^measurements-\d{4}-\d{2}-\d{2}\.zip$")
        r = c.post("/api/measurements/download", json={})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "application/zip")
        self.assertIn(preview["file_name"], r.headers["content-disposition"])
        with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
            self.assertEqual(
                sorted(zf.namelist()),
                sorted([
                    "lijnmarkt-20-utrecht_adr-two.measurement.json",
                    f"lijnmarkt-20-utrecht_{SITE['address_id']}.measurement.json",
                ]),
            )
            doc = json.loads(zf.read("lijnmarkt-20-utrecht_adr-two.measurement.json"))
            self.assertEqual(doc["site"]["address_id"], "adr-two")

    def test_ticked_recordings_only_and_refusals(self) -> None:
        _recording(self.rec_dir / "rec2.jsonl", n=120)
        c = self._client("admin")
        c.post("/api/recordings/site", json={"files": [self.name], "site": SITE})
        c.post("/api/recordings/site", json={"files": ["rec2.jsonl"], "site": {**SITE, "floor": 5}})
        # Both: the site is refused because the floors differ; nothing to download.
        preview = self._preview(c)
        self.assertEqual(preview["exportable"], 0)
        self.assertIsNone(preview["file_name"])
        self.assertIn("floor", preview["sites"][0]["error"])
        r = c.post("/api/measurements/download", json={})
        self.assertEqual(r.status_code, 422)
        self.assertIn("floor", r.json()["sites"][0]["error"])
        # Leave the odd recording out: exported from the ticked one only.
        preview = self._preview(c, [self.name])
        self.assertEqual(preview["exportable"], 1)
        self.assertEqual(preview["sites"][0]["recordings"], [self.name])
        r = c.post("/api/measurements/download", json={"files": [self.name]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["period"]["recordings"], 1)

    def test_site_without_mounting_is_refused(self) -> None:
        c = self._client("admin")
        c.post("/api/recordings/site", json={"files": [self.name], "site": {**SITE, "mounting": None}})
        preview = self._preview(c)
        self.assertIn("set where the sensor was mounted", preview["sites"][0]["error"])
        self.assertEqual(c.post("/api/measurements/download", json={}).status_code, 422)

    def test_bad_selection_is_refused(self) -> None:
        c = self._client("admin")
        for files in (["missing.jsonl"], ["../etc/passwd"], [3]):
            with self.subTest(files=files):
                self.assertEqual(c.post("/api/measurements/preview", json={"files": files}).status_code, 400)
                self.assertEqual(c.post("/api/measurements/download", json={"files": files}).status_code, 400)

    def test_viewer_and_anonymous_cannot_export_measurements(self) -> None:
        self._client("admin").post("/api/recordings/site", json={"files": [self.name], "site": SITE})
        for role, status in (("viewer", 403), (None, 401)):
            c = self._client(role)
            for url in ("/api/measurements/preview", "/api/measurements/download"):
                with self.subTest(role=role, url=url):
                    r = c.post(url, json={})
                    self.assertEqual(r.status_code, status)
                    self.assertNotIn(SITE["address_label"], r.text)

    def test_start_rejects_invalid_site_before_starting(self) -> None:
        c = self._client("admin")
        with mock.patch("web.routes.control._find_collector_process", return_value=None),                 mock.patch("web.routes.control.check_capture_device_available"),                 mock.patch("web.routes.control.subprocess.Popen") as popen:
            r = c.post(
                "/api/start",
                data={"site": json.dumps({**SITE, "floor": -2}), "recording_name": "x"},
                headers={"Accept": "application/json"},
            )
            self.assertEqual(r.status_code, 400)
            self.assertEqual(r.json()["code"], "site_invalid")
            popen.assert_not_called()
            r = c.post(
                "/api/start",
                data={"site": json.dumps(SITE), "recording_name": "x"},
                headers={"Accept": "application/json"},
            )
            self.assertEqual(r.status_code, 200, r.text)
            popen.assert_called_once()
        out = Path(r.json()["output_file"])
        self.assertTrue(out.with_name(out.stem + ".site.json").exists())


if __name__ == "__main__":
    unittest.main()
