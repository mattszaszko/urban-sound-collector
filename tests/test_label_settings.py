"""Tests for local label settings, per-label confidence and the labels API helpers."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from core.label_summary import LabelSummary
from core.report.label_settings import (
    ENV_PATH,
    apply_local_settings,
    normalize_settings,
)
from core.report.votes import (
    clear_label_map_cache,
    load_base_label_map,
    load_label_map,
    report_categories,
    vote_label_for_event,
)
from web.labels import labels_payload, save_labels

CATS = ["Traffic & Transit", "Human & Community", "Environmental & Weather", "Infrastructure & Mechanical"]


def _evt(label: str, conf: float = 0.5) -> dict:
    return {
        "top_label": label,
        "top_confidence": conf,
        "yamnet_preprocess": {"gated": False},
    }


class _LocalSettingsCase(unittest.TestCase):
    """Points the local settings file at a temp path for each test."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.settings_path = Path(self._tmp.name) / "label_settings.json"
        self._old = os.environ.get(ENV_PATH)
        os.environ[ENV_PATH] = str(self.settings_path)
        clear_label_map_cache()

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop(ENV_PATH, None)
        else:
            os.environ[ENV_PATH] = self._old
        clear_label_map_cache()
        self._tmp.cleanup()

    def write_settings(self, data: dict) -> None:
        self.settings_path.write_text(json.dumps(data), encoding="utf-8")
        clear_label_map_cache()


class NormalizeTests(unittest.TestCase):
    def test_rejects_unknown_category(self) -> None:
        with self.assertRaises(ValueError):
            normalize_settings({"labels": {"Car": {"category": "Nope"}}}, allowed_categories=CATS)

    def test_rejects_bad_confidence(self) -> None:
        with self.assertRaises(ValueError):
            normalize_settings({"min_confidence": 2}, allowed_categories=CATS)

    def test_drops_empty_entries(self) -> None:
        out = normalize_settings(
            {"labels": {"Car": {"category": ""}, "Siren": {"min_confidence": 0.1}}},
            allowed_categories=CATS,
        )
        self.assertEqual(out["labels"], {"Siren": {"min_confidence": 0.1}})

    def test_categories_exclude_hidden_catch_all(self) -> None:
        self.assertNotIn("Unclassified / Ambient", report_categories())


class OverlayTests(_LocalSettingsCase):
    def test_no_local_file_equals_defaults(self) -> None:
        self.assertEqual(
            load_label_map()["min_confidence"], load_base_label_map()["min_confidence"]
        )

    def test_category_ignore_and_confidence(self) -> None:
        self.write_settings(
            {
                "min_confidence": 0.4,
                "labels": {
                    "Baby cry, infant cry": {"category": "Human & Community"},
                    "Car": {"category": "ignore"},
                    "Siren": {"min_confidence": 0.1},
                },
            }
        )
        cfg = load_label_map()
        self.assertEqual(cfg["min_confidence"], 0.4)
        self.assertEqual(cfg["label_overrides"]["Baby cry, infant cry"], "Human & Community")
        self.assertIn("Car", cfg["blacklist_labels"])
        # Global 0.4 rejects 0.3, the per-label 0.1 for Siren accepts it.
        self.assertIsNone(vote_label_for_event(_evt("Speech", 0.3), label_map=cfg))
        self.assertEqual(vote_label_for_event(_evt("Siren", 0.3), label_map=cfg), "Siren")
        self.assertIsNone(vote_label_for_event(_evt("Car", 0.9), label_map=cfg))

    def test_explicit_category_unblocks_shipped_blacklist(self) -> None:
        base = load_base_label_map()
        self.assertIn("Printer", base["blacklist_labels"])
        merged = apply_local_settings(
            base, {"labels": {"Printer": {"category": "Infrastructure & Mechanical"}}}
        )
        self.assertNotIn("Printer", merged["blacklist_labels"])
        self.assertEqual(vote_label_for_event(_evt("Printer"), label_map=merged), "Printer")

    def test_explicit_path_skips_local_overlay(self) -> None:
        self.write_settings({"min_confidence": 0.9})
        from core.report.votes import DEFAULT_LABEL_MAP_PATH

        self.assertNotEqual(load_label_map(str(DEFAULT_LABEL_MAP_PATH))["min_confidence"], 0.9)


class LabelsApiTests(_LocalSettingsCase):
    def test_payload_seen_counts_and_save(self) -> None:
        rec_dir = Path(self._tmp.name) / "recordings"
        rec_dir.mkdir()
        jsonl = rec_dir / "a.jsonl"
        jsonl.write_text("{}\n", encoding="utf-8")
        summary = LabelSummary()
        for conf in (0.1, 0.3, 0.6):
            summary.add_event(_evt("Car", conf))
        summary.write(jsonl)

        catalog = [
            {"display_name": "Car", "theme": "Vehicles"},
            {"display_name": "Baby cry, infant cry", "theme": "Other"},
        ]
        payload = labels_payload(rec_dir, catalog=catalog, editable=True)
        rows = {r["label"]: r for r in payload["labels"]}
        self.assertEqual(rows["Car"]["seen"], 3)
        self.assertEqual(rows["Car"]["seen_passing"], 2)  # ≥ 0.25
        self.assertEqual(rows["Car"]["default_category"], "Traffic & Transit")
        self.assertEqual(rows["Baby cry, infant cry"]["default_category"], "Unclassified / Ambient")

        save_labels({"labels": {"Baby cry, infant cry": {"category": "Human & Community"}}})
        payload = labels_payload(rec_dir, catalog=catalog, editable=True)
        rows = {r["label"]: r for r in payload["labels"]}
        self.assertEqual(rows["Baby cry, infant cry"]["category"], "Human & Community")
        self.assertTrue(self.settings_path.is_file())

    def test_save_rejects_invalid(self) -> None:
        with self.assertRaises(ValueError):
            save_labels({"labels": {"Car": {"category": "Unclassified / Ambient"}}})


if __name__ == "__main__":
    unittest.main()
