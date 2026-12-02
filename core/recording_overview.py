"""Past-recording overview stats and slim chart series for the Data tab."""

from __future__ import annotations

import bisect
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from core.events import event_recording_id
from core.loudness import DEFAULT_CALIB_OFFSET

# Target chart points when downsampling long recordings.
CHART_MAX_POINTS = 1500
DEFAULT_LOUD_THRESHOLD_LAFMAX = 65.0
DEFAULT_SERIES_WINDOW_S = 120.0


def percentile_nearest(sorted_values: list[float], pct: float) -> float | None:
    """Percentile on a pre-sorted ascending list (nearest-rank)."""
    if not sorted_values:
        return None
    if pct <= 0:
        return float(sorted_values[0])
    if pct >= 100:
        return float(sorted_values[-1])
    # Nearest-rank: index = ceil(p/100 * n) - 1
    n = len(sorted_values)
    rank = max(1, int((pct / 100.0) * n + 0.999999999))
    return float(sorted_values[min(n, rank) - 1])


def loud_disturbance_stats(
    lafmax_values: list[float],
    *,
    threshold: float,
) -> tuple[int, float]:
    """Return (loud_chunk_count, loud_pct)."""
    if not lafmax_values:
        return 0, 0.0
    loud = sum(1 for v in lafmax_values if v >= threshold)
    return loud, round(100.0 * loud / len(lafmax_values), 1)


