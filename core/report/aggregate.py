"""Build three-zone dashboard report payload from JSONL events."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Iterable

from core.audio_constants import YAMNET_CHUNK_DURATION_SECONDS
from core.recording_overview import percentile_nearest
from core.report.copy import build_takeaway
from core.report.macros import label_to_macro
from core.report.partial import ReportPartial
from core.report.periods import (
    NIGHT_HOURS,
    PERIOD_DAY,
    PERIOD_EVENING,
    PERIOD_NIGHT,
    period_for_hour,
)
from core.report.segment import (
    DEFAULT_MAX_EVENT_CHUNKS,
    DEFAULT_ROLLING_OFFSET_DB,
    DEFAULT_ROLLING_WINDOW_S,
    DEFAULT_SPLIT_DIP_DB,
    DEFAULT_THRESHOLD_MODE,
    AcousticChunk,
    AcousticEvent,
    energetic_leq,
    iter_chunks,
    relabel_rules,
)
from core.report.stats import LevelHist
from core.report.timeutil import (
    DEFAULT_SITE_TIMEZONE,
    format_local,
    resolve_zone,
)
from core.report.votes import MACRO_UNCLASSIFIED, load_display_theme_map, load_label_map

QUIET_BACKGROUND = "Quiet background"
# Kept for older imports; the category was renamed.
RELATIVE_SILENCE = QUIET_BACKGROUND
UNIDENTIFIED_LABEL = "Unidentified sound"
DEFAULT_ACTIVE_DBA_THRESHOLD = 45.0
DEFAULT_L90_OFFSET_DB = 5.0
# Chronological hour charts: drop buckets with less than half an hour of chunks
# (avoids a few trailing seconds reading like a full noisy hour).
MIN_HOUR_COVERAGE_SECONDS = 30 * 60


def leq_context(leq_db: float | None) -> str:
    """Map an A-weighted level (typically L50) to a layperson anchor band."""
    if leq_db is None:
        return "—"
    if leq_db < 40:
        return "Quiet bedroom"
    if leq_db < 55:
        return "Conversational backdrop"
    if leq_db < 70:
        return "Busy street / TV"
    return "Lawnmower / peak traffic"


def _level_percentiles(levels_db: list[float]) -> dict[str, float | None]:
    """Acoustic Ln from chunk dBA: L10=loud spikes, L50=median, L90=quiet floor."""
    if not levels_db:
        return {"l10_db": None, "l50_db": None, "l90_db": None}
    sorted_levels = sorted(float(v) for v in levels_db)
    l10 = percentile_nearest(sorted_levels, 90)
    l50 = percentile_nearest(sorted_levels, 50)
    l90 = percentile_nearest(sorted_levels, 10)
    return {
        "l10_db": round(l10, 1) if l10 is not None else None,
        "l50_db": round(l50, 1) if l50 is not None else None,
        "l90_db": round(l90, 1) if l90 is not None else None,
    }


def _header_date_span(start: str, end: str) -> str:
    """Pretty local date span for header."""
    if start == end:
        return start
    try:
        from datetime import datetime

        a = datetime.strptime(start, "%Y-%m-%d")
        b = datetime.strptime(end, "%Y-%m-%d")
        if a.year == b.year and a.month == b.month:
            return f"{a.strftime('%b')} {a.day} – {b.day}"
        if a.year == b.year:
            return f"{a.strftime('%b')} {a.day} – {b.strftime('%b')} {b.day}"
        return f"{a.strftime('%b %d, %Y')} – {b.strftime('%b %d, %Y')}"
    except ValueError:
        return f"{start} – {end}"


SOUND_EVENT_LIST_LIMIT = 5


def _event_row(ev: AcousticEvent) -> dict[str, Any]:
    return {
        "label": ev.resolved_label,
        "category": ev.macro,
        "start_local": ev.start_local,
        "peak_local": ev.peak_local,
        "at_utc": ev.peak_utc,
        "source_file": ev.source_file,
        "duration_s": ev.duration_s,
        "max_db": ev.max_lafmax if ev.max_lafmax is not None else ev.max_dba,
        "leq_db": ev.leq_db,
        "rule": ev.applied_rule,
    }


def build_sound_events(
    events: list[Any],
    covered_days_by_hour: dict[int, set],
) -> dict[str, Any]:
    """Event-level summary for the report: counts per category, busiest hour, lists.

    ``events`` are ``EventLite`` records (start hour/date included);
    ``covered_days_by_hour`` maps each clock hour to the dates it was recorded,
    so "per hour" rates aren't diluted by gaps. Events without a usable label
    are counted but not listed (hidden category).
    """
    visible = [e for e in events if e.macro != MACRO_UNCLASSIFIED]
    hidden = len(events) - len(visible)

    def _start_hour(ev: Any) -> int | None:
        return ev.start_hour

    by_cat: dict[str, dict[str, Any]] = {}
    for ev in visible:
        row = by_cat.setdefault(
            ev.macro,
            {
                "category": ev.macro,
                "events": 0,
                "seconds": 0.0,
                "periods": {PERIOD_DAY: 0, PERIOD_EVENING: 0, PERIOD_NIGHT: 0},
                "_hours": Counter(),
            },
        )
        row["events"] += 1
        row["seconds"] += float(ev.duration_s)
        hour = _start_hour(ev)
        if hour is not None:
            row["periods"][period_for_hour(hour)] += 1
            row["_hours"][hour] += 1

    categories: list[dict[str, Any]] = []
    for row in sorted(by_cat.values(), key=lambda r: (-r["events"], r["category"])):
        hours: Counter = row.pop("_hours")
        busiest = None
        best_rate = -1.0
        for hour, n in hours.items():
            days = len(covered_days_by_hour.get(hour) or ()) or 1
            rate = n / days
            if rate > best_rate:
                best_rate, busiest = rate, hour
        row["seconds"] = round(row["seconds"], 1)
        row["busiest_hour"] = (
            {"hour": busiest, "events_per_hour": round(best_rate, 1)}
            if busiest is not None
            else None
        )
        categories.append(row)

    longest = sorted(visible, key=lambda e: (-e.duration_s, -(e.max_dba or 0.0)))
    loudest = sorted(
        visible,
        key=lambda e: -(e.max_lafmax if e.max_lafmax is not None else e.max_dba),
    )
    rules = Counter(e.applied_rule for e in visible if e.applied_rule)
    return {
        "total": len(events),
        "shown": len(visible),
        "unidentified": hidden,
        "categories": categories,
        "longest": [_event_row(e) for e in longest[:SOUND_EVENT_LIST_LIMIT]],
        "loudest": [_event_row(e) for e in loudest[:SOUND_EVENT_LIST_LIMIT]],
        "rules": dict(rules),
    }


def sound_diet_from_events(events: list[AcousticEvent]) -> list[dict[str, Any]]:
    """Duration-weighted macro share (pct from event_seconds, never event count)."""
    seconds: Counter[str] = Counter()
    counts: Counter[str] = Counter()
    for ev in events:
        seconds[ev.macro] += float(ev.duration_s)
        counts[ev.macro] += 1
    total = sum(seconds.values())
    rows: list[dict[str, Any]] = []
    for macro, secs in sorted(seconds.items(), key=lambda kv: (-kv[1], kv[0])):
        pct = round(100.0 * secs / total, 1) if total > 0 else 0.0
        rows.append(
            {
                "macro": macro,
                "pct": pct,
                "event_seconds": round(secs, 1),
                "events": int(counts[macro]),
            }
        )
    return rows


def _clamp_nonneg_int(value: Any, default: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, n)


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def apply_report_segmentation_overrides(
    label_map: dict[str, Any],
    *,
    min_event_chunks: int | None = None,
    max_gap_chunks: int | None = None,
    threshold_mode: str | None = None,
    threshold_db: float | None = None,
    l90_offset_db: float | None = None,
    rolling_offset_db: float | None = None,
    split_dip_db: float | None = None,
    chunk_dbas: list[float] | None = None,
    selection_l90_db: float | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Copy label_map with report-time segmentation overrides.

    Threshold modes:
    - rolling (default): L90 of the previous ~10 min + ``rolling_offset_db`` (default +6),
      recomputed for every reading so events are sounds that stand out locally
    - absolute: use ``threshold_db`` (default 45)
    - l90_offset: use selection L90 + ``l90_offset_db`` (default +5; may be negative)
    """
    seg = dict(label_map.get("segmentation") or {})
    cfg_min = _clamp_nonneg_int(seg.get("min_event_chunks", 2), 2)
    cfg_gap = _clamp_nonneg_int(seg.get("max_gap_chunks", 2), 2)
    cfg_thr = _as_float(seg.get("active_dba_threshold", DEFAULT_ACTIVE_DBA_THRESHOLD), DEFAULT_ACTIVE_DBA_THRESHOLD)

    min_chunks = cfg_min if min_event_chunks is None else _clamp_nonneg_int(min_event_chunks, cfg_min)
    max_gap = cfg_gap if max_gap_chunks is None else _clamp_nonneg_int(max_gap_chunks, cfg_gap)

    default_mode = str(seg.get("threshold_mode") or DEFAULT_THRESHOLD_MODE)
    mode = str(threshold_mode or default_mode).strip().lower()
    if mode not in {"rolling", "absolute", "l90_offset"}:
        mode = default_mode

    l90_used: float | None = None
    offset_used: float | None = None
    if mode == "l90_offset":
        offset_used = (
            DEFAULT_L90_OFFSET_DB
            if l90_offset_db is None
            else _as_float(l90_offset_db, DEFAULT_L90_OFFSET_DB)
        )
        if selection_l90_db is not None:
            l90_used = round(float(selection_l90_db), 1)
        else:
            l90_used = _level_percentiles(list(chunk_dbas or []))["l90_db"]
        if l90_used is not None:
            resolved = float(l90_used) + float(offset_used)
        else:
            resolved = cfg_thr if threshold_db is None else _as_float(threshold_db, cfg_thr)
    else:
        resolved = cfg_thr if threshold_db is None else _as_float(threshold_db, cfg_thr)

    seg.update(
        {
            "min_event_chunks": min_chunks,
            "max_gap_chunks": max_gap,
            "active_dba_threshold": round(float(resolved), 2),
            "threshold_mode": mode,
        }
    )
    if mode == "rolling":
        seg["rolling_offset_db"] = round(
            _as_float(
                rolling_offset_db,
                _as_float(seg.get("rolling_offset_db"), DEFAULT_ROLLING_OFFSET_DB),
            )
            if rolling_offset_db is not None
            else _as_float(seg.get("rolling_offset_db"), DEFAULT_ROLLING_OFFSET_DB),
            2,
        )
        seg.setdefault("rolling_window_s", DEFAULT_ROLLING_WINDOW_S)
    if split_dip_db is not None:
        seg["split_dip_db"] = round(max(0.0, _as_float(split_dip_db, DEFAULT_SPLIT_DIP_DB)), 2)
    else:
        seg["split_dip_db"] = round(
            max(0.0, _as_float(seg.get("split_dip_db"), DEFAULT_SPLIT_DIP_DB)), 2
        )
    if offset_used is not None:
        seg["l90_offset_db"] = round(float(offset_used), 2)
    if l90_used is not None:
        seg["l90_db_used"] = round(float(l90_used), 1)

    out_map = {**label_map, "segmentation": seg}
    meta = {
        "min_event_chunks": min_chunks,
        "max_gap_chunks": max_gap,
        "threshold_mode": mode,
        "active_dba_threshold": seg["active_dba_threshold"],
        "l90_offset_db": seg.get("l90_offset_db"),
        "l90_db_used": seg.get("l90_db_used"),
        "rolling_offset_db": seg.get("rolling_offset_db"),
        "rolling_window_s": seg.get("rolling_window_s"),
        "max_event_chunks": seg.get("max_event_chunks", DEFAULT_MAX_EVENT_CHUNKS),
        "split_dip_db": seg.get("split_dip_db"),
    }
    return out_map, meta


