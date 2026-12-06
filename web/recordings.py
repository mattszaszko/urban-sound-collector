"""Recording files: listing, safe paths, Inspect overviews, report streaming, delete."""


from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from fastapi import Request

from core.audio_constants import (
    CAPTURE_CHUNK_SAMPLES,
    CAPTURE_SAMPLE_RATE,
)
from core.audio_writer import (
    ensure_flac_seekable,
    read_flac_total_samples,
    sibling_audio_path,
)
from core.jsonfast import loads as fast_json_loads
from core.label_summary import summary_path as label_summary_path
from core.overview_cache import (
    OverviewStore,
    overview_path,
    read_window,
)
from core.overview_cache import (
    load_cache as load_overview_cache,
)
from core.report.cache import build_report_for_files, report_cache_path
from core.report.export import (
    SiteExport,
    build_measurements,
    measurement_bytes,
    measurements_zip,
)
from core.report.stats import LevelHist
from core.report.timeutil import resolve_zone, to_local
from core.site import (
    common_site,
    delete_site,
    load_site,
    mounting_correction_db,
    save_site,
    short_label,
    site_path,
    validate_site,
)
from web import config
from web.collector import (
    _active_output_path,
    _detect_heavy_ml_in_jsonl,
    _parse_event_time,
    _read_jsonl_event,
)

logger = logging.getLogger("noiserisk.web")


def _format_duration(seconds: float | int | None) -> str | None:
    """Human duration: minutes; hours + minutes; or days + hours + minutes."""
    if seconds is None:
        return None
    try:
        total = int(round(float(seconds)))
    except (TypeError, ValueError):
        return None
    if total < 0:
        return None
    if total < 60:
        return "< 1 min" if total > 0 else "0 min"
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts: list[str] = []
    if days:
        parts.append(f"{days} d")
    if hours or days:
        parts.append(f"{hours} h")
    parts.append(f"{minutes} min")
    return " ".join(parts)


def _jsonl_list_stats(path: Path) -> tuple[int, datetime | None, datetime | None]:
    """Return (event_count, first_created_at, last_created_at) cheaply.

    Reads only the first and last JSONL records (not the full file). Event count
    prefers ``chunk_index + 1`` from the last record; falls back to a binary
    newline count when that field is missing.
    """
    first_event = _read_jsonl_event(path, last=False)
    last_event = _read_jsonl_event(path, last=True)
    first_at = _parse_event_time(first_event.get("created_at")) if first_event else None
    last_at = _parse_event_time(last_event.get("created_at")) if last_event else None

    lines = 0
    if last_event is not None:
        raw_idx = last_event.get("chunk_index")
        try:
            if raw_idx is not None:
                lines = int(raw_idx) + 1
        except (TypeError, ValueError):
            lines = 0
    if lines <= 0:
        try:
            with path.open("rb") as f:
                lines = sum(1 for ln in f if ln.strip())
        except OSError:
            lines = 0
    return lines, first_at, last_at


