"""Compact, mergeable level statistics for reports.

Reports used to keep every ~1 s reading in memory to compute medians, L90/L10
and energetic averages. A histogram at 0.1 dB resolution (the resolution the
collector writes) gives the same nearest-rank percentiles, and an energy sum
gives the same Leq, in constant memory. Histograms from different recordings
(or cached per recording) simply add up.
"""

from __future__ import annotations

import math
from typing import Any


def tenths(value: float) -> int:
    return int(round(float(value) * 10.0))


def leq_from_energy(energy: float, n: int) -> float | None:
    """Energetic mean level, rounded like ``energetic_leq``."""
    if n <= 0 or energy <= 0:
        return None
    return round(10.0 * math.log10(energy / n), 1)


class LevelHist:
    """0.1 dB level histogram plus energy sum (for Leq)."""

    __slots__ = ("counts", "n", "energy")

    def __init__(self) -> None:
        self.counts: dict[int, int] = {}
        self.n = 0
        self.energy = 0.0

    def add(self, level: float) -> None:
        k = tenths(level)
        self.counts[k] = self.counts.get(k, 0) + 1
        self.n += 1
        self.energy += 10.0 ** (float(level) / 10.0)

    def merge(self, other: "LevelHist") -> None:
        for k, c in other.counts.items():
            self.counts[k] = self.counts.get(k, 0) + c
        self.n += other.n
        self.energy += other.energy

    def percentile(self, pct: float) -> float | None:
        """Nearest-rank percentile (same as ``percentile_nearest`` on the raw list)."""
        if self.n <= 0:
            return None
        keys = sorted(self.counts)
        if pct <= 0:
            return keys[0] / 10.0
        if pct >= 100:
            return keys[-1] / 10.0
        rank = max(1, int((pct / 100.0) * self.n + 0.999999999))
        cum = 0
        for k in keys:
            cum += self.counts[k]
            if cum >= rank:
                return k / 10.0
        return keys[-1] / 10.0

    def leq(self) -> float | None:
        return leq_from_energy(self.energy, self.n)

    def ln(self) -> dict[str, float | None]:
        """Acoustic Ln: L10 = loud spikes, L50 = median, L90 = quiet floor."""
        out = {}
        for key, pct in (("l10_db", 90), ("l50_db", 50), ("l90_db", 10)):
            v = self.percentile(pct)
            out[key] = round(v, 1) if v is not None else None
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"c": {str(k): v for k, v in self.counts.items()}, "n": self.n, "e": self.energy}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LevelHist":
        h = cls()
        h.counts = {int(k): int(v) for k, v in (data.get("c") or {}).items()}
        h.n = int(data.get("n", 0))
        h.energy = float(data.get("e", 0.0))
        return h
