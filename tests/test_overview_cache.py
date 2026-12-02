"""Tests for the streaming, cached Inspect overview."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.label_summary import summary_is_current
from core.overview_cache import (
    OverviewAccumulator,
    OverviewStore,
    load_cache,
    overview_path,
    read_window,
)
from core.recording_overview import (
    CHART_MAX_POINTS,
    build_overview_window_series,
    build_recording_overview,
    percentile_nearest,
    slim_points_from_events,
)
from web.labels import _prepare_recording

T0 = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)


def _event(i: int) -> dict:
    dba = 40.0 + (i * 7 % 30) / 1.0 + (i % 10) / 10.0
    return {
        "created_at": (T0 + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "chunk_index": i,
        "device_id": "pi-test",
        "recording_id": "rec-1",
        "dBA_spl": round(dba, 1),
        "LAFmax_dB": round(dba + 3, 1),
        "top_label": "gated" if i % 4 == 0 else ("Vehicle" if i % 3 else "Speech"),
        "top_confidence": 0.5,
        "yamnet_preprocess": {"gated": i % 4 == 0, "gate_open": i % 4 != 0},
    }


def _write(path: Path, start: int, stop: int, *, mode: str = "a") -> None:
    with path.open(mode, encoding="utf-8") as f:
        for i in range(start, stop):
            f.write(json.dumps(_event(i)) + "\n")


class AccumulatorTests(unittest.TestCase):
    def test_histogram_percentiles_match_sorted_list(self) -> None:
        events = [_event(i) for i in range(997)]
        acc = OverviewAccumulator()
        for e in events:
            acc.add_event(e)
        payload = acc.payload(name="x", has_wav=False, wav_name=None, recording_active=False)
        dbas = sorted(e["dBA_spl"] for e in events)
        loud = payload["summary"]["loudness"]
        self.assertEqual(loud["dba_l90"], percentile_nearest(dbas, 10))
        self.assertEqual(loud["dba_l50"], percentile_nearest(dbas, 50))
        self.assertEqual(loud["dba_l10"], percentile_nearest(dbas, 90))

    def test_adaptive_points_stay_bounded(self) -> None:
        acc = OverviewAccumulator()
        for i in range(10_000):
            acc.add_event(_event(i))
        self.assertGreater(acc.bucket_size, 1)
        self.assertLess(len(acc.base_points), 2 * CHART_MAX_POINTS)
        payload = acc.payload(name="x", has_wav=False, wav_name=None, recording_active=False)
        self.assertEqual(len(payload["points"]), CHART_MAX_POINTS)
        self.assertFalse(payload["points_full"])

    def test_loud_stats_follow_threshold_and_offset(self) -> None:
        acc = OverviewAccumulator()
        for v in (60.0, 64.9, 65.0, 70.0):
            acc.add_event({"created_at": "2026-09-01T12:00:00.000Z", "dBA_spl": v - 3, "LAFmax_dB": v})
        self.assertEqual(acc.loud_stats(65.0), (2, 50.0))
        self.assertEqual(acc.loud_stats(70.0), (1, 25.0))
        # Display offset −5: displayed 65.0 means raw 70.0.
        self.assertEqual(acc.loud_stats(65.0, offset=-5.0), (1, 25.0))

    def test_round_trip_dict(self) -> None:
        acc = OverviewAccumulator()
        for i in range(500):
            acc.add_event(_event(i))
        clone = OverviewAccumulator.from_dict(json.loads(json.dumps(acc.to_dict())))
        kw = dict(name="x", has_wav=False, wav_name=None, recording_active=False)
        self.assertEqual(acc.payload(**kw), clone.payload(**kw))


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "rec.jsonl"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _expected(self, n: int) -> dict:
        events = [_event(i) for i in range(n)]
        return build_recording_overview(
            events, name="rec.jsonl", has_wav=False, wav_name=None, recording_active=False
        )

    def _payload(self, acc: OverviewAccumulator) -> dict:
        return acc.payload(name="rec.jsonl", has_wav=False, wav_name=None, recording_active=False)

    def test_incremental_append_matches_full_build(self) -> None:
        _write(self.path, 0, 4000, mode="w")
        store = OverviewStore()
        store.ensure(self.path, growing=True)
        _write(self.path, 4000, 7000)
        with self.path.open("a", encoding="utf-8") as f:
            f.write('{"created_at": "half-written')  # collector mid-write
        acc = store.ensure(self.path, growing=True)
        self.assertEqual(self._payload(acc), self._expected(7000))
        self.assertLess(acc.processed_offset, self.path.stat().st_size)

    def test_cache_reused_from_disk(self) -> None:
        _write(self.path, 0, 3000, mode="w")
        OverviewStore().ensure(self.path)
        self.assertTrue(overview_path(self.path).is_file())
        cached = load_cache(self.path)
        assert cached is not None
        self.assertEqual(cached.processed_offset, self.path.stat().st_size)
        store = OverviewStore()
        self.assertEqual(store.pending_bytes(self.path), 0)
        self.assertEqual(self._payload(store.ensure(self.path)), self._expected(3000))

    def test_replaced_file_is_rebuilt(self) -> None:
        _write(self.path, 0, 2000, mode="w")
        OverviewStore().ensure(self.path)
        _write(self.path, 5000, 5500, mode="w")  # different, shorter content
        acc = OverviewStore().ensure(self.path)
        self.assertEqual(acc.chunks, 500)

    def test_window_matches_in_memory(self) -> None:
        _write(self.path, 0, 5000, mode="w")
        acc = OverviewStore().ensure(self.path)
        events = [_event(i) for i in range(5000)]
        center = (T0 + timedelta(seconds=3210)).timestamp() * 1000.0
        expected = build_overview_window_series(
            slim_points_from_events(events), center_ms=center, window_s=120
        )
        self.assertEqual(read_window(self.path, acc, center_ms=center, window_s=120), expected)

    def test_backfill_builds_both_caches_in_one_pass(self) -> None:
        _write(self.path, 0, 1500, mode="w")
        _prepare_recording(self.path, OverviewStore())
        self.assertTrue(summary_is_current(self.path))
        self.assertTrue(overview_path(self.path).is_file())


if __name__ == "__main__":
    unittest.main()