def chunk_time_budget_category(
    chunk: AcousticChunk,
    *,
    label_map: dict[str, Any] | None = None,
    theme_by_label: dict[str, str] | None = None,
) -> str:
    """Per-chunk fallback category (used when no event assignment is given)."""
    if chunk.gated:
        return QUIET_BACKGROUND
    if chunk.vote_label:
        return label_to_macro(
            chunk.vote_label,
            label_map=label_map,
            theme_by_label=theme_by_label,
        )
    return MACRO_UNCLASSIFIED


def assign_chunk_categories(
    chunks: list[AcousticChunk],
    events: list[AcousticEvent],
    *,
    label_map: dict[str, Any] | None = None,
    theme_by_label: dict[str, str] | None = None,
) -> list[tuple[str, str | None]]:
    """``(category, label)`` per chunk.

    - Inside an event: the event's voted (and rule-adjusted) label and category,
      so every second of a passing truck counts as that truck.
    - Outside events: the chunk's own label, so steady background sound (a
      constant traffic hum) still counts as what it is.
    - Gate closed: Quiet background.
    Chunks with no usable label end up as ``MACRO_UNCLASSIFIED`` (hidden in charts).
    """
    cfg = label_map or load_label_map()
    themes = theme_by_label if theme_by_label is not None else load_display_theme_map()
    out: list[tuple[str, str | None]] = []
    for chunk in chunks:
        if chunk.gated:
            out.append((QUIET_BACKGROUND, None))
        elif chunk.vote_label:
            out.append(
                (
                    label_to_macro(chunk.vote_label, label_map=cfg, theme_by_label=themes),
                    str(chunk.vote_label),
                )
            )
        else:
            out.append((MACRO_UNCLASSIFIED, None))
    for ev in events:
        if ev.start_index < 0 or ev.end_index < ev.start_index:
            continue
        label = None if ev.macro == MACRO_UNCLASSIFIED else ev.resolved_label
        for i in range(ev.start_index, min(ev.end_index, len(out) - 1) + 1):
            out[i] = (ev.macro, label)
    return out


