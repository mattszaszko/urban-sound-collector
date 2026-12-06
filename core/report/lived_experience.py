"""Lived Experience & Health Impact card — exterior levels + Dutch glazing heuristics.

Lden is computed for scoring (home-office / annoyance framing) but must not be
shown in the report UI. Sleep badges use outdoor night Leq from complete nights
plus a count of loud night events. Indoor estimates apply fixed open/closed
façade attenuation (not measured indoor levels).
"""

from __future__ import annotations

import math
from typing import Any

from core.report.periods import (
    DAY_HOURS,
    DAYTIME_HOURS,
    EVENING_HOURS,
    MIN_NIGHT_COVERAGE_S,
    PERIOD_DAY,
    PERIOD_EVENING,
    PERIOD_LENGTH_H,
    PERIOD_NIGHT,
    chunk_seconds,
    night_key,
    period_for_hour,
    period_has_coverage,
)
from core.report.segment import AcousticChunk
from core.report.stats import leq_from_energy

# Backwards-compatible names (EU Environmental Noise Directive periods, local).
LDEN_DAY_HOURS = DAY_HOURS            # 07–18
LDEN_EVENING_HOURS = EVENING_HOURS    # 19–22

# Dutch double-glazing / ventilation heuristics (dB).
ATTEN_CLOSED_DB = 30.0
ATTEN_OPEN_DB = 15.0
INDOOR_FLOOR_DB = 20.0

# Indoor dBA badge thresholds (WHO-oriented heuristics).
SLEEP_OK_CLOSED = 30.0
SLEEP_OK_OPEN = 40.0
SLEEP_ALERT_OPEN = 45.0

OFFICE_OK_CLOSED = 35.0
OFFICE_WATCH_CLOSED = 45.0
OFFICE_ALERT_CLOSED = 50.0
# Without full day/evening/night coverage, fall back to the 07–19 day level
# when at least this much daytime audio exists.
OFFICE_MIN_DAY_S = 2 * 3600.0

BABY_OK_CLOSED = 30.0
BABY_WATCH_OPEN = 40.0
BABY_PEAK_ALERT_DB = 70.0  # outdoor LAFmax spike concern

# WHO Environmental Noise Guidelines (Europe, 2018) — road traffic, outdoor façade.
# Lden guideline is used only for scoring; UI never labels the value as Lden.
WHO_ROAD_LNIGHT_DB = 45.0
WHO_ROAD_LDEN_DB = 53.0

# WHO Guidelines for Community Noise (1999): indoor LAmax 45 dB should not be
# exceeded more than 10–15 times per night. Outdoor thresholds follow the same
# façade assumptions as the indoor estimates.
NIGHT_EVENT_INDOOR_DB = 45.0
NIGHT_EVENT_OPEN_DB = NIGHT_EVENT_INDOOR_DB + ATTEN_OPEN_DB      # 60 outdoors
NIGHT_EVENT_CLOSED_DB = NIGHT_EVENT_INDOOR_DB + ATTEN_CLOSED_DB  # 75 outdoors
NIGHT_EVENTS_GUIDELINE_MIN = 10
NIGHT_EVENTS_GUIDELINE_MAX = 15
# One loud moment lasts this long from its first peak (e.g. one passing truck).
# A peak later than that starts a new moment, so a long loud stretch counts as
# one moment per 30 s instead of one in total. Measured from the moment's start,
# not its last peak: peaks above 75 dB are also above 60 dB, and counted this way
# the closed-window count can never exceed the open-window count.
NIGHT_EVENT_MIN_GAP_S = 30.0


def indoor_from_exterior(exterior_db: float | None, atten_db: float) -> float | None:
    if exterior_db is None:
        return None
    return round(max(INDOOR_FLOOR_DB, float(exterior_db) - float(atten_db)), 1)


def _peak_level(chunk: AcousticChunk) -> float:
    return float(chunk.lafmax) if chunk.lafmax is not None else float(chunk.dba)


