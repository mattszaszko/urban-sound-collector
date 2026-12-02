"""Streaming, incremental Inspect overview with an on-disk cache.

Opening Inspect used to parse the whole JSONL into memory (GBs for multi-day
recordings). This module instead:

- reads the file **once, line by line**, keeping only constant-size state:
  counters, 0.1 dB level histograms and an adaptive set of 1,500–3,000 chart
  points (pairs are merged by "loudest point" as the recording grows);
- records a **byte-offset index** (one entry per ``INDEX_EVERY`` lines) so a
  2-minute zoom window reads only ~a few hundred lines;
- saves everything to ``<name>.overview.json`` next to the recording and
  resumes from the last processed byte, so a growing (running) recording only
  reads what was appended since the last request.

Levels are cached raw; the display offset is applied when a payload is built.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import os
import tempfile
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from core.events import event_recording_id
from core.jsonfast import loads as fast_json_loads
from core.loudness import DEFAULT_CALIB_OFFSET
from core.recording_overview import (
    CHART_MAX_POINTS,
    DEFAULT_LOUD_THRESHOLD_LAFMAX,
    DEFAULT_SERIES_WINDOW_S,
    build_overview_window_series,
    clap_triggered_markers,
    created_at_to_ms,
    dasm_triggered_markers,
    downsample_points,
    loudest_point,
    slim_event_point,
    yamnet_change_markers,
    yamnet_label_spans,
)

CACHE_VERSION = 1
SUFFIX = ".overview.json"
INDEX_EVERY = 60          # lines between byte-offset index entries (~1 min)
HEAD_BYTES = 4096         # file-identity fingerprint
SAVE_EVERY_S = 30.0       # throttle disk writes while a recording keeps growing
TOP_N = 8


def overview_path(jsonl_path: Path) -> Path:
    return jsonl_path.with_name(jsonl_path.stem + SUFFIX)


def _head_hash(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.sha1(f.read(HEAD_BYTES)).hexdigest()


def _tenths(value: float) -> int:
    return int(round(float(value) * 10.0))


def _hist_percentile(hist: dict[int, int], n: int, pct: float) -> float | None:
    """Nearest-rank percentile from a 0.1 dB histogram (matches ``percentile_nearest``)."""
    if n <= 0 or not hist:
        return None
    keys = sorted(hist)
    if pct <= 0:
        return keys[0] / 10.0
    if pct >= 100:
        return keys[-1] / 10.0
    rank = max(1, int((pct / 100.0) * n + 0.999999999))
    cum = 0
    for k in keys:
        cum += hist[k]
        if cum >= rank:
            return k / 10.0
    return keys[-1] / 10.0


def _parse_dt(t: str) -> datetime:
    raw = t[:-1] + "+00:00" if t.endswith("Z") else t
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


class OverviewAccumulator:
    """Constant-memory overview state; feed events in recording order."""

    def __init__(self, *, calib_offset: float = DEFAULT_CALIB_OFFSET) -> None:
        self.calib_offset = float(calib_offset)
        self.chunks = 0
        self.lines_seen = 0
        self.processed_offset = 0
        self.first_t: str | None = None
        self.last_t: str | None = None
        self.device_id: str | None = None
        self.recording_id: str | None = None
        self.dba_hist: dict[int, int] = {}
        self.dba_n = 0
        self.dba_sum = 0.0
        self.laf_hist: dict[int, int] = {}
        self.laf_n = 0
        self.laf_sum = 0.0
        self.gated_n = 0
        self.gate_open_n = 0
        self.yamnet_counts: Counter[str] = Counter()
        self.clap_counts: Counter[str] = Counter()
        self.dasm_counts: Counter[str] = Counter()
        self.clap_triggered = 0
        self.dasm_triggered = 0
        self.saw_clap = False
        self.saw_dasm = False
        # Adaptive chart points: each base point is the loudest of ``bucket_size`` chunks.
        self.bucket_size = 1
        self.base_points: list[dict] = []
        self.pending: list[dict] = []
        # [t_ms, byte_offset] of every INDEX_EVERY-th line.
        self.index: list[list[float]] = []
        self.head_hash: str | None = None

    # ── feeding ──────────────────────────────────────────────────────
    def add_event(self, event: dict, *, line_offset: int | None = None) -> None:
        slim = slim_event_point(event, calib_offset=self.calib_offset, display_db_offset=0.0)
        if slim is None:
            return
        if line_offset is not None and self.chunks % INDEX_EVERY == 0:
            ms = created_at_to_ms(slim["t"])
            if ms is not None:
                self.index.append([ms, int(line_offset)])
        self.chunks += 1
        if self.first_t is None:
            self.first_t = slim["t"]
        self.last_t = slim["t"]
        if self.device_id is None and isinstance(event.get("device_id"), str):
            self.device_id = event["device_id"]
        if self.recording_id is None:
            self.recording_id = event_recording_id(event)
        if slim["dba"] is not None:
            v = float(slim["dba"])
            k = _tenths(v)
            self.dba_hist[k] = self.dba_hist.get(k, 0) + 1
            self.dba_n += 1
            self.dba_sum += v
        if slim["lafmax"] is not None:
            v = float(slim["lafmax"])
            k = _tenths(v)
            self.laf_hist[k] = self.laf_hist.get(k, 0) + 1
            self.laf_n += 1
            self.laf_sum += v
        if slim["gated"]:
            self.gated_n += 1
        elif slim["gate_open"]:
            self.gate_open_n += 1
        label = slim.get("yamnet")
        if label and label != "gated" and not slim["gated"]:
            self.yamnet_counts[label] += 1
        if slim.get("clap_status"):
            self.saw_clap = True
        if slim.get("dasm_status"):
            self.saw_dasm = True
        if slim.get("clap_status") == "triggered":
            self.clap_triggered += 1
            if slim.get("clap"):
                self.clap_counts[slim["clap"]] += 1
        if slim.get("dasm_status") == "triggered":
            self.dasm_triggered += 1
            counted = False
            multi = slim.get("dasm_labels")
            if isinstance(multi, list):
                for item in multi:
                    lab = item.get("label") if isinstance(item, dict) else None
                    if isinstance(lab, str) and lab:
                        self.dasm_counts[lab] += 1
                        counted = True
            if not counted and isinstance(slim.get("dasm"), str) and slim["dasm"]:
                self.dasm_counts[slim["dasm"]] += 1
        self._add_point(slim)

    def _add_point(self, slim: dict) -> None:
        self.pending.append(slim)
        if len(self.pending) < self.bucket_size:
            return
        self.base_points.append(loudest_point(self.pending))
        self.pending = []
        if len(self.base_points) >= 2 * CHART_MAX_POINTS:
            pts = self.base_points
            self.base_points = [loudest_point(pts[i:i + 2]) for i in range(0, len(pts), 2)]
            self.bucket_size *= 2

    def chart_points(self) -> list[dict]:
        pts = list(self.base_points)
        if self.pending:
            pts.append(loudest_point(self.pending))
        return pts

    # ── stats ────────────────────────────────────────────────────────
    def loud_stats(self, threshold: float, *, offset: float = 0.0) -> tuple[int, float]:
        if not self.laf_n:
            return 0, 0.0
        cut = _tenths(float(threshold) - float(offset))
        loud = sum(c for k, c in self.laf_hist.items() if k >= cut)
        return loud, round(100.0 * loud / self.laf_n, 1)

    def payload(
        self,
        *,
        name: str,
        has_wav: bool,
        wav_name: str | None,
        recording_active: bool,
        loud_threshold: float = DEFAULT_LOUD_THRESHOLD_LAFMAX,
        display_db_offset: float = 0.0,
        audio_duration_s: float | None = None,
        audio_chunk_seconds: float | None = None,
    ) -> dict[str, Any]:
        off = float(display_db_offset or 0.0)
        raw_points = self.chart_points()
        points_chart = shift_points(downsample_points(raw_points), off)
        points_full_flag = self.bucket_size == 1 and len(raw_points) <= CHART_MAX_POINTS
        chunks = self.chunks
        duration_s = 0
        if chunks >= 2 and self.first_t and self.last_t:
            try:
                duration_s = max(0, int((_parse_dt(self.last_t) - _parse_dt(self.first_t)).total_seconds()))
            except Exception:  # noqa: BLE001
                duration_s = int(round((chunks - 1) * 0.975))
        elif chunks == 1:
            duration_s = 1

        def _pct(p: float) -> float | None:
            v = _hist_percentile(self.dba_hist, self.dba_n, p)
            return round(v + off, 1) if v is not None else None

        def _top(counter: Counter[str]) -> list[dict[str, Any]]:
            return [{"label": k, "count": int(v)} for k, v in counter.most_common(TOP_N)]

        if self.saw_dasm:
            heavy_ml = "dasm"
        elif self.saw_clap:
            heavy_ml = "clap"
        else:
            heavy_ml = "off"
        loud_n, loud_pct = self.loud_stats(loud_threshold, offset=off)
        laf_max = (max(self.laf_hist) / 10.0 + off) if self.laf_hist else None
        return {
            "ok": True,
            "name": name,
            "has_wav": bool(has_wav),
            "wav_name": wav_name if has_wav else None,
            "recording_active": bool(recording_active),
            "calib_offset": self.calib_offset,
            "display_db_offset": off,
            "heavy_ml": heavy_ml,
            "summary": {
                "device_id": self.device_id,
                "recording_id": self.recording_id,
                "started_at": self.first_t,
                "ended_at": self.last_t,
                "duration_s": duration_s,
                "chunks": chunks,
                "heavy_ml": heavy_ml,
                "loudness": {
                    "dba_mean": round(self.dba_sum / self.dba_n + off, 1) if self.dba_n else None,
                    "dba_median": _pct(50),
                    "dba_l10": _pct(90),
                    "dba_l50": _pct(50),
                    "dba_l90": _pct(10),
                    "lafmax_mean": round(self.laf_sum / self.laf_n + off, 1) if self.laf_n else None,
                    "lafmax_max": round(laf_max, 1) if laf_max is not None else None,
                },
                "disturbances": {
                    "threshold_lafmax_db": float(loud_threshold),
                    "loud_chunks": loud_n,
                    "loud_pct": loud_pct,
                    "gate_open_pct": round(100.0 * self.gate_open_n / chunks, 1) if chunks else 0.0,
                    "gated_pct": round(100.0 * self.gated_n / chunks, 1) if chunks else 0.0,
                },
                "yamnet": {
                    "classified_chunks": sum(self.yamnet_counts.values()),
                    "gated_chunks": self.gated_n,
                    "top_labels": _top(self.yamnet_counts),
                },
                "clap": {"triggered": self.clap_triggered, "top_labels": _top(self.clap_counts)},
                "dasm": {"triggered": self.dasm_triggered, "top_labels": _top(self.dasm_counts)},
            },
            # Coarse series for the scrubber only; the chart loads a dense window via /overview/series.
            "points": points_chart,
            "points_full": points_full_flag,
            "yamnet_spans": yamnet_label_spans(points_chart),
            "yamnet_markers": yamnet_change_markers(points_chart),
            "clap_markers": clap_triggered_markers(points_chart),
            "dasm_markers": dasm_triggered_markers(points_chart),
            "scrub_points": points_chart,
            "series_window_s": DEFAULT_SERIES_WINDOW_S,
            "audio_chunk_seconds": (
                float(audio_chunk_seconds)
                if audio_chunk_seconds is not None and float(audio_chunk_seconds) > 0
                else 0.975
            ),
            "audio_duration_s": (
                float(audio_duration_s)
                if audio_duration_s is not None and float(audio_duration_s) > 0
                else (float(chunks) * 0.975 if has_wav and chunks else None)
            ),
        }

    # ── persistence ──────────────────────────────────────────────────
    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CACHE_VERSION,
            "calib_offset": self.calib_offset,
            "head_hash": self.head_hash,
            "processed_offset": self.processed_offset,
            "chunks": self.chunks,
            "lines_seen": self.lines_seen,
            "first_t": self.first_t,
            "last_t": self.last_t,
            "device_id": self.device_id,
            "recording_id": self.recording_id,
            "dba_hist": {str(k): v for k, v in self.dba_hist.items()},
            "dba_n": self.dba_n,
            "dba_sum": self.dba_sum,
            "laf_hist": {str(k): v for k, v in self.laf_hist.items()},
            "laf_n": self.laf_n,
            "laf_sum": self.laf_sum,
            "gated_n": self.gated_n,
            "gate_open_n": self.gate_open_n,
            "yamnet_counts": dict(self.yamnet_counts),
            "clap_counts": dict(self.clap_counts),
            "dasm_counts": dict(self.dasm_counts),
            "clap_triggered": self.clap_triggered,
            "dasm_triggered": self.dasm_triggered,
            "saw_clap": self.saw_clap,
            "saw_dasm": self.saw_dasm,
            "bucket_size": self.bucket_size,
            "base_points": self.base_points,
            "pending": self.pending,
            "index": self.index,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OverviewAccumulator":
        acc = cls(calib_offset=float(data.get("calib_offset", DEFAULT_CALIB_OFFSET)))
        for key in (
            "head_hash", "processed_offset", "chunks", "lines_seen", "first_t", "last_t",
            "device_id", "recording_id", "dba_n", "dba_sum", "laf_n", "laf_sum", "gated_n",
            "gate_open_n", "clap_triggered", "dasm_triggered", "saw_clap", "saw_dasm",
            "bucket_size", "base_points", "pending", "index",
        ):
            if key in data:
                setattr(acc, key, data[key])
        acc.dba_hist = {int(k): int(v) for k, v in (data.get("dba_hist") or {}).items()}
        acc.laf_hist = {int(k): int(v) for k, v in (data.get("laf_hist") or {}).items()}
        acc.yamnet_counts = Counter(data.get("yamnet_counts") or {})
        acc.clap_counts = Counter(data.get("clap_counts") or {})
        acc.dasm_counts = Counter(data.get("dasm_counts") or {})
        return acc


def shift_points(points: list[dict], offset: float) -> list[dict]:
    """Copy of chart points with dba/lafmax shifted by ``offset`` (cache stays raw)."""
    if not offset:
        return points
    out = []
    for p in points:
        q = dict(p)
        for key in ("dba", "lafmax"):
            if q.get(key) is not None:
                q[key] = round(float(q[key]) + offset, 1)
        out.append(q)
    return out


def feed_file(
    acc: OverviewAccumulator,
    path: Path,
    *,
    progress: Callable[[int, int], None] | None = None,
    extra: Callable[[dict], None] | None = None,
) -> int:
    """Read complete lines appended since ``acc.processed_offset``. Returns lines read."""
    size = path.stat().st_size
    read = 0
    with path.open("rb") as f:
        f.seek(acc.processed_offset)
        offset = acc.processed_offset
        while True:
            line = f.readline()
            if not line or not line.endswith(b"\n"):
                break  # EOF or a half-written last line: pick it up next time
            line_offset = offset
            offset += len(line)
            acc.processed_offset = offset
            acc.lines_seen += 1
            read += 1
            text = line.strip()
            if text:
                try:
                    event = fast_json_loads(text)
                except ValueError:
                    event = None
                if isinstance(event, dict):
                    acc.add_event(event, line_offset=line_offset)
                    if extra is not None:
                        extra(event)
            if progress is not None and read % 5000 == 0:
                progress(offset, size)
    if progress is not None:
        progress(acc.processed_offset, size)
    return read


def load_cache(path: Path) -> OverviewAccumulator | None:
    target = overview_path(path)
    if not target.is_file():
        return None
    try:
        with target.open(encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != CACHE_VERSION:
        return None
    return OverviewAccumulator.from_dict(data)


def save_cache(path: Path, acc: OverviewAccumulator) -> None:
    target = overview_path(path)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(acc.to_dict(), f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _cache_valid_for(acc: OverviewAccumulator, path: Path, size: int) -> bool:
    if acc.processed_offset > size:
        return False  # file shrank or was replaced
    try:
        return acc.head_hash == _head_hash(path)
    except OSError:
        return False


class OverviewStore:
    """Thread-safe front door: in-memory LRU over the on-disk caches.

    Per-file locks mean one file's long first build never blocks another
    file; a semaphore caps concurrent full builds so the Pi isn't saturated.
    """

    def __init__(self, *, max_memory: int = 4, max_parallel_builds: int = 1) -> None:
        self._lock = threading.Lock()
        self._file_locks: dict[str, threading.Lock] = {}
        self._mem: dict[str, OverviewAccumulator] = {}
        self._last_save: dict[str, float] = {}
        self._progress: dict[str, tuple[int, int]] = {}
        self._building: set[str] = set()
        self._build_slots = threading.Semaphore(max_parallel_builds)
        self.max_memory = max_memory

    def _file_lock(self, key: str) -> threading.Lock:
        with self._lock:
            return self._file_locks.setdefault(key, threading.Lock())

    def progress(self, path: Path) -> dict[str, Any] | None:
        key = str(path.resolve())
        with self._lock:
            if key not in self._building:
                return None
            done, total = self._progress.get(key, (0, 0))
        return {"done_bytes": done, "total_bytes": total,
                "fraction": round(done / total, 3) if total else 0.0}

    def pending_bytes(self, path: Path) -> int:
        """Bytes that still need parsing before the overview is current."""
        key = str(path.resolve())
        size = path.stat().st_size
        with self._lock:
            acc = self._mem.get(key)
        if acc is None:
            acc = load_cache(path)
            if acc is None or not _cache_valid_for(acc, path, size):
                return size
        return max(0, size - acc.processed_offset)

    def ensure(
        self,
        path: Path,
        *,
        growing: bool = False,
        extra_factory: Callable[[OverviewAccumulator], Callable[[dict], None] | None] | None = None,
    ) -> OverviewAccumulator:
        """Bring the overview for ``path`` up to date and return it."""
        key = str(path.resolve())
        with self._file_lock(key):
            size = path.stat().st_size
            with self._lock:
                acc = self._mem.get(key)
            if acc is None:
                acc = load_cache(path)
            if acc is None or not _cache_valid_for(acc, path, size):
                acc = OverviewAccumulator()
                acc.head_hash = _head_hash(path) if size else None
            if acc.head_hash is None and size:
                acc.head_hash = _head_hash(path)
            if acc.processed_offset < size:
                big = size - acc.processed_offset > 5_000_000
                if big:
                    self._build_slots.acquire()
                try:
                    with self._lock:
                        self._building.add(key)
                        self._progress[key] = (acc.processed_offset, size)

                    def _progress(done: int, total: int) -> None:
                        with self._lock:
                            self._progress[key] = (done, total)

                    extra = extra_factory(acc) if extra_factory else None
                    read = feed_file(acc, path, progress=_progress, extra=extra)
                finally:
                    with self._lock:
                        self._building.discard(key)
                    if big:
                        self._build_slots.release()
                now = time.monotonic()
                if read and (not growing or now - self._last_save.get(key, 0.0) >= SAVE_EVERY_S):
                    try:
                        save_cache(path, acc)
                        self._last_save[key] = now
                    except OSError:
                        pass
            with self._lock:
                self._mem.pop(key, None)
                self._mem[key] = acc
                while len(self._mem) > self.max_memory:
                    self._mem.pop(next(iter(self._mem)))
            return acc

    def forget(self, path: Path) -> None:
        key = str(path.resolve())
        with self._lock:
            self._mem.pop(key, None)


def read_window(
    path: Path,
    acc: OverviewAccumulator,
    *,
    center_ms: float,
    window_s: float = DEFAULT_SERIES_WINDOW_S,
    display_db_offset: float = 0.0,
) -> dict[str, Any]:
    """Full-resolution points around ``center_ms`` read via the byte-offset index."""
    window_s = max(30.0, min(900.0, float(window_s)))
    lo = float(center_ms) - window_s * 500.0
    hi = float(center_ms) + window_s * 500.0
    keys = [row[0] for row in acc.index]
    i = max(0, bisect.bisect_right(keys, lo) - 1)
    start = int(acc.index[i][1]) if acc.index else 0
    points: list[dict] = []
    with path.open("rb") as f:
        f.seek(start)
        offset = start
        while offset < acc.processed_offset:
            line = f.readline()
            if not line:
                break
            offset += len(line)
            text = line.strip()
            if not text:
                continue
            try:
                event = fast_json_loads(text)
            except ValueError:
                continue
            slim = slim_event_point(
                event, calib_offset=acc.calib_offset, display_db_offset=display_db_offset
            ) if isinstance(event, dict) else None
            if slim is None:
                continue
            ms = created_at_to_ms(slim.get("t"))
            if ms is not None and ms > hi + 5_000:
                break
            points.append(slim)
    return build_overview_window_series(points, center_ms=center_ms, window_s=window_s)