def _chunk_peak_level(chunk: AcousticChunk) -> float:
    """Prefer LAFmax for peak ranking; fall back to dBA."""
    if chunk.lafmax is not None:
        return float(chunk.lafmax)
    return float(chunk.dba)


# ±window around a Top-3 peak for the executive-summary SPL snapshot.
SNIPPET_HALF_WINDOW_S = 45.0


def _peak_level_snippet(
    siblings: list[AcousticChunk],
    peak: AcousticChunk,
    *,
    half_window_s: float = SNIPPET_HALF_WINDOW_S,
) -> dict[str, Any]:
    """Compact dBA series around a peak (no ML labels — shape + level only)."""
    half = max(5.0, float(half_window_s))
    t0 = peak.dt_utc - timedelta(seconds=half)
    t1 = peak.dt_utc + timedelta(seconds=half)
    window = [c for c in siblings if t0 <= c.dt_utc <= t1]
    if not window:
        window = [peak]
    dba = [round(float(c.dba), 1) for c in window]
    peak_index = min(
        range(len(window)),
        key=lambda i: abs((window[i].dt_utc - peak.dt_utc).total_seconds()),
    )
    return {
        "dba": dba,
        "peak_index": int(peak_index),
        "start_local": format_local(window[0].dt_local),
        "end_local": format_local(window[-1].dt_local),
    }


