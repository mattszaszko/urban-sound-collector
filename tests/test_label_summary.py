"""Tests for per-recording label summaries."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.label_summary import (
    CONF_BINS,
    LabelSummary,
    combine_summaries,
    ensure_summary,
    passing_count,
    read_summary,
    summary_is_current,
    summary_path,
)


def _line(label: str, conf: float, gated: bool = False) -> str:
    return json.dumps(
        {
            "top_label": "gated" if gated else label,
            "top_confidence": conf,
            "yamnet_preprocess": {"gated": gated},
        }
    )


class LabelSummaryTests(unittest.TestCase):
    def test_counts_and_bins(self) -> None:
        s = LabelSummary()
        s.add_event({"top_label": "Car", "top_confidence": 0.31, "yamnet_preprocess": {}})
        s.add_event({"top_label": "Car", "top_confidence": 1.0, "yamnet_preprocess": {}})
        s.add_event({"top_label": "gated", "yamnet_preprocess": {"gated": True}})
        data = s.to_dict(source_size=10)
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["gated"], 1)
        bins = data["labels"]["Car"]["conf_bins"]
        self.assertEqual(len(bins), CONF_BINS)
        self.assertEqual(sum(bins), 2)
        self.assertEqual(bins[6], 1)   # 0.31 → bucket 0.30–0.35
        self.assertEqual(bins[-1], 1)  # 1.0 clamps into the last bucket

    def test_passing_count(self) -> None:
        bins = [0] * CONF_BINS
        bins[4] = 2   # 0.20–0.25
        bins[5] = 3   # 0.25–0.30
        self.assertEqual(passing_count(bins, 0.25), 3)
        self.assertEqual(passing_count(bins, 0.0), 5)

    def test_ensure_summary_rebuilds_when_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rec.jsonl"
            path.write_text(_line("Car", 0.5) + "\n" + _line("x", 0, gated=True) + "\n", encoding="utf-8")
            self.assertTrue(ensure_summary(path))
            self.assertTrue(summary_is_current(path))
            self.assertFalse(ensure_summary(path))
            self.assertEqual(summary_path(path).name, "rec.labels.json")

            with path.open("a", encoding="utf-8") as f:
                f.write(_line("Speech", 0.9) + "\n")
            self.assertFalse(summary_is_current(path))
            self.assertTrue(ensure_summary(path))
            data = read_summary(path)
            assert data is not None
            self.assertEqual(set(data["labels"]), {"Car", "Speech"})

    def test_combine(self) -> None:
        a = {"labels": {"Car": {"conf_bins": [1] * CONF_BINS}}}
        b = {"labels": {"Car": {"conf_bins": [2] * CONF_BINS}, "Bad": {"conf_bins": [1]}}}
        out = combine_summaries([a, b])
        self.assertEqual(out["Car"], [3] * CONF_BINS)
        self.assertNotIn("Bad", out)


if __name__ == "__main__":
    unittest.main()
