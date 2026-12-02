"""Small per-recording label summaries (``<name>.labels.json`` next to the JSONL).

Each summary counts how often every YAMNet top-1 label occurred, with a
confidence histogram so "how many passed the threshold" can be computed for
any threshold later. The collector writes it while recording; the web UI
back-fills summaries for older recordings in a background thread.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable

from core.jsonfast import loads as fast_json_loads

SUMMARY_VERSION = 1
CONF_BINS = 20  # 0.05-wide confidence buckets
SUFFIX = ".labels.json"


def summary_path(jsonl_path: Path) -> Path:
    return jsonl_path.with_name(jsonl_path.stem + SUFFIX)


def _gated(event: dict) -> bool:
    prep = event.get("yamnet_preprocess")
    if isinstance(prep, dict) and bool(prep.get("gated")):
        return True
    return event.get("top_label") == "gated"


class LabelSummary:
    def __init__(self) -> None:
        self.total = 0
        self.gated = 0
        self.labels: dict[str, list[int]] = {}

    def add_event(self, event: dict) -> None:
        if not isinstance(event, dict):
            return
        self.total += 1
        if _gated(event):
            self.gated += 1
            return
        label = event.get("top_label")
        if not isinstance(label, str) or not label.strip() or label in {"gated", "n/a"}:
            return
        try:
            conf = float(event.get("top_confidence"))
        except (TypeError, ValueError):
            conf = 0.0
        idx = min(CONF_BINS - 1, max(0, int(conf * CONF_BINS)))
        bins = self.labels.setdefault(label, [0] * CONF_BINS)
        bins[idx] += 1

    def to_dict(self, *, source_size: int) -> dict[str, Any]:
        return {
            "version": SUMMARY_VERSION,
            "source_size": int(source_size),
            "total": self.total,
            "gated": self.gated,
            "labels": {name: {"n": sum(b), "conf_bins": b} for name, b in self.labels.items()},
        }

    def write(self, jsonl_path: Path, *, source_size: int | None = None) -> Path:
        size = source_size
        if size is None:
            size = jsonl_path.stat().st_size if jsonl_path.exists() else 0
        target = summary_path(jsonl_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(source_size=size), f, ensure_ascii=False)
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return target


def summarize_jsonl(jsonl_path: Path) -> LabelSummary:
    """Stream a JSONL recording line by line (never loads it whole)."""
    summary = LabelSummary()
    with jsonl_path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                summary.add_event(fast_json_loads(line))
            except ValueError:
                continue
    return summary


def read_summary(jsonl_path: Path) -> dict[str, Any] | None:
    path = summary_path(jsonl_path)
    if not path.is_file():
        return None
    try:
        with path.open(encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != SUMMARY_VERSION:
        return None
    return data


def summary_is_current(jsonl_path: Path) -> bool:
    data = read_summary(jsonl_path)
    if data is None:
        return False
    try:
        return int(data.get("source_size", -1)) == jsonl_path.stat().st_size
    except OSError:
        return False


def ensure_summary(jsonl_path: Path) -> bool:
    """(Re)build the summary when missing or stale. Returns True if rebuilt."""
    if summary_is_current(jsonl_path):
        return False
    size = jsonl_path.stat().st_size
    summarize_jsonl(jsonl_path).write(jsonl_path, source_size=size)
    return True


def passing_count(conf_bins: list[int], min_confidence: float) -> int:
    """Approximate count at or above ``min_confidence`` (0.05 bucket resolution)."""
    start = min(CONF_BINS, max(0, int(round(float(min_confidence) * CONF_BINS, 6))))
    return int(sum(conf_bins[start:]))


def combine_summaries(summaries: Iterable[dict[str, Any]]) -> dict[str, list[int]]:
    """Sum confidence histograms per label across recordings."""
    out: dict[str, list[int]] = {}
    for data in summaries:
        for name, row in (data.get("labels") or {}).items():
            bins = row.get("conf_bins") if isinstance(row, dict) else None
            if not isinstance(bins, list) or len(bins) != CONF_BINS:
                continue
            acc = out.setdefault(name, [0] * CONF_BINS)
            for i, v in enumerate(bins):
                acc[i] += int(v)
    return out