def slim_event_point(
    event: dict,
    *,
    calib_offset: float = DEFAULT_CALIB_OFFSET,
    display_db_offset: float = 0.0,
) -> dict | None:
    """Project a JSONL event into a chart/detail point.

    ``display_db_offset`` shifts ``dba`` / ``lafmax`` for UI/analysis only
    (does not mutate the underlying event). Gate L90 relative is unchanged.
    """
    created = event.get("created_at")
    if not isinstance(created, str):
        return None

    def _f(key: str) -> float | None:
        raw = event.get(key)
        try:
            return float(raw) if raw is not None else None
        except (TypeError, ValueError):
            return None

    dba = _f("dBA_spl")
    lafmax = _f("LAFmax_dB")
    if display_db_offset:
        if dba is not None:
            dba = round(dba + float(display_db_offset), 1)
        if lafmax is not None:
            lafmax = round(lafmax + float(display_db_offset), 1)

    prep = event.get("yamnet_preprocess")
    l90_rel = None
    gated = False
    gate_open = False
    if isinstance(prep, dict):
        floor = prep.get("ambient_noise_floor_dbfs")
        try:
            if floor is not None:
                l90_rel = round(float(floor) + float(calib_offset), 1)
        except (TypeError, ValueError):
            l90_rel = None
        gated = bool(prep.get("gated"))
        gate_open = bool(prep.get("gate_open"))

    yamnet = event.get("top_label")
    if not isinstance(yamnet, str):
        yamnet = None
    if yamnet == "gated":
        gated = True
        gate_open = False

    clap_status = event.get("clap_status")
    if not isinstance(clap_status, str):
        clap_status = None
    clap_label = event.get("clap_top_label")
    if not isinstance(clap_label, str):
        clap_label = None
    clap_conf = _f("clap_top_confidence")
    yamnet_conf = _f("top_confidence")

    clap_event_seconds: float | None = None
    clap_meta = event.get("clap_meta")
    if isinstance(clap_meta, dict):
        for key in ("event_seconds", "window_seconds"):
            raw_sec = clap_meta.get(key)
            try:
                if raw_sec is not None:
                    clap_event_seconds = float(raw_sec)
                    break
            except (TypeError, ValueError):
                continue

    dasm_status: str | None = None
    dasm_label: str | None = None
    dasm_conf: float | None = None
    dasm_event_seconds: float | None = None
    dasm_labels: list[dict[str, Any]] | None = None
    dasm_raw = event.get("dasm")
    if isinstance(dasm_raw, dict):
        raw_status = dasm_raw.get("status")
        if isinstance(raw_status, str):
            dasm_status = raw_status
        raw_lab = dasm_raw.get("top_label")
        if isinstance(raw_lab, str):
            dasm_label = raw_lab
        try:
            if dasm_raw.get("top_confidence") is not None:
                dasm_conf = float(dasm_raw["top_confidence"])
        except (TypeError, ValueError):
            dasm_conf = None
        try:
            if dasm_raw.get("event_seconds") is not None:
                dasm_event_seconds = float(dasm_raw["event_seconds"])
        except (TypeError, ValueError):
            dasm_event_seconds = None
        raw_labels = dasm_raw.get("labels")
        if isinstance(raw_labels, list) and dasm_status == "triggered":
            # Keep a compact multilabel payload for chart overlays.
            compact: list[dict[str, Any]] = []
            for item in raw_labels:
                if not isinstance(item, dict):
                    continue
                lab = item.get("label")
                if not isinstance(lab, str) or not lab:
                    continue
                entry: dict[str, Any] = {"label": lab}
                try:
                    if item.get("clip_confidence") is not None:
                        entry["clip_confidence"] = float(item["clip_confidence"])
                except (TypeError, ValueError):
                    pass
                spans = item.get("spans")
                if isinstance(spans, list):
                    clean_spans = []
                    for sp in spans:
                        if not isinstance(sp, dict):
                            continue
                        try:
                            clean_spans.append(
                                {
                                    "t0_s": float(sp["t0_s"]),
                                    "t1_s": float(sp["t1_s"]),
                                    "confidence": float(sp.get("confidence", 0.0)),
                                }
                            )
                        except (KeyError, TypeError, ValueError):
                            continue
                    if clean_spans:
                        entry["spans"] = clean_spans
                compact.append(entry)
            if compact:
                dasm_labels = compact

    chunk_index = event.get("chunk_index")
    try:
        chunk_i = int(chunk_index) if chunk_index is not None else None
    except (TypeError, ValueError):
        chunk_i = None

    point: dict[str, Any] = {
        "t": created,
        "chunk_index": chunk_i,
        "dba": dba,
        "lafmax": lafmax,
        "l90_rel": l90_rel,
        "yamnet": yamnet,
        "yamnet_conf": yamnet_conf,
        "gated": gated,
        "gate_open": gate_open,
        "clap_status": clap_status,
        "clap": clap_label,
        "clap_conf": clap_conf,
        "clap_event_seconds": clap_event_seconds,
        "dasm_status": dasm_status,
        "dasm": dasm_label,
        "dasm_conf": dasm_conf,
        "dasm_event_seconds": dasm_event_seconds,
        "dasm_labels": dasm_labels,
    }

    # Compact A-weighted spectrum for chart coloring / Spectrum widget (timbre, not ML labels).
    spectrum = event.get("spectrum")
    if isinstance(spectrum, dict):
        a_metrics = spectrum.get("a")
        if isinstance(a_metrics, dict):
            raw_centroid = a_metrics.get("centroid_hz")
            try:
                if raw_centroid is not None:
                    point["centroid_hz"] = float(raw_centroid)
            except (TypeError, ValueError):
                pass
            energy = a_metrics.get("energy_pct")
            if isinstance(energy, dict):
                bands: dict[str, float] = {}
                for src_key, dest_key in (("low", "dark"), ("mid", "mid"), ("high", "bright")):
                    raw_pct = energy.get(src_key)
                    try:
                        if raw_pct is not None:
                            bands[dest_key] = float(raw_pct)
                    except (TypeError, ValueError):
                        continue
                if bands:
                    point["spectrum_bands"] = bands

    return point