def _list_recordings() -> list[dict]:
    """Return past JSONL recordings sorted newest first."""
    config.RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    zone, _, _ = resolve_zone(config.SITE_TIMEZONE)
    recordings = []
    for p in sorted(config.RECORDINGS_DIR.glob("*.jsonl"), key=lambda x: x.stat().st_mtime, reverse=True):
        size = p.stat().st_size
        lines, first_at, last_at = _jsonl_list_stats(p) if size > 0 else (0, None, None)
        heavy_ml = _detect_heavy_ml_in_jsonl(p) if size > 0 else "off"

        duration_s = None
        if first_at is not None and last_at is not None:
            duration_s = max(0, int((last_at - first_at).total_seconds()))
            # Single-chunk files: treat as ~1 s rather than 0.
            if duration_s == 0 and lines >= 1:
                duration_s = 1

        if first_at is not None:
            local = to_local(first_at, zone)
            started_label = local.strftime("%Y-%m-%d %H:%M")
            # Include short zone abbrev when available (CET/CEST).
            tz_name = local.tzname() or config.SITE_TIMEZONE
            started_display = f"{started_label} {tz_name}"
        else:
            # Fallback: file mtime in site timezone.
            mtime_utc = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
            local = to_local(mtime_utc, zone)
            tz_name = local.tzname() or config.SITE_TIMEZONE
            started_display = f"{local.strftime('%Y-%m-%d %H:%M')} {tz_name}"

        audio_path = sibling_audio_path(p)
        has_audio = audio_path is not None
        audio_size = audio_path.stat().st_size if has_audio else 0
        audio_format = (
            audio_path.suffix.lower().lstrip(".") if has_audio and audio_path else None
        )
        if first_at is not None:
            started_ts = int(first_at.timestamp())
        else:
            started_ts = int(p.stat().st_mtime)
        entry: dict = {
            "name": p.name,
            "size_bytes": int(size),
            "size_label": _format_bytes(size),
            "lines": lines,
            "started_ts": started_ts,
            "started_display": started_display,
            "duration_s": int(duration_s) if duration_s is not None else None,
            "duration_label": _format_duration(duration_s),
            "heavy_ml": heavy_ml,
            "has_audio": has_audio,
            "audio_name": audio_path.name if has_audio and audio_path else None,
            "audio_format": audio_format,
            "audio_size_bytes": int(audio_size) if has_audio else 0,
            "audio_size_label": _format_bytes(audio_size) if has_audio else None,
            # Legacy keys kept for older UI/clients.
            "has_wav": has_audio,
            "wav_name": audio_path.name if has_audio and audio_path else None,
            "wav_size_label": _format_bytes(audio_size) if has_audio else None,
        }
        site = load_site(p)
        entry["site"] = site
        entry["site_label"] = short_label(site)
        recordings.append(entry)
    return recordings


