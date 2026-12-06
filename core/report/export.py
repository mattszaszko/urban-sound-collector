"""Export measured sites for the noiserisk map (``<address_id>.measurement.json``).

Format ``noiserisk.measurement/1`` as agreed in noiserisk-map
``docs/measurement-contract.md`` (section 2). All recordings whose site record
(``<name>.site.json``) has the same ``address_id`` form one site: their report
summaries (``ReportPartial``, cached as ``<name>.report.json``) are merged.
Different addresses are never merged: always one file per address.

The file holds only totals: levels per period, coverage, event counts and
loud night peaks. Never audio, snippets, per-second levels, loudest-moment
picks, event times or the site note. Every site is written, including ones the
customer did not agree to publish (``publish: false``); the map keeps those
private.

Facade recordings have 3 dB taken off every reading (wall reflection), like
the calibration offset; ``device.mounting_correction_db`` says what was applied.

A site is refused (no file written) when its recordings differ in side, floor
or mounting, when the mounting is not set, or when they come from more than one
device (the calibration offset is per device).
"""

from __future__ import annotations

import io
import json
import os
import re
import tempfile
import unicodedata
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from core.jsonfast import loads as fast_json_loads
from core.report.aggregate import apply_report_segmentation_overrides, report_label_map
from core.report.cache import (
    REPORT_LOGIC_VERSION,
    load_or_build_partial,
    settings_fingerprint,
)
from core.report.lived_experience import (
    lden_from_inputs,
    lden_from_levels,
    night_event_stats,
)
from core.report.partial import ReportPartial
from core.report.periods import (
    DAY_HOURS,
    EVENING_HOURS,
    NIGHT_HOURS,
    PERIOD_DAY,
    PERIOD_EVENING,
    PERIOD_NIGHT,
    period_for_hour,
)
from core.report.stats import LevelHist, leq_from_energy
from core.report.timeutil import DEFAULT_SITE_TIMEZONE, resolve_zone
from core.report.votes import load_display_theme_map
from core.site import load_site, mounting_correction_db

FORMAT = "noiserisk.measurement/1"
SUFFIX = ".measurement.json"
TRAFFIC_CATEGORY = "Traffic & Transit"
SITE_FIELDS = ("address_id", "address_label", "lat", "lon", "side", "floor", "mounting", "publish")
MUST_MATCH = ("side", "floor", "mounting")
PERIOD_HOURS = {PERIOD_DAY: DAY_HOURS, PERIOD_EVENING: EVENING_HOURS, PERIOD_NIGHT: NIGHT_HOURS}
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# Dutch postcode at the start of the "3511KH Utrecht" part of an address label.
_POSTCODE = re.compile(r"^\d{4}\s?[A-Za-z]{2}(?=\s|$)")
MAX_SLUG = 80
# Lines read to find a recording's device_id before its summary is built.
DEVICE_SCAN_LINES = 200


@dataclass
class SiteExport:
    """What happened to one site: ``path`` when written, ``error`` when refused."""

    address_id: str
    recordings: list[str]
    path: Path | None = None
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    publish: bool = False
    address_label: str | None = None
    payload: dict[str, Any] | None = None  # the measurement document, when not refused

    @property
    def file_name(self) -> str:
        return measurement_file_name(self.address_id, self.address_label)

    def to_dict(self) -> dict[str, Any]:
        return {
            "address_id": self.address_id,
            "address_label": self.address_label,
            "recordings": self.recordings,
            "file": str(self.path) if self.path else None,
            "error": self.error,
            "warnings": self.warnings,
            "publish": self.publish,
        }


# ── grouping and checks ────────────────────────────────────────────────
def sites_by_address(recordings_dir: Path) -> dict[str, list[tuple[Path, dict[str, Any]]]]:
    """Recordings with a site record, grouped by ``address_id`` (sorted by name)."""
    groups: dict[str, list[tuple[Path, dict[str, Any]]]] = {}
    for path in sorted(Path(recordings_dir).glob("*.jsonl")):
        site = load_site(path)
        if site:
            groups.setdefault(site["address_id"], []).append((path, site))
    return groups


def _slug(text: str) -> str:
    text = text.replace("ß", "ss").replace("ẞ", "SS")
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")


