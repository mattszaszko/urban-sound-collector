"""Shared day / evening / night periods and night coverage helpers.

All report modules use the EU Environmental Noise Directive periods (local time):
day 07:00–18:59, evening 19:00–22:59, night 23:00–06:59. "Daytime" (anything
that is not night, 07:00–22:59) is used where only a two-way split makes sense.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Iterable

from core.audio_constants import YAMNET_CHUNK_DURATION_SECONDS
from core.report.segment import AcousticChunk

DAY_HOURS = frozenset(range(7, 19))
EVENING_HOURS = frozenset(range(19, 23))
NIGHT_HOURS = frozenset({23, 0, 1, 2, 3, 4, 5, 6})
DAYTIME_HOURS = DAY_HOURS | EVENING_HOURS

PERIOD_DAY = "day"
PERIOD_EVENING = "evening"
PERIOD_NIGHT = "night"

# Standard period lengths (hours) used by Lden.
PERIOD_LENGTH_H = {PERIOD_DAY: 12.0, PERIOD_EVENING: 4.0, PERIOD_NIGHT: 8.0}

# A night counts as "complete" with at least 75% of 23:00–07:00 recorded.
MIN_NIGHT_COVERAGE_S = 6 * 3600.0
# Lden needs at least 75% of each period's standard length (summed over days).
MIN_PERIOD_COVERAGE_FRACTION = 0.75


def period_for_hour(hour: int) -> str:
    if hour in NIGHT_HOURS:
        return PERIOD_NIGHT
    if hour in EVENING_HOURS:
        return PERIOD_EVENING
    return PERIOD_DAY


def is_night_hour(hour: int) -> bool:
    return hour in NIGHT_HOURS


def chunk_seconds(count: int) -> float:
    return float(count) * float(YAMNET_CHUNK_DURATION_SECONDS)


def night_key(chunk: AcousticChunk) -> date | None:
    """Local date of the evening a night chunk belongs to (night of D → D+1)."""
    local = chunk.dt_local
    if local.hour not in NIGHT_HOURS:
        return None
    return (local - timedelta(hours=7)).date()


def group_nights(chunks: Iterable[AcousticChunk]) -> dict[date, list[AcousticChunk]]:
    nights: dict[date, list[AcousticChunk]] = {}
    for c in chunks:
        key = night_key(c)
        if key is not None:
            nights.setdefault(key, []).append(c)
    for members in nights.values():
        members.sort(key=lambda c: c.dt_utc)
    return nights


def split_nights(
    chunks: Iterable[AcousticChunk],
    *,
    min_seconds: float = MIN_NIGHT_COVERAGE_S,
) -> tuple[dict[date, list[AcousticChunk]], dict[date, list[AcousticChunk]]]:
    """Return ``(complete, partial)`` nights keyed by evening date."""
    complete: dict[date, list[AcousticChunk]] = {}
    partial: dict[date, list[AcousticChunk]] = {}
    for key, members in group_nights(chunks).items():
        if chunk_seconds(len(members)) >= float(min_seconds):
            complete[key] = members
        else:
            partial[key] = members
    return complete, partial


def period_seconds(chunks: Iterable[AcousticChunk]) -> dict[str, float]:
    counts = {PERIOD_DAY: 0, PERIOD_EVENING: 0, PERIOD_NIGHT: 0}
    for c in chunks:
        counts[period_for_hour(c.dt_local.hour)] += 1
    return {k: round(chunk_seconds(n), 1) for k, n in counts.items()}


def period_has_coverage(period: str, seconds: float) -> bool:
    need = PERIOD_LENGTH_H[period] * 3600.0 * MIN_PERIOD_COVERAGE_FRACTION
    return float(seconds) >= need


def coverage_summary(chunks: list[AcousticChunk]) -> dict[str, Any]:
    complete, partial = split_nights(chunks)
    secs = period_seconds(chunks)
    return {
        "seconds": secs,
        "complete_nights": len(complete),
        "partial_nights": len(partial),
        "night_seconds_partial": round(
            sum(chunk_seconds(len(m)) for m in partial.values()), 1
        ),
        "day_ok": period_has_coverage(PERIOD_DAY, secs[PERIOD_DAY]),
        "evening_ok": period_has_coverage(PERIOD_EVENING, secs[PERIOD_EVENING]),
        "night_ok": bool(complete),
    }
