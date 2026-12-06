"""Where a recording was measured (``<name>.site.json`` next to the JSONL).

The site record ties a recording to a home: the BAG address (the same key the
noiserisk map uses), the side of the building, the floor and how the device was
mounted. It is optional; recordings without one keep working everywhere.

``publish`` records whether the customer agreed to show the measurement on the
public noise map (location shown roughly). It defaults to no.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SITE_VERSION = 1
SUFFIX = ".site.json"

SIDES = (
    "north", "north-east", "east", "south-east",
    "south", "south-west", "west", "north-west",
)
MOUNTINGS = {
    "facade": "On the façade",
    "free_field": "Free-standing (balcony, garden)",
}
# Removed 2026-12-06: old records with these read as "mounting not set".
REMOVED_MOUNTINGS = {
    "window": "Behind an open window",
    "indoor": "Indoors",
}
# A sensor on the façade also hears the sound reflected by the wall, about 3 dB
# more than the sound arriving at the façade (ISO 1996-2). Facade recordings
# have this taken off every reading, like the calibration offset.
WALL_CORRECTION_DB = -3.0
SIDE_SHORT = {
    "north": "N", "north-east": "NE", "east": "E", "south-east": "SE",
    "south": "S", "south-west": "SW", "west": "W", "north-west": "NW",
}
MAX_FLOOR = 100
MAX_NOTE = 500
MAX_TEXT = 200


class SiteError(ValueError):
    """The submitted site record is not valid; the message is shown to the user."""


def site_path(jsonl_path: Path) -> Path:
    return jsonl_path.with_name(jsonl_path.stem + SUFFIX)


def _text(raw: Any, limit: int = MAX_TEXT) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise SiteError("Text fields must be text.")
    return raw.strip()[:limit]


def _number(raw: Any, name: str, lo: float, hi: float) -> float:
    if isinstance(raw, bool):
        raise SiteError(f"{name} must be a number.")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise SiteError(f"{name} must be a number.") from exc
    if not (lo <= value <= hi):
        raise SiteError(f"{name} is out of range.")
    return value


def validate_site(raw: Any) -> dict[str, Any]:
    """Check a submitted site and return a clean record. Raises SiteError."""
    if not isinstance(raw, dict):
        raise SiteError("Site must be an object.")
    address_id = _text(raw.get("address_id"))
    address_label = _text(raw.get("address_label"))
    if not address_id or not address_label:
        raise SiteError("Pick an address from the suggestions.")

    lat_raw, lon_raw = raw.get("lat"), raw.get("lon")
    if lat_raw in (None, "") or lon_raw in (None, ""):
        raise SiteError("The address has no coordinates. Pick it again from the suggestions.")
    # The Netherlands, with a margin.
    lat = round(_number(lat_raw, "Latitude", 50.0, 54.0), 6)
    lon = round(_number(lon_raw, "Longitude", 2.5, 8.0), 6)

    side = _text(raw.get("side")) or None
    if side is not None and side not in SIDES:
        raise SiteError("Unknown side.")

    floor_raw = raw.get("floor")
    floor: int | None = None
    if floor_raw not in (None, ""):
        f = _number(floor_raw, "Floor", 0, MAX_FLOOR)
        if f != int(f):
            raise SiteError("Floor must be a whole number.")
        floor = int(f)

    mounting = _text(raw.get("mounting")) or None
    if mounting is not None and mounting not in MOUNTINGS:
        raise SiteError("Unknown mounting.")

    publish = raw.get("publish", False)
    if not isinstance(publish, bool):
        publish = str(publish).strip().lower() in {"1", "true", "on", "yes"}

    return {
        "version": SITE_VERSION,
        "address_id": address_id,
        "address_label": address_label,
        "lat": lat,
        "lon": lon,
        "side": side,
        "floor": floor,
        "mounting": mounting,
        "publish": publish,
        "note": _text(raw.get("note"), MAX_NOTE),
    }


def load_site(jsonl_path: Path) -> dict[str, Any] | None:
    """The saved site for a recording, or None (missing or unreadable)."""
    path = site_path(jsonl_path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        removed = data.get("mounting") if isinstance(data, dict) else None
        removed = removed if removed in REMOVED_MOUNTINGS else None
        site = validate_site({**data, "mounting": None} if removed else data)
    except (OSError, ValueError):
        return None
    site["updated_at"] = data.get("updated_at") if isinstance(data.get("updated_at"), str) else None
    if removed:
        # Shown in the site dialog so the user picks façade or free-standing.
        site["mounting_removed"] = REMOVED_MOUNTINGS[removed]
    return site


def mounting_correction_db(site: dict[str, Any] | None) -> float:
    """Wall correction for a recording: −3 dB on the façade, else 0."""
    if site and site.get("mounting") == "facade":
        return WALL_CORRECTION_DB
    return 0.0


def save_site(jsonl_path: Path, raw: Any) -> dict[str, Any]:
    """Validate and save a site next to the recording (atomic write). Raises SiteError."""
    site = validate_site(raw)
    site["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    target = site_path(jsonl_path)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(site, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return site


def delete_site(jsonl_path: Path) -> bool:
    try:
        site_path(jsonl_path).unlink()
        return True
    except FileNotFoundError:
        return False


def floor_label(floor: int | None) -> str | None:
    if floor is None:
        return None
    if floor == 0:
        return "ground floor"
    n = floor % 100
    suffix = "th" if 11 <= n <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(floor % 10, "th")
    return f"{floor}{suffix} floor"


def short_label(site: dict[str, Any] | None) -> str | None:
    """'Lijnmarkt 20 · SW · 2nd floor' for the recordings table."""
    if not site:
        return None
    street = str(site.get("address_label") or "").split(",")[0].strip()
    parts = [street, SIDE_SHORT.get(site.get("side") or ""), floor_label(site.get("floor"))]
    return " · ".join(p for p in parts if p)


def common_site(sites: list[dict[str, Any] | None]) -> dict[str, Any] | None:
    """The site shared by all recordings, or None when any is missing or they differ."""
    if not sites or any(s is None for s in sites):
        return None
    first = sites[0]
    if all(s["address_id"] == first["address_id"] for s in sites):  # type: ignore[index]
        return first
    return None
