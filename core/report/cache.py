"""Per-recording report summaries cached next to each recording.

``<name>.report.json`` holds the ``ReportPartial`` of one recording for one set
of report settings (label map incl. local label edits, event options, time
zone, display offset and the YAMNet theme catalog). A report then only reads
recordings whose summary is missing or stale; repeat reports, and multi-week
selections, merge small summaries instead of re-reading gigabytes.

A summary is stale when the recording changed size or its first bytes differ
(replaced file), or when the settings fingerprint differs. The recording that
is still being written is never cached.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable

from core.report.aggregate import (
    apply_report_segmentation_overrides,
    effective_threshold_mode,
    report_from_partials,
    report_label_map,
)
from core.report.partial import PARTIAL_VERSION, ReportPartial
from core.report.timeutil import DEFAULT_SITE_TIMEZONE, resolve_zone
from core.report.votes import load_display_theme_map

# Bump when report logic changes in a way that affects cached summaries.
REPORT_LOGIC_VERSION = 3  # 3: night peak moments last 30 s from their start
SUFFIX = ".report.json"
HEAD_BYTES = 4096


def report_cache_path(jsonl_path: Path) -> Path:
    return jsonl_path.with_name(jsonl_path.stem + SUFFIX)


def _head_hash(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.sha1(f.read(HEAD_BYTES)).hexdigest()


def settings_fingerprint(
    *,
    label_map: dict[str, Any],
    themes: dict[str, str],
    tz_name: str,
    display_db_offset: float,
    wall_db: float = 0.0,
) -> str:
    blob = json.dumps(
        {
            "logic": REPORT_LOGIC_VERSION,
            "partial": PARTIAL_VERSION,
            "label_map": label_map,
            "themes": themes,
            "tz": tz_name,
            "offset": round(float(display_db_offset or 0.0), 3),
            "wall": round(float(wall_db or 0.0), 3),
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def load_cached_partial(jsonl_path: Path, key: str) -> ReportPartial | None:
    target = report_cache_path(jsonl_path)
    if not target.is_file():
        return None
    try:
        with target.open(encoding="utf-8") as f:
            data = json.load(f)
        if data.get("key") != key:
            return None
        if int(data.get("source_size", -1)) != jsonl_path.stat().st_size:
            return None
        if data.get("head_hash") != _head_hash(jsonl_path):
            return None
        return ReportPartial.from_dict(data["partial"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_cached_partial(jsonl_path: Path, key: str, part: ReportPartial, *, source_size: int) -> None:
    target = report_cache_path(jsonl_path)
    payload = {
        "key": key,
        "source_size": int(source_size),
        "head_hash": _head_hash(jsonl_path),
        "partial": part.to_dict(),
    }
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_or_build_partial(
    path: Path,
    *,
    key: str,
    events_for: Callable[[Path], Iterable[dict]],
    zone: Any,
    label_map: dict[str, Any],
    themes: dict[str, str],
    display_db_offset: float,
    growing: bool = False,
    on_cached: Callable[[Path], None] | None = None,
) -> ReportPartial:
    """The recording's cached summary when it is fresh, else read it (and save the summary)."""
    part = None if growing else load_cached_partial(path, key)
    if part is not None:
        if on_cached is not None:
            on_cached(path)
        return part
    size_before = path.stat().st_size
    part = ReportPartial.from_events(
        path.name,
        events_for(path),
        zone=zone,
        label_map=label_map,
        themes=themes,
        display_db_offset=display_db_offset,
    )
    if not growing and path.stat().st_size == size_before:
        try:
            save_cached_partial(path, key, part, source_size=size_before)
        except OSError:
            pass
    return part


def build_report_for_files(
    files: list[Path],
    *,
    events_for: Callable[[Path], Iterable[dict]],
    is_growing: Callable[[Path], bool] = lambda p: False,
    on_cached: Callable[[Path], None] | None = None,
    selection_l90_for: Callable[[list[Path], float], float | None] | None = None,
    timezone_name: str | None = None,
    site_label: str | None = None,
    label_map_path: str | None = None,
    min_confidence: float | None = None,
    min_event_chunks: int | None = None,
    max_gap_chunks: int | None = None,
    threshold_mode: str | None = None,
    threshold_db: float | None = None,
    l90_offset_db: float | None = None,
    rolling_offset_db: float | None = None,
    split_dip_db: float | None = None,
    display_db_offset: float = 0.0,
    mounting_correction_for: Callable[[Path], float] | None = None,
) -> dict[str, Any]:
    """Like ``build_dashboard_report``, but reads each recording only when its
    cached summary is missing or stale (and saves the new one).

    ``events_for(path)`` yields that recording's events (the web UI streams
    them with progress and cancellation). ``selection_l90_for(paths, offset)``
    supplies the selection's L90 for the "selection L90 + offset" mode, e.g.
    from the Inspect overview caches, so files aren't read just for that.
    ``mounting_correction_for(path)`` gives each recording's wall correction
    (−3 dB on the façade), added to every reading like the calibration offset.
    """
    zone, tz_name, tz_warning = resolve_zone(timezone_name or DEFAULT_SITE_TIMEZONE)
    label_map = report_label_map(label_map_path=label_map_path, min_confidence=min_confidence)
    themes = load_display_theme_map()

    selection_l90_db = None
    if effective_threshold_mode(label_map, threshold_mode) == "l90_offset" and selection_l90_for:
        selection_l90_db = selection_l90_for(files, float(display_db_offset or 0.0))
    final_map, seg_meta = apply_report_segmentation_overrides(
        label_map,
        min_event_chunks=min_event_chunks,
        max_gap_chunks=max_gap_chunks,
        threshold_mode=threshold_mode,
        threshold_db=threshold_db,
        l90_offset_db=l90_offset_db,
        rolling_offset_db=rolling_offset_db,
        split_dip_db=split_dip_db,
        selection_l90_db=selection_l90_db,
    )
    walls = {
        path: float(mounting_correction_for(path)) if mounting_correction_for else 0.0
        for path in files
    }
    parts = [
        load_or_build_partial(
            path,
            key=settings_fingerprint(
                label_map=final_map,
                themes=themes,
                tz_name=tz_name,
                display_db_offset=display_db_offset,
                wall_db=walls[path],
            ),
            events_for=events_for,
            zone=zone,
            label_map=final_map,
            themes=themes,
            display_db_offset=float(display_db_offset or 0.0) + walls[path],
            growing=is_growing(path),
            on_cached=on_cached,
        )
        for path in files
    ]

    payload = report_from_partials(
        parts,
        label_map=final_map,
        tz_name=tz_name,
        tz_warning=tz_warning,
        site_label=site_label,
        seg_meta=seg_meta,
        display_db_offset=display_db_offset,
    )
    corrected = [w for w in walls.values() if w]
    if corrected and isinstance(payload.get("meta"), dict):
        # "Corrected for the wall" line in the report header.
        payload["meta"]["mounting_correction"] = {
            "db": corrected[0],
            "recordings": len(corrected),
            "total": len(files),
        }
    return payload
