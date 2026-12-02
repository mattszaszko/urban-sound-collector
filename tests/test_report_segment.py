"""Tests for acoustic event segmentation."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from core.report.segment import (
    AcousticChunk,
    prepare_chunks,
    segment_acoustic_events,
)
from core.report.votes import clear_label_map_cache, load_label_map, vote_label_for_event



def _abs_map() -> dict:
    """Label map with the fixed 45 dBA threshold these mechanics tests assume."""
    cfg = load_label_map()
    return {**cfg, "segmentation": {**cfg["segmentation"], "threshold_mode": "absolute"}}


def _chunk(
    i: int,
    *,
    dba: float,
    label: str = "Vehicle",
    conf: float = 0.5,
    gated: bool = False,
    base: datetime | None = None,
) -> dict:
    start = base or datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    ts = start + timedelta(seconds=i)
    return {
        "created_at": ts.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "dBA_spl": dba,
        "LAFmax_dB": dba + 2,
        "top_label": "gated" if gated else label,
        "top_confidence": 1.0 if gated else conf,
        "yamnet_preprocess": {"gated": gated},
        "device_id": "pi-test",
    }


class SegmentAcousticEventsTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_label_map_cache()
        self.zone = ZoneInfo("Europe/Amsterdam")

    def _prepare(self, events: list[dict]):
        return prepare_chunks(events, zone=self.zone)

    def test_flickering_labels_one_event(self) -> None:
        labels = ["Wind", "Vehicle", "Vehicle horn, car horn, honking", "Vehicle"]
        events = [_chunk(i, dba=60.0, label=labels[i]) for i in range(4)]
        chunks = self._prepare(events)
        segs = segment_acoustic_events(chunks, label_map=_abs_map())
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0].chunk_count, 4)

    def test_one_quiet_chunk_bridged(self) -> None:
        # High, high, quiet, high, high — one quiet gap bridged (max_gap=2)
        events = [
            _chunk(0, dba=60.0, label="Vehicle"),
            _chunk(1, dba=58.0, label="Vehicle"),
            _chunk(2, dba=40.0, label="Silence"),  # below 45
            _chunk(3, dba=59.0, label="Vehicle"),
            _chunk(4, dba=57.0, label="Vehicle"),
        ]
        chunks = self._prepare(events)
        segs = segment_acoustic_events(chunks, label_map=_abs_map())
        self.assertEqual(len(segs), 1, "1s quiet dip must not split the event")
        self.assertGreaterEqual(segs[0].bridged_gap_chunks, 1)

    def test_three_quiet_chunks_split(self) -> None:
        events = [
            _chunk(0, dba=60.0, label="Vehicle"),
            _chunk(1, dba=58.0, label="Vehicle"),
            _chunk(2, dba=40.0, label="Silence"),
            _chunk(3, dba=40.0, label="Silence"),
            _chunk(4, dba=40.0, label="Silence"),
            _chunk(5, dba=59.0, label="Vehicle"),
            _chunk(6, dba=57.0, label="Vehicle"),
        ]
        chunks = self._prepare(events)
        segs = segment_acoustic_events(chunks, label_map=_abs_map())
        self.assertEqual(len(segs), 2)

    def test_tire_hiss_override_on_wind_majority(self) -> None:
        events = [
            _chunk(0, dba=58.0, label="Wind"),
            _chunk(1, dba=60.0, label="Wind"),
            _chunk(2, dba=55.0, label="White noise"),
            _chunk(3, dba=57.0, label="Wind"),
        ]
        chunks = self._prepare(events)
        segs = segment_acoustic_events(chunks, label_map=_abs_map())
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0].resolved_label, "Vehicle / Tire Rolling")
        self.assertEqual(segs[0].macro, "Traffic & Transit")


class VoteEligibilityTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_label_map_cache()

    def test_gated_and_blacklist_excluded(self) -> None:
        self.assertIsNone(
            vote_label_for_event(
                {
                    "top_label": "Vehicle",
                    "top_confidence": 0.9,
                    "yamnet_preprocess": {"gated": True},
                }
            )
        )
        self.assertIsNone(
            vote_label_for_event(
                {
                    "top_label": "Printer",
                    "top_confidence": 0.9,
                    "yamnet_preprocess": {"gated": False},
                }
            )
        )
        self.assertEqual(
            vote_label_for_event(
                {
                    "top_label": "Vehicle",
                    "top_confidence": 0.4,
                    "yamnet_preprocess": {"gated": False},
                }
            ),
            "Vehicle",
        )



class RelabelRuleTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_label_map_cache()
        self.zone = ZoneInfo("Europe/Amsterdam")

    def _segs(self, labels: list[str], dba: float = 60.0):
        events = [_chunk(i, dba=dba, label=lab) for i, lab in enumerate(labels)]
        return segment_acoustic_events(prepare_chunks(events, zone=self.zone), label_map=_abs_map())

    def test_tire_hiss_needs_loud_event(self) -> None:
        segs = self._segs(["Wind", "Wind", "Wind"], dba=50.0)
        self.assertEqual(segs[0].resolved_label, "Wind")
        self.assertIsNone(segs[0].applied_rule)

    def test_water_labels_become_wet_road(self) -> None:
        segs = self._segs(["Waves, surf", "Ocean", "Waves, surf", "Car"])
        self.assertEqual(segs[0].resolved_label, "Vehicle / Wet road")
        self.assertEqual(segs[0].macro, "Traffic & Transit")
        self.assertEqual(segs[0].applied_rule, "wet_road_water")

    def test_rain_with_vehicle_votes_becomes_wet_road(self) -> None:
        segs = self._segs(["Rain", "Rain", "Rain", "Car", "Vehicle"])
        self.assertEqual(segs[0].resolved_label, "Vehicle / Wet road")
        self.assertEqual(segs[0].applied_rule, "wet_road_rain")

    def test_rain_without_traffic_stays_rain(self) -> None:
        labels = ["Rain"] * 12 + ["Car"]  # 1 of 13 votes is a vehicle (< 20%)
        segs = self._segs(labels)
        self.assertEqual(segs[0].resolved_label, "Rain")
        self.assertEqual(segs[0].macro, "Environmental & Weather")

    def test_legacy_tire_hiss_config(self) -> None:
        from core.report.segment import relabel_rules

        rules = relabel_rules(
            {"tire_hiss": {"source_labels": ["Wind"], "target_label": "T", "confused_min_event_max_dba": 50}}
        )
        self.assertEqual(rules[0]["name"], "tire_hiss")
        self.assertEqual(rules[0]["min_event_max_dba"], 50.0)


class EventBoundaryTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_label_map_cache()
        self.zone = ZoneInfo("Europe/Amsterdam")

    def test_time_gap_splits_events(self) -> None:
        events = [_chunk(i, dba=60.0) for i in range(3)] + [
            _chunk(600 + i, dba=60.0) for i in range(3)
        ]
        segs = segment_acoustic_events(prepare_chunks(events, zone=self.zone), label_map=_abs_map())
        self.assertEqual(len(segs), 2)
        self.assertEqual((segs[1].start_index, segs[1].end_index), (3, 5))

    def test_trailing_quiet_trimmed_and_indices(self) -> None:
        events = [
            _chunk(0, dba=40.0),
            _chunk(1, dba=60.0),
            _chunk(2, dba=61.0),
            _chunk(3, dba=40.0),
            _chunk(4, dba=40.0),
            _chunk(5, dba=40.0),
        ]
        segs = segment_acoustic_events(prepare_chunks(events, zone=self.zone), label_map=_abs_map())
        self.assertEqual(len(segs), 1)
        self.assertEqual((segs[0].start_index, segs[0].end_index), (1, 2))
        self.assertEqual(segs[0].chunk_count, 2)


class RollingThresholdTests(unittest.TestCase):
    def test_threshold_follows_background(self) -> None:
        from core.report.segment import rolling_thresholds

        zone = ZoneInfo("Europe/Amsterdam")
        events = [_chunk(i, dba=50.0 + (i % 5)) for i in range(200)]
        chunks = prepare_chunks(events, zone=zone)
        thr = rolling_thresholds(chunks, window_chunks=100, offset_db=6.0)
        # Background L90 of 50..54 cycling is 50 → threshold 56.
        self.assertEqual(thr[150], 56.0)
        # First chunk has no history: threshold sits above its own level.
        self.assertEqual(thr[0], chunks[0].dba + 6.0)

    def test_window_restarts_after_gap(self) -> None:
        from core.report.segment import rolling_thresholds

        zone = ZoneInfo("Europe/Amsterdam")
        events = [_chunk(i, dba=70.0) for i in range(60)] + [_chunk(1000, dba=40.0)]
        thr = rolling_thresholds(prepare_chunks(events, zone=zone), window_chunks=600, offset_db=6.0)
        self.assertEqual(thr[-1], 46.0)

if __name__ == "__main__":
    unittest.main()