def count_peak_events(
    chunks: list[AcousticChunk],
    threshold_db: float,
    *,
    min_gap_s: float = NIGHT_EVENT_MIN_GAP_S,
) -> int:
    """Count separate moments where the peak level reaches ``threshold_db``."""
    events = 0
    moment_start = None
    for c in sorted(chunks, key=lambda c: c.dt_utc):
        if _peak_level(c) < threshold_db:
            continue
        if moment_start is None or (c.dt_utc - moment_start).total_seconds() > min_gap_s:
            events += 1
            moment_start = c.dt_utc
    return events


class NightStats:
    """Running totals for one night (23:00–07:00), fed in time order."""

    __slots__ = ("n", "energy", "peak", "open_events", "closed_events", "_last_open", "_last_closed")

    def __init__(self) -> None:
        self.n = 0
        self.energy = 0.0
        self.peak: float | None = None
        self.open_events = 0
        self.closed_events = 0
        self._last_open: float | None = None
        self._last_closed: float | None = None

    def add(self, dba: float, peak: float, t: float) -> None:
        self.n += 1
        self.energy += 10.0 ** (float(dba) / 10.0)
        if self.peak is None or peak > self.peak:
            self.peak = peak
        # _last_open / _last_closed: when the current loud moment started.
        if peak >= NIGHT_EVENT_OPEN_DB:
            if self._last_open is None or t - self._last_open > NIGHT_EVENT_MIN_GAP_S:
                self.open_events += 1
                self._last_open = t
        if peak >= NIGHT_EVENT_CLOSED_DB:
            if self._last_closed is None or t - self._last_closed > NIGHT_EVENT_MIN_GAP_S:
                self.closed_events += 1
                self._last_closed = t

    def merge(self, other: "NightStats") -> None:
        # Recordings of one night are counted separately and added up.
        self.n += other.n
        self.energy += other.energy
        if other.peak is not None and (self.peak is None or other.peak > self.peak):
            self.peak = other.peak
        self.open_events += other.open_events
        self.closed_events += other.closed_events

    def to_dict(self) -> dict[str, Any]:
        return {"n": self.n, "e": self.energy, "p": self.peak, "o": self.open_events, "c": self.closed_events}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "NightStats":
        ns = cls()
        ns.n, ns.energy, ns.peak = int(data["n"]), float(data["e"]), data.get("p")
        ns.open_events, ns.closed_events = int(data["o"]), int(data["c"])
        return ns