def top_peak_disturbances(
    chunks: list[AcousticChunk],
    *,
    label_map: dict[str, Any] | None = None,
    theme_by_label: dict[str, str] | None = None,
    limit: int = 3,
    min_separation_s: float = 60.0,
    snippet_half_window_s: float = SNIPPET_HALF_WINDOW_S,
    assignments: list[tuple[str, str | None]] | None = None,
) -> list[dict[str, Any]]:
    """Loudest moments spaced apart, with category + source for Inspect links."""
    cfg = label_map or load_label_map()
    themes = theme_by_label if theme_by_label is not None else load_display_theme_map()
    ranked = sorted(chunks, key=_chunk_peak_level, reverse=True)
    picked: list[AcousticChunk] = []
    sep = max(0.0, float(min_separation_s))
    for chunk in ranked:
        if any(
            abs((chunk.dt_utc - other.dt_utc).total_seconds()) < sep for other in picked
        ):
            continue
        picked.append(chunk)
        if len(picked) >= max(1, int(limit)):
            break

    by_file: dict[str, list[AcousticChunk]] = {}
    for c in chunks:
        by_file.setdefault(c.source_file or "", []).append(c)
    for rows in by_file.values():
        rows.sort(key=lambda c: c.dt_utc)

    index_of = {id(c): i for i, c in enumerate(chunks)} if assignments else {}
    out: list[dict[str, Any]] = []
    for chunk in picked:
        if assignments:
            category, label = assignments[index_of[id(chunk)]]
        else:
            category = chunk_time_budget_category(
                chunk, label_map=cfg, theme_by_label=themes
            )
            label = str(chunk.vote_label) if chunk.vote_label else None
        if category == MACRO_UNCLASSIFIED:
            category, label = UNIDENTIFIED_LABEL, None
        peak_db = _chunk_peak_level(chunk)
        siblings = by_file.get(chunk.source_file or "", [chunk])
        out.append(
            {
                "lafmax_db": round(peak_db, 1),
                "dba": round(float(chunk.dba), 1),
                "category": category,
                "label": label,
                "at_local": format_local(chunk.dt_local),
                "at_utc": chunk.created_at,
                "source_file": chunk.source_file,
                "snippet": _peak_level_snippet(
                    siblings,
                    chunk,
                    half_window_s=snippet_half_window_s,
                ),
            }
        )
    return out


def _category_order(label_map: dict[str, Any], present: set[str]) -> list[str]:
    """Visible categories: configured macros first (stack bottom), quiet background last.

    The unidentified catch-all is never listed; its time stays in the totals.
    """
    hidden = {QUIET_BACKGROUND, MACRO_UNCLASSIFIED}
    preferred = [str(m) for m in (label_map.get("macros") or []) if str(m) not in hidden]
    ordered = [c for c in preferred if c in present]
    extras = sorted(c for c in present if c not in ordered and c not in hidden)
    # Chart.js stacks the first dataset at the bottom; quiet background goes on top.
    out = ordered + extras
    if QUIET_BACKGROUND in present:
        out.append(QUIET_BACKGROUND)
    return out


def _unidentified_pct(seconds: Counter[str]) -> float:
    total = float(sum(seconds.values()))
    if total <= 0:
        return 0.0
    return round(100.0 * float(seconds.get(MACRO_UNCLASSIFIED, 0.0)) / total, 1)


def _budget_rows(seconds: Counter[str], *, label_map: dict[str, Any]) -> list[dict[str, Any]]:
    """Shares of *all* recorded time; hidden unidentified time is not renormalized away."""
    total = float(sum(seconds.values()))
    rows: list[dict[str, Any]] = []
    for cat in _category_order(label_map, set(seconds.keys())):
        secs = float(seconds[cat])
        pct = round(100.0 * secs / total, 1) if total > 0 else 0.0
        rows.append(
            {
                "category": cat,
                "pct": pct,
                "seconds": round(secs, 1),
            }
        )
    return rows


def format_timeline_gap_label(gap_hours: int) -> str:
    """Human label for omitted empty hours between data segments."""
    n = max(0, int(gap_hours))
    if n <= 0:
        return "gap"
    if n < 24:
        return f"{n} h gap"
    days, rem = divmod(n, 24)
    if rem == 0:
        return f"{days} d gap"
    return f"{days} d {rem} h gap"


