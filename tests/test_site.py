"""Tests for the per-recording site record (core/site.py)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core import site as S

GOOD = {
    "address_id": "adr-ae1bdc77a318add4403d0447ab1b901c",
    "address_label": "Lijnmarkt 20, 3511KH Utrecht",
    "lat": 52.0915,
    "lon": 5.1182,
    "side": "south-west",
    "floor": 2,
    "mounting": "facade",
    "publish": False,
    "note": "  Scaffolding next door  ",
}


class ValidateTests(unittest.TestCase):
    def test_clean_record(self) -> None:
        site = S.validate_site(GOOD)
        self.assertEqual(site["version"], S.SITE_VERSION)
        self.assertEqual(site["side"], "south-west")
        self.assertEqual(site["floor"], 2)
        self.assertEqual(site["note"], "Scaffolding next door")
        self.assertFalse(site["publish"])

    def test_optional_fields(self) -> None:
        site = S.validate_site({**GOOD, "side": "", "floor": "", "mounting": None, "note": None})
        self.assertIsNone(site["side"])
        self.assertIsNone(site["floor"])
        self.assertIsNone(site["mounting"])
        self.assertEqual(site["note"], "")

    def test_publish_defaults_to_no(self) -> None:
        raw = dict(GOOD)
        del raw["publish"]
        self.assertFalse(S.validate_site(raw)["publish"])
        self.assertTrue(S.validate_site({**GOOD, "publish": "on"})["publish"])

    def test_rejects_bad_values(self) -> None:
        bad = [
            {**GOOD, "address_id": ""},
            {**GOOD, "lat": None},
            {**GOOD, "lat": 40.0},  # not in the Netherlands
            {**GOOD, "side": "up"},
            {**GOOD, "floor": -1},
            {**GOOD, "floor": 2.5},
            {**GOOD, "floor": True},
            {**GOOD, "mounting": "roof"},
            {**GOOD, "mounting": "window"},
            {**GOOD, "mounting": "indoor"},
            "not a dict",
        ]
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(S.SiteError):
                S.validate_site(raw)


class FileTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.jsonl = Path(self._tmp.name) / "rec-2026-12-01T10-00Z.jsonl"
        self.jsonl.write_text("", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_path_sits_next_to_recording(self) -> None:
        self.assertEqual(S.site_path(self.jsonl).name, "rec-2026-12-01T10-00Z.site.json")

    def test_save_load_delete(self) -> None:
        self.assertIsNone(S.load_site(self.jsonl))
        saved = S.save_site(self.jsonl, GOOD)
        self.assertTrue(saved["updated_at"].endswith("Z"))
        loaded = S.load_site(self.jsonl)
        self.assertEqual(loaded["address_id"], GOOD["address_id"])
        self.assertEqual(loaded["updated_at"], saved["updated_at"])
        self.assertTrue(S.delete_site(self.jsonl))
        self.assertFalse(S.delete_site(self.jsonl))
        self.assertIsNone(S.load_site(self.jsonl))

    def test_unreadable_file_is_ignored(self) -> None:
        S.site_path(self.jsonl).write_text("{broken", encoding="utf-8")
        self.assertIsNone(S.load_site(self.jsonl))
        S.site_path(self.jsonl).write_text(json.dumps({"side": "north"}), encoding="utf-8")
        self.assertIsNone(S.load_site(self.jsonl))

    def test_removed_mounting_reads_as_not_set(self) -> None:
        for old, label in (("window", "Behind an open window"), ("indoor", "Indoors")):
            with self.subTest(old=old):
                record = {**GOOD, "mounting": old, "publish": True, "updated_at": "2026-12-01T10:00:00Z"}
                S.site_path(self.jsonl).write_text(json.dumps(record), encoding="utf-8")
                loaded = S.load_site(self.jsonl)
                self.assertIsNone(loaded["mounting"])
                self.assertEqual(loaded["mounting_removed"], label)
                self.assertEqual(loaded["address_id"], GOOD["address_id"])
                self.assertTrue(loaded["publish"])
                self.assertEqual(S.mounting_correction_db(loaded), 0.0)
                # Saving it again drops the marker.
                self.assertNotIn("mounting_removed", S.save_site(self.jsonl, loaded))

    def test_wall_correction(self) -> None:
        self.assertEqual(S.mounting_correction_db({**GOOD, "mounting": "facade"}), -3.0)
        self.assertEqual(S.mounting_correction_db({**GOOD, "mounting": "free_field"}), 0.0)
        self.assertEqual(S.mounting_correction_db({**GOOD, "mounting": None}), 0.0)
        self.assertEqual(S.mounting_correction_db(None), 0.0)

    def test_invalid_save_writes_nothing(self) -> None:
        with self.assertRaises(S.SiteError):
            S.save_site(self.jsonl, {**GOOD, "side": "up"})
        self.assertFalse(S.site_path(self.jsonl).exists())
        self.assertEqual([p.name for p in self.jsonl.parent.iterdir()], [self.jsonl.name])


class LabelTests(unittest.TestCase):
    def test_short_label(self) -> None:
        site = S.validate_site(GOOD)
        self.assertEqual(S.short_label(site), "Lijnmarkt 20 · SW · 2nd floor")
        self.assertEqual(S.short_label({**site, "side": None, "floor": 0}), "Lijnmarkt 20 · ground floor")
        self.assertIsNone(S.short_label(None))

    def test_floor_label(self) -> None:
        self.assertEqual(S.floor_label(1), "1st floor")
        self.assertEqual(S.floor_label(11), "11th floor")
        self.assertEqual(S.floor_label(23), "23rd floor")
        self.assertIsNone(S.floor_label(None))

    def test_common_site(self) -> None:
        a = S.validate_site(GOOD)
        b = S.validate_site({**GOOD, "side": "north"})  # same home, other side
        c = S.validate_site({**GOOD, "address_id": "adr-other"})
        self.assertEqual(S.common_site([a, b]), a)
        self.assertIsNone(S.common_site([a, c]))
        self.assertIsNone(S.common_site([a, None]))
        self.assertIsNone(S.common_site([]))


if __name__ == "__main__":
    unittest.main()