def address_slug(address_label: str | None) -> str:
    """'Vleutenseweg 385, 3532HH Utrecht' -> 'vleutenseweg-385-utrecht' ('' if unusable)."""
    parts = [p.strip() for p in str(address_label or "").split(",") if p.strip()]
    if not parts:
        return ""
    street = parts[0]
    city = parts[-1] if len(parts) > 1 else ""
    city = _POSTCODE.sub("", city).strip()
    return _slug(f"{street} {city}")[:MAX_SLUG].strip("-")


def measurement_file_name(address_id: str, address_label: str | None = None) -> str:
    """``<street>-<number>-<city>_<address_id>.measurement.json``.

    The readable part is for people; the address ID keeps two homes with the
    same street, number and city name apart. The map reads the address from the
    content, never from the name.
    """
    slug = address_slug(address_label)
    return f"{slug}_{address_id}{SUFFIX}" if slug else f"{address_id}{SUFFIX}"


def _describe(value: Any) -> str:
    return "not set" if value is None else str(value)


def check_site_records(entries: list[tuple[Path, dict[str, Any]]]) -> tuple[dict[str, Any] | None, str | None, list[str]]:
    """The exported ``site`` block, or an error when the recordings disagree."""
    first_path, first = entries[0]
    if not _SAFE_ID.match(str(first["address_id"])):
        return None, f"Address ID {first['address_id']!r} can't be used as a file name.", []
    for name in MUST_MATCH:
        values: dict[Any, list[str]] = {}
        for path, site in entries:
            values.setdefault(site.get(name), []).append(path.name)
        if len(values) > 1:
            detail = "; ".join(
                f"{_describe(v)}: {', '.join(names)}" for v, names in values.items()
            )
            return None, (
                f"The recordings differ in {name} ({detail}). "
                "Split the measurement or fix the site records."
            ), []
    if first.get("mounting") is None:
        removed = first.get("mounting_removed")
        why = f' (it said "{removed}", which is no longer an option)' if removed else ""
        return None, (
            f"No mounting{why}: set where the sensor was mounted (on the façade or "
            "free-standing) in the site record."
        ), []
    warnings: list[str] = []
    publish = all(bool(site.get("publish")) for _, site in entries)
    if not publish and any(site.get("publish") for _, site in entries):
        warnings.append("Only some recordings have publish consent; exported as publish: false.")
    out = {k: first.get(k) for k in SITE_FIELDS}
    out["publish"] = publish
    return out, None, warnings


def recording_device(path: Path, *, max_lines: int = DEVICE_SCAN_LINES) -> str | None:
    """The ``device_id`` in the first lines of a recording (cheap; no full read)."""
    try:
        with path.open("rb") as f:
            for i, line in enumerate(f):
                if i >= max_lines:
                    break
                try:
                    raw = fast_json_loads(line)
                except ValueError:
                    continue
                if isinstance(raw, dict) and isinstance(raw.get("device_id"), str) and raw["device_id"]:
                    return raw["device_id"]
    except OSError:
        return None
    return None


def iter_recording_events(path: Path) -> Iterator[dict]:
    """Stream a recording's JSONL lines (one at a time)."""
    with path.open("rb") as f:
        for line in f:
            text = line.strip()
            if not text:
                continue
            try:
                raw = fast_json_loads(text)
            except ValueError:
                continue
            if isinstance(raw, dict):
                yield raw


# ── the measurement payload ────────────────────────────────────────────
def _period_hist(part: ReportPartial, period: str) -> LevelHist:
    hist = LevelHist()
    for hour in PERIOD_HOURS[period]:
        hist.merge(part.clock[hour].hist)
    return hist


def _empty_levels() -> dict[str, None]:
    return {"leq_db": None, "l90_db": None, "l50_db": None, "l10_db": None}


def _levels(part: ReportPartial, metrics: dict[str, Any], coverage: dict[str, Any]) -> dict[str, Any]:
    leq = {
        PERIOD_DAY: metrics["lday_db"],
        PERIOD_EVENING: metrics["levening_db"],
        PERIOD_NIGHT: metrics["lnight_db"],  # complete nights only
    }
    out: dict[str, Any] = {}
    for period in (PERIOD_DAY, PERIOD_EVENING, PERIOD_NIGHT):
        if not coverage[f"{period}_ok"] or leq[period] is None:
            out[period] = _empty_levels()
            continue
        ln = _period_hist(part, period).ln()
        out[period] = {
            "leq_db": leq[period],
            "l90_db": ln["l90_db"],
            "l50_db": ln["l50_db"],
            "l10_db": ln["l10_db"],
        }
    out["lden_db"] = metrics["lden_db"]
    return out


