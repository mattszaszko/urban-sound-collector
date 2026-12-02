"""Energy-envelope acoustic event segmentation and label resolution."""

from __future__ import annotations

from collections import Counter
import bisect
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from core.audio_constants import YAMNET_CHUNK_DURATION_SECONDS
from core.report.macros import label_to_macro
from core.report.timeutil import format_local, parse_created_at_utc, to_local
from core.report.votes import (
    MACRO_UNCLASSIFIED,
    is_yamnet_gated,
    load_display_theme_map,
    load_label_map,
    vote_label_for_event,
)


def _f(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def energetic_leq(levels_db: list[float]) -> float | None:
    """Energetic average of dB values."""
    if not levels_db:
        return None
    import math

    linear = [10.0 ** (L / 10.0) for L in levels_db]
    return round(10.0 * math.log10(sum(linear) / len(linear)), 1)


@dataclass(slots=True)
class AcousticChunk:
    """One ~1 s reading as used by reports (kept small: millions per report)."""

    created_at: str
    dt_utc: datetime
    dt_local: datetime
    dba: float
    lafmax: float | None
    vote_label: str | None
    gated: bool = False
    device_id: str | None = None
    source_file: str | None = None


@dataclass
class AcousticEvent:
    start_utc: str
    end_utc: str
    start_local: str
    end_local: str
    duration_s: float
    chunk_count: int
    max_dba: float
    max_lafmax: float | None
    leq_db: float | None
    dominant_label: str | None
    resolved_label: str
    macro: str
    vote_labels: list[str]
    bridged_gap_chunks: int = 0
    # Inclusive indices into the chunk list passed to ``segment_acoustic_events``.
    start_index: int = -1
    end_index: int = -1
    applied_rule: str | None = None
    source_file: str | None = None
    peak_utc: str | None = None
    peak_local: str | None = None


def prepare_chunks(
    events: list[dict],
    *,
    zone: ZoneInfo,
    label_map: dict[str, Any] | None = None,
    theme_by_label: dict[str, str] | None = None,
    source_file: str | None = None,
    display_db_offset: float = 0.0,
) -> list[AcousticChunk]:
    """Build acoustic timeline chunks (keep quiet/gated rows with valid dBA)."""
    cfg = label_map or load_label_map()
    themes = theme_by_label if theme_by_label is not None else load_display_theme_map()
    offset = float(display_db_offset or 0.0)
    out: list[AcousticChunk] = []
    for event in events:
        dba = _f(event.get("dBA_spl"))
        if dba is None:
            continue
        if offset:
            dba = round(dba + offset, 1)
        created = event.get("created_at")
        dt_utc = parse_created_at_utc(created if isinstance(created, str) else None)
        if dt_utc is None:
            continue
        dt_local = to_local(dt_utc, zone)
        vote = vote_label_for_event(event, label_map=cfg, theme_by_label=themes)
        device = event.get("device_id")
        lafmax = _f(event.get("LAFmax_dB"))
        if lafmax is not None and offset:
            lafmax = round(lafmax + offset, 1)
        out.append(
            AcousticChunk(
                created_at=str(created),
                dt_utc=dt_utc,
                dt_local=dt_local,
                dba=dba,
                lafmax=lafmax,
                vote_label=vote,
                gated=is_yamnet_gated(event),
                device_id=device if isinstance(device, str) else None,
                source_file=source_file,
            )
        )
    out.sort(key=lambda c: c.dt_utc)
    return out


def relabel_rules(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Ordered relabel rules; converts the legacy single ``tire_hiss`` block."""
    rules = cfg.get("relabel_rules")
    if isinstance(rules, list):
        return [r for r in rules if isinstance(r, dict) and r.get("target_label")]
    tire = cfg.get("tire_hiss")
    if isinstance(tire, dict):
        return [
            {
                "name": "tire_hiss",
                "source_labels": list(tire.get("source_labels") or []),
                "target_label": str(tire.get("target_label") or "Vehicle / Tire Rolling"),
                "min_event_max_dba": float(tire.get("confused_min_event_max_dba", 52.0)),
            }
        ]
    return []


def match_relabel_rule(
    dominant: str,
    *,
    votes: list[str],
    max_dba: float,
    rules: list[dict[str, Any]],
    theme_by_label: dict[str, str],
) -> dict[str, Any] | None:
    """First rule whose conditions hold for an event, or None.

    Conditions (all optional except ``source_labels``):
    - ``min_event_max_dba``: event's loudest chunk must exceed this level.
    - ``require_vote_themes`` + ``min_vote_share``: at least that share of the
      event's votes must be labels from those themes (e.g. Vehicles).
    """
    for rule in rules:
        sources = {str(x) for x in (rule.get("source_labels") or [])}
        if dominant not in sources:
            continue
        floor = rule.get("min_event_max_dba")
        if floor is not None and not max_dba > float(floor):
            continue
        themes = {str(x) for x in (rule.get("require_vote_themes") or [])}
        if themes:
            share_needed = float(rule.get("min_vote_share", 0.0))
            hits = sum(1 for v in votes if theme_by_label.get(v) in themes)
            share = hits / len(votes) if votes else 0.0
            if hits == 0 or share < share_needed:
                continue
        return rule
    return None


def finalize_event(
    member_chunks: list[AcousticChunk],
    *,
    bridged_gap_chunks: int,
    label_map: dict[str, Any] | None = None,
    theme_by_label: dict[str, str] | None = None,
    start_index: int = -1,
) -> AcousticEvent | None:
    if not member_chunks:
        return None
    cfg = label_map or load_label_map()
    themes = theme_by_label if theme_by_label is not None else load_display_theme_map()
    seg = cfg.get("segmentation") or {}
    min_chunks = int(seg.get("min_event_chunks", 2))
    if len(member_chunks) < min_chunks:
        return None

    votes = [c.vote_label for c in member_chunks if c.vote_label]
    dominant: str | None = None
    if votes:
        dominant = Counter(votes).most_common(1)[0][0]

    max_dba = max(c.dba for c in member_chunks)
    lafmaxes = [c.lafmax for c in member_chunks if c.lafmax is not None]
    max_laf = max(lafmaxes) if lafmaxes else None

    applied_rule: str | None = None
    if dominant:
        resolved = dominant
        rule = match_relabel_rule(
            dominant,
            votes=votes,
            max_dba=max_dba,
            rules=relabel_rules(cfg),
            theme_by_label=themes,
        )
        if rule is not None:
            resolved = str(rule["target_label"])
            applied_rule = str(rule.get("name") or "rule")
    else:
        resolved = MACRO_UNCLASSIFIED
    peak_chunk = max(
        member_chunks,
        key=lambda c: c.lafmax if c.lafmax is not None else c.dba,
    )

    macro = label_to_macro(resolved, label_map=cfg, theme_by_label=themes)
    # Prefer timestamp span; fall back to nominal chunk duration.
    span = (member_chunks[-1].dt_utc - member_chunks[0].dt_utc).total_seconds()
    if span > 0:
        duration_s = round(span + YAMNET_CHUNK_DURATION_SECONDS, 2)
    else:
        duration_s = round(len(member_chunks) * YAMNET_CHUNK_DURATION_SECONDS, 2)

    return AcousticEvent(
        start_utc=member_chunks[0].created_at,
        end_utc=member_chunks[-1].created_at,
        start_local=format_local(member_chunks[0].dt_local),
        end_local=format_local(member_chunks[-1].dt_local),
        duration_s=duration_s,
        chunk_count=len(member_chunks),
        max_dba=round(max_dba, 1),
        max_lafmax=round(max_laf, 1) if max_laf is not None else None,
        leq_db=energetic_leq([c.dba for c in member_chunks]),
        dominant_label=dominant,
        resolved_label=resolved,
        macro=macro,
        vote_labels=votes,
        bridged_gap_chunks=bridged_gap_chunks,
        start_index=start_index,
        end_index=start_index + len(member_chunks) - 1 if start_index >= 0 else -1,
        applied_rule=applied_rule,
        source_file=peak_chunk.source_file,
        peak_utc=peak_chunk.created_at,
        peak_local=format_local(peak_chunk.dt_local),
    )


# Consecutive chunks further apart than this (seconds) never share an event,
# e.g. two recordings in one selection or a capture gap inside a file.
MAX_CHUNK_STEP_S = 5.0
# Event detection defaults (overridable in ``segmentation``).
DEFAULT_THRESHOLD_MODE = "rolling"
DEFAULT_ROLLING_WINDOW_S = 600.0     # background = L90 of the previous 10 minutes
DEFAULT_ROLLING_OFFSET_DB = 6.0      # an event must stand this far above it
DEFAULT_MAX_EVENT_CHUNKS = 180       # ~3 minutes; longer runs are split
DEFAULT_SPLIT_DIP_DB = 6.0           # a dip this deep between two peaks starts a new event
SPLIT_DIP_MIN_CHUNKS = 2             # ...if it lasts this many readings (no 1 s glitches)
ROLLING_MIN_SAMPLES = 30             # until then the background is the quietest so far


def _breaks_event(prev: AcousticChunk, nxt: AcousticChunk) -> bool:
    if prev.source_file != nxt.source_file:
        return True
    return (nxt.dt_utc - prev.dt_utc).total_seconds() > MAX_CHUNK_STEP_S


def rolling_thresholds(
    chunks: list[AcousticChunk],
    *,
    window_chunks: int,
    offset_db: float,
) -> list[float]:
    """Per-chunk event threshold: L90 of the preceding window + ``offset_db``.

    L90 (the level exceeded 90% of the time) tracks the local background, so a
    steady traffic hum is not an event but a truck passing over it is. The
    window restarts at time gaps and file boundaries.
    """
    window_chunks = max(1, int(window_chunks))
    out: list[float] = []
    ordered: list[float] = []    # sorted levels in the window
    fifo: list[float] = []       # same levels in arrival order
    head = 0
    prev: AcousticChunk | None = None
    for chunk in chunks:
        if prev is not None and _breaks_event(prev, chunk):
            ordered, fifo, head = [], [], 0
        prev = chunk
        n = len(fifo) - head
        if n == 0:
            background = float(chunk.dba)
        elif n < ROLLING_MIN_SAMPLES:
            background = ordered[0]
        else:
            background = ordered[int(0.1 * n)]
        out.append(background + float(offset_db))
        level = float(chunk.dba)
        bisect.insort(ordered, level)
        fifo.append(level)
        if len(fifo) - head > window_chunks:
            old = fifo[head]
            head += 1
            del ordered[bisect.bisect_left(ordered, old)]
            if head > 4 * window_chunks:  # compact the consumed prefix
                fifo = fifo[head:]
                head = 0
    return out


def event_thresholds(chunks: list[AcousticChunk], seg: dict[str, Any]) -> list[float] | float:
    """Rolling per-chunk thresholds, or one fixed dBA threshold for other modes."""
    mode = str(seg.get("threshold_mode") or DEFAULT_THRESHOLD_MODE)
    if mode == "rolling":
        window_s = float(seg.get("rolling_window_s", DEFAULT_ROLLING_WINDOW_S))
        return rolling_thresholds(
            chunks,
            window_chunks=int(round(window_s / float(YAMNET_CHUNK_DURATION_SECONDS))),
            offset_db=float(seg.get("rolling_offset_db", DEFAULT_ROLLING_OFFSET_DB)),
        )
    return float(seg.get("active_dba_threshold", 45.0))


def segment_acoustic_events(
    chunks: list[AcousticChunk],
    *,
    label_map: dict[str, Any] | None = None,
    theme_by_label: dict[str, str] | None = None,
) -> list[AcousticEvent]:
    """Group chunks that stand out above the background into acoustic events.

    Up to ``max_gap_chunks`` quieter chunks are bridged inside an event; quiet
    chunks at the end are trimmed. A time gap or a different source file always
    ends the current event, and events longer than ``max_event_chunks`` are split.

    Dip splitting (``split_dip_db``, 0 disables): in continuous traffic the level
    may never fall back to the background, yet each passing car is a separate
    peak. When the level stays at least ``split_dip_db`` below the event's peak
    for ``SPLIT_DIP_MIN_CHUNKS`` readings and then rises at least as much again,
    a new event starts at the dip.
    """
    cfg = label_map or load_label_map()
    themes = theme_by_label if theme_by_label is not None else load_display_theme_map()
    seg = cfg.get("segmentation") or {}
    max_gap = int(seg.get("max_gap_chunks", 2))
    max_len = max(1, int(seg.get("max_event_chunks", DEFAULT_MAX_EVENT_CHUNKS)))
    split_dip = max(0.0, float(seg.get("split_dip_db", DEFAULT_SPLIT_DIP_DB)))
    thresholds = event_thresholds(chunks, seg)
    per_chunk = isinstance(thresholds, list)

    def _thr(i: int) -> float:
        return thresholds[i] if per_chunk else thresholds  # type: ignore[index,return-value]

    events: list[AcousticEvent] = []
    current: list[AcousticChunk] = []
    current_start = -1
    quiet_gap = 0
    bridged = 0
    # Dip tracking inside the current event.
    peak: float | None = None
    dip: float | None = None
    dip_pos = -1  # position of the dip within ``current``
    low_run = 0  # consecutive readings at least ``split_dip`` below the peak
    dip_confirmed = False

    def _track(level: float) -> None:
        nonlocal peak, dip, dip_pos, low_run, dip_confirmed
        if peak is None or level > peak:
            peak, dip, dip_pos = level, None, -1
            low_run, dip_confirmed = 0, False
            return
        if dip is None or level < dip:
            dip, dip_pos = level, len(current) - 1
        if split_dip and peak - level >= split_dip:
            low_run += 1
            if low_run >= SPLIT_DIP_MIN_CHUNKS:
                dip_confirmed = True
        else:
            low_run = 0

    def _split_at_dip() -> None:
        """Close the event before the dip; continue a new one from the dip."""
        nonlocal current, current_start, peak, dip, dip_pos, low_run, dip_confirmed
        tail = current[dip_pos:]
        tail_start = current_start + dip_pos
        current = current[:dip_pos]
        _flush()
        current, current_start = tail, tail_start
        peak = max(c.dba for c in tail)
        dip, dip_pos = None, -1
        low_run, dip_confirmed = 0, False

    def _flush() -> None:
        nonlocal current, quiet_gap, bridged, peak, dip, dip_pos, low_run, dip_confirmed
        while current and current[-1].dba < _thr(current_start + len(current) - 1):
            current.pop()
        if current:
            finished = finalize_event(
                current,
                bridged_gap_chunks=bridged,
                label_map=cfg,
                theme_by_label=themes,
                start_index=current_start,
            )
            if finished is not None:
                events.append(finished)
        current = []
        quiet_gap = 0
        bridged = 0
        peak, dip, dip_pos = None, None, -1
        low_run, dip_confirmed = 0, False

    prev: AcousticChunk | None = None
    for idx, chunk in enumerate(chunks):
        if current and prev is not None and _breaks_event(prev, chunk):
            _flush()
        prev = chunk
        level = float(chunk.dba)
        if level >= _thr(idx):
            if (
                split_dip
                and current
                and dip_confirmed
                and dip is not None
                and level - dip >= split_dip
                and dip_pos > 0
            ):
                _split_at_dip()
            if current and len(current) >= max_len:
                _flush()
            if current and quiet_gap:
                bridged += quiet_gap
            if not current:
                current_start = idx
            quiet_gap = 0
            current.append(chunk)
            _track(level)
            continue

        # Below threshold
        if not current:
            continue
        quiet_gap += 1
        if quiet_gap <= max_gap:
            current.append(chunk)
            _track(level)
            continue
        _flush()

    _flush()
    return events
