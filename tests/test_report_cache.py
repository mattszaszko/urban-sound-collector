"""Tests for per-recording report summaries and their on-disk cache."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from core.jsonfast import loads
from core.report import build_dashboard_report
from core.report.cache import build_report_for_files, report_cache_path
from core.report.votes import clear_label_map_cache


def _write(path: Path, start: datetime, seconds: int, *, mode: str = "w", seed: int = 0) -> None:
    with path.open(mode, encoding="utf-8") as f:
        for i in range(seconds):
            t = start + timedelta(seconds=i)
            loud = (i + seed) % 240 < 8
            dba = 68.0 if loud else 50.0 + ((i * 7 + seed) % 5)
            f.write(json.dumps({
                "created_at": t.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "dBA_spl": dba, "LAFmax_dB": dba + 2,
                "top_label": "Vehicle" if loud else "Speech", "top_confidence": 0.6,
                "yamnet_preprocess": {"gated": False}, "device_id": "pi-test",
            }) + "\n")


def _events(path: Path):
    with path.open(encoding="utf-8") as f:
        for line in f:
            yield loads(line)


class ReportCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {"USC_LABEL_SETTINGS_PATH": str(self.dir / "none.json")})
        self._env.start()
        clear_label_map_cache()
        t0 = datetime(2026, 11, 30, 20, 0, tzinfo=timezone.utc)
        self.a, self.b = self.dir / "a.jsonl", self.dir / "b.jsonl"
        _write(self.a, t0, 3 * 3600)
        _write(self.b, t0 + timedelta(hours=10), 2 * 3600, seed=3)
        self.reads: list[str] = []

    def tearDown(self) -> None:
        self._env.stop()
        clear_label_map_cache()
        self._tmp.cleanup()

    def _build(self, files=None, **kw):
        def events_for(path: Path):
            self.reads.append(path.name)
            return _events(path)

        return build_report_for_files(
            files or [self.a, self.b], events_for=events_for,
            timezone_name="Europe/Amsterdam", **kw,
        )

    def test_matches_in_memory_report(self) -> None:
        cached = self._build()
        direct = build_dashboard_report(
            [("a.jsonl", _events(self.a)), ("b.jsonl", _events(self.b))],
            timezone_name="Europe/Amsterdam",
        )
        self.assertEqual(json.dumps(cached, sort_keys=True), json.dumps(direct, sort_keys=True))

    def test_second_report_uses_cache(self) -> None:
        first = self._build()
        self.assertEqual(self.reads, ["a.jsonl", "b.jsonl"])
        self.assertTrue(report_cache_path(self.a).is_file())
        self.reads.clear()
        second = self._build()
        self.assertEqual(self.reads, [])
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))

    def test_settings_change_rebuilds(self) -> None:
        self._build()
        self.reads.clear()
        self._build(split_dip_db=0)
        self.assertEqual(self.reads, ["a.jsonl", "b.jsonl"])

    def test_appended_file_rebuilds_only_that_file(self) -> None:
        self._build()
        self.reads.clear()
        _write(self.b, datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc), 60, mode="a")
        self._build()
        self.assertEqual(self.reads, ["b.jsonl"])

    def test_growing_recording_is_never_cached(self) -> None:
        self._build(files=[self.a], is_growing=lambda p: True)
        self.assertFalse(report_cache_path(self.a).exists())

    def test_l90_mode_uses_supplied_selection_level(self) -> None:
        report = self._build(threshold_mode="l90_offset", selection_l90_for=lambda paths, off: 50.0)
        self.assertEqual(report["meta"]["report_options"]["l90_db_used"], 50.0)


if __name__ == "__main__":
    unittest.main()
