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


# Levels (dBA) from a real recording, 2026-11-30 17:59:30–18:03:30 local, of a busy street in
# rush hour: the level never returns to the ~47 dBA background, but individual car passes
# peak at 61.7, 65.0, 69.5, 70.1, 63.1 and 62.4 dBA with 6–14 dB dips between them.
RUSH_HOUR_LEVELS = [
    46.8, 46.3, 46.7, 46.5, 47.5, 48.9, 49.5, 54.7, 54.5, 57.9, 59.7, 61.7,
    61.0, 60.0, 58.4, 56.7, 55.3, 54.7, 55.2, 55.6, 57.6, 59.4, 59.8, 60.1,
    60.3, 59.3, 58.5, 57.3, 55.3, 52.7, 50.7, 49.7, 51.5, 51.0, 51.7, 51.4,
    52.3, 53.5, 53.0, 55.0, 57.0, 60.8, 63.4, 64.5, 65.0, 64.6, 64.2, 64.1,
    62.5, 63.2, 63.3, 63.0, 63.3, 62.6, 61.1, 60.8, 59.2, 58.7, 60.9, 63.6,
    63.5, 62.2, 63.2, 62.0, 60.8, 59.7, 60.4, 59.6, 58.2, 58.1, 59.4, 60.4,
    60.0, 58.5, 59.3, 59.6, 58.1, 57.7, 58.5, 58.1, 58.5, 59.0, 60.2, 60.0,
    59.7, 59.3, 58.6, 59.0, 59.1, 59.5, 60.1, 60.0, 59.3, 58.0, 58.3, 58.8,
    58.6, 59.1, 57.4, 54.9, 54.6, 58.0, 60.3, 62.5, 62.6, 62.9, 61.8, 63.1,
    62.8, 63.5, 62.7, 61.0, 58.1, 58.1, 58.7, 60.8, 63.5, 65.3, 66.3, 66.8,
    68.2, 69.5, 69.3, 67.1, 65.6, 65.2, 64.3, 64.8, 63.2, 61.4, 59.8, 58.2,
    57.6, 56.1, 55.9, 56.9, 55.8, 55.6, 55.7, 55.8, 56.4, 56.8, 56.4, 56.5,
    57.7, 57.6, 57.6, 61.4, 62.3, 66.8, 70.1, 69.0, 65.4, 62.6, 60.0, 58.5,
    58.8, 59.4, 58.3, 60.3, 58.8, 56.5, 57.0, 54.7, 54.0, 53.4, 55.8, 58.9,
    58.3, 58.6, 60.5, 63.1, 62.0, 59.4, 57.4, 54.8, 56.4, 56.0, 58.0, 60.4,
    60.4, 60.2, 55.8, 53.5, 52.7, 52.0, 52.7, 52.7, 55.1, 57.8, 60.2, 61.3,
    62.4, 61.6, 61.7, 61.7, 60.1, 60.7, 60.3, 61.5, 61.6, 60.6, 59.6, 58.3,
    55.9, 53.7, 52.2, 51.0, 49.4, 48.6, 48.2, 48.6, 48.7, 49.2, 49.8, 50.5,
    51.8, 52.6, 55.2, 58.5, 60.2, 61.4, 60.9, 59.8, 60.6, 63.3, 62.6, 61.5,
    61.0, 59.7, 60.4, 59.6, 59.4, 60.6, 59.1, 56.2, 54.0, 55.1, 54.6, 56.0,
    57.6, 58.2, 57.7, 56.7, 56.7, 55.7,
]


class DipSplitTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_label_map_cache()
        self.zone = ZoneInfo("Europe/Amsterdam")

    def _events(self, split_dip_db: float):
        background = [46.5 + (i % 7) * 0.5 for i in range(615)]  # 10 min, L90 ≈ 47
        levels = background + RUSH_HOUR_LEVELS
        chunks = prepare_chunks(
            [_chunk(i, dba=v) for i, v in enumerate(levels)], zone=self.zone
        )
        cfg = load_label_map()
        cfg = {**cfg, "segmentation": {**cfg["segmentation"], "split_dip_db": split_dip_db}}
        return [e for e in segment_acoustic_events(chunks, label_map=cfg) if e.start_index >= 615]

    def test_rush_hour_is_one_long_event_without_dip_split(self) -> None:
        longest = max(e.chunk_count for e in self._events(0.0))
        self.assertGreater(longest, 120)

    def test_dip_split_separates_car_passes(self) -> None:
        events = self._events(6.0)
        self.assertGreaterEqual(len(events), 5)
        self.assertLessEqual(max(e.chunk_count for e in events), 70)
        peaks = sorted(round(e.max_dba) for e in events)
        for expected in (65, 70, 70):  # the 65.0, 69.5 and 70.1 dBA passes are separate
            self.assertIn(expected, peaks)
            peaks.remove(expected)

    def test_one_second_glitch_does_not_split(self) -> None:
        levels = [40.0] * 30 + [65.0, 66.0, 64.0, 50.0, 65.0, 66.0, 64.0] + [40.0] * 10
        chunks = prepare_chunks(
            [_chunk(i, dba=v) for i, v in enumerate(levels)], zone=self.zone
        )
        events = segment_acoustic_events(chunks)
        self.assertEqual(len(events), 1)

if __name__ == "__main__":
    unittest.main()
