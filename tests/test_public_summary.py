"""The public 15-minute summary: delay, averaging, sound groups and incremental reading."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from core.public_summary import DELAY_S, HISTORY_S, STEP_S, WINDOW_S, PublicSummary

NOW = datetime(2026, 12, 22, 12, 2, tzinfo=timezone.utc).timestamp()


def line(ts: float, dba: float = 50.0, label: str = "gated", conf: float = 0.9) -> str:
    created = datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")
    event = {"created_at": created, "dBA_spl": dba, "top_label": label, "top_confidence": conf}
    return json.dumps(event) + "\n"


class PublicSummaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "rec.jsonl"
        self.summary = PublicSummary()

    def write(self, seconds, mode: str = "w", **kwargs) -> None:
        with self.path.open(mode, encoding="utf-8", newline="\n") as f:
            f.writelines(line(NOW - s, **kwargs) for s in seconds)

    def get(self, now: float = NOW, offset_db: float = 0.0) -> dict:
        return self.summary.summary(self.path, offset_db=offset_db, now=now)

    def test_no_recording(self) -> None:
        out = self.summary.summary(None, offset_db=0, now=NOW)
        self.assertFalse(out["recording"])
        self.assertEqual(out["points"], [])

    def test_nothing_from_the_last_15_minutes(self) -> None:
        self.write(range(4000, DELAY_S, -1), dba=50)
        self.write(range(DELAY_S, 0, -1), mode="a", dba=90)
        points = self.get()["points"]
        self.assertLessEqual(points[-1]["end"], NOW - DELAY_S)
        self.assertEqual({p["dba"] for p in points}, {50})

    def test_average_is_by_energy_with_the_offset(self) -> None:
        end = int((NOW - DELAY_S) // STEP_S) * STEP_S
        half = int(NOW - end) + WINDOW_S // 2
        self.write(range(int(NOW - end) + WINDOW_S, half, -1), dba=40)
        self.write(range(half, int(NOW - end), -1), mode="a", dba=60)
        self.assertEqual(self.get(offset_db=-5.0)["points"][-1]["dba"], 52)  # 57 - 5

    def test_most_heard_group_wins_and_a_short_sound_is_not_named(self) -> None:
        self.write(range(2400, 1700, -1), label="Vehicle")
        self.write(range(1700, 1600, -1), mode="a", label="Speech")
        self.write(range(1600, 0, -1), mode="a")
        self.assertEqual(self.get()["points"][-1]["group"], "Traffic & Transit")
        other = PublicSummary()
        self.write(range(2400, 1500, -1))
        self.write(range(1500, 1480, -1), mode="a", label="Vehicle")
        self.write(range(1480, 0, -1), mode="a")
        self.assertIsNone(other.summary(self.path, offset_db=0, now=NOW)["points"][-1]["group"])

    def test_a_gap_is_not_filled_in(self) -> None:
        self.write(range(9000, 6000, -1))
        self.write(range(3000, 0, -1), mode="a")
        levels = [p["dba"] for p in self.get()["points"]]
        self.assertIsNotNone(levels[0])
        self.assertIn(None, levels)
        self.assertIsNotNone(levels[-1])

    def test_reads_on_where_it_stopped_and_waits_for_a_whole_line(self) -> None:
        self.write(range(4000, 0, -1))
        self.get()
        size = self.path.stat().st_size
        with self.path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(line(NOW + 1)[:20])
        self.get()
        self.assertEqual(self.summary._offset, size)
        self.assertEqual(self.get(), PublicSummary().summary(self.path, offset_db=0, now=NOW))

    def test_a_long_recording_gives_six_hours_without_reading_it_all(self) -> None:
        self.write(range(12 * 3600, 0, -1))
        points = self.get()["points"]
        self.assertEqual(len(points), HISTORY_S // STEP_S + 1)
        self.assertTrue(all(p["dba"] == 50 for p in points))
        with self.path.open("rb") as f:
            from core.public_summary import _offset_at

            start = _offset_at(f, self.path.stat().st_size, NOW - 6 * 3600)
        self.assertGreater(start, self.path.stat().st_size * 0.45)


if __name__ == "__main__":
    unittest.main()
