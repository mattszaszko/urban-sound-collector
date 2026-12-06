"""Per-recording report summaries ("partials"): streaming, mergeable, cacheable.

A report used to load every ~1 s reading of every selected recording into
memory. Instead, each recording is read once, line by line, into a
``ReportPartial`` that keeps only what the report needs:

- 0.1 dB level histograms + energy sums (percentiles, Leq) overall, daytime, night
- per clock hour and per calendar hour: levels, gated share, category seconds
- Lived Experience totals (periods, nights, loud night peaks)
- category seconds per period (time budget) and category energy per period
  (and per night, for levels of one source such as traffic)
- one compact record per sound event
- the loudest spaced moments with their ±45 s level snippet

Memory while reading is bounded (the open event, the 10-minute background
window and a few hundred peak candidates), whatever the recording length.
Partials of several recordings merge by adding up, and a partial can be saved
next to its recording so the next report skips reading it at all.

Recordings are processed independently: events and the rolling background
restart at file boundaries (as they already did between non-overlapping files).
"""

from __future__ import annotations

import heapq
from collections import Counter
from datetime import datetime
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from core.audio_constants import YAMNET_CHUNK_DURATION_SECONDS
from core.report.comfort import comfort_from_stats
from core.report.lived_experience import LivedInputs, lived_from_inputs
from core.report.macros import label_to_macro
from core.report.periods import DAYTIME_HOURS, NIGHT_HOURS, night_key, period_for_hour
from core.report.segment import (
    AcousticChunk,
    AcousticEvent,
    EventSegmenter,
    iter_chunks,
)
from core.report.stats import LevelHist
from core.report.timeutil import format_local, format_local_date
from core.report.votes import MACRO_UNCLASSIFIED

PARTIAL_VERSION = 2
QUIET_BACKGROUND = "Quiet background"
PEAK_CANDIDATES = 800        # enough for an exact greedy pick of 6 spaced peaks
PEAK_PICKS_PER_FILE = 6
PEAK_SEPARATION_S = 60.0
SNIPPET_HALF_WINDOW_S = 45.0
CHUNK_S = float(YAMNET_CHUNK_DURATION_SECONDS)


def _peak(chunk: AcousticChunk) -> float:
    return float(chunk.lafmax) if chunk.lafmax is not None else float(chunk.dba)


def _add_energy(into: dict[str, float], other: dict[str, float]) -> None:
    for cat, e in other.items():
        into[cat] = into.get(cat, 0.0) + float(e)


class EventLite:
    """The fields of an ``AcousticEvent`` the report uses, plus its start hour/date."""

    FIELDS = (
        "resolved_label", "macro", "start_local", "end_local", "peak_local", "peak_utc",
        "source_file", "duration_s", "max_dba", "max_lafmax", "leq_db", "chunk_count",
        "applied_rule", "start_hour", "start_date", "start_epoch",
    )
    __slots__ = FIELDS

    def __init__(self, **kw: Any) -> None:
        for f in self.FIELDS:
            setattr(self, f, kw.get(f))

    @classmethod
    def from_event(cls, ev: AcousticEvent, first: AcousticChunk) -> "EventLite":
        return cls(
            resolved_label=ev.resolved_label, macro=ev.macro, start_local=ev.start_local,
            end_local=ev.end_local, peak_local=ev.peak_local, peak_utc=ev.peak_utc,
            source_file=ev.source_file, duration_s=ev.duration_s, max_dba=ev.max_dba,
            max_lafmax=ev.max_lafmax, leq_db=ev.leq_db, chunk_count=ev.chunk_count,
            applied_rule=ev.applied_rule, start_hour=first.dt_local.hour,
            start_date=first.dt_local.date().isoformat(), start_epoch=first.dt_utc.timestamp(),
        )

    def to_list(self) -> list[Any]:
        return [getattr(self, f) for f in self.FIELDS]

    @classmethod
    def from_list(cls, row: list[Any]) -> "EventLite":
        return cls(**dict(zip(cls.FIELDS, row, strict=True)))