def _point_confidence(point: dict, key: str) -> float | None:
    raw = point.get(key)
    try:
        return float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def yamnet_label_spans(
    points: list[dict],
    *,
    min_confidence: float = 0.0,
) -> list[dict]:
    """Consecutive non-gated same-label runs (for chart brackets).

    Points without ``yamnet_conf`` (older JSONL) are kept so labels still show.
    ``min_confidence`` hides runs whose confidence is known and below the floor.
    """
    out: list[dict] = []
    run_label: str | None = None
    run_start_t: str | None = None
    run_end_t: str | None = None
    run_dba: float | None = None
    run_conf: float | None = None

    def flush() -> None:
        nonlocal run_label, run_start_t, run_end_t, run_dba, run_conf
        if run_label and run_start_t and run_end_t and run_dba is not None:
            span: dict[str, Any] = {
                "t0": run_start_t,
                "t1": run_end_t,
                "dba": run_dba,
                "label": run_label,
            }
            if run_conf is not None:
                span["confidence"] = run_conf
            out.append(span)
        run_label = None
        run_start_t = None
        run_end_t = None
        run_dba = None
        run_conf = None

    for p in points:
        label = p.get("yamnet")
        conf = _point_confidence(p, "yamnet_conf")
        below = conf is not None and conf < float(min_confidence)
        if (
            p.get("gated")
            or not label
            or label == "gated"
            or p.get("dba") is None
            or below
        ):
            flush()
            continue
        if label != run_label:
            flush()
            run_label = str(label)
            run_start_t = p["t"]
            run_end_t = p["t"]
            run_dba = p["dba"]
            run_conf = conf
        else:
            run_end_t = p["t"]
            # Keep first-chunk dBA as the bracket height (stable along the run).
            if run_conf is None and conf is not None:
                run_conf = conf
            elif run_conf is not None and conf is not None:
                run_conf = min(run_conf, conf)
    flush()
    return out


def yamnet_change_markers(
    points: list[dict],
    *,
    min_confidence: float = 0.0,
) -> list[dict]:
    """Start-of-run markers (compat); prefer ``yamnet_label_spans`` for charts."""
    return [
        {"t": s["t0"], "dba": s["dba"], "label": s["label"], **(
            {"confidence": s["confidence"]} if "confidence" in s else {}
        )}
        for s in yamnet_label_spans(points, min_confidence=min_confidence)
    ]


def clap_triggered_markers(
    points: list[dict],
    *,
    min_confidence: float = 0.0,
) -> list[dict]:
    out: list[dict] = []
    for p in points:
        if p.get("clap_status") != "triggered" or not p.get("clap") or p.get("dba") is None:
            continue
        conf = _point_confidence(p, "clap_conf")
        if conf is not None and conf < float(min_confidence):
            continue
        marker: dict[str, Any] = {"t": p["t"], "dba": p["dba"], "label": p["clap"]}
        if conf is not None:
            marker["confidence"] = conf
        secs = p.get("clap_event_seconds")
        try:
            if secs is not None and float(secs) > 0:
                marker["event_seconds"] = float(secs)
        except (TypeError, ValueError):
            pass
        out.append(marker)
    return out


def dasm_triggered_markers(
    points: list[dict],
    *,
    min_confidence: float = 0.0,
) -> list[dict]:
    out: list[dict] = []
    for p in points:
        if p.get("dasm_status") != "triggered" or not p.get("dasm") or p.get("dba") is None:
            continue
        conf = _point_confidence(p, "dasm_conf")
        if conf is not None and conf < float(min_confidence):
            continue
        marker: dict[str, Any] = {"t": p["t"], "dba": p["dba"], "label": p["dasm"]}
        if conf is not None:
            marker["confidence"] = conf
        secs = p.get("dasm_event_seconds")
        try:
            if secs is not None and float(secs) > 0:
                marker["event_seconds"] = float(secs)
        except (TypeError, ValueError):
            pass
        labels = p.get("dasm_labels")
        if isinstance(labels, list):
            marker["labels"] = labels
        out.append(marker)
    return out


def downsample_points(points: list[dict], max_points: int = CHART_MAX_POINTS) -> list[dict]:
    """Bucket points, keeping max dBA / LAFmax per bucket for chart visibility."""
    n = len(points)
    if n <= max_points or max_points < 2:
        return points
    out: list[dict] = []
    for i in range(max_points):
        start = int(i * n / max_points)
        end = int((i + 1) * n / max_points)
        bucket = points[start:end]
        if not bucket:
            continue
        out.append(loudest_point(bucket))
    return out