def _timeline_gap_marker(prev: datetime, nxt: datetime) -> dict[str, Any]:
    """Single placeholder column standing in for one or more empty hours."""
    delta_h = int((nxt - prev).total_seconds() // 3600)
    missing = max(0, delta_h - 1)
    return {
        "is_gap": True,
        "gap_hours": missing,
        "gap_from": prev.isoformat(timespec="seconds"),
        "gap_to": nxt.isoformat(timespec="seconds"),
        "label": format_timeline_gap_label(missing),
        "t_local": None,
        "date_short": None,
        "hour": None,
        "period": None,
        "leq_db": None,
        "l90_db": None,
        "l10_db": None,
        "gated_pct": None,
        "chunk_count": 0,
        "gated_count": 0,
        "seconds_total": 0.0,
        "shares": [],
    }


def _iter_hour_keys_with_gaps(
    hour_keys: list[datetime],
) -> list[tuple[str, datetime, datetime | None]]:
    """
    Walk occupied hour buckets in order.

    Yields ``("gap", prev, cur)`` before a data hour when at least one hour
    between them has no samples, then ``("hour", cur, None)``.
    """
    out: list[tuple[str, datetime, datetime | None]] = []
    prev: datetime | None = None
    for cur in hour_keys:
        if prev is not None:
            delta_h = int((cur - prev).total_seconds() // 3600)
            if delta_h > 1:
                out.append(("gap", prev, cur))
        out.append(("hour", cur, None))
        prev = cur
    return out


def hour_coverage_seconds(chunk_count: int) -> float:
    """Nominal recorded duration for ``chunk_count`` capture windows."""
    return float(chunk_count) * float(YAMNET_CHUNK_DURATION_SECONDS)


def hour_has_enough_coverage(
    seconds: float,
    *,
    min_seconds: float = MIN_HOUR_COVERAGE_SECONDS,
) -> bool:
    """True when an hour bucket has at least half an hour of recorded audio."""
    return float(seconds) >= float(min_seconds)


def build_time_budget(
    chunks: list[AcousticChunk],
    *,
    label_map: dict[str, Any] | None = None,
    theme_by_label: dict[str, str] | None = None,
    assignments: list[tuple[str, str | None]] | None = None,
) -> dict[str, Any]:
    """Whole-selection time budget including Quiet background.

    Percentages are of all recorded time; the unidentified share is reported
    separately (``unidentified``) instead of being drawn.
    """
    cfg = label_map or load_label_map()
    themes = theme_by_label if theme_by_label is not None else load_display_theme_map()
    chunk_dur = float(YAMNET_CHUNK_DURATION_SECONDS)

    total_s: Counter[str] = Counter()
    day_s: Counter[str] = Counter()
    evening_s: Counter[str] = Counter()
    night_s: Counter[str] = Counter()
    by_period = {PERIOD_DAY: day_s, PERIOD_EVENING: evening_s, PERIOD_NIGHT: night_s}
    hour_counters: dict[datetime, Counter[str]] = {}

    def _hour_floor(dt: datetime) -> datetime:
        return dt.replace(minute=0, second=0, microsecond=0)

    for i, chunk in enumerate(chunks):
        if assignments is not None:
            cat = assignments[i][0]
        else:
            cat = chunk_time_budget_category(
                chunk, label_map=cfg, theme_by_label=themes
            )
        total_s[cat] += chunk_dur
        by_period[period_for_hour(chunk.dt_local.hour)][cat] += chunk_dur
        key = _hour_floor(chunk.dt_local)
        hour_counters.setdefault(key, Counter())[cat] += chunk_dur

    # Drop sparse calendar hours from the By-hour chart only (totals keep all chunks).
    hour_counters = {
        key: counter
        for key, counter in hour_counters.items()
        if hour_has_enough_coverage(float(sum(counter.values())))
    }

    hourly: list[dict[str, Any]] = []
    for kind, a, b in _iter_hour_keys_with_gaps(sorted(hour_counters.keys())):
        if kind == "gap" and b is not None:
            hourly.append(_timeline_gap_marker(a, b))
            continue
        cur = a
        counter = hour_counters.get(cur, Counter())
        hour = int(cur.hour)
        rows = _budget_rows(counter, label_map=cfg)
        hour_total = float(sum(counter.values()))
        hourly.append(
            {
                "is_gap": False,
                "t_local": cur.isoformat(timespec="seconds"),
                "label": cur.strftime("%d %b %H:%M"),
                "date_short": cur.strftime("%d %b"),
                "hour": hour,
                "period": period_for_hour(hour),
                "seconds_total": round(hour_total, 1),
                "shares": rows,
                "unidentified_pct": _unidentified_pct(counter),
            }
        )

    categories = _category_order(
        cfg,
        set(total_s.keys())
        | set(day_s.keys())
        | set(evening_s.keys())
        | set(night_s.keys()),
    )
    return {
        "chunk_duration_s": chunk_dur,
        "categories": categories,
        "total": _budget_rows(total_s, label_map=cfg),
        "day": _budget_rows(day_s, label_map=cfg),
        "evening": _budget_rows(evening_s, label_map=cfg),
        "night": _budget_rows(night_s, label_map=cfg),
        "hourly": hourly,
        "seconds_total": round(float(sum(total_s.values())), 1),
        "seconds_day": round(float(sum(day_s.values())), 1),
        "seconds_evening": round(float(sum(evening_s.values())), 1),
        "seconds_night": round(float(sum(night_s.values())), 1),
        "unidentified": {
            "total": _unidentified_pct(total_s),
            "day": _unidentified_pct(day_s),
            "evening": _unidentified_pct(evening_s),
            "night": _unidentified_pct(night_s),
        },
    }

def build_hourly_profile(chunks: list[AcousticChunk]) -> list[dict[str, Any]]:
    """Clock-hour (typical day) profile: all chunks bucketed by local hour 0–23."""
    buckets: dict[int, list[AcousticChunk]] = {h: [] for h in range(24)}
    for c in chunks:
        buckets[c.dt_local.hour].append(c)
    out: list[dict[str, Any]] = []
    for hour in range(24):
        members = buckets[hour]
        period = period_for_hour(hour)
        stats = _bucket_loudness_stats(members)
        out.append(
            {
                "hour": hour,
                "period": period,
                **stats,
            }
        )
    return out


def build_timeline_profile(chunks: list[AcousticChunk]) -> list[dict[str, Any]]:
    """Chronological hourly L_eq for occupied hours only.

    Empty hours between recordings (or sparse coverage) are omitted and replaced
    with a single ``is_gap`` marker so charts stay readable while still showing
    that time was skipped.
    """
    if not chunks:
        return []

    def _hour_floor(dt: datetime) -> datetime:
        return dt.replace(minute=0, second=0, microsecond=0)

    buckets: dict[datetime, list[AcousticChunk]] = {}
    for c in chunks:
        key = _hour_floor(c.dt_local)
        buckets.setdefault(key, []).append(c)

    buckets = {
        key: members
        for key, members in buckets.items()
        if hour_has_enough_coverage(hour_coverage_seconds(len(members)))
    }
    if not buckets:
        return []

    out: list[dict[str, Any]] = []
    for kind, a, b in _iter_hour_keys_with_gaps(sorted(buckets.keys())):
        if kind == "gap" and b is not None:
            out.append(_timeline_gap_marker(a, b))
            continue
        cur = a
        members = buckets.get(cur, [])
        hour = int(cur.hour)
        stats = _bucket_loudness_stats(members)
        out.append(
            {
                "is_gap": False,
                "t_local": cur.isoformat(timespec="seconds"),
                "label": cur.strftime("%d %b %H:%M"),
                "date_short": cur.strftime("%d %b"),
                "hour": hour,
                "period": period_for_hour(hour),
                **stats,
            }
        )
    return out


def _bucket_loudness_stats(members: list[AcousticChunk]) -> dict[str, Any]:
    """Leq, within-hour L90/L10 spread, and gated quiet share for one hour bucket."""
    if not members:
        return {
            "leq_db": None,
            "l90_db": None,
            "l10_db": None,
            "gated_pct": None,
            "chunk_count": 0,
            "gated_count": 0,
        }
    dbas = [c.dba for c in members]
    percentiles = _level_percentiles(dbas)
    gated_n = sum(1 for c in members if c.gated)
    n = len(members)
    return {
        "leq_db": energetic_leq(dbas),
        "l90_db": percentiles["l90_db"],
        "l10_db": percentiles["l10_db"],
        "gated_pct": round(100.0 * gated_n / n, 1),
        "chunk_count": n,
        "gated_count": gated_n,
    }


def effective_threshold_mode(label_map: dict[str, Any], threshold_mode: str | None) -> str:
    seg = label_map.get("segmentation") or {}
    default_mode = str(seg.get("threshold_mode") or DEFAULT_THRESHOLD_MODE)
    mode = str(threshold_mode or default_mode).strip().lower()
    return mode if mode in {"rolling", "absolute", "l90_offset"} else default_mode


def report_label_map(
    *,
    label_map_path: str | None = None,
    min_confidence: float | None = None,
) -> dict[str, Any]:
    label_map = load_label_map(label_map_path)
    if min_confidence is not None:
        label_map = {**label_map, "min_confidence": float(min_confidence)}
    return label_map


def build_dashboard_report(
    recording_events: list[tuple[str, Iterable[dict]]],
    *,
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
    selection_l90_db: float | None = None,
) -> dict[str, Any]:
    """
    Build Zone A/B/C payload.

    ``recording_events`` is a list of ``(filename, events)``; ``events`` may be a
    list or a one-shot iterator (each recording is streamed once into a
    ``ReportPartial``). Only the "selection L90 + offset" mode needs the levels
    up front: pass ``selection_l90_db`` or the events are read twice.
    """
    zone, tz_name, tz_warning = resolve_zone(timezone_name or DEFAULT_SITE_TIMEZONE)
    label_map = report_label_map(label_map_path=label_map_path, min_confidence=min_confidence)
    themes = load_display_theme_map()

    mode = effective_threshold_mode(label_map, threshold_mode)
    if mode == "l90_offset" and selection_l90_db is None:
        materialized = [(name, list(events)) for name, events in recording_events]
        recording_events = materialized
        hist = LevelHist()
        for name, events in materialized:
            for chunk in iter_chunks(
                events, zone=zone, label_map=label_map, theme_by_label=themes,
                source_file=name, display_db_offset=display_db_offset,
            ):
                hist.add(chunk.dba)
        selection_l90_db = hist.ln()["l90_db"]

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
    parts = [
        ReportPartial.from_events(
            name,
            events,
            zone=zone,
            label_map=final_map,
            themes=themes,
            display_db_offset=display_db_offset,
        )
        for name, events in recording_events
    ]
    return report_from_partials(
        parts,
        label_map=final_map,
        tz_name=tz_name,
        tz_warning=tz_warning,
        site_label=site_label,
        seg_meta=seg_meta,
        display_db_offset=display_db_offset,
    )


def _hour_rows(part: ReportPartial) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Chronological timeline rows and By-hour time-budget rows (with gap markers)."""
    keyed = sorted(
        ((datetime.fromisoformat(k), hs) for k, hs in part.hours.items()),
        key=lambda kv: kv[0],
    )
    timeline_src = {
        dt: hs for dt, hs in keyed if hour_has_enough_coverage(hour_coverage_seconds(hs.hist.n))
    }
    timeline: list[dict[str, Any]] = []
    for kind, a, b in _iter_hour_keys_with_gaps(list(timeline_src)):
        if kind == "gap" and b is not None:
            timeline.append(_timeline_gap_marker(a, b))
            continue
        hour = int(a.hour)
        timeline.append(
            {
                "is_gap": False,
                "t_local": a.isoformat(timespec="seconds"),
                "label": a.strftime("%d %b %H:%M"),
                "date_short": a.strftime("%d %b"),
                "hour": hour,
                "period": period_for_hour(hour),
                **timeline_src[a].stats(),
            }
        )

    chunk_dur = float(YAMNET_CHUNK_DURATION_SECONDS)
    budget_src = {
        dt: Counter({c: n * chunk_dur for c, n in hs.cats.items()})
        for dt, hs in keyed
    }
    budget_src = {
        dt: counter
        for dt, counter in budget_src.items()
        if hour_has_enough_coverage(float(sum(counter.values())))
    }
    return timeline, budget_src  # type: ignore[return-value]


def report_from_partials(
    parts: list[ReportPartial],
    *,
    label_map: dict[str, Any],
    tz_name: str,
    tz_warning: str | None,
    site_label: str | None,
    seg_meta: dict[str, Any],
    display_db_offset: float = 0.0,
) -> dict[str, Any]:
    """Assemble the Zone A/B/C payload from per-recording partials."""
    part = ReportPartial.merged(parts)
    chunk_dur = float(YAMNET_CHUNK_DURATION_SECONDS)

    # Zone A
    leq = part.hist_all.leq()
    percentiles = part.hist_all.ln()
    daytime_pct = part.hist_daytime.ln()
    night_pct = part.hist_night.ln()
    context_level = next(
        (v for v in (daytime_pct["l50_db"], percentiles["l50_db"], leq) if v is not None),
        None,
    )
    top_disturbances = part.top_disturbances(limit=3)
    for row in top_disturbances:
        if row.get("category") == MACRO_UNCLASSIFIED:
            row["category"], row["label"] = UNIDENTIFIED_LABEL, None
    peak_row = top_disturbances[0] if top_disturbances else None

    if site_label and site_label.strip():
        location_id = site_label.strip()
    elif part.devices:
        location_id = part.devices.most_common(1)[0][0]
    else:
        location_id = "Unknown site"
    date_start = part.first_date or "—"
    date_end = part.last_date or "—"
    header_line = f"Site: {location_id} | {_header_date_span(date_start, date_end)}"
    total_duration_s = round(
        sum(float(r["duration_s"]) for r in part.recordings if r.get("duration_s") is not None),
        1,
    )

    zone_a = {
        "location_id": location_id,
        "timezone": tz_name,
        "date_start": date_start,
        "date_end": date_end,
        "header_line": header_line,
        "leq_db": leq,
        # "Sounds like" follows the daytime typical level (falls back to 24 h).
        "leq_context": leq_context(context_level),
        "l10_db": percentiles["l10_db"],
        "l50_db": percentiles["l50_db"],
        "l90_db": percentiles["l90_db"],
        "typical": {"daytime": daytime_pct, "night": night_pct},
        "coverage": part.lived.coverage(),
        "peak_lafmax_db": round(float(peak_row["lafmax_db"]), 1) if peak_row else None,
        "peak_lafmax_at_local": peak_row["at_local"] if peak_row else None,
        "peak_lafmax_at_utc": peak_row["at_utc"] if peak_row else None,
        "top_disturbances": top_disturbances,
        "recordings": part.recordings,
        "chunk_count": part.n,
        "duration_s": total_duration_s if part.recordings else None,
        "comfort_rating": part.comfort(),
        "lived_experience": part.lived_experience(),
    }

    # Zone B
    typical_day = [
        {"hour": hour, "period": period_for_hour(hour), **part.clock[hour].stats()}
        for hour in range(24)
    ]
    timeline, budget_hours = _hour_rows(part)
    zone_b = {
        "timezone": tz_name,
        "timeline": timeline,
        "typical_day": typical_day,
        # Alias kept for takeaway / older clients.
        "hourly": typical_day,
        "default_view": "timeline",
        "night_hours": sorted(NIGHT_HOURS, key=lambda h: (h < 12, h)),
    }

    # Zone C
    def _secs(counter: Counter[str]) -> Counter[str]:
        return Counter({c: n * chunk_dur for c, n in counter.items()})

    total_s, day_s = _secs(part.budget["total"]), _secs(part.budget["day"])
    evening_s, night_s = _secs(part.budget["evening"]), _secs(part.budget["night"])
    hourly_budget: list[dict[str, Any]] = []
    for kind, a, b in _iter_hour_keys_with_gaps(list(budget_hours)):  # type: ignore[arg-type]
        if kind == "gap" and b is not None:
            hourly_budget.append(_timeline_gap_marker(a, b))
            continue
        counter = budget_hours[a]  # type: ignore[index]
        hour = int(a.hour)
        hourly_budget.append(
            {
                "is_gap": False,
                "t_local": a.isoformat(timespec="seconds"),
                "label": a.strftime("%d %b %H:%M"),
                "date_short": a.strftime("%d %b"),
                "hour": hour,
                "period": period_for_hour(hour),
                "seconds_total": round(float(sum(counter.values())), 1),
                "shares": _budget_rows(counter, label_map=label_map),
                "unidentified_pct": _unidentified_pct(counter),
            }
        )
    categories = _category_order(
        label_map, set(total_s) | set(day_s) | set(evening_s) | set(night_s)
    )
    time_budget = {
        "chunk_duration_s": chunk_dur,
        "categories": categories,
        "total": _budget_rows(total_s, label_map=label_map),
        "day": _budget_rows(day_s, label_map=label_map),
        "evening": _budget_rows(evening_s, label_map=label_map),
        "night": _budget_rows(night_s, label_map=label_map),
        "hourly": hourly_budget,
        "seconds_total": round(float(sum(total_s.values())), 1),
        "seconds_day": round(float(sum(day_s.values())), 1),
        "seconds_evening": round(float(sum(evening_s.values())), 1),
        "seconds_night": round(float(sum(night_s.values())), 1),
        "unidentified": {
            "total": _unidentified_pct(total_s),
            "day": _unidentified_pct(day_s),
            "evening": _unidentified_pct(evening_s),
            "night": _unidentified_pct(night_s),
        },
    }
    events = part.events
    top_events = sorted(events, key=lambda e: (-e.duration_s, -(e.max_dba or 0)))[:12]
    zone_c = {
        "time_budget": time_budget,
        "sound_diet": sound_diet_from_events(events),
        "diet_basis": "duration_seconds",
        "acoustic_events_top": [
            {
                "resolved_label": e.resolved_label,
                "macro": e.macro,
                "start_local": e.start_local,
                "end_local": e.end_local,
                "duration_s": e.duration_s,
                "max_dba": e.max_dba,
                "leq_db": e.leq_db,
                "chunk_count": e.chunk_count,
            }
            for e in top_events
        ],
        "sound_events": build_sound_events(events, part.covered),
        "takeaway": "",
    }
    briefing = build_takeaway(zone_a=zone_a, zone_b=zone_b, zone_c=zone_c)
    zone_a["briefing"] = briefing
    zone_c["takeaway"] = briefing  # compat alias for older clients

    meta = {
        "min_confidence": float(label_map.get("min_confidence", 0.25)),
        "timezone": tz_name,
        "timezone_warning": tz_warning,
        "segmentation": dict(label_map.get("segmentation") or {}),
        "report_options": seg_meta,
        "relabel_rules": [
            {"name": r.get("name"), "target_label": r.get("target_label")}
            for r in relabel_rules(label_map)
        ],
        "acoustic_event_count": len(events),
        "display_db_offset": float(display_db_offset or 0.0),
    }
    return {"ok": True, "zone_a": zone_a, "zone_b": zone_b, "zone_c": zone_c, "meta": meta}