class HourStats:
    __slots__ = ("hist", "gated", "cats")

    def __init__(self) -> None:
        self.hist = LevelHist()
        self.gated = 0
        self.cats: Counter[str] = Counter()

    def merge(self, other: "HourStats") -> None:
        self.hist.merge(other.hist)
        self.gated += other.gated
        self.cats.update(other.cats)

    def stats(self) -> dict[str, Any]:
        """Leq, within-hour L90/L10 spread and gated share (like ``_bucket_loudness_stats``)."""
        n = self.hist.n
        if not n:
            return {"leq_db": None, "l90_db": None, "l10_db": None, "gated_pct": None,
                    "chunk_count": 0, "gated_count": 0}
        ln = self.hist.ln()
        return {
            "leq_db": self.hist.leq(),
            "l90_db": ln["l90_db"],
            "l10_db": ln["l10_db"],
            "gated_pct": round(100.0 * self.gated / n, 1),
            "chunk_count": n,
            "gated_count": self.gated,
        }

    def to_dict(self) -> dict[str, Any]:
        return {"h": self.hist.to_dict(), "g": self.gated, "c": dict(self.cats)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HourStats":
        hs = cls()
        hs.hist = LevelHist.from_dict(data["h"])
        hs.gated = int(data["g"])
        hs.cats = Counter({k: int(v) for k, v in (data.get("c") or {}).items()})
        return hs


class _Candidate:
    __slots__ = ("level", "t", "created_at", "dba", "local", "source_file", "before",
                 "after", "cat", "label", "dt_local")

    def __init__(self, chunk: AcousticChunk, before: list[tuple[float, float, datetime]]) -> None:
        self.level = _peak(chunk)
        self.t = chunk.dt_utc.timestamp()
        self.created_at = chunk.created_at
        self.dba = round(float(chunk.dba), 1)
        self.dt_local = chunk.dt_local
        self.local = format_local(chunk.dt_local)
        self.source_file = chunk.source_file
        self.before = before
        self.after: list[tuple[float, float, datetime]] = []
        self.cat: str | None = None
        self.label: str | None = None

    def snippet(self) -> dict[str, Any]:
        window = self.before + [(self.t, self.dba, self.dt_local)] + self.after
        peak_index = len(self.before)
        return {
            "dba": [round(v, 1) for _, v, _ in window],
            "peak_index": peak_index,
            "start_local": format_local(window[0][2]),
            "end_local": format_local(window[-1][2]),
        }


class ReportPartial:
    """Everything one or more recordings contribute to a report."""

    def __init__(self) -> None:
        self.recordings: list[dict[str, Any]] = []
        self.n = 0
        self.first_epoch: float | None = None
        self.last_epoch: float | None = None
        self.first_date: str | None = None
        self.last_date: str | None = None
        self.devices: Counter[str] = Counter()
        self.hist_all = LevelHist()
        self.hist_daytime = LevelHist()
        self.hist_night = LevelHist()
        self.ungated = 0
        self.lived = LivedInputs()
        self.clock = [HourStats() for _ in range(24)]
        self.hours: dict[str, HourStats] = {}
        self.budget: dict[str, Counter[str]] = {k: Counter() for k in ("total", "day", "evening", "night")}
        # Summed 10^(dBA/10) of the chunks assigned to each category, per period,
        # and per night (keyed like ``LivedInputs.nights``) for complete-night levels.
        self.cat_energy: dict[str, dict[str, float]] = {k: {} for k in ("day", "evening", "night")}
        self.cat_energy_nights: dict[str, dict[str, float]] = {}
        self.covered: dict[int, set[str]] = {}
        self.events: list[EventLite] = []
        self.picks: list[dict[str, Any]] = []

    # ── building from one recording ───────────────────────────────────
    @classmethod
    def from_events(
        cls,
        name: str,
        events: Iterable[dict],
        *,
        zone: ZoneInfo,
        label_map: dict[str, Any],
        themes: dict[str, str],
        display_db_offset: float = 0.0,
    ) -> "ReportPartial":
        part = cls()
        builder = _Builder(part, label_map=label_map, themes=themes)
        for chunk in iter_chunks(
            events,
            zone=zone,
            label_map=label_map,
            theme_by_label=themes,
            source_file=name,
            display_db_offset=display_db_offset,
        ):
            builder.add(chunk)
        builder.close()
        duration = None
        if part.n:
            span = (part.last_epoch or 0.0) - (part.first_epoch or 0.0)
            duration = round(span + CHUNK_S, 1) if span > 0 else round(part.n * CHUNK_S, 1)
        part.recordings = [{"name": name, "chunks": part.n, "duration_s": duration}]
        return part

    # ── merging ──────────────────────────────────────────────────────
    def merge(self, other: "ReportPartial") -> None:
        self.recordings.extend(other.recordings)
        self.n += other.n
        if other.first_epoch is not None and (self.first_epoch is None or other.first_epoch < self.first_epoch):
            self.first_epoch, self.first_date = other.first_epoch, other.first_date
        if other.last_epoch is not None and (self.last_epoch is None or other.last_epoch > self.last_epoch):
            self.last_epoch, self.last_date = other.last_epoch, other.last_date
        self.devices.update(other.devices)
        self.hist_all.merge(other.hist_all)
        self.hist_daytime.merge(other.hist_daytime)
        self.hist_night.merge(other.hist_night)
        self.ungated += other.ungated
        self.lived.merge(other.lived)
        for mine, theirs in zip(self.clock, other.clock, strict=True):
            mine.merge(theirs)
        for key, hs in other.hours.items():
            if key in self.hours:
                self.hours[key].merge(hs)
            else:
                self.hours[key] = HourStats.from_dict(hs.to_dict())
        for k, counter in other.budget.items():
            self.budget[k].update(counter)
        for k, energies in other.cat_energy.items():
            _add_energy(self.cat_energy.setdefault(k, {}), energies)
        for k, energies in other.cat_energy_nights.items():
            _add_energy(self.cat_energy_nights.setdefault(k, {}), energies)
        for hour, dates in other.covered.items():
            self.covered.setdefault(hour, set()).update(dates)
        self.events.extend(other.events)
        self.picks.extend(other.picks)

    @classmethod
    def merged(cls, parts: list["ReportPartial"]) -> "ReportPartial":
        out = cls()
        for p in parts:
            out.merge(p)
        out.events.sort(key=lambda e: e.start_epoch or 0.0)
        return out

    # ── persistence ──────────────────────────────────────────────────
    def to_dict(self) -> dict[str, Any]:
        return {
            "version": PARTIAL_VERSION,
            "recordings": self.recordings,
            "n": self.n,
            "first": [self.first_epoch, self.first_date],
            "last": [self.last_epoch, self.last_date],
            "devices": dict(self.devices),
            "hist_all": self.hist_all.to_dict(),
            "hist_daytime": self.hist_daytime.to_dict(),
            "hist_night": self.hist_night.to_dict(),
            "ungated": self.ungated,
            "lived": self.lived.to_dict(),
            "clock": [h.to_dict() for h in self.clock],
            "hours": {k: v.to_dict() for k, v in self.hours.items()},
            "budget": {k: dict(v) for k, v in self.budget.items()},
            "cat_energy": self.cat_energy,
            "cat_energy_nights": self.cat_energy_nights,
            "covered": {str(h): sorted(d) for h, d in self.covered.items()},
            "event_fields": list(EventLite.FIELDS),
            "events": [e.to_list() for e in self.events],
            "picks": self.picks,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReportPartial":
        if data.get("version") != PARTIAL_VERSION or data.get("event_fields") != list(EventLite.FIELDS):
            raise ValueError("incompatible report partial")
        p = cls()
        p.recordings = list(data["recordings"])
        p.n = int(data["n"])
        p.first_epoch, p.first_date = data["first"]
        p.last_epoch, p.last_date = data["last"]
        p.devices = Counter(data.get("devices") or {})
        p.hist_all = LevelHist.from_dict(data["hist_all"])
        p.hist_daytime = LevelHist.from_dict(data["hist_daytime"])
        p.hist_night = LevelHist.from_dict(data["hist_night"])
        p.ungated = int(data["ungated"])
        p.lived = LivedInputs.from_dict(data["lived"])
        p.clock = [HourStats.from_dict(h) for h in data["clock"]]
        p.hours = {k: HourStats.from_dict(v) for k, v in data["hours"].items()}
        p.budget = {k: Counter({c: int(n) for c, n in v.items()}) for k, v in data["budget"].items()}
        p.cat_energy = {k: {c: float(e) for c, e in v.items()} for k, v in data["cat_energy"].items()}
        p.cat_energy_nights = {
            k: {c: float(e) for c, e in v.items()} for k, v in data["cat_energy_nights"].items()
        }
        p.covered = {int(h): set(d) for h, d in data["covered"].items()}
        p.events = [EventLite.from_list(r) for r in data["events"]]
        p.picks = list(data["picks"])
        return p

    # ── report pieces ────────────────────────────────────────────────
    def comfort(self) -> dict[str, Any] | None:
        return comfort_from_stats(
            night=self.hist_night, daytime=self.hist_daytime, ungated=self.ungated, total=self.n
        )

    def lived_experience(self) -> dict[str, Any] | None:
        return lived_from_inputs(self.lived)

    def top_disturbances(self, limit: int = 3) -> list[dict[str, Any]]:
        """Loudest moments at least a minute apart, across all merged recordings."""
        ranked = sorted(self.picks, key=lambda r: (-r["level"], r["t"]))
        chosen: list[dict[str, Any]] = []
        for row in ranked:
            if any(abs(row["t"] - c["t"]) < PEAK_SEPARATION_S for c in chosen):
                continue
            chosen.append(row)
            if len(chosen) >= max(1, int(limit)):
                break
        return [{k: v for k, v in r.items() if k not in ("level", "t")} for r in chosen]


class _Builder:
    """Feeds one recording's chunks into a ``ReportPartial`` (streaming)."""

    def __init__(self, part: ReportPartial, *, label_map: dict[str, Any], themes: dict[str, str]) -> None:
        self.part = part
        self.cfg = label_map
        self.themes = themes
        self.seg = EventSegmenter(
            label_map=label_map,
            theme_by_label=themes,
            on_event=self._on_event,
            on_plain=self._on_plain,
        )
        # Peak candidates: min-heap of (level, seq) + data, with snippet collection.
        self._heap: list[tuple[float, int]] = []
        self._cands: dict[int, _Candidate] = {}
        self._seq = 0
        self._pending_cat: dict[int, int] = {}   # id(chunk) -> seq awaiting category
        self._collecting: list[_Candidate] = []  # candidates still collecting "after"
        self._ring: list[tuple[float, float, datetime]] = []  # last 45 s of this file

    # Category-independent parts, then the segmenter (which assigns categories).
    def add(self, chunk: AcousticChunk) -> None:
        part = self.part
        t = chunk.dt_utc.timestamp()
        part.n += 1
        if part.first_epoch is None:
            part.first_epoch, part.first_date = t, format_local_date(chunk.dt_local)
        part.last_epoch, part.last_date = t, format_local_date(chunk.dt_local)
        if chunk.device_id:
            part.devices[chunk.device_id] += 1
        hour = chunk.dt_local.hour
        part.hist_all.add(chunk.dba)
        if hour in DAYTIME_HOURS:
            part.hist_daytime.add(chunk.dba)
        if hour in NIGHT_HOURS:
            part.hist_night.add(chunk.dba)
        if not chunk.gated:
            part.ungated += 1
        part.lived.add(chunk)
        clock = part.clock[hour]
        clock.hist.add(chunk.dba)
        key = chunk.dt_local.replace(minute=0, second=0, microsecond=0).isoformat()
        hs = part.hours.get(key)
        if hs is None:
            hs = part.hours[key] = HourStats()
        hs.hist.add(chunk.dba)
        if chunk.gated:
            clock.gated += 1
            hs.gated += 1
        part.covered.setdefault(hour, set()).add(chunk.dt_local.date().isoformat())
        self._peaks(chunk, t)
        self.seg.feed(chunk)

    def _peaks(self, chunk: AcousticChunk, t: float) -> None:
        dba = round(float(chunk.dba), 1)
        point = (t, dba, chunk.dt_local)
        # Finish/extend snippets of earlier candidates.
        if self._collecting:
            still = []
            for cand in self._collecting:
                if cand.t + SNIPPET_HALF_WINDOW_S >= t:
                    cand.after.append(point)
                    still.append(cand)
            self._collecting = still
        level = _peak(chunk)
        if len(self._heap) < PEAK_CANDIDATES or level > self._heap[0][0]:
            before = [p for p in self._ring if p[0] >= t - SNIPPET_HALF_WINDOW_S]
            cand = _Candidate(chunk, before)
            self._seq += 1
            seq = self._seq
            self._cands[seq] = cand
            self._pending_cat[id(chunk)] = seq
            self._collecting.append(cand)
            if len(self._heap) < PEAK_CANDIDATES:
                heapq.heappush(self._heap, (level, seq))
            else:
                _, old = heapq.heapreplace(self._heap, (level, seq))
                evicted = self._cands.pop(old, None)
                if evicted is not None and evicted in self._collecting:
                    self._collecting.remove(evicted)
        self._ring.append(point)
        while self._ring and self._ring[0][0] < t - SNIPPET_HALF_WINDOW_S:
            self._ring.pop(0)

    def _assign(self, chunk: AcousticChunk, category: str, label: str | None) -> None:
        part = self.part
        period = period_for_hour(chunk.dt_local.hour)
        part.budget["total"][category] += 1
        part.budget[period][category] += 1
        energy = 10.0 ** (float(chunk.dba) / 10.0)
        bucket = part.cat_energy[period]
        bucket[category] = bucket.get(category, 0.0) + energy
        nk = night_key(chunk)
        if nk is not None:
            per_night = part.cat_energy_nights.setdefault(nk.isoformat(), {})
            per_night[category] = per_night.get(category, 0.0) + energy
        key = chunk.dt_local.replace(minute=0, second=0, microsecond=0).isoformat()
        part.hours[key].cats[category] += 1
        seq = self._pending_cat.pop(id(chunk), None)
        if seq is not None and seq in self._cands:
            self._cands[seq].cat, self._cands[seq].label = category, label

    def _on_event(self, ev: AcousticEvent, members: list[AcousticChunk]) -> None:
        self.part.events.append(EventLite.from_event(ev, members[0]))
        label = None if ev.macro == MACRO_UNCLASSIFIED else ev.resolved_label
        for c in members:
            self._assign(c, ev.macro, label)

    def _on_plain(self, chunk: AcousticChunk) -> None:
        if chunk.gated:
            self._assign(chunk, QUIET_BACKGROUND, None)
        elif chunk.vote_label:
            macro = label_to_macro(chunk.vote_label, label_map=self.cfg, theme_by_label=self.themes)
            self._assign(chunk, macro, str(chunk.vote_label))
        else:
            self._assign(chunk, MACRO_UNCLASSIFIED, None)

    def close(self) -> None:
        self.seg.close()
        ranked = sorted(self._cands.values(), key=lambda c: (-c.level, c.t))
        chosen: list[_Candidate] = []
        for cand in ranked:
            if any(abs(cand.t - c.t) < PEAK_SEPARATION_S for c in chosen):
                continue
            chosen.append(cand)
            if len(chosen) >= PEAK_PICKS_PER_FILE:
                break
        self.part.picks = [
            {
                "level": cand.level,
                "t": cand.t,
                "lafmax_db": round(cand.level, 1),
                "dba": cand.dba,
                "category": cand.cat,
                "label": cand.label,
                "at_local": cand.local,
                "at_utc": cand.created_at,
                "source_file": cand.source_file,
                "snippet": cand.snippet(),
            }
            for cand in chosen
        ]
