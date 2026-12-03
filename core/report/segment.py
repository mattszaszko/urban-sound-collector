"""Energy-envelope acoustic event segmentation and label resolution."""

from __future__ import annotations

import bisect
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Iterator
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


def iter_chunks(
    events: list[dict],
    *,
    zone: ZoneInfo,
    label_map: dict[str, Any] | None = None,
    theme_by_label: dict[str, str] | None = None,
    source_file: str | None = None,
    display_db_offset: float = 0.0,
) -> Iterator[AcousticChunk]:
    """Yield acoustic chunks one by one in file order (keeps quiet/gated rows with valid dBA)."""
    cfg = label_map or load_label_map()
    themes = theme_by_label if theme_by_label is not None else load_display_theme_map()
    offset = float(display_db_offset or 0.0)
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
        yield (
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


def prepare_chunks(
    events: Iterable[dict],
    *,
    zone: ZoneInfo,
    label_map: dict[str, Any] | None = None,
    theme_by_label: dict[str, str] | None = None,
    source_file: str | None = None,
    display_db_offset: float = 0.0,
) -> list[AcousticChunk]:
    """Build acoustic timeline chunks sorted by time (see ``iter_chunks``)."""
    out = list(
        iter_chunks(
            events,
            zone=zone,
            label_map=label_map,
            theme_by_label=theme_by_label,
            source_file=source_file,
            display_db_offset=display_db_offset,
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


class RollingThreshold:
    """Streaming version of the rolling background threshold.

    ``next(chunk)`` returns the event threshold for ``chunk``: the L90 of the
    preceding window + ``offset_db`` (L90 = level exceeded 90% of the time, i.e.
    the local background). The window restarts at time gaps and file boundaries.
    Memory is bounded by the window length.
    """

    def __init__(self, *, window_chunks: int, offset_db: float) -> None:
        self.window_chunks = max(1, int(window_chunks))
        self.offset_db = float(offset_db)
        self._ordered: list[float] = []   # sorted levels in the window
        self._fifo: list[float] = []      # same levels in arrival order
        self._head = 0
        self._prev: AcousticChunk | None = None

    def next(self, chunk: AcousticChunk) -> float:
        if self._prev is not None and _breaks_event(self._prev, chunk):
            self._ordered, self._fifo, self._head = [], [], 0
        self._prev = chunk
        n = len(self._fifo) - self._head
        if n == 0:
            background = float(chunk.dba)
        elif n < ROLLING_MIN_SAMPLES:
            background = self._ordered[0]
        else:
            background = self._ordered[int(0.1 * n)]
        level = float(chunk.dba)
        bisect.insort(self._ordered, level)
        self._fifo.append(level)
        if len(self._fifo) - self._head > self.window_chunks:
            old = self._fifo[self._head]
            self._head += 1
            del self._ordered[bisect.bisect_left(self._ordered, old)]
            if self._head > 4 * self.window_chunks:  # compact the consumed prefix
                self._fifo = self._fifo[self._head:]
                self._head = 0
        return background + self.offset_db


class FixedThreshold:
    def __init__(self, threshold_db: float) -> None:
        self.threshold_db = float(threshold_db)

    def next(self, chunk: AcousticChunk) -> float:  # noqa: ARG002 - same API as rolling
        return self.threshold_db


def make_threshold(seg: dict[str, Any]) -> RollingThreshold | FixedThreshold:
    """Rolling per-chunk threshold, or one fixed dBA threshold for other modes."""
    mode = str(seg.get("threshold_mode") or DEFAULT_THRESHOLD_MODE)
    if mode == "rolling":
        window_s = float(seg.get("rolling_window_s", DEFAULT_ROLLING_WINDOW_S))
        return RollingThreshold(
            window_chunks=int(round(window_s / float(YAMNET_CHUNK_DURATION_SECONDS))),
            offset_db=float(seg.get("rolling_offset_db", DEFAULT_ROLLING_OFFSET_DB)),
        )
    return FixedThreshold(float(seg.get("active_dba_threshold", 45.0)))


def rolling_thresholds(
    chunks: list[AcousticChunk],
    *,
    window_chunks: int,
    offset_db: float,
) -> list[float]:
    """Per-chunk event thresholds for a list (see ``RollingThreshold``)."""
    roll = RollingThreshold(window_chunks=window_chunks, offset_db=offset_db)
    return [roll.next(c) for c in chunks]


def event_thresholds(chunks: list[AcousticChunk], seg: dict[str, Any]) -> list[float]:
    thr = make_threshold(seg)
    return [thr.next(c) for c in chunks]


class EventSegmenter:
    """Streaming event detection: feed chunks in time order, get events as they close.

    Up to ``max_gap_chunks`` quieter chunks are bridged inside an event; quiet
    chunks at the end are trimmed. A time gap or a different source file always
    ends the current event, and events longer than ``max_event_chunks`` are split.

    Dip splitting (``split_dip_db``, 0 disables): in continuous traffic the level
    may never fall back to the background, yet each passing car is a separate
    peak. When the level stays at least ``split_dip_db`` below the event's peak
    for ``SPLIT_DIP_MIN_CHUNKS`` readings and then rises at least as much again,
    a new event starts at the dip.

    Every chunk is reported exactly once, in time order of release, either via
    ``on_event(event, members)`` or ``on_plain(chunk)`` (outside any event).
    Only the currently open event is buffered, so memory stays bounded.
    """

    def __init__(
        self,
        *,
        label_map: dict[str, Any] | None = None,
        theme_by_label: dict[str, str] | None = None,
        on_event: Any = None,
        on_plain: Any = None,
    ) -> None:
        self.cfg = label_map or load_label_map()
        self.themes = theme_by_label if theme_by_label is not None else load_display_theme_map()
        seg = self.cfg.get("segmentation") or {}
        self.max_gap = int(seg.get("max_gap_chunks", 2))
        self.max_len = max(1, int(seg.get("max_event_chunks", DEFAULT_MAX_EVENT_CHUNKS)))
        self.split_dip = max(0.0, float(seg.get("split_dip_db", DEFAULT_SPLIT_DIP_DB)))
        self.threshold = make_threshold(seg)
        self.on_event = on_event or (lambda ev, members: None)
        self.on_plain = on_plain or (lambda chunk: None)
        self.index = -1
        self._current: list[AcousticChunk] = []
        self._thr: list[float] = []
        self._start = -1
        self._quiet_gap = 0
        self._bridged = 0
        self._prev: AcousticChunk | None = None
        self._reset_dip()

    def _reset_dip(self) -> None:
        self._peak: float | None = None
        self._dip: float | None = None
        self._dip_pos = -1
        self._low_run = 0
        self._dip_confirmed = False

    def _track(self, level: float) -> None:
        if self._peak is None or level > self._peak:
            self._peak = level
            self._dip, self._dip_pos = None, -1
            self._low_run, self._dip_confirmed = 0, False
            return
        if self._dip is None or level < self._dip:
            self._dip, self._dip_pos = level, len(self._current) - 1
        if self.split_dip and self._peak - level >= self.split_dip:
            self._low_run += 1
            if self._low_run >= SPLIT_DIP_MIN_CHUNKS:
                self._dip_confirmed = True
        else:
            self._low_run = 0

    def _flush(self) -> None:
        trailing: list[AcousticChunk] = []
        while self._current and self._current[-1].dba < self._thr[-1]:
            trailing.append(self._current.pop())
            self._thr.pop()
        if self._current:
            finished = finalize_event(
                self._current,
                bridged_gap_chunks=self._bridged,
                label_map=self.cfg,
                theme_by_label=self.themes,
                start_index=self._start,
            )
            if finished is not None:
                self.on_event(finished, self._current)
            else:
                for c in self._current:
                    self.on_plain(c)
        for c in reversed(trailing):
            self.on_plain(c)
        self._current, self._thr = [], []
        self._quiet_gap = 0
        self._bridged = 0
        self._reset_dip()

    def _split_at_dip(self) -> None:
        """Close the event before the dip; continue a new one from the dip."""
        pos = self._dip_pos
        tail, tail_thr = self._current[pos:], self._thr[pos:]
        tail_start = self._start + pos
        self._current, self._thr = self._current[:pos], self._thr[:pos]
        self._flush()
        self._current, self._thr, self._start = tail, tail_thr, tail_start
        self._peak = max(c.dba for c in tail)

    def feed(self, chunk: AcousticChunk) -> None:
        self.index += 1
        idx = self.index
        thr = self.threshold.next(chunk)
        if self._current and self._prev is not None and _breaks_event(self._prev, chunk):
            self._flush()
        self._prev = chunk
        level = float(chunk.dba)
        if level >= thr:
            if (
                self.split_dip
                and self._current
                and self._dip_confirmed
                and self._dip is not None
                and level - self._dip >= self.split_dip
                and self._dip_pos > 0
            ):
                self._split_at_dip()
            if self._current and len(self._current) >= self.max_len:
                self._flush()
            if self._current and self._quiet_gap:
                self._bridged += self._quiet_gap
            if not self._current:
                self._start = idx
            self._quiet_gap = 0
            self._current.append(chunk)
            self._thr.append(thr)
            self._track(level)
            return

        # Below threshold
        if not self._current:
            self.on_plain(chunk)
            return
        self._quiet_gap += 1
        if self._quiet_gap <= self.max_gap:
            self._current.append(chunk)
            self._thr.append(thr)
            self._track(level)
            return
        self._flush()
        self.on_plain(chunk)

    def close(self) -> None:
        self._flush()


def segment_acoustic_events(
    chunks: list[AcousticChunk],
    *,
    label_map: dict[str, Any] | None = None,
    theme_by_label: dict[str, str] | None = None,
) -> list[AcousticEvent]:
    """Group chunks that stand out above the background into acoustic events.

    Batch wrapper around ``EventSegmenter`` (see there for the rules).
    """
    events: list[AcousticEvent] = []
    seg = EventSegmenter(
        label_map=label_map,
        theme_by_label=theme_by_label,
        on_event=lambda ev, members: events.append(ev),
    )
    for chunk in chunks:
        seg.feed(chunk)
    seg.close()
    return events
