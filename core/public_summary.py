"""Rolling 15-minute summary for the public sensor page (``GET /api/summary``).

Deliberately coarse, because anyone can see it: per 5 minutes the average level (Leq)
of the 15 minutes before, in whole dB, and the sound group heard most. Nothing from the
last 15 minutes, no single sounds, no names. The recording is read once and then only
its new lines, so a request costs little."""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO

from core.jsonfast import loads as fast_json_loads
from core.report.macros import label_to_macro
from core.report.stats import leq_from_energy
from core.report.votes import (
    MACRO_UNCLASSIFIED,
    load_display_theme_map,
    load_label_map,
    vote_label_for_event,
)

STEP_S = 5 * 60
WINDOW_S = 15 * 60
DELAY_S = 15 * 60
HISTORY_S = 6 * 3600
MIN_READINGS = 450  # about half of the ~920 readings in 15 minutes
MIN_GROUP_READINGS = 30  # a group must be heard for about half a minute to be named


def _event_ts(event: Any) -> float | None:
    raw = event.get("created_at") if isinstance(event, dict) else None
    if not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def _parse(line: bytes) -> Any:
    try:
        return fast_json_loads(line)
    except ValueError:
        return None


def _offset_at(f: BinaryIO, size: int, ts: float) -> int:
    """Start of a line at or a little before time ``ts`` (events are in time order)."""
    lo, hi = 0, size
    while hi - lo > 64 * 1024:
        mid = (lo + hi) // 2
        f.seek(mid)
        f.readline()  # rest of a line
        found = None
        while found is None and f.tell() < hi:
            line = f.readline()
            if not line:
                break
            found = _event_ts(_parse(line))
        if found is not None and found < ts:
            lo = mid
        else:
            hi = mid
    if lo == 0:
        return 0
    f.seek(lo)
    f.readline()
    return f.tell()


class PublicSummary:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._path: Path | None = None
        self._offset = 0
        # Start of the 5 minutes → [readings, energy, {group: readings}]
        self._steps: dict[int, list] = {}

    def _read_new(self, path: Path, now: float) -> None:
        size = path.stat().st_size
        oldest = now - HISTORY_S - DELAY_S - WINDOW_S - STEP_S
        with path.open("rb") as f:
            if path != self._path or size < self._offset:
                self._path, self._steps = path, {}
                self._offset = _offset_at(f, size, oldest)
            f.seek(self._offset)
            label_map, themes = load_label_map(), load_display_theme_map()
            for line in f:
                if not line.endswith(b"\n"):
                    break  # still being written
                self._offset += len(line)
                event = _parse(line)
                ts = _event_ts(event)
                if ts is None or ts < oldest:
                    continue
                try:
                    level = float(event["dBA_spl"])
                except (KeyError, TypeError, ValueError):
                    continue
                step = self._steps.setdefault(int(ts // STEP_S) * STEP_S, [0, 0.0, {}])
                step[0] += 1
                step[1] += 10.0 ** (level / 10.0)
                label = vote_label_for_event(event, label_map=label_map, theme_by_label=themes)
                group = label_to_macro(label, label_map=label_map, theme_by_label=themes)
                if group != MACRO_UNCLASSIFIED:
                    step[2][group] = step[2].get(group, 0) + 1
        self._steps = {start: s for start, s in self._steps.items() if start >= oldest - STEP_S}

    def _point(self, end: int, offset_db: float) -> dict[str, Any]:
        """The 15 minutes up to ``end``; level and group are None with too few readings."""
        n, energy, groups = 0, 0.0, {}
        for start in range(end - WINDOW_S, end, STEP_S):
            step = self._steps.get(start)
            if step is None:
                continue
            n += step[0]
            energy += step[1]
            for group, count in step[2].items():
                groups[group] = groups.get(group, 0) + count
        leq = leq_from_energy(energy, n) if n >= MIN_READINGS else None
        if leq is None:
            return {"end": end, "dba": None, "group": None}
        top = max(sorted(groups), key=groups.__getitem__, default=None)
        if top is not None and groups[top] < MIN_GROUP_READINGS:
            top = None
        return {"end": end, "dba": round(leq + offset_db), "group": top}

    def summary(self, path: Path | None, *, offset_db: float, now: float) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": True,
            "recording": path is not None,
            "window_s": WINDOW_S,
            "delay_s": DELAY_S,
            "points": [],
        }
        if path is None:
            return out
        with self._lock:
            try:
                self._read_new(path, now)
            except OSError:
                return out
            last = int((now - DELAY_S) // STEP_S) * STEP_S
            points = [self._point(end, offset_db) for end in range(last - HISTORY_S, last + STEP_S, STEP_S)]
        # Leave out the time before the recording started.
        first = next((i for i, p in enumerate(points) if p["dba"] is not None), len(points))
        out["points"] = points[first:]
        return out