def _traffic(part: ReportPartial, coverage: dict[str, Any]) -> dict[str, Any]:
    """Traffic energy spread over all seconds of each period (night: complete nights)."""
    cat = TRAFFIC_CATEGORY
    levels: dict[str, float | None] = {}
    for period in (PERIOD_DAY, PERIOD_EVENING):
        energy = part.cat_energy.get(period, {}).get(cat, 0.0)
        levels[period] = (
            leq_from_energy(energy, part.lived.period_n[period]) if coverage[f"{period}_ok"] else None
        )
    complete = part.lived.complete_nights()
    night_energy = sum(part.cat_energy_nights.get(k, {}).get(cat, 0.0) for k in complete)
    night_n = sum(ns.n for ns in complete.values())
    levels[PERIOD_NIGHT] = leq_from_energy(night_energy, night_n) if coverage["night_ok"] else None
    lden = None
    if coverage["day_ok"] and coverage["evening_ok"] and coverage["night_ok"]:
        lden = lden_from_levels(levels[PERIOD_DAY], levels[PERIOD_EVENING], levels[PERIOD_NIGHT])
    return {
        "category": cat,
        "day_db": levels[PERIOD_DAY],
        "evening_db": levels[PERIOD_EVENING],
        "night_db": levels[PERIOD_NIGHT],
        "lden_db": lden,
    }


def _event_counts(part: ReportPartial) -> dict[str, dict[str, int]]:
    counts: dict[str, Counter[str]] = {p: Counter() for p in (PERIOD_DAY, PERIOD_EVENING, PERIOD_NIGHT)}
    for ev in part.events:
        if ev.start_hour is None or not ev.macro:
            continue
        counts[period_for_hour(int(ev.start_hour))][str(ev.macro)] += 1
    return {p: dict(c.most_common()) for p, c in counts.items()}


def _night_peaks(part: ReportPartial) -> dict[str, Any] | None:
    stats = night_event_stats(part.lived.complete_nights())
    if stats is None:
        return None
    return {
        "above_60_db": stats["per_night_open"],
        "above_75_db": stats["per_night_closed"],
        "per": "complete night (average)",
    }