def loudest_point(bucket: list[dict]) -> dict:
    """Representative point of a bucket: max dBA, LAFmax as tie-breaker."""
    best = bucket[0]
    best_dba = best.get("dba")
    best_laf = best.get("lafmax")
    for p in bucket[1:]:
        dba = p.get("dba")
        laf = p.get("lafmax")
        if dba is not None and (best_dba is None or dba > best_dba):
            best = p
            best_dba = dba
            best_laf = laf
        elif laf is not None and (best_laf is None or laf > (best_laf or -1e9)):
            # Prefer louder LAFmax when dBA tie/missing
            if best_dba is None or dba == best_dba:
                best = p
                best_laf = laf
    return best


def created_at_to_ms(created_at: object) -> float | None:
    """Parse an event/point ``created_at`` string to UTC epoch milliseconds."""
    if not isinstance(created_at, str) or not created_at:
        return None
    raw = created_at.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp() * 1000.0


def slim_points_from_events(
    events: list[dict],
    *,
    calib_offset: float = DEFAULT_CALIB_OFFSET,
    display_db_offset: float = 0.0,
) -> list[dict]:
    """Project events to slim chart points (skip rows without ``created_at``)."""
    out: list[dict] = []
    for event in events:
        slim = slim_event_point(
            event,
            calib_offset=calib_offset,
            display_db_offset=display_db_offset,
        )
        if slim is not None:
            out.append(slim)
    return out


def build_overview_window_series(
    slim_points: list[dict],
    *,
    center_ms: float,
    window_s: float = DEFAULT_SERIES_WINDOW_S,
) -> dict[str, Any]:
    """Return full-resolution slim points for a time window around ``center_ms``."""
    window_s = max(30.0, min(900.0, float(window_s)))
    half_ms = window_s * 500.0
    lo = float(center_ms) - half_ms
    hi = float(center_ms) + half_ms

    # Timestamps in recording order (JSONL is chronological). Missing → +inf so they sort last.
    keys: list[float] = []
    for p in slim_points:
        ms = created_at_to_ms(p.get("t"))
        keys.append(ms if ms is not None else float("inf"))

    start_i = bisect.bisect_left(keys, lo)
    end_i = bisect.bisect_right(keys, hi)
    filtered = [
        p
        for p, ms in zip(slim_points[start_i:end_i], keys[start_i:end_i])
        if ms != float("inf") and lo <= ms <= hi
    ]

    return {
        "ok": True,
        "center_ms": float(center_ms),
        "window_s": window_s,
        "t_min": filtered[0].get("t") if filtered else None,
        "t_max": filtered[-1].get("t") if filtered else None,
        "points": filtered,
        "yamnet_spans": yamnet_label_spans(filtered),
        "yamnet_markers": yamnet_change_markers(filtered),
        "clap_markers": clap_triggered_markers(filtered),
    }


def build_recording_overview(
    events: list[dict],
    *,
    name: str,
    has_wav: bool,
    wav_name: str | None,
    recording_active: bool,
    loud_threshold: float = DEFAULT_LOUD_THRESHOLD_LAFMAX,
    calib_offset: float = DEFAULT_CALIB_OFFSET,
    display_db_offset: float = 0.0,
    audio_duration_s: float | None = None,
    audio_chunk_seconds: float | None = None,
) -> dict[str, Any]:
    """Build overview payload from in-memory events (spectrum ignored).

    Thin wrapper over the streaming ``OverviewAccumulator`` so in-memory and
    cached (Inspect) overviews are computed identically.
    """
    from core.overview_cache import OverviewAccumulator

    acc = OverviewAccumulator(calib_offset=calib_offset)
    for event in events:
        if isinstance(event, dict):
            acc.add_event(event)
    return acc.payload(
        name=name,
        has_wav=has_wav,
        wav_name=wav_name,
        recording_active=recording_active,
        loud_threshold=loud_threshold,
        display_db_offset=display_db_offset,
        audio_duration_s=audio_duration_s,
        audio_chunk_seconds=audio_chunk_seconds,
    )