class LivedInputs:
    """Everything Lived Experience, Lden and coverage need, as mergeable totals."""

    __slots__ = ("period_n", "day_energy", "evening_energy", "daytime_peak", "nights")

    def __init__(self) -> None:
        self.period_n = {PERIOD_DAY: 0, PERIOD_EVENING: 0, PERIOD_NIGHT: 0}
        self.day_energy = 0.0      # 07–19, for Lday
        self.evening_energy = 0.0  # 19–23, for Levening
        self.daytime_peak: float | None = None  # 07–23
        self.nights: dict[str, NightStats] = {}

    def add(self, chunk: AcousticChunk) -> None:
        """Feed chunks of one recording in time order."""
        hour = chunk.dt_local.hour
        period = period_for_hour(hour)
        self.period_n[period] += 1
        level = float(chunk.dba)
        peak = _peak_level(chunk)
        if period == PERIOD_NIGHT:
            key = night_key(chunk)
            ns = self.nights.get(key.isoformat()) if key else None
            if ns is None and key is not None:
                ns = self.nights[key.isoformat()] = NightStats()
            if ns is not None:
                ns.add(level, peak, chunk.dt_utc.timestamp())
            return
        energy = 10.0 ** (level / 10.0)
        if period == PERIOD_DAY:
            self.day_energy += energy
        else:
            self.evening_energy += energy
        if hour in DAYTIME_HOURS and (self.daytime_peak is None or peak > self.daytime_peak):
            self.daytime_peak = peak

    def merge(self, other: "LivedInputs") -> None:
        for k, v in other.period_n.items():
            self.period_n[k] += v
        self.day_energy += other.day_energy
        self.evening_energy += other.evening_energy
        if other.daytime_peak is not None and (
            self.daytime_peak is None or other.daytime_peak > self.daytime_peak
        ):
            self.daytime_peak = other.daytime_peak
        for key, ns in other.nights.items():
            if key in self.nights:
                self.nights[key].merge(ns)
            else:
                self.nights[key] = NightStats.from_dict(ns.to_dict())

    def complete_nights(self) -> dict[str, NightStats]:
        return {k: v for k, v in self.nights.items() if chunk_seconds(v.n) >= MIN_NIGHT_COVERAGE_S}

    def coverage(self) -> dict[str, Any]:
        """Same shape as ``periods.coverage_summary``."""
        secs = {k: round(chunk_seconds(n), 1) for k, n in self.period_n.items()}
        complete = self.complete_nights()
        partial = [v for k, v in self.nights.items() if k not in complete]
        return {
            "seconds": secs,
            "complete_nights": len(complete),
            "partial_nights": len(partial),
            "night_seconds_partial": round(sum(chunk_seconds(v.n) for v in partial), 1),
            "day_ok": period_has_coverage(PERIOD_DAY, secs[PERIOD_DAY]),
            "evening_ok": period_has_coverage(PERIOD_EVENING, secs[PERIOD_EVENING]),
            "night_ok": bool(complete),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "period_n": self.period_n,
            "day_e": self.day_energy,
            "evening_e": self.evening_energy,
            "daytime_peak": self.daytime_peak,
            "nights": {k: v.to_dict() for k, v in self.nights.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LivedInputs":
        li = cls()
        li.period_n = {k: int(v) for k, v in data["period_n"].items()}
        li.day_energy = float(data["day_e"])
        li.evening_energy = float(data["evening_e"])
        li.daytime_peak = data.get("daytime_peak")
        li.nights = {k: NightStats.from_dict(v) for k, v in (data.get("nights") or {}).items()}
        return li


def lived_inputs_from_chunks(chunks: list[AcousticChunk]) -> LivedInputs:
    li = LivedInputs()
    for c in sorted(chunks, key=lambda c: c.dt_utc):
        li.add(c)
    return li


def night_event_stats(nights: dict[Any, Any]) -> dict[str, Any] | None:
    """Loud peaks per complete night, for windows open and closed.

    Accepts ``NightStats`` values, or lists of chunks (counted on the fly).
    """
    if not nights:
        return None
    open_counts, closed_counts = [], []
    for value in nights.values():
        if isinstance(value, NightStats):
            open_counts.append(value.open_events)
            closed_counts.append(value.closed_events)
        else:
            open_counts.append(count_peak_events(value, NIGHT_EVENT_OPEN_DB))
            closed_counts.append(count_peak_events(value, NIGHT_EVENT_CLOSED_DB))
    n = len(open_counts)
    return {
        "nights": n,
        "per_night_open": round(sum(open_counts) / n, 1),
        "per_night_closed": round(sum(closed_counts) / n, 1),
        "worst_night_open": max(open_counts),
        "worst_night_closed": max(closed_counts),
        "threshold_open_db": NIGHT_EVENT_OPEN_DB,
        "threshold_closed_db": NIGHT_EVENT_CLOSED_DB,
        "guideline_min": NIGHT_EVENTS_GUIDELINE_MIN,
        "guideline_max": NIGHT_EVENTS_GUIDELINE_MAX,
    }


def lden_from_levels(
    day: float | None, evening: float | None, night: float | None
) -> float | None:
    """24-hour average with +5 dB evening and +10 dB night (None if a level is missing)."""
    if day is None or evening is None or night is None:
        return None
    terms = (
        (PERIOD_LENGTH_H["day"], day, 0.0),
        (PERIOD_LENGTH_H["evening"], evening, 5.0),
        (PERIOD_LENGTH_H["night"], night, 10.0),
    )
    total_h = sum(h for h, _, _ in terms)
    acc = sum(h * (10.0 ** ((level + pen) / 10.0)) for h, level, pen in terms)
    return round(10.0 * math.log10(acc / total_h), 1)


def lden_from_inputs(inp: LivedInputs) -> dict[str, Any]:
    """EU-style Lden from day / evening / night energetic means.

    Night uses complete nights only (≥ 6 h between 23:00 and 07:00). Lden is
    only returned when day, evening and night each have enough coverage; it is
    never re-weighted from missing periods.
    """
    complete = inp.complete_nights()
    day = leq_from_energy(inp.day_energy, inp.period_n[PERIOD_DAY])
    evening = leq_from_energy(inp.evening_energy, inp.period_n[PERIOD_EVENING])
    night = leq_from_energy(
        sum(v.energy for v in complete.values()), sum(v.n for v in complete.values())
    )
    coverage = inp.coverage()

    lden: float | None = None
    if coverage["day_ok"] and coverage["evening_ok"] and coverage["night_ok"]:
        lden = lden_from_levels(day, evening, night)

    return {
        "lden_db": lden,
        "lday_db": day,
        "levening_db": evening,
        "lnight_db": night,
        "has_day": day is not None,
        "has_evening": evening is not None,
        "has_night": night is not None,
        "coverage": coverage,
    }


def compute_lden_db(chunks: list[AcousticChunk]) -> dict[str, Any]:
    return lden_from_inputs(lived_inputs_from_chunks(chunks))


def _badge(label: str, tone: str) -> dict[str, str]:
    return {"label": label, "tone": tone}


def _partial_night_hours(coverage: dict[str, Any]) -> float:
    return round(float(coverage.get("night_seconds_partial") or 0.0) / 3600.0, 1)


def _sleep_dimension(
    *,
    lnight: float | None,
    indoor_closed: float | None,
    indoor_open: float | None,
    events: dict[str, Any] | None,
    coverage: dict[str, Any],
) -> dict[str, Any]:
    period = "Night (23:00–07:00)"
    if lnight is None or indoor_closed is None or indoor_open is None:
        partial_h = _partial_night_hours(coverage)
        if partial_h > 0:
            badge = _badge("Full night needed", "watch")
            summary = (
                f"Only {partial_h:g} h of night recorded — a verdict needs at least "
                f"{MIN_NIGHT_COVERAGE_S / 3600:g} h between 23:00 and 07:00."
            )
        else:
            badge = _badge("Night data needed", "watch")
            summary = "Not enough night audio yet — add overnight recordings."
        return {
            "id": "sleep",
            "title": "Sleep Quality & Rest",
            "icon": "sleep",
            "period_label": period,
            "badge": badge,
            "summary": summary,
            "exterior_db": lnight,
            "indoor_closed_db": indoor_closed,
            "indoor_open_db": indoor_open,
            "night_events": None,
        }

    if indoor_closed <= SLEEP_OK_CLOSED and indoor_open <= SLEEP_OK_OPEN:
        badge = _badge("Well protected", "ok")
        summary = "Quiet enough for sleep with windows closed or open."
    elif indoor_closed <= SLEEP_OK_CLOSED and indoor_open <= SLEEP_ALERT_OPEN:
        badge = _badge("Protected if windows closed", "watch")
        summary = "Fine with windows closed; open windows can interrupt sleep."
    elif indoor_closed <= SLEEP_OK_OPEN:
        badge = _badge("Easily disrupted when open", "watch")
        summary = "Keep windows closed for uninterrupted rest."
    else:
        badge = _badge("High sleep disruption risk", "alert")
        summary = "Even closed windows may not fully protect sleep."

    # Frequent loud peaks wake people even when the night average is low.
    if events is not None and badge["tone"] != "alert":
        if events["per_night_closed"] > NIGHT_EVENTS_GUIDELINE_MAX:
            badge = _badge("High sleep disruption risk", "alert")
            summary = "Frequent loud peaks can wake you even with windows closed."
        elif events["per_night_open"] > NIGHT_EVENTS_GUIDELINE_MAX and badge["tone"] == "ok":
            badge = _badge("Protected if windows closed", "watch")
            summary = "The night is quiet on average, but loud peaks can wake you with windows open."

    return {
        "id": "sleep",
        "title": "Sleep Quality & Rest",
        "icon": "sleep",
        "period_label": period,
        "badge": badge,
        "summary": summary,
        "exterior_db": lnight,
        "indoor_closed_db": indoor_closed,
        "indoor_open_db": indoor_open,
        "night_events": events,
    }


def _office_dimension(
    *,
    level: float | None,
    period: str,
    indoor_closed: float | None,
    indoor_open: float | None,
) -> dict[str, Any]:
    if level is None or indoor_closed is None or indoor_open is None:
        return {
            "id": "office",
            "title": "Home Office Suitability",
            "icon": "office",
            "period_label": period,
            "badge": _badge("Daytime data needed", "watch"),
            "summary": "Not enough daytime audio yet — include working hours.",
            "exterior_db": level,
            "indoor_closed_db": indoor_closed,
            "indoor_open_db": indoor_open,
        }

    if indoor_closed <= OFFICE_OK_CLOSED and indoor_open <= OFFICE_WATCH_CLOSED:
        badge = _badge("Good with windows closed", "ok")
        summary = "Quiet enough for calls and focus with windows closed."
    elif indoor_closed <= OFFICE_WATCH_CLOSED:
        badge = _badge("Calls need windows closed", "watch")
        summary = "Workable when closed; open windows hurt calls and focus."
    elif indoor_closed <= OFFICE_ALERT_CLOSED:
        badge = _badge("Distracting with windows open", "watch")
        summary = "Keep windows closed for meetings and deep work."
    else:
        badge = _badge("Distracting even closed", "alert")
        summary = "Noticeable backdrop even with windows closed."

    return {
        "id": "office",
        "title": "Home Office Suitability",
        "icon": "office",
        "period_label": period,
        "badge": badge,
        "summary": summary,
        "exterior_db": level,
        "indoor_closed_db": indoor_closed,
        "indoor_open_db": indoor_open,
    }


def _baby_dimension(
    *,
    lnight: float | None,
    night_closed: float | None,
    night_open: float | None,
    night_peak: float | None,
    day_closed: float | None,
    day_open: float | None,
    day_peak: float | None,
) -> dict[str, Any]:
    # Prefer complete nights for bedtime levels; fall back to daytime naps.
    if night_closed is not None:
        period = "Night (naps & bedtime)"
        closed_level = night_closed
        open_level = night_open
        exterior = lnight
        peak = night_peak
    elif day_closed is not None:
        period = "Daytime (naps)"
        closed_level = day_closed
        open_level = day_open
        exterior = None  # day mean only; avoid exposing weighted average
        peak = day_peak
    else:
        period = "Naps & bedtime"
        closed_level = None
        open_level = None
        exterior = lnight
        peak = None

    if closed_level is None and open_level is None:
        return {
            "id": "baby",
            "title": "Baby Rest Experience",
            "icon": "baby",
            "period_label": period,
            "badge": _badge("More data needed", "watch"),
            "summary": "Not enough day or night coverage for nap and bedtime.",
            "exterior_db": exterior,
            "indoor_closed_db": closed_level,
            "indoor_open_db": open_level,
        }

    spike = peak is not None and float(peak) >= BABY_PEAK_ALERT_DB
    closed_ok = closed_level is not None and closed_level <= BABY_OK_CLOSED
    open_sensitive = open_level is not None and open_level > BABY_WATCH_OPEN

    if spike or (open_sensitive and not closed_ok):
        badge = _badge("Sensitive Environment Alert", "alert")
        summary = (
            "Loud peaks can startle light sleepers — keep windows closed for naps."
            if spike
            else "Open windows let road noise through that can startle naps."
        )
    elif open_sensitive and closed_ok:
        badge = _badge("Sensitive when windows open", "watch")
        summary = "Protected with windows closed; open windows can startle naps."
    else:
        badge = _badge("Protected naps (windows closed)", "ok")
        summary = "Typical street noise stays manageable with windows closed."

    return {
        "id": "baby",
        "title": "Baby Rest Experience",
        "icon": "baby",
        "period_label": period,
        "badge": badge,
        "summary": summary,
        "exterior_db": exterior,
        "indoor_closed_db": closed_level,
        "indoor_open_db": open_level,
    }


def _who_dimension(
    *,
    lnight: float | None,
    lden: float | None,
    coverage: dict[str, Any],
) -> dict[str, Any]:
    """Outdoor WHO road-traffic guideline card (positive if under, negative if over)."""
    checks: list[dict[str, Any]] = []
    if lnight is not None:
        meets_night = float(lnight) <= WHO_ROAD_LNIGHT_DB
        delta_n = round(float(lnight) - WHO_ROAD_LNIGHT_DB, 1)
        checks.append(
            {
                "id": "night",
                "label": "Night outdoors",
                "measured_db": round(float(lnight), 1),
                "guideline_db": WHO_ROAD_LNIGHT_DB,
                "meets": meets_night,
                "delta_db": delta_n,
            }
        )
    if lden is not None:
        meets_day = float(lden) <= WHO_ROAD_LDEN_DB
        delta_d = round(float(lden) - WHO_ROAD_LDEN_DB, 1)
        checks.append(
            {
                "id": "full_day",
                "label": "Around-the-clock outdoors",
                "measured_db": round(float(lden), 1),
                "guideline_db": WHO_ROAD_LDEN_DB,
                "meets": meets_day,
                # Value comes from EU day–evening–night average; never name Lden in UI.
                "delta_db": delta_d,
            }
        )

    if not checks:
        if coverage.get("partial_nights"):
            summary = "Record at least one full night (23:00–07:00) to compare with WHO limits."
        else:
            summary = "Add day and night coverage to compare with WHO limits."
        return {
            "id": "who",
            "title": "WHO Noise Guideline",
            "icon": "who",
            "period_label": "Outdoor façade (road traffic)",
            "badge": _badge("More data needed", "watch"),
            "summary": summary,
            "checks": [],
            "indoor_closed_db": None,
            "indoor_open_db": None,
            "exterior_db": None,
        }

    meets_all = all(c["meets"] for c in checks)
    meets_any = any(c["meets"] for c in checks)
    if meets_all:
        badge = _badge("Within WHO guideline", "ok")
        summary = "Outdoor levels stay within WHO road-traffic limits."
    elif meets_any:
        badge = _badge("Partly above WHO guideline", "watch")
        summary = "Some outdoor periods exceed WHO road-traffic limits."
    else:
        badge = _badge("Above WHO guideline", "alert")
        summary = "Outdoor levels exceed WHO road-traffic limits."

    return {
        "id": "who",
        "title": "WHO Noise Guideline",
        "icon": "who",
        "period_label": "Outdoor façade (road traffic)",
        "badge": badge,
        "summary": summary,
        "checks": checks,
        "indoor_closed_db": None,
        "indoor_open_db": None,
        "exterior_db": lnight if lnight is not None else lden,
    }


def build_lived_experience(chunks: list[AcousticChunk]) -> dict[str, Any] | None:
    """Build Lived Experience payload for zone_a, or None if no chunks."""
    if not chunks:
        return None
    return lived_from_inputs(lived_inputs_from_chunks(chunks))


def lived_from_inputs(inp: LivedInputs) -> dict[str, Any] | None:
    """Lived Experience payload from mergeable totals (see ``LivedInputs``)."""
    if not any(inp.period_n.values()):
        return None
    metrics = lden_from_inputs(inp)
    coverage = metrics["coverage"]
    complete_nights = inp.complete_nights()
    lden = metrics["lden_db"]
    lnight = metrics["lnight_db"]
    lday = metrics["lday_db"]

    night_peak = max((v.peak for v in complete_nights.values() if v.peak is not None), default=None)
    day_peak = inp.daytime_peak
    events = night_event_stats(complete_nights)

    # Office: full day–evening–night average when available, else the day level.
    if lden is not None:
        office_level, office_period = lden, "Day–evening–night average"
    elif lday is not None and float(coverage["seconds"]["day"]) >= OFFICE_MIN_DAY_S:
        office_level, office_period = lday, "Daytime (07:00–19:00)"
    else:
        office_level, office_period = None, "Daytime (07:00–19:00)"

    sleep_closed = indoor_from_exterior(lnight, ATTEN_CLOSED_DB)
    sleep_open = indoor_from_exterior(lnight, ATTEN_OPEN_DB)

    dimensions = [
        _sleep_dimension(
            lnight=lnight,
            indoor_closed=sleep_closed,
            indoor_open=sleep_open,
            events=events,
            coverage=coverage,
        ),
        _office_dimension(
            level=office_level,
            period=office_period,
            indoor_closed=indoor_from_exterior(office_level, ATTEN_CLOSED_DB),
            indoor_open=indoor_from_exterior(office_level, ATTEN_OPEN_DB),
        ),
        _baby_dimension(
            lnight=lnight,
            night_closed=sleep_closed,
            night_open=sleep_open,
            night_peak=night_peak,
            day_closed=indoor_from_exterior(lday, ATTEN_CLOSED_DB),
            day_open=indoor_from_exterior(lday, ATTEN_OPEN_DB),
            day_peak=day_peak,
        ),
        _who_dimension(lnight=lnight, lden=lden, coverage=coverage),
    ]

    insufficient = lden is None
    warning = None
    if lnight is None:
        partial_h = _partial_night_hours(coverage)
        if partial_h > 0:
            warning = (
                f"Only part of a night was recorded ({partial_h:g} h) — sleep and WHO "
                f"night verdicts need at least {MIN_NIGHT_COVERAGE_S / 3600:g} h "
                "between 23:00 and 07:00."
            )
        else:
            warning = (
                "Sleep judgment is limited — little or no nighttime audio in this selection."
            )
    elif lden is None:
        warning = (
            "The around-the-clock WHO check needs fuller day (07–19) and evening "
            "(19–23) coverage."
        )

    nights = coverage["complete_nights"]
    basis = f"Based on {nights} full night{'s' if nights != 1 else ''}." if nights else None

    return {
        "title": "Lived Experience & Health Impact",
        "intro": (
            "Estimated indoor levels with typical Dutch double glazing "
            "(−30 dB closed, −15 dB open) — not measured indoors."
        ),
        "attenuation": {
            "closed_db": ATTEN_CLOSED_DB,
            "open_db": ATTEN_OPEN_DB,
        },
        "dimensions": dimensions,
        "insufficient_data": insufficient,
        "warning": warning,
        "basis": basis,
        "coverage": {
            "complete_nights": coverage["complete_nights"],
            "partial_nights": coverage["partial_nights"],
            "seconds": coverage["seconds"],
        },
        # Internal / tests — UI must not display lden_db or the word Lden.
        "metrics": {
            "lden_db": lden,
            "lnight_db": lnight,
            "lday_db": lday,
            "levening_db": metrics["levening_db"],
        },
    }