def _format_bytes(n: int) -> str:
    """Human-readable byte size (binary units)."""
    size = float(max(0, int(n)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} TB"


def _disk_usage_summary(path: Path | None = None) -> dict:
    """Return free/total disk stats for the filesystem holding ``path``."""
    target = path or config.RECORDINGS_DIR
    try:
        target.mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(target)
    except OSError:
        return {
            "ok": False,
            "free_bytes": 0,
            "total_bytes": 0,
            "used_bytes": 0,
            "free_pct": 0.0,
            "free_label": "—",
            "total_label": "—",
            "line": "Disk space unavailable",
            "level": "unknown",
        }

    free_pct = (100.0 * usage.free / usage.total) if usage.total else 0.0
    # Warn when free space is getting tight for WAV (~330 MB/h) + JSONL.
    if usage.free < 1 * 1024**3 or free_pct < 10.0:
        level = "critical"
    elif usage.free < 4 * 1024**3 or free_pct < 20.0:
        level = "warn"
    else:
        level = "ok"

    free_label = _format_bytes(usage.free)
    total_label = _format_bytes(usage.total)
    return {
        "ok": True,
        "free_bytes": int(usage.free),
        "total_bytes": int(usage.total),
        "used_bytes": int(usage.used),
        "free_pct": round(free_pct, 1),
        "free_label": free_label,
        "total_label": total_label,
        "line": f"{free_label} free of {total_label} ({free_pct:.0f}%)",
        "level": level,
    }


def _safe_recordings_path(filename: str) -> Path | None:
    """Resolve a basename under RECORDINGS_DIR, or None if unsafe/missing parent guard."""
    if not filename or "/" in filename or "\\" in filename or filename in {".", ".."}:
        return None
    path = (config.RECORDINGS_DIR / filename).resolve()
    if not str(path).startswith(str(config.RECORDINGS_DIR.resolve())):
        return None
    return path


# Inspect overviews are built by streaming the JSONL once and cached next to the
# recording (``<name>.overview.json``); see core/overview_cache.py.
# Two build slots so a user's Inspect never waits behind the startup backfill.
OVERVIEW_STORE = OverviewStore(max_parallel_builds=2)
# Above this many unparsed bytes the overview is built in a background thread and
# the browser polls for progress (a first build of a multi-day file takes minutes
# on a Pi, longer than the Cloudflare tunnel's ~100 s request timeout).
OVERVIEW_BACKGROUND_BYTES = 20_000_000
_overview_jobs: set[str] = set()
_overview_jobs_lock = threading.Lock()


def _is_active_recording(path: Path) -> bool:
    active = _active_output_path()
    return active is not None and path.resolve() == active


def _start_overview_job(path: Path) -> None:
    key = str(path.resolve())
    with _overview_jobs_lock:
        if key in _overview_jobs:
            return
        _overview_jobs.add(key)

    def _run() -> None:
        try:
            OVERVIEW_STORE.ensure(path, growing=_is_active_recording(path))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Overview build failed for %s: %s", path.name, exc)
        finally:
            with _overview_jobs_lock:
                _overview_jobs.discard(key)

    threading.Thread(target=_run, name=f"overview-{path.name}", daemon=True).start()


def _overview_building_payload(path: Path) -> dict | None:
    """If ``path`` needs a long (re)build, start it and return a progress payload."""
    key = str(path.resolve())
    with _overview_jobs_lock:
        running = key in _overview_jobs
    if not running and OVERVIEW_STORE.pending_bytes(path) <= OVERVIEW_BACKGROUND_BYTES:
        return None
    _start_overview_job(path)
    prog = OVERVIEW_STORE.progress(path) or {}
    total = prog.get("total_bytes") or path.stat().st_size
    return {
        "ok": False,
        "building": True,
        "progress": prog.get("fraction", 0.0),
        "total_bytes": total,
        "message": "Preparing the overview for this long recording (first time only)…",
    }


def _wall_db(path: Path) -> float:
    """The recording's wall correction (−3 dB when its site says façade, else 0)."""
    return mounting_correction_db(load_site(path))


def _recording_overview_payload(path: Path, *, loud_threshold: float) -> dict:
    audio_path = sibling_audio_path(path)
    has_audio = audio_path is not None
    recording_active = _is_active_recording(path)
    acc = OVERVIEW_STORE.ensure(path, growing=recording_active)
    chunk_seconds = float(CAPTURE_CHUNK_SAMPLES) / float(CAPTURE_SAMPLE_RATE)
    audio_duration_s = None
    if has_audio and audio_path is not None and audio_path.suffix.lower() == ".flac":
        fallback = acc.chunks * int(CAPTURE_CHUNK_SAMPLES) if acc.chunks else None
        ensure_flac_seekable(audio_path, fallback_samples=fallback)
        total = read_flac_total_samples(audio_path)
        if total is not None and total > 0:
            audio_duration_s = float(total) / float(CAPTURE_SAMPLE_RATE)
    if audio_duration_s is None and has_audio and acc.chunks:
        audio_duration_s = float(acc.chunks) * chunk_seconds
    calibration, wall = float(config.DISPLAY_DB_OFFSET), _wall_db(path)
    payload = acc.payload(
        name=path.name,
        has_wav=has_audio,
        wav_name=audio_path.name if has_audio and audio_path else None,
        recording_active=recording_active,
        loud_threshold=loud_threshold,
        display_db_offset=calibration + wall,
        audio_duration_s=audio_duration_s,
        audio_chunk_seconds=chunk_seconds,
    )
    # Levels include both; report them apart for the status line.
    payload["display_db_offset"] = calibration
    payload["mounting_correction_db"] = wall
    return payload


def _recording_overview_series_payload(
    path: Path,
    *,
    center_ms: float,
    window_s: float,
) -> dict:
    acc = OVERVIEW_STORE.ensure(path, growing=_is_active_recording(path))
    wall = _wall_db(path)
    payload = read_window(
        path,
        acc,
        center_ms=center_ms,
        window_s=window_s,
        display_db_offset=float(config.DISPLAY_DB_OFFSET) + wall,
    )
    payload["display_db_offset"] = float(config.DISPLAY_DB_OFFSET)
    payload["mounting_correction_db"] = wall
    return payload


# Fields required for report aggregation (spectrum etc. are dropped to save RAM).
_REPORT_EVENT_KEYS = (
    "created_at",
    "device_id",
    "dBA_spl",
    "LAFmax_dB",
    "top_label",
    "top_confidence",
    "clap_status",
)


def _slim_event_for_report(event: dict) -> dict:
    """Keep only fields needed by dashboard aggregation."""
    out = {k: event[k] for k in _REPORT_EVENT_KEYS if k in event}
    prep = event.get("yamnet_preprocess")
    if isinstance(prep, dict) and "gated" in prep:
        out["yamnet_preprocess"] = {"gated": bool(prep.get("gated"))}
    return out


def _iter_jsonl_events_for_report(path: Path) -> list[dict]:
    """Load JSONL events for reports without bulky spectrum / CLAP payloads."""
    return list(_stream_report_events(path))


class _ReportCancelled(Exception):
    """The browser went away; stop reading so the Pi isn't busy for nothing."""


def _stream_report_events(
    path: Path,
    *,
    on_bytes: Any = None,
    cancel: threading.Event | None = None,
) -> Iterator[dict]:
    """Yield slim report events one line at a time (nothing is kept here)."""
    pending = 0
    with path.open("rb") as f:
        for n, line in enumerate(f):
            pending += len(line)
            if n % 2000 == 0:
                if on_bytes is not None:
                    on_bytes(pending)
                    pending = 0
                if cancel is not None and cancel.is_set():
                    raise _ReportCancelled()
            text = line.strip()
            if not text:
                continue
            try:
                raw = fast_json_loads(text)
            except ValueError:
                continue
            if isinstance(raw, dict):
                yield _slim_event_for_report(raw)
    if on_bytes is not None and pending:
        on_bytes(pending)


def _report_error_payload(
    *,
    code: str,
    message: str,
    **extra: object,
) -> dict:
    return {
        "stage": "error",
        "ok": False,
        "code": code,
        "error": message,
        **extra,
    }


def _selection_l90_from_overviews(paths: list[Path], display_offset: float) -> float | None:
    """Selection L90 for the "L90 + offset" event mode, from the Inspect caches
    (so recordings aren't read just to find their quiet level). Each recording's
    levels are shifted by its own wall correction first, as in the report."""
    hist = LevelHist()
    for path in paths:
        acc = OVERVIEW_STORE.ensure(path, growing=_is_active_recording(path))
        shift = int(round(_wall_db(path) * 10.0))
        for tenth, count in acc.dba_hist.items():
            key = int(tenth) + shift
            hist.counts[key] = hist.counts.get(key, 0) + int(count)
            hist.n += int(count)
    raw = hist.percentile(10)
    return round(raw + display_offset, 1) if raw is not None else None


# Seconds between progress lines while a report builds (keeps the tunnel alive).
REPORT_HEARTBEAT_S = 3.0


def _report_site_label(paths: list[Path]) -> str | None:
    """The shared site's address when all recordings have one, else the SITE_LABEL setting."""
    site = common_site([load_site(p) for p in paths])
    if site:
        return site["address_label"]
    return config.SITE_LABEL or None


def set_recording_sites(names: list[str], raw_site: Any) -> dict[str, Any]:
    """Save one site for several recordings, or remove it when ``raw_site`` is None.

    Validates the site once, then every file name, before writing anything.
    Raises SiteError for a bad site; returns {"ok": False, ...} for bad file names.
    """
    site = validate_site(raw_site) if raw_site is not None else None
    paths: list[Path] = []
    for name in names:
        path = _safe_recordings_path(name) if name.lower().endswith(".jsonl") else None
        if path is None or not path.is_file():
            return {"ok": False, "error": "not_found", "message": f"Recording not found: {name}"}
        paths.append(path)
    for path in paths:
        if site is None:
            delete_site(path)
        else:
            save_site(path, site)
    return {"ok": True, "updated": [p.name for p in paths], "site": site}


# Heartbeat while a map export is prepared (keeps the Cloudflare tunnel alive).
MEASUREMENT_HEARTBEAT_S = 3.0
MAX_EXPORT_FILES = 500


def measurement_selection(raw: Any) -> list[str] | None:
    """Recording names from ``{"files": [...]}``: None = all recordings with a site.

    Raises ValueError for a bad list or a name that isn't a recording on disk.
    """
    if raw is None or raw == []:
        return None
    if not isinstance(raw, list) or len(raw) > MAX_EXPORT_FILES:
        raise ValueError(f"Select at most {MAX_EXPORT_FILES} recordings.")
    names: list[str] = []
    for name in raw:
        path = (
            _safe_recordings_path(name)
            if isinstance(name, str) and name.lower().endswith(".jsonl")
            else None
        )
        if path is None or not path.is_file():
            raise ValueError(f"Recording not found: {name}")
        names.append(path.name)
    return names


def build_measurement_sites(names: list[str] | None) -> list[SiteExport]:
    """Measurement documents per site, in memory (blocking; run in a thread)."""
    return build_measurements(
        config.RECORDINGS_DIR,
        only=names,
        default_offset_db=float(config.DISPLAY_DB_OFFSET),
        timezone_name=config.SITE_TIMEZONE,
        events_for=_stream_report_events,
        is_growing=_is_active_recording,
    )


def measurement_preview_payload(results: list[SiteExport]) -> dict[str, Any]:
    """What the download will hold: sites, their recordings, refusals with reasons."""
    ok = [r for r in results if r.payload is not None]
    if len(ok) == 1:
        file_name = ok[0].file_name
    elif ok:
        file_name = measurement_zip_name()
    else:
        file_name = None
    return {
        "ok": True,
        "exportable": len(ok),
        "refused": sum(1 for r in results if r.error),
        "file_name": file_name,
        # One file per address: different addresses are never merged.
        "sites": [
            {
                **{k: v for k, v in r.to_dict().items() if k != "file"},
                "file_name": r.file_name if r.payload is not None else None,
            }
            for r in results
        ],
    }


def measurement_zip_name() -> str:
    zone, _, _ = resolve_zone(config.SITE_TIMEZONE)
    return f"measurements-{datetime.now(zone).strftime('%Y-%m-%d')}.zip"


def measurement_preview_ndjson(names: list[str] | None) -> Iterator[str]:
    """Build (and cache) the selected sites' summaries with progress lines, then the preview.

    The first build of a long recording can take minutes on a Pi; the progress
    lines keep the tunnel open, and the download afterwards reads the caches.
    """

    def _line(obj: dict) -> str:
        return json.dumps(obj, ensure_ascii=False) + "\n"

    result: dict[str, Any] = {}

    def _work() -> None:
        try:
            result["sites"] = build_measurement_sites(names)
        except Exception as exc:  # noqa: BLE001
            result["error"] = exc

    worker = threading.Thread(target=_work, name="measurement-export", daemon=True)
    started = time.monotonic()
    worker.start()
    yield _line({"stage": "start", "ok": True, "message": "Preparing the export…"})
    while True:
        worker.join(timeout=MEASUREMENT_HEARTBEAT_S)
        if not worker.is_alive():
            break
        elapsed = int(time.monotonic() - started)
        yield _line({"stage": "working", "ok": True, "message": f"Preparing the export… {elapsed} s"})
    if "error" in result:
        logger.warning("Measurement export failed: %s", result["error"])
        yield _line(
            _report_error_payload(code="export_failed", message=f"The export failed: {result['error']}")
        )
        return
    yield _line({"stage": "done", **measurement_preview_payload(result["sites"])})


def measurement_download(names: list[str] | None) -> tuple[bytes, str, str] | dict[str, Any]:
    """The download (bytes, file name, media type), or the preview when nothing can be exported."""
    results = build_measurement_sites(names)
    ok = [r for r in results if r.payload is not None]
    if not ok:
        return measurement_preview_payload(results)
    if len(ok) == 1:
        return measurement_bytes(ok[0].payload or {}), ok[0].file_name, "application/json"
    return measurements_zip(ok), measurement_zip_name(), "application/zip"


def _build_report_ndjson(
    files: list[str],
    *,
    min_confidence: float | None,
    min_event_chunks: int | None = None,
    max_gap_chunks: int | None = None,
    threshold_mode: str | None = None,
    threshold_db: float | None = None,
    l90_offset_db: float | None = None,
    rolling_offset_db: float | None = None,
    split_dip_db: float | None = None,
) -> Iterator[str]:
    """Yield NDJSON progress lines, then a final done/error object."""

    def _line(obj: dict) -> str:
        return json.dumps(obj, ensure_ascii=False) + "\n"

    total = len(files)
    yield _line(
        {
            "stage": "start",
            "ok": True,
            "message": f"Preparing report for {total} recording(s)…",
            "total": total,
        }
    )

    # Validate every file first, then stream them straight into the aggregator from a
    # worker thread while this generator sends a progress line every few seconds.
    # Nothing holds whole files in memory, and the browser/tunnel never sits idle.
    paths: list[Path] = []
    total_bytes = 0
    try:
        for name in files:
            path = _safe_recordings_path(name)
            if path is None or not path.exists() or not path.is_file():
                yield _line(
                    _report_error_payload(
                        code="not_found",
                        message=f"Recording not found: {name}",
                        file=name,
                    )
                )
                return
            try:
                total_bytes += path.stat().st_size
            except OSError as exc:
                yield _line(
                    _report_error_payload(
                        code="io_error",
                        message=f"Could not read {name}: {exc}",
                        file=name,
                    )
                )
                return
            paths.append(path)

        progress = {"read": 0, "file": "", "index": 0}
        progress_lock = threading.Lock()
        cancel = threading.Event()
        result: dict[str, Any] = {}

        def _on_bytes(n: int) -> None:
            with progress_lock:
                progress["read"] += n

        def _events_for(index: int, path: Path) -> Iterator[dict]:
            with progress_lock:
                progress["file"] = path.name
                progress["index"] = index
            yield from _stream_report_events(path, on_bytes=_on_bytes, cancel=cancel)

        index_of = {path: i for i, path in enumerate(paths, start=1)}

        def _on_cached(path: Path) -> None:
            # A saved summary was used: count the file as read straight away.
            with progress_lock:
                progress["read"] += path.stat().st_size
                progress["file"] = path.name
                progress["index"] = index_of[path]

        def _work() -> None:
            try:
                result["payload"] = build_report_for_files(
                    paths,
                    events_for=lambda path: _events_for(index_of[path], path),
                    is_growing=_is_active_recording,
                    on_cached=_on_cached,
                    selection_l90_for=_selection_l90_from_overviews,
                    timezone_name=config.SITE_TIMEZONE,
                    site_label=_report_site_label(paths),
                    min_confidence=min_confidence,
                    min_event_chunks=min_event_chunks,
                    max_gap_chunks=max_gap_chunks,
                    threshold_mode=threshold_mode,
                    threshold_db=threshold_db,
                    l90_offset_db=l90_offset_db,
                    rolling_offset_db=rolling_offset_db,
                    split_dip_db=split_dip_db,
                    display_db_offset=float(config.DISPLAY_DB_OFFSET),
                    mounting_correction_for=lambda p: mounting_correction_db(load_site(p)),
                )
            except _ReportCancelled:
                result["cancelled"] = True
            except MemoryError:
                result["oom"] = True
            except Exception as exc:  # noqa: BLE001
                result["error"] = exc

        worker = threading.Thread(target=_work, name="report-build", daemon=True)
        started = time.monotonic()
        worker.start()
        try:
            while True:
                worker.join(timeout=REPORT_HEARTBEAT_S)
                if not worker.is_alive():
                    break
                with progress_lock:
                    read, fname, idx = progress["read"], progress["file"], progress["index"]
                elapsed = int(time.monotonic() - started)
                if read < total_bytes:
                    pct = int(100 * read / total_bytes) if total_bytes else 0
                    msg = (
                        f"Reading {fname} ({idx}/{total}) · {pct}% of "
                        f"{_format_bytes(total_bytes)} · {elapsed} s"
                    )
                    stage = "loading"
                else:
                    msg = f"Computing levels, events and categories… {elapsed} s"
                    stage = "aggregating"
                yield _line(
                    {
                        "stage": stage,
                        "ok": True,
                        "message": msg,
                        "bytes_read": read,
                        "bytes_total": total_bytes,
                    }
                )
        finally:
            # Runs when the browser disconnects (generator closed) or on error.
            if worker.is_alive():
                cancel.set()

        if result.get("oom"):
            yield _line(
                _report_error_payload(
                    code="oom",
                    message=(
                        "The Pi ran out of memory while building the report. "
                        "Select fewer/shorter files and try again."
                    ),
                )
            )
            return
        if "error" in result:
            yield _line(
                _report_error_payload(
                    code="aggregate_failed",
                    message=f"Report aggregation failed: {result['error']}",
                )
            )
            return
        payload = result.get("payload") or {}

        if not payload.get("ok", True):
            yield _line(
                _report_error_payload(
                    code="aggregate_failed",
                    message=str(payload.get("error") or "Report aggregation failed"),
                )
            )
            return

        yield _line(
            {
                "stage": "done",
                "ok": True,
                "message": "Report ready",
                "report": payload,
            }
        )
    except MemoryError:
        yield _line(
            _report_error_payload(
                code="oom",
                message=(
                    "The Pi ran out of memory while building the report. "
                    "Select fewer/shorter files and try again."
                ),
            )
        )
    except Exception as exc:  # noqa: BLE001
        yield _line(
            _report_error_payload(
                code="internal",
                message=f"Unexpected error while building report: {exc}",
            )
        )


# ---------------------------------------------------------------------------
# File download
# ---------------------------------------------------------------------------

def _query_flag(request: Request, name: str, *, default: bool = True) -> bool:
    """Parse a boolean query flag (1/true/yes/on vs 0/false/no/off)."""
    raw = request.query_params.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _repair_flac_if_needed(path: Path) -> None:
    total = read_flac_total_samples(path)
    if total is not None and total > 0:
        return
    jsonl_sibling = path.with_suffix(".jsonl")
    fallback = None
    if jsonl_sibling.is_file():
        try:
            cached = load_overview_cache(jsonl_sibling)
            if cached is not None and cached.processed_offset == jsonl_sibling.stat().st_size:
                n_lines = cached.chunks
            else:
                with jsonl_sibling.open("rb") as f:
                    n_lines = sum(1 for line in f if line.strip())
            if n_lines > 0:
                fallback = int(n_lines) * int(CAPTURE_CHUNK_SAMPLES)
        except OSError:
            fallback = None
    ensure_flac_seekable(path, fallback_samples=fallback)


def _delete_recording_by_name(filename: str) -> dict[str, str]:
    """Delete a JSONL (+ sibling FLAC/WAV). Returns {name, status} or {name, status, error}."""
    name = (filename or "").strip()
    if not name.lower().endswith(".jsonl"):
        return {"name": name, "status": "error", "error": "bad_request"}
    path = _safe_recordings_path(name)
    if path is None:
        return {"name": name, "status": "error", "error": "bad_request"}
    if not path.exists() or not path.is_file():
        return {"name": name, "status": "error", "error": "not_found"}

    active = _active_output_path()
    if active is not None and path.resolve() == active:
        return {"name": name, "status": "error", "error": "recording_in_use"}

    audio_path = sibling_audio_path(path)
    # Also clean up the other extension if both somehow exist, and the label summary.
    extras = [
        path.with_suffix(".flac"),
        path.with_suffix(".wav"),
        label_summary_path(path),
        overview_path(path),
        report_cache_path(path),
        site_path(path),
    ]
    OVERVIEW_STORE.forget(path)
    try:
        path.unlink()
        deleted: set[Path] = set()
        if audio_path is not None and audio_path.is_file():
            audio_path.unlink()
            deleted.add(audio_path.resolve())
        for extra in extras:
            try:
                resolved = extra.resolve()
            except OSError:
                continue
            if resolved in deleted:
                continue
            if extra.is_file():
                extra.unlink()
    except OSError:
        return {"name": name, "status": "error", "error": "bad_request"}
    return {"name": name, "status": "deleted"}