def measurement_payload(
    part: ReportPartial,
    *,
    site: dict[str, Any],
    device_id: str,
    calibration_offset_db: float,
    mounting_correction_db: float = 0.0,
    tz_name: str,
    exported_at: datetime | None = None,
) -> dict[str, Any]:
    """The ``noiserisk.measurement/1`` document for one merged site."""
    when = (exported_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    metrics = lden_from_inputs(part.lived)
    coverage = metrics["coverage"]
    return {
        "format": FORMAT,
        "exported_at": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "report_logic_version": REPORT_LOGIC_VERSION,
        "site": {k: site.get(k) for k in SITE_FIELDS},
        "period": {
            "first_local": part.first_date,
            "last_local": part.last_date,
            "recordings": len(part.recordings),
            "timezone": tz_name,
        },
        "device": {
            "device_id": device_id,
            "calibration_offset_db": round(float(calibration_offset_db), 2),
            "mounting_correction_db": round(float(mounting_correction_db), 1),
        },
        "coverage": coverage,
        "levels": _levels(part, metrics, coverage),
        "traffic": _traffic(part, coverage),
        "events": _event_counts(part),
        "night_peaks": _night_peaks(part),
    }


def _write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# ── running an export ──────────────────────────────────────────────────
def build_measurements(
    recordings_dir: Path,
    *,
    address_id: str | None = None,
    only: Iterable[str] | None = None,
    default_offset_db: float = 0.0,
    device_offsets: dict[str, float] | None = None,
    timezone_name: str | None = None,
    label_map_path: str | None = None,
    events_for: Callable[[Path], Iterable[dict]] = iter_recording_events,
    is_growing: Callable[[Path], bool] = lambda p: False,
    exported_at: datetime | None = None,
) -> list[SiteExport]:
    """The measurement document of every site (or one), in memory (``SiteExport.payload``).

    ``only`` limits the export to these recording file names (merged per
    ``address_id`` as usual), e.g. to leave out a test recording. Levels use the
    report settings defaults and each device's calibration offset
    (``device_offsets[device_id]``, else ``default_offset_db``). Summaries are
    read from / saved to the per-recording report cache.
    """
    groups = sites_by_address(Path(recordings_dir))
    if address_id is not None:
        groups = {k: v for k, v in groups.items() if k == address_id}
    if only is not None:
        keep = set(only)
        groups = {k: [e for e in v if e[0].name in keep] for k, v in groups.items()}
        groups = {k: v for k, v in groups.items() if v}
    zone, tz_name, _ = resolve_zone(timezone_name or DEFAULT_SITE_TIMEZONE)
    label_map = report_label_map(label_map_path=label_map_path)
    final_map, _ = apply_report_segmentation_overrides(label_map)
    themes = load_display_theme_map()
    offsets = device_offsets or {}

    results: list[SiteExport] = []
    for aid in sorted(groups):
        entries = groups[aid]
        res = SiteExport(
            address_id=aid,
            recordings=[p.name for p, _ in entries],
            address_label=entries[0][1].get("address_label"),
        )
        results.append(res)
        site, error, warnings = check_site_records(entries)
        res.warnings.extend(warnings)
        if site is None:
            res.error = error
            continue
        res.publish = bool(site["publish"])

        devices: dict[str | None, list[str]] = {}
        for path, _ in entries:
            devices.setdefault(recording_device(path), []).append(path.name)
        if None in devices:
            res.error = f"No device_id found in: {', '.join(devices[None])}."
            continue
        if len(devices) > 1:
            detail = "; ".join(f"{d}: {', '.join(n)}" for d, n in devices.items())
            res.error = (
                f"The recordings come from more than one device ({detail}). "
                "Each device has its own calibration offset; split the measurement."
            )
            continue
        device_id = next(iter(devices))
        offset = float(offsets.get(device_id, default_offset_db))
        wall = mounting_correction_db(site)
        key = settings_fingerprint(
            label_map=final_map, themes=themes, tz_name=tz_name, display_db_offset=offset, wall_db=wall
        )
        parts = [
            load_or_build_partial(
                path,
                key=key,
                events_for=events_for,
                zone=zone,
                label_map=final_map,
                themes=themes,
                display_db_offset=offset + wall,
                growing=is_growing(path),
            )
            for path, _ in entries
        ]
        part = ReportPartial.merged(parts)
        if not part.n:
            res.error = "The recordings hold no readings."
            continue
        seen = {d for d in part.devices if d}
        if seen - {device_id}:
            res.error = (
                f"The recordings contain more than one device ({', '.join(sorted(seen | {device_id}))})."
            )
            continue
        if any(is_growing(p) for p, _ in entries):
            res.warnings.append("A recording is still running; exported what was recorded so far.")

        res.payload = measurement_payload(
            part,
            site=site,
            device_id=device_id,
            calibration_offset_db=offset,
            mounting_correction_db=wall,
            tz_name=tz_name,
            exported_at=exported_at,
        )
    return results


def export_measurements(recordings_dir: Path, out_dir: Path, **kwargs: Any) -> list[SiteExport]:
    """Write ``<address_id>.measurement.json`` for every site (or one) into ``out_dir``.

    Takes the same options as ``build_measurements``.
    """
    results = build_measurements(recordings_dir, **kwargs)
    for res in results:
        if res.payload is not None:
            target = Path(out_dir) / res.file_name
            _write_json(target, res.payload)
            res.path = target
    return results


def measurement_bytes(payload: dict[str, Any]) -> bytes:
    """A measurement document as the file's bytes (same format as written files)."""
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def measurements_zip(results: list[SiteExport]) -> bytes:
    """One zip (in memory) with a ``<address_id>.measurement.json`` per exported site."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for res in results:
            if res.payload is not None:
                zf.writestr(res.file_name, measurement_bytes(res.payload))
    return buf.getvalue()


def summarize(results: list[SiteExport]) -> str:
    """Plain-language summary for the CLI and the dashboard."""
    written = [r for r in results if r.path]
    refused = [r for r in results if r.error]
    lines = [f"{len(written)} site(s) written, {len(refused)} refused."]
    for r in results:
        if r.path:
            tag = "published" if r.publish else "private"
            lines.append(f"  wrote {r.path.name} ({len(r.recordings)} recording(s), {tag})")
        else:
            lines.append(f"  refused {r.address_id}: {r.error}")
        for w in r.warnings:
            lines.append(f"    note: {w}")
    return "\n".join(lines)
