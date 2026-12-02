"""Label settings API helpers and the background label-summary backfill."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

from core.label_summary import (
    LabelSummary,
    combine_summaries,
    ensure_summary,
    passing_count,
    read_summary,
    summary_is_current,
)
from core.report.label_settings import (
    IGNORE,
    load_local_settings,
    normalize_settings,
    save_local_settings,
)
from core.report.macros import label_to_macro
from core.report.votes import (
    MACRO_UNCLASSIFIED,
    clear_label_map_cache,
    load_base_label_map,
    load_label_map,
    report_categories,
)

logger = logging.getLogger(__name__)

_backfill_lock = threading.Lock()
_backfill_state: dict[str, Any] = {"running": False, "done": 0, "total": 0, "errors": 0}


def backfill_status() -> dict[str, Any]:
    with _backfill_lock:
        return dict(_backfill_state)


def _prepare_recording(path: Path, overview_store: Any | None) -> None:
    """Bring label summary and (optionally) Inspect overview up to date in one pass."""
    need_summary = not summary_is_current(path)
    if overview_store is None:
        if need_summary:
            ensure_summary(path)
        return
    summary = LabelSummary() if need_summary else None

    def _extra_factory(acc: Any):
        # Share the overview's read only when it starts from byte 0 (full pass).
        if summary is not None and acc.processed_offset == 0:
            return summary.add_event
        return None

    acc = overview_store.ensure(path, extra_factory=_extra_factory)
    if summary is not None:
        if summary.total and acc.processed_offset == path.stat().st_size:
            summary.write(path, source_size=acc.processed_offset)
        else:
            ensure_summary(path)


def start_backfill(
    recordings_dir: Path,
    *,
    active_path: Callable[[], Path | None],
    overview_store: Any | None = None,
    pause_s: float = 0.05,
) -> None:
    """Build missing/stale per-recording caches one file at a time.

    Label summaries (``.labels.json``) and, when ``overview_store`` is given,
    Inspect overviews (``.overview.json``) are built in a single read of each
    file. Runs in a daemon thread so no web request ever parses a whole
    recording. The recording currently being written is skipped; the collector
    keeps its own label summary up to date and Inspect catches up on demand.
    """
    with _backfill_lock:
        if _backfill_state["running"]:
            return
        _backfill_state.update(running=True, done=0, total=0, errors=0)

    def _worker() -> None:
        try:
            files = sorted(recordings_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
            with _backfill_lock:
                _backfill_state["total"] = len(files)
            for path in files:
                try:
                    active = active_path()
                    if active is None or path.resolve() != active:
                        _prepare_recording(path, overview_store)
                except Exception as exc:  # noqa: BLE001 — keep going on bad files
                    logger.warning("Label summary failed for %s: %s", path.name, exc)
                    with _backfill_lock:
                        _backfill_state["errors"] += 1
                with _backfill_lock:
                    _backfill_state["done"] += 1
                time.sleep(pause_s)
        finally:
            with _backfill_lock:
                _backfill_state["running"] = False

    threading.Thread(target=_worker, name="label-summary-backfill", daemon=True).start()


def _default_category(label: str, base: dict[str, Any], themes: dict[str, str]) -> str:
    """Shipped behaviour for a label: a category, ``ignore`` or the hidden catch-all."""
    blacklist = set(base.get("blacklist_labels") or [])
    blacklist_themes = set(base.get("blacklist_themes") or [])
    if label in blacklist or themes.get(label) in blacklist_themes:
        return IGNORE
    return label_to_macro(label, label_map=base, theme_by_label=themes)


def labels_payload(
    recordings_dir: Path,
    *,
    catalog: list[dict[str, Any]],
    editable: bool,
) -> dict[str, Any]:
    base = load_base_label_map()
    effective = load_label_map()
    local = load_local_settings()
    themes = {
        str(r["display_name"]): str(r.get("theme") or "")
        for r in catalog
        if isinstance(r, dict) and r.get("display_name")
    }
    summaries = [s for s in (read_summary(p) for p in recordings_dir.glob("*.jsonl")) if s]
    seen = combine_summaries(summaries)
    global_conf = float(effective.get("min_confidence", 0.25))
    per_label = effective.get("label_min_confidence") or {}
    rows = []
    for name, theme in themes.items():
        local_entry = (local.get("labels") or {}).get(name) or {}
        default = _default_category(name, base, themes)
        category = local_entry.get("category") or default
        bins = seen.get(name)
        threshold = float(per_label.get(name, global_conf))
        rows.append(
            {
                "label": name,
                "theme": theme,
                "default_category": default,
                "category": category,
                "local_category": local_entry.get("category"),
                "min_confidence": local_entry.get("min_confidence"),
                "seen": sum(bins) if bins else 0,
                "seen_passing": passing_count(bins, threshold) if bins else 0,
            }
        )
    return {
        "ok": True,
        "editable": editable,
        "categories": report_categories(base),
        "unidentified_category": MACRO_UNCLASSIFIED,
        "default_min_confidence": float(base.get("min_confidence", 0.25)),
        "min_confidence": local.get("min_confidence"),
        "themes": sorted({t for t in themes.values() if t}),
        "labels": rows,
        "recordings_summarized": len(summaries),
        "backfill": backfill_status(),
        "local": local,
    }


def save_labels(raw: Any) -> dict[str, Any]:
    """Validate and persist local label settings; raises ``ValueError``."""
    clean = normalize_settings(raw, allowed_categories=report_categories(load_base_label_map()))
    save_local_settings(clean)
    clear_label_map_cache()
    return clean
