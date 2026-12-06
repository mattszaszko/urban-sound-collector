"""Tests for Lived Experience & Health Impact builder."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from core.report.aggregate import build_dashboard_report
from core.report.lived_experience import (
    ATTEN_CLOSED_DB,
    ATTEN_OPEN_DB,
    NIGHT_EVENT_CLOSED_DB,
    NIGHT_EVENT_OPEN_DB,
    WHO_ROAD_LDEN_DB,
    WHO_ROAD_LNIGHT_DB,
    NightStats,
    build_lived_experience,
    compute_lden_db,
    count_peak_events,
    indoor_from_exterior,
)
from core.report.periods import group_nights, period_for_hour, split_nights
from core.report.segment import AcousticChunk
from core.report.votes import clear_label_map_cache

TZ = ZoneInfo("Europe/Amsterdam")


def _chunk_at(local: datetime, *, dba: float, lafmax: float | None = None) -> AcousticChunk:
    dt_local = local.replace(tzinfo=TZ)
    dt_utc = dt_local.astimezone(timezone.utc)
    return AcousticChunk(
        created_at=dt_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        dt_utc=dt_utc,
        dt_local=dt_local,
        dba=dba,
        lafmax=dba + 2 if lafmax is None else lafmax,
        vote_label="Vehicle",
        gated=False,
        device_id="pi-test",
    )


def _span(start: datetime, hours: float, *, dba: float) -> list[AcousticChunk]:
    """One chunk per second from ``start`` (local, naive) for ``hours``."""
    n = int(hours * 3600)
    return [_chunk_at(start + timedelta(seconds=i), dba=dba) for i in range(n)]


def _night(dba: float, *, hours: float = 8.0, day: int = 15) -> list[AcousticChunk]:
    return _span(datetime(2026, 1, day, 23, 0), hours, dba=dba)


def _day(dba: float, *, hours: float = 12.0, day: int = 15) -> list[AcousticChunk]:
    return _span(datetime(2026, 1, day, 7, 0), hours, dba=dba)


def _evening(dba: float, *, day: int = 15) -> list[AcousticChunk]:
    return _span(datetime(2026, 1, day, 19, 0), 4.0, dba=dba)


def _with_peaks(
    chunks: list[AcousticChunk], *, count: int, level: float, every_s: int = 600
) -> list[AcousticChunk]:
    """Raise LAFmax on ``count`` chunks spaced ``every_s`` apart."""
    for k in range(count):
        chunks[k * every_s].lafmax = level
    return chunks


def _dim(lived: dict, dim_id: str) -> dict:
    return next(d for d in lived["dimensions"] if d["id"] == dim_id)


class AttenuationTests(unittest.TestCase):
    def test_closed_and_open(self) -> None:
        self.assertEqual(indoor_from_exterior(60.0, ATTEN_CLOSED_DB), 30.0)
        self.assertEqual(indoor_from_exterior(60.0, ATTEN_OPEN_DB), 45.0)

    def test_floor_clamp(self) -> None:
        self.assertEqual(indoor_from_exterior(40.0, ATTEN_CLOSED_DB), 20.0)

    def test_none_passthrough(self) -> None:
        self.assertIsNone(indoor_from_exterior(None, ATTEN_CLOSED_DB))


class PeriodTests(unittest.TestCase):
    def test_period_boundaries(self) -> None:
        self.assertEqual(period_for_hour(6), "night")
        self.assertEqual(period_for_hour(7), "day")
        self.assertEqual(period_for_hour(18), "day")
        self.assertEqual(period_for_hour(19), "evening")
        self.assertEqual(period_for_hour(22), "evening")
        self.assertEqual(period_for_hour(23), "night")

    def test_night_spans_midnight(self) -> None:
        nights = group_nights(_night(40.0, hours=2.0) + _span(
            datetime(2026, 1, 16, 3, 0), 1.0, dba=40.0
        ))
        self.assertEqual(len(nights), 1)

    def test_complete_vs_partial(self) -> None:
        complete, partial = split_nights(_night(40.0) + _night(40.0, hours=2.0, day=16))
        self.assertEqual(len(complete), 1)
        self.assertEqual(len(partial), 1)


class LdenHelperTests(unittest.TestCase):
    def test_full_coverage(self) -> None:
        chunks = _day(50.0) + _evening(48.0) + _night(42.0)
        m = compute_lden_db(chunks)
        self.assertEqual(m["lday_db"], 50.0)
        self.assertEqual(m["levening_db"], 48.0)
        self.assertEqual(m["lnight_db"], 42.0)
        assert m["lden_db"] is not None
        # Night +10 and evening +5 pull Lden above the day mean.
        self.assertGreater(m["lden_db"], 50.0)

    def test_missing_evening_gives_no_lden(self) -> None:
        m = compute_lden_db(_day(50.0) + _night(40.0))
        self.assertFalse(m["has_evening"])
        self.assertTrue(m["has_night"])
        self.assertIsNone(m["lden_db"])

    def test_partial_night_gives_no_lnight(self) -> None:
        m = compute_lden_db(_night(45.0, hours=2.0))
        self.assertFalse(m["has_night"])
        self.assertIsNone(m["lnight_db"])
        self.assertEqual(m["coverage"]["partial_nights"], 1)


class NightEventTests(unittest.TestCase):
    def test_close_peaks_merge(self) -> None:
        start = datetime(2026, 1, 16, 2, 0)
        chunks = [
            _chunk_at(start, dba=40.0, lafmax=65.0),
            _chunk_at(start + timedelta(seconds=10), dba=40.0, lafmax=66.0),
            _chunk_at(start + timedelta(seconds=120), dba=40.0, lafmax=64.0),
        ]
        self.assertEqual(count_peak_events(chunks, NIGHT_EVENT_OPEN_DB), 2)
        self.assertEqual(count_peak_events(chunks, NIGHT_EVENT_CLOSED_DB), 0)

    def test_long_loud_stretch_counts_once_per_30_s(self) -> None:
        # Ten minutes above 60 dB, one reading a second: 20 moments, not 1.
        start = datetime(2026, 1, 16, 2, 0)
        chunks = [_chunk_at(start + timedelta(seconds=s), dba=58.0, lafmax=63.0) for s in range(600)]
        self.assertEqual(count_peak_events(chunks, NIGHT_EVENT_OPEN_DB), 20)

    def test_closed_count_never_exceeds_open_count(self) -> None:
        # A busy road at night: the level stays above 60 dB with short peaks above 75 dB
        # every 40 s. Before the fix this gave 1 open-window moment and 15 closed.
        start = datetime(2026, 1, 16, 2, 0)
        chunks = [
            _chunk_at(start + timedelta(seconds=s), dba=60.0, lafmax=78.0 if s % 40 == 0 else 64.0)
            for s in range(600)
        ]
        open_n = count_peak_events(chunks, NIGHT_EVENT_OPEN_DB)
        closed_n = count_peak_events(chunks, NIGHT_EVENT_CLOSED_DB)
        self.assertEqual(closed_n, 15)
        self.assertGreaterEqual(open_n, closed_n)

    def test_night_stats_count_like_count_peak_events(self) -> None:
        start = datetime(2026, 1, 16, 2, 0)
        chunks = [
            _chunk_at(start + timedelta(seconds=s), dba=60.0, lafmax=(78.0 if s % 40 == 0 else 64.0) if s < 300 else 50.0)
            for s in range(600)
        ]
        ns = NightStats()
        for c in chunks:
            ns.add(c.dba, c.lafmax, c.dt_utc.timestamp())
        self.assertEqual(ns.open_events, count_peak_events(chunks, NIGHT_EVENT_OPEN_DB))
        self.assertEqual(ns.closed_events, count_peak_events(chunks, NIGHT_EVENT_CLOSED_DB))
        self.assertGreaterEqual(ns.open_events, ns.closed_events)

    def test_stats_on_sleep_card(self) -> None:
        night = _with_peaks(_night(40.0), count=12, level=65.0)
        lived = build_lived_experience(night)
        assert lived is not None
        events = _dim(lived, "sleep")["night_events"]
        self.assertEqual(events["nights"], 1)
        self.assertEqual(events["per_night_open"], 12.0)
        self.assertEqual(events["per_night_closed"], 0.0)


class BadgeBoundaryTests(unittest.TestCase):
    def test_sleep_well_protected(self) -> None:
        # night 55 → closed 25, open 40
        lived = build_lived_experience(_night(55.0))
        assert lived is not None
        sleep = _dim(lived, "sleep")
        self.assertEqual(sleep["badge"]["label"], "Well protected")
        self.assertEqual(sleep["badge"]["tone"], "ok")

    def test_sleep_protected_if_closed(self) -> None:
        # night 58 → closed 28, open 43
        lived = build_lived_experience(_night(58.0))
        assert lived is not None
        self.assertEqual(_dim(lived, "sleep")["badge"]["label"], "Protected if windows closed")

    def test_sleep_high_disruption(self) -> None:
        lived = build_lived_experience(_night(75.0))
        assert lived is not None
        sleep = _dim(lived, "sleep")
        self.assertEqual(sleep["badge"]["label"], "High sleep disruption risk")
        self.assertEqual(sleep["badge"]["tone"], "alert")

    def test_sleep_partial_night_needs_full_night(self) -> None:
        lived = build_lived_experience(_night(40.0, hours=2.0))
        assert lived is not None
        sleep = _dim(lived, "sleep")
        self.assertEqual(sleep["badge"]["label"], "Full night needed")
        self.assertIsNone(sleep["exterior_db"])
        self.assertIn("part of a night", lived["warning"])

    def test_sleep_peaks_downgrade_quiet_night(self) -> None:
        night = _with_peaks(_night(50.0), count=20, level=65.0)
        lived = build_lived_experience(night)
        assert lived is not None
        sleep = _dim(lived, "sleep")
        self.assertEqual(sleep["badge"]["label"], "Protected if windows closed")
        self.assertIn("peaks", sleep["summary"])

    def test_sleep_peaks_through_closed_windows_alert(self) -> None:
        night = _with_peaks(_night(50.0), count=20, level=80.0)
        lived = build_lived_experience(night)
        assert lived is not None
        self.assertEqual(_dim(lived, "sleep")["badge"]["tone"], "alert")

    def test_office_day_fallback(self) -> None:
        # 3 h of daytime 60 → closed 30, open 45
        lived = build_lived_experience(_day(60.0, hours=3.0))
        assert lived is not None
        office = _dim(lived, "office")
        self.assertEqual(office["badge"]["label"], "Good with windows closed")
        self.assertEqual(office["period_label"], "Daytime (07:00–19:00)")

    def test_office_distracting_even_closed(self) -> None:
        lived = build_lived_experience(_day(85.0, hours=3.0))
        assert lived is not None
        office = _dim(lived, "office")
        self.assertEqual(office["badge"]["label"], "Distracting even closed")
        self.assertEqual(office["badge"]["tone"], "alert")

    def test_office_too_little_day(self) -> None:
        lived = build_lived_experience(_day(60.0, hours=1.0))
        assert lived is not None
        self.assertEqual(_dim(lived, "office")["badge"]["label"], "Daytime data needed")

    def test_baby_night_peak_alert(self) -> None:
        night = _with_peaks(_night(50.0), count=1, level=78.0)
        lived = build_lived_experience(night)
        assert lived is not None
        baby = _dim(lived, "baby")
        self.assertEqual(baby["badge"]["label"], "Sensitive Environment Alert")

    def test_baby_ignores_daytime_peak_at_night(self) -> None:
        day = _with_peaks(_day(45.0, hours=3.0), count=1, level=85.0)
        lived = build_lived_experience(day + _night(50.0))
        assert lived is not None
        baby = _dim(lived, "baby")
        self.assertEqual(baby["period_label"], "Night (naps & bedtime)")
        self.assertEqual(baby["badge"]["tone"], "ok")

    def test_payload_keeps_lden_internal(self) -> None:
        lived = build_lived_experience(_day(50.0) + _evening(48.0) + _night(42.0))
        assert lived is not None
        self.assertIsNotNone(lived["metrics"]["lden_db"])
        blob = " ".join(d["summary"] for d in lived["dimensions"]).lower()
        self.assertNotIn("lden", blob)
        self.assertNotIn("l_den", blob)
        sleep = _dim(lived, "sleep")
        self.assertEqual(sleep["indoor_closed_db"], indoor_from_exterior(42.0, ATTEN_CLOSED_DB))
        self.assertEqual(lived["basis"], "Based on 1 full night.")

    def test_who_within_guideline(self) -> None:
        lived = build_lived_experience(_day(40.0) + _evening(40.0) + _night(38.0))
        assert lived is not None
        who = _dim(lived, "who")
        self.assertEqual(who["badge"]["label"], "Within WHO guideline")
        night = next(c for c in who["checks"] if c["id"] == "night")
        self.assertEqual(night["guideline_db"], WHO_ROAD_LNIGHT_DB)
        full = next(c for c in who["checks"] if c["id"] == "full_day")
        self.assertEqual(full["guideline_db"], WHO_ROAD_LDEN_DB)

    def test_who_above_guideline(self) -> None:
        lived = build_lived_experience(_day(70.0) + _evening(65.0) + _night(60.0))
        assert lived is not None
        who = _dim(lived, "who")
        self.assertEqual(who["badge"]["label"], "Above WHO guideline")
        self.assertTrue(all(not c["meets"] for c in who["checks"]))

    def test_who_partial_night_no_verdict(self) -> None:
        lived = build_lived_experience(_night(60.0, hours=1.0))
        assert lived is not None
        who = _dim(lived, "who")
        self.assertEqual(who["checks"], [])
        self.assertIn("full night", who["summary"])


class AggregateSmokeTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_label_map_cache()

    def test_zone_a_includes_lived_experience(self) -> None:
        base = datetime(2026, 1, 15, 11, 0, tzinfo=timezone.utc)
        events = []
        for i in range(60):
            ts = base + timedelta(seconds=i)
            events.append({
                "created_at": ts.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "dBA_spl": 52.0,
                "LAFmax_dB": 57.0,
                "top_label": "Vehicle",
                "top_confidence": 0.6,
                "yamnet_preprocess": {"gated": False},
                "device_id": "pi-ams",
            })
        report = build_dashboard_report(
            [("rec.jsonl", events)], timezone_name="Europe/Amsterdam"
        )
        lived = report["zone_a"]["lived_experience"]
        self.assertEqual({d["id"] for d in lived["dimensions"]}, {"sleep", "office", "baby", "who"})
        self.assertIn("lden_db", lived["metrics"])


if __name__ == "__main__":
    unittest.main()
