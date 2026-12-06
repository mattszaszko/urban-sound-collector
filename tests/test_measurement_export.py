"""Tests for the noiserisk map export (``core/report/export.py``)."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from core.jsonfast import loads
from core.report.aggregate import apply_report_segmentation_overrides, report_label_map
from core.report.cache import (
    REPORT_LOGIC_VERSION,
    build_report_for_files,
    report_cache_path,
)
from core.report.export import (
    FORMAT,
    SITE_FIELDS,
    export_measurements,
    measurement_file_name,
)
from core.report.partial import ReportPartial
from core.report.votes import clear_label_map_cache, load_display_theme_map
from core.site import load_site, mounting_correction_db, save_site

SITE = {
    "address_id": "0344200000123456",
    "address_label": "Lijnmarkt 20, 3511KH Utrecht",
    "lat": 52.091234,
    "lon": 5.118765,
    "side": "south-west",
    "floor": 2,
    "mounting": "facade",
    "publish": True,
    "note": "Key under the mat",
}
# 07:00 local (Europe/Amsterdam, UTC+1 in December).
START = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)


def _write(path: Path, start: datetime, seconds: int, *, device: str = "pi-a") -> None:
    """One line per second: a passing vehicle (8 s, peaks 72 or 80 dB) every minute, else speech."""
    lines = []
    for i in range(seconds):
        t = (start + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        k = i % 60
        if k < 8:
            dba, peak, label = 66.0, (80.0 if (i // 60) % 10 == 0 else 72.0), "Vehicle"
        else:
            dba, peak, label = 45.0 + (i % 3), 47.0, "Speech"
        lines.append(
            f'{{"created_at":"{t}","dBA_spl":{dba},"LAFmax_dB":{peak},"top_label":"{label}",'
            f'"top_confidence":0.6,"yamnet_preprocess":{{"gated":false}},"device_id":"{device}"}}\n'
        )
    path.write_text("".join(lines), encoding="utf-8")


def _events(path: Path):
    with path.open(encoding="utf-8") as f:
        for line in f:
            yield loads(line)


def _partial(path: Path) -> ReportPartial:
    label_map, _ = apply_report_segmentation_overrides(report_label_map())
    return ReportPartial.from_events(
        path.name, _events(path), zone=ZoneInfo("Europe/Amsterdam"),
        label_map=label_map, themes=load_display_theme_map(),
    )


class PartialCategoryEnergyTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_label_map_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_category_energy_adds_up_and_round_trips(self) -> None:
        path = self.dir / "a.jsonl"
        _write(path, START, 1800)  # 07:00–07:30 local
        part = _partial(path)
        self.assertAlmostEqual(
            sum(part.cat_energy["day"].values()), part.lived.day_energy, delta=part.lived.day_energy * 1e-9
        )
        self.assertGreater(part.cat_energy["day"].get("Traffic & Transit", 0.0), 0.0)
        again = ReportPartial.from_dict(json.loads(json.dumps(part.to_dict())))
        self.assertEqual(again.cat_energy, part.cat_energy)
        merged = ReportPartial.merged([part, again])
        self.assertAlmostEqual(
            merged.cat_energy["day"]["Traffic & Transit"], 2 * part.cat_energy["day"]["Traffic & Transit"]
        )

    def test_night_category_energy_is_kept_per_night(self) -> None:
        path = self.dir / "n.jsonl"
        _write(path, datetime(2026, 12, 1, 22, 30, tzinfo=timezone.utc), 1800)  # 23:30 local
        part = _partial(path)
        self.assertEqual(list(part.cat_energy_nights), ["2026-12-01"])
        self.assertAlmostEqual(
            sum(part.cat_energy_nights["2026-12-01"].values()),
            part.lived.nights["2026-12-01"].energy,
            delta=part.lived.nights["2026-12-01"].energy * 1e-9,
        )

    def test_logic_version_bumped_for_category_energy(self) -> None:
        self.assertGreaterEqual(REPORT_LOGIC_VERSION, 2)


class MeasurementExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        clear_label_map_cache()
        cls._tmp = tempfile.TemporaryDirectory()
        cls.rec = Path(cls._tmp.name) / "recordings"
        cls.rec.mkdir()
        # 27 h in two recordings: full day, evening and one complete night.
        _write(cls.rec / "week-1.jsonl", START, 13 * 3600)
        _write(cls.rec / "week-2.jsonl", START + timedelta(hours=13), 14 * 3600)
        for name in ("week-1.jsonl", "week-2.jsonl"):
            save_site(cls.rec / name, SITE)
        cls.out = Path(cls._tmp.name) / "out"
        cls.when = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
        cls.results = export_measurements(cls.rec, cls.out, default_offset_db=1.5, exported_at=cls.when)
        cls.file = cls.out / f"lijnmarkt-20-utrecht_{SITE['address_id']}.measurement.json"
        cls.doc = json.loads(cls.file.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_one_site_written_from_both_recordings(self) -> None:
        self.assertEqual(len(self.results), 1)
        res = self.results[0]
        self.assertIsNone(res.error)
        self.assertEqual(res.recordings, ["week-1.jsonl", "week-2.jsonl"])
        self.assertTrue(report_cache_path(self.rec / "week-1.jsonl").exists())

    def test_header_site_period_device(self) -> None:
        d = self.doc
        self.assertEqual(d["format"], FORMAT)
        self.assertEqual(d["exported_at"], "2026-12-20T10:00:00Z")
        self.assertEqual(d["report_logic_version"], REPORT_LOGIC_VERSION)
        self.assertEqual(list(d["site"]), list(SITE_FIELDS))
        self.assertEqual(d["site"]["address_id"], SITE["address_id"])
        self.assertTrue(d["site"]["publish"])
        self.assertEqual(
            d["period"],
            {"first_local": "2026-12-01", "last_local": "2026-12-02", "recordings": 2,
             "timezone": "Europe/Amsterdam"},
        )
        self.assertEqual(
            d["device"], {"device_id": "pi-a", "calibration_offset_db": 1.5, "mounting_correction_db": -3.0}
        )

    def test_coverage_and_levels(self) -> None:
        cov = self.doc["coverage"]
        self.assertTrue(cov["day_ok"] and cov["evening_ok"] and cov["night_ok"])
        self.assertEqual(cov["complete_nights"], 1)
        levels = self.doc["levels"]
        for period in ("day", "evening", "night"):
            lv = levels[period]
            self.assertIsNotNone(lv["leq_db"])
            self.assertLessEqual(lv["l90_db"], lv["l50_db"])
            self.assertLessEqual(lv["l50_db"], lv["l10_db"])
            # Background 45–47 dB + 1.5 dB calibration − 3 dB wall (façade).
            self.assertGreaterEqual(lv["l90_db"], 43.5)
            self.assertLess(lv["l90_db"], 45.0)
        self.assertIsNotNone(levels["lden_db"])
        self.assertGreater(levels["lden_db"], levels["day"]["leq_db"])

    def test_traffic_is_part_of_the_total(self) -> None:
        tr = self.doc["traffic"]
        self.assertEqual(tr["category"], "Traffic & Transit")
        for period in ("day", "evening", "night"):
            self.assertIsNotNone(tr[f"{period}_db"])
            self.assertLessEqual(tr[f"{period}_db"], self.doc["levels"][period]["leq_db"])
        self.assertLessEqual(tr["lden_db"], self.doc["levels"]["lden_db"])

    def test_events_and_night_peaks(self) -> None:
        ev = self.doc["events"]
        self.assertEqual(set(ev), {"day", "evening", "night"})
        for period in ev:
            self.assertGreater(ev[period].get("Traffic & Transit", 0), 0)
            self.assertTrue(all(isinstance(n, int) for n in ev[period].values()))
        peaks = self.doc["night_peaks"]
        self.assertEqual(peaks["per"], "complete night (average)")
        # A 72 or 80 dB peak every minute: one moment per minute above 60, one in ten above 75.
        self.assertAlmostEqual(peaks["above_60_db"], 480, delta=5)
        self.assertAlmostEqual(peaks["above_75_db"], 48, delta=2)

    def test_nothing_private_or_per_second(self) -> None:
        text = self.file.read_text(encoding="utf-8")
        for word in ("note", "updated_at", "Key under the mat", "snippet", "picks", "start_local",
                     "week-1"):
            self.assertNotIn(word, text)

    def test_calibration_offset_per_device(self) -> None:
        out = Path(self._tmp.name) / "out-offset"
        export_measurements(self.rec, out, default_offset_db=1.5, device_offsets={"pi-a": 4.5})
        doc = json.loads((out / self.file.name).read_text(encoding="utf-8"))
        self.assertEqual(doc["device"]["calibration_offset_db"], 4.5)
        self.assertAlmostEqual(
            doc["levels"]["day"]["leq_db"], self.doc["levels"]["day"]["leq_db"] + 3.0, delta=0.11
        )


class MeasurementExportRulesTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_label_map_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.rec = Path(self._tmp.name) / "recordings"
        self.rec.mkdir()
        self.out = Path(self._tmp.name) / "out"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _rec(self, name: str, site: dict, *, device: str = "pi-a", hours: float = 0.25) -> None:
        _write(self.rec / name, START, int(hours * 3600), device=device)
        save_site(self.rec / name, site)

    def test_short_measurement_has_no_levels_but_is_written(self) -> None:
        self._rec("a.jsonl", {**SITE, "publish": False})
        (res,) = export_measurements(self.rec, self.out)
        self.assertIsNone(res.error)
        doc = json.loads(res.path.read_text(encoding="utf-8"))
        self.assertFalse(doc["site"]["publish"])
        self.assertFalse(doc["coverage"]["day_ok"])
        for period in ("day", "evening", "night"):
            self.assertEqual(set(doc["levels"][period].values()), {None})
            self.assertIsNone(doc["traffic"][f"{period}_db"])
        self.assertIsNone(doc["levels"]["lden_db"])
        self.assertIsNone(doc["traffic"]["lden_db"])
        self.assertIsNone(doc["night_peaks"])
        self.assertGreater(doc["events"]["day"]["Traffic & Transit"], 0)

    def test_refuses_recordings_on_different_floors(self) -> None:
        self._rec("a.jsonl", SITE)
        self._rec("b.jsonl", {**SITE, "floor": 3})
        (res,) = export_measurements(self.rec, self.out)
        self.assertIsNone(res.path)
        self.assertIn("floor", res.error)
        self.assertIn("a.jsonl", res.error)
        self.assertIn("b.jsonl", res.error)
        self.assertFalse(self.out.exists())

    def test_refuses_more_than_one_device(self) -> None:
        self._rec("a.jsonl", SITE, device="pi-a")
        self._rec("b.jsonl", SITE, device="pi-b")
        (res,) = export_measurements(self.rec, self.out)
        self.assertIsNone(res.path)
        self.assertIn("more than one device", res.error)
        self.assertIn("pi-b", res.error)

    def test_one_refused_site_does_not_stop_others(self) -> None:
        self._rec("a.jsonl", SITE)
        self._rec("b.jsonl", {**SITE, "mounting": "free_field"})
        self._rec("c.jsonl", {**SITE, "address_id": "0344200000999999"})
        results = export_measurements(self.rec, self.out)
        by_id = {r.address_id: r for r in results}
        self.assertIsNotNone(by_id[SITE["address_id"]].error)
        self.assertIsNotNone(by_id["0344200000999999"].path)
        only = export_measurements(self.rec, self.out / "one", address_id="0344200000999999")
        self.assertEqual([r.address_id for r in only], ["0344200000999999"])

    def test_mixed_publish_consent_exports_as_private(self) -> None:
        self._rec("a.jsonl", SITE)
        self._rec("b.jsonl", {**SITE, "publish": False})
        (res,) = export_measurements(self.rec, self.out)
        self.assertIsNone(res.error)
        self.assertFalse(json.loads(res.path.read_text(encoding="utf-8"))["site"]["publish"])
        self.assertTrue(res.warnings)

    def test_wall_correction_only_on_the_facade(self) -> None:
        self._rec("a.jsonl", SITE)
        self._rec("b.jsonl", {**SITE, "address_id": "adr-free", "mounting": "free_field"})
        by_id = {r.address_id: r for r in export_measurements(self.rec, self.out)}
        facade = json.loads(by_id[SITE["address_id"]].path.read_text(encoding="utf-8"))
        free = json.loads(by_id["adr-free"].path.read_text(encoding="utf-8"))
        self.assertEqual(facade["device"]["mounting_correction_db"], -3.0)
        self.assertEqual(free["device"]["mounting_correction_db"], 0.0)

    def test_report_corrects_each_recording_by_its_own_site(self) -> None:
        self._rec("a.jsonl", SITE)
        self._rec("b.jsonl", {**SITE, "mounting": "free_field"})

        def report(names: list[str]) -> dict:
            return build_report_for_files(
                [self.rec / n for n in names], events_for=_events,
                mounting_correction_for=lambda p: mounting_correction_db(load_site(p)),
            )

        facade, free, both = report(["a.jsonl"]), report(["b.jsonl"]), report(["a.jsonl", "b.jsonl"])
        self.assertAlmostEqual(facade["zone_a"]["leq_db"], free["zone_a"]["leq_db"] - 3.0, delta=0.11)
        self.assertEqual(facade["meta"]["mounting_correction"], {"db": -3.0, "recordings": 1, "total": 1})
        self.assertNotIn("mounting_correction", free["meta"])
        self.assertEqual(both["meta"]["mounting_correction"]["recordings"], 1)
        self.assertEqual(both["meta"]["mounting_correction"]["total"], 2)
        # The wall correction is part of the summary cache key.
        after = report(["a.jsonl"])
        self.assertEqual(after["zone_a"]["leq_db"], facade["zone_a"]["leq_db"])
        uncorrected = build_report_for_files([self.rec / "a.jsonl"], events_for=_events)
        self.assertAlmostEqual(uncorrected["zone_a"]["leq_db"], free["zone_a"]["leq_db"], delta=0.01)

    def test_refuses_site_without_mounting(self) -> None:
        self._rec("a.jsonl", {**SITE, "mounting": None})
        (res,) = export_measurements(self.rec, self.out)
        self.assertIsNone(res.path)
        self.assertIn("set where the sensor was mounted", res.error)

    def test_removed_mounting_reads_as_not_set(self) -> None:
        self._rec("a.jsonl", SITE)
        path = self.rec / "a.site.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**data, "mounting": "window"}), encoding="utf-8")
        (res,) = export_measurements(self.rec, self.out)
        self.assertIn("set where the sensor was mounted", res.error)
        self.assertIn("Behind an open window", res.error)

    def test_different_addresses_are_never_merged(self) -> None:
        # Same street, number and city name, different addresses: two files, two names.
        self._rec("a.jsonl", SITE)
        self._rec("b.jsonl", {**SITE, "address_id": "0344200000777777"})
        results = export_measurements(self.rec, self.out)
        self.assertEqual([r.recordings for r in results], [["a.jsonl"], ["b.jsonl"]])
        names = sorted(p.name for p in self.out.iterdir())
        self.assertEqual(
            names,
            [
                "lijnmarkt-20-utrecht_0344200000123456.measurement.json",
                "lijnmarkt-20-utrecht_0344200000777777.measurement.json",
            ],
        )
        for res in results:
            doc = json.loads(res.path.read_text(encoding="utf-8"))
            self.assertEqual(doc["site"]["address_id"], res.address_id)
            self.assertEqual(doc["period"]["recordings"], 1)

    def test_recordings_without_site_are_skipped(self) -> None:
        _write(self.rec / "x.jsonl", START, 60)
        self.assertEqual(export_measurements(self.rec, self.out), [])


class FileNameTests(unittest.TestCase):
    def test_readable_name_keeps_the_address_id(self) -> None:
        cases = {
            "Vleutenseweg 385, 3532HH Utrecht": "vleutenseweg-385-utrecht_adr-1.measurement.json",
            "Lijnmarkt 20 A, 3511 KH Utrecht": "lijnmarkt-20-a-utrecht_adr-1.measurement.json",
            "Café Straße 1-3, 1234AB ’s-Hertogenbosch": "cafe-strasse-1-3-s-hertogenbosch_adr-1.measurement.json",
            "Hoofdstraat 1": "hoofdstraat-1_adr-1.measurement.json",
            "": "adr-1.measurement.json",
        }
        for label, expected in cases.items():
            with self.subTest(label=label):
                self.assertEqual(measurement_file_name("adr-1", label), expected)
        self.assertEqual(measurement_file_name("adr-1", None), "adr-1.measurement.json")
        long = measurement_file_name("adr-1", "A" * 300 + " 1, 1234AB Utrecht")
        self.assertLessEqual(len(long), 80 + len("_adr-1.measurement.json"))


if __name__ == "__main__":
    unittest.main()
