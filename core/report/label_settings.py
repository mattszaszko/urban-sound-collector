"""Local (per-device) label settings layered over ``config/dashboard_label_map.json``.

The tracked label map holds the shipped defaults. Edits made in the web UI are
saved to an untracked local file so a ``git pull`` on the Pi never conflicts:

```json
{
  "min_confidence": 0.3,
  "labels": {
    "Baby cry, infant cry": {"category": "Human & Community"},
    "Printer": {"category": "ignore"},
    "Siren": {"min_confidence": 0.15}
  }
}
```

``category`` is a report macro, ``"ignore"`` (the label never votes), or
absent (use the shipped default). ``min_confidence`` overrides the global
threshold for that label only.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LOCAL_PATH = REPO_ROOT / "config" / "local" / "label_settings.json"
ENV_PATH = "USC_LABEL_SETTINGS_PATH"

IGNORE = "ignore"


def local_settings_path() -> Path:
    override = os.environ.get(ENV_PATH)
    return Path(override) if override else DEFAULT_LOCAL_PATH


def empty_settings() -> dict[str, Any]:
    return {"min_confidence": None, "labels": {}}


def _conf(value: Any) -> float | None:
    if value is None or value == "":
        return None
    v = float(value)
    if not 0.0 <= v <= 1.0:
        raise ValueError("confidence must be between 0 and 1")
    return round(v, 3)


def normalize_settings(
    raw: Any,
    *,
    allowed_categories: list[str] | set[str],
) -> dict[str, Any]:
    """Validate and clean a settings object (raises ``ValueError``)."""
    if raw is None:
        return empty_settings()
    if not isinstance(raw, dict):
        raise ValueError("settings must be an object")
    allowed = set(allowed_categories)
    out = empty_settings()
    out["min_confidence"] = _conf(raw.get("min_confidence"))
    labels = raw.get("labels") or {}
    if not isinstance(labels, dict):
        raise ValueError("labels must be an object")
    for name, entry in labels.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("label names must be non-empty strings")
        if not isinstance(entry, dict):
            raise ValueError(f"settings for {name!r} must be an object")
        clean: dict[str, Any] = {}
        category = entry.get("category")
        if category not in (None, ""):
            if category != IGNORE and category not in allowed:
                raise ValueError(f"unknown category {category!r} for {name!r}")
            clean["category"] = category
        conf = _conf(entry.get("min_confidence"))
        if conf is not None:
            clean["min_confidence"] = conf
        if clean:
            out["labels"][name] = clean
    return out


def load_local_settings(path: Path | None = None) -> dict[str, Any]:
    target = path or local_settings_path()
    if not target.is_file():
        return empty_settings()
    try:
        with target.open(encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return empty_settings()
    if not isinstance(data, dict):
        return empty_settings()
    labels = data.get("labels") if isinstance(data.get("labels"), dict) else {}
    return {"min_confidence": data.get("min_confidence"), "labels": labels}


def save_local_settings(settings: dict[str, Any], path: Path | None = None) -> Path:
    target = path or local_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2, ensure_ascii=False, sort_keys=True)
            f.write("\n")
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return target


def apply_local_settings(base: dict[str, Any], local: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``base`` with local overrides merged in."""
    merged = copy.deepcopy(base)
    if local.get("min_confidence") is not None:
        merged["min_confidence"] = float(local["min_confidence"])
    overrides = dict(merged.get("label_overrides") or {})
    blacklist = [str(x) for x in (merged.get("blacklist_labels") or [])]
    explicit = set(merged.get("explicit_labels") or [])
    per_label = dict(merged.get("label_min_confidence") or {})
    for name, entry in (local.get("labels") or {}).items():
        if not isinstance(entry, dict):
            continue
        category = entry.get("category")
        if category == IGNORE:
            overrides.pop(name, None)
            explicit.discard(name)
            if name not in blacklist:
                blacklist.append(name)
        elif category:
            overrides[name] = category
            explicit.add(name)
            blacklist = [b for b in blacklist if b != name]
        if entry.get("min_confidence") is not None:
            per_label[name] = float(entry["min_confidence"])
    merged["label_overrides"] = overrides
    merged["blacklist_labels"] = blacklist
    merged["explicit_labels"] = sorted(explicit)
    merged["label_min_confidence"] = per_label
    return merged
