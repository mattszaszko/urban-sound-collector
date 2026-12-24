"""Collector process control: start/stop, status, live series, poweroff."""


from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil

from core.audio_writer import (
    DEFAULT_AUDIO_FORMAT,
    normalize_audio_format,
)
from core.events import event_recording_id
from core.jsonfast import loads as fast_json_loads
from core.loudness import DEFAULT_CALIB_OFFSET
from core.recording_overview import (
    slim_event_point,
)
from core.report.macros import label_to_macro
from core.report.votes import (
    MACRO_UNCLASSIFIED,
    load_display_theme_map,
    load_label_map,
    vote_label_for_event,
)
from core.site import load_site, mounting_correction_db
from web import config

logger = logging.getLogger("noiserisk.web")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%MZ")


def _default_recording_name() -> str:
    """Suggest a sensible prefix from the current UTC hour."""
    hour = datetime.now(timezone.utc).hour
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 18:
        return "day"
    if 18 <= hour < 23:
        return "evening"
    return "night"


def _sanitize_recording_name(name: str) -> str:
    """Keep only safe filename characters; fall back to 'recording'."""
    cleaned = "".join(c for c in name.strip() if c.isalnum() or c in "-_")
    return cleaned or "recording"


def _hours_to_timeout(hours: float) -> str:
    """Convert hours to a GNU timeout duration string."""
    return _duration_to_timeout(hours, 0.0)


def _duration_to_timeout(hours: float = 0.0, minutes: float = 0.0) -> str:
    """Convert hours + minutes to a GNU timeout duration string."""
    try:
        h = float(hours)
    except (TypeError, ValueError):
        h = 0.0
    try:
        m = float(minutes)
    except (TypeError, ValueError):
        m = 0.0
    total_minutes = int(round(max(0.0, h) * 60.0 + max(0.0, m)))
    if total_minutes <= 0:
        total_minutes = 60
    if total_minutes % 60 == 0:
        return f"{total_minutes // 60}h"
    return f"{total_minutes}m"


def _read_jsonl_event(path: Path, *, last: bool) -> dict | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
    try:
        if last:
            with path.open("rb") as f:
                try:
                    f.seek(-4096, 2)
                except OSError:
                    f.seek(0)
                lines = [ln for ln in f.read().splitlines() if ln.strip()]
            if not lines:
                return None
            return json.loads(lines[-1])
        with path.open(encoding="utf-8") as f:
            line = f.readline()
        return json.loads(line) if line.strip() else None
    except (OSError, json.JSONDecodeError):
        return None


def _tail_jsonl_events(path: Path, max_lines: int = 320) -> list[dict]:
    """Return up to ``max_lines`` trailing JSONL events (oldest → newest)."""
    if max_lines <= 0 or not path.exists():
        return []
    try:
        size = path.stat().st_size
    except OSError:
        return []
    if size == 0:
        return []

    # Grow from the end until we have enough complete lines (spectrum rows are large).
    chunk = min(size, 256 * 1024)
    data = b""
    start = 0
    lines: list[bytes] = []
    try:
        with path.open("rb") as f:
            while True:
                start = max(0, size - chunk)
                f.seek(start)
                data = f.read(size - start)
                lines = [ln for ln in data.splitlines() if ln.strip()]
                if start == 0 or len(lines) >= max_lines + 1:
                    break
                chunk = min(size, chunk * 2)
    except OSError:
        return []

    if start > 0 and lines:
        # First line may be a partial record after seek.
        lines = lines[1:]
    lines = lines[-max_lines:]

    events: list[dict] = []
    for ln in lines:
        try:
            events.append(fast_json_loads(ln))
        except json.JSONDecodeError:
            continue
    return events


def _parse_event_time(created_at: object) -> datetime | None:
    if not isinstance(created_at, str) or not created_at:
        return None
    raw = created_at.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _slim_series_point(event: dict, *, calib_offset: float) -> dict | None:
    """Project a JSONL event into a chart-friendly point."""
    return slim_event_point(
        event,
        calib_offset=calib_offset,
        display_db_offset=float(config.DISPLAY_DB_OFFSET),
    )


def _upsert_env_value(key: str, value: str) -> None:
    """Create or replace ``key=value`` in the repo ``.env`` file."""
    path = config.ENV_PATH
    lines: list[str] = []
    if path.is_file():
        try:
            lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        except OSError:
            lines = []
    prefix = f"{key}="
    found = False
    out: list[str] = []
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith(prefix) or stripped.startswith(f"{key} ="):
            out.append(f"{key}={value}\n")
            found = True
        else:
            out.append(line if line.endswith("\n") else f"{line}\n")
    if not found:
        if out and not out[-1].endswith("\n"):
            out[-1] = f"{out[-1]}\n"
        if out and out[-1].strip():
            out.append("\n")
        out.append(f"{key}={value}\n")
    path.write_text("".join(out), encoding="utf-8")


def _set_display_db_offset(value: float) -> float:
    """Persist and activate a new display offset; returns the clamped value."""
    offset = config._parse_display_db_offset(value)
    config.DISPLAY_DB_OFFSET = offset
    os.environ["DISPLAY_DB_OFFSET"] = str(offset)
    _upsert_env_value("DISPLAY_DB_OFFSET", str(offset))
    return offset


def _set_audio_format(value: object) -> str:
    """Persist and activate WAV/FLAC preference; returns normalized format."""
    fmt = normalize_audio_format(value, default=DEFAULT_AUDIO_FORMAT)
    config.AUDIO_FORMAT = fmt
    os.environ["AUDIO_FORMAT"] = fmt
    _upsert_env_value("AUDIO_FORMAT", fmt)
    return fmt


def _status_series(*, window_s: int = 120) -> dict:
    """Build a slim rolling series for the live loudness chart."""
    window_s = max(60, min(900, int(window_s)))
    calib = float(DEFAULT_CALIB_OFFSET)
    path = _active_output_path()
    if path is None:
        return {
            "ok": True,
            "recording": False,
            "window_s": window_s,
            "calib_offset": calib,
            "display_db_offset": float(config.DISPLAY_DB_OFFSET),
            "points": [],
        }

    # ~0.975 s/chunk → slightly over-fetch lines for the window.
    max_lines = max(80, int(window_s / 0.9) + 20)
    events = _tail_jsonl_events(path, max_lines=max_lines)
    now = datetime.now(timezone.utc)
    cutoff = now.timestamp() - window_s
    points: list[dict] = []
    for event in events:
        dt = _parse_event_time(event.get("created_at"))
        if dt is None or dt.timestamp() < cutoff:
            continue
        slim = _slim_series_point(event, calib_offset=calib)
        if slim is not None:
            points.append(slim)
    return {
        "ok": True,
        "recording": True,
        "window_s": window_s,
        "calib_offset": calib,
        "display_db_offset": float(config.DISPLAY_DB_OFFSET),
        "points": points,
    }


LIVE_WINDOW_S = 120


def active_wall_correction_db() -> float | None:
    """Wall correction of the running recording, as in its report: −3 dB on the façade, 0 when
    free-standing. None without a recording or when its mounting isn't filled in."""
    path = _active_output_path()
    site = load_site(path) if path is not None else None
    return mounting_correction_db(site) if site and site.get("mounting") else None


def live_series() -> dict:
    """Last two minutes for the sensor live view (``GET /api/live``).

    Only time, level, label and sound group. Labels pass the same filter as the
    reports (confidence, hidden labels); a filtered label is ``None``. Blocking:
    call from a sync route (thread pool)."""
    now = datetime.now(timezone.utc)
    out: dict = {
        "ok": True,
        "time": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "recording": False,
        "window_s": LIVE_WINDOW_S,
        "points": [],
    }
    path = _active_output_path()
    if path is None:
        return out
    out["recording"] = True
    label_map = load_label_map()
    themes = load_display_theme_map()
    wall = active_wall_correction_db() or 0.0
    # ~0.975 s/chunk, slightly over-fetched as in _status_series.
    for event in _tail_jsonl_events(path, max_lines=int(LIVE_WINDOW_S / 0.9) + 20):
        if not isinstance(event, dict):
            continue
        dt = _parse_event_time(event.get("created_at"))
        if dt is None or dt.timestamp() < now.timestamp() - LIVE_WINDOW_S:
            continue
        slim = _slim_series_point(event, calib_offset=float(DEFAULT_CALIB_OFFSET))
        if slim is None or slim.get("dba") is None:
            continue
        label = vote_label_for_event(event, label_map=label_map, theme_by_label=themes)
        group = label_to_macro(label, label_map=label_map, theme_by_label=themes)
        out["points"].append(
            {
                "t": event["created_at"],
                "dba": round(slim["dba"] + wall, 1),
                "label": label,
                "group": None if group == MACRO_UNCLASSIFIED else group,
            }
        )
    return out


def _stop_collector() -> bool:
    """Stop a running collector process. Returns True if one was stopped."""
    proc = _find_collector_process()
    if proc is None:
        return False
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        proc.terminate()
    return True


def _run_poweroff() -> None:
    """Flush filesystems and power off the Pi (requires passwordless sudo)."""
    subprocess.run(["sudo", "sync"], check=False)
    result = subprocess.run(["sudo", "systemctl", "poweroff"], check=False)
    if result.returncode != 0:
        subprocess.run(["sudo", "shutdown", "-h", "now"], check=False)


# Brief pause so the shutdown API response can reach the browser before poweroff.
_POWEROFF_RESPONSE_FLUSH_SEC = 1.5


def _schedule_immediate_poweroff() -> None:
    """Issue poweroff almost immediately after the HTTP response can flush."""

    def _worker() -> None:
        time.sleep(_POWEROFF_RESPONSE_FLUSH_SEC)
        _run_poweroff()

    threading.Thread(target=_worker, daemon=True).start()


def _find_collector_process() -> psutil.Process | None:
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            cmd = proc.info["cmdline"] or []
            if any("main.py" in c for c in cmd) and any(
                "python" in c.lower() for c in cmd
            ):
                return proc
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return None


def _heavy_ml_from_cmdline(cmd: list[str] | None) -> str:
    """Infer exclusive heavy ML mode from collector argv."""
    parts = list(cmd or [])
    if "--enable-dasm" in parts:
        return "dasm"
    if "--enable-clap" in parts:
        return "clap"
    return "off"


def _detect_heavy_ml_in_jsonl(
    path: Path,
    *,
    max_bytes: int = 6_000_000,
    max_lines: int = 4000,
) -> str:
    """Return ``clap`` / ``dasm`` / ``off`` by scanning events (early exit).

    Exclusive product runs write either CLAP flat fields or a nested ``dasm``
    object; YAMNet-only runs have neither.
    """
    has_clap = False
    has_dasm = False
    try:
        with path.open("rb") as f:
            nbytes = 0
            nlines = 0
            for raw in f:
                nbytes += len(raw)
                if not raw.strip():
                    continue
                nlines += 1
                try:
                    event = fast_json_loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                if not has_clap and isinstance(event.get("clap_status"), str):
                    has_clap = True
                if not has_dasm and isinstance(event.get("dasm"), dict):
                    has_dasm = True
                if has_clap and has_dasm:
                    break
                if nlines >= max_lines or nbytes >= max_bytes:
                    break
    except OSError:
        return "off"
    if has_dasm and not has_clap:
        return "dasm"
    if has_clap and not has_dasm:
        return "clap"
    if has_dasm and has_clap:
        # Prefer whichever appears; product is exclusive — DASM wins if both.
        return "dasm"
    return "off"


def _get_status() -> dict:
    """Return current collector status dict."""
    proc = _find_collector_process()
    if proc is None:
        return {
            "recording": False,
            "heavy_ml": "off",
            "display_db_offset": float(config.DISPLAY_DB_OFFSET),
        }

    # Find the output file from the cmdline
    cmd = proc.cmdline()
    heavy_ml = _heavy_ml_from_cmdline(cmd)
    output_file: str | None = None
    for i, part in enumerate(cmd):
        if part in ("-o", "--output") and i + 1 < len(cmd):
            output_file = cmd[i + 1]
            break

    chunk_count = 0
    last_label = None
    last_dba = None
    last_centroid_hz = None
    last_spectrum_bands = None
    started_at = None
    recording_id = None

    if output_file:
        output_path = Path(output_file)
        last_event = _read_jsonl_event(output_path, last=True)
        if last_event:
            chunk_count = last_event.get("chunk_index", 0) + 1
            last_label = last_event.get("top_label")
            recording_id = event_recording_id(last_event)
            slim = slim_event_point(
                last_event,
                calib_offset=float(DEFAULT_CALIB_OFFSET),
                display_db_offset=float(config.DISPLAY_DB_OFFSET),
            )
            if slim:
                last_dba = slim.get("dba")
                last_centroid_hz = slim.get("centroid_hz")
                last_spectrum_bands = slim.get("spectrum_bands")
            else:
                raw_dba = last_event.get("dBA_spl")
                try:
                    last_dba = (
                        round(float(raw_dba) + float(config.DISPLAY_DB_OFFSET), 1)
                        if raw_dba is not None
                        else None
                    )
                except (TypeError, ValueError):
                    last_dba = raw_dba
        first_event = _read_jsonl_event(output_path, last=False)
        if first_event:
            started_at = first_event.get("created_at")
            if recording_id is None:
                recording_id = event_recording_id(first_event)
        output_file = str(output_path)

    elapsed_s = None
    if started_at:
        try:
            dt = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            elapsed_s = int(
                (datetime.now(timezone.utc) - dt).total_seconds()
            )
        except ValueError:
            pass

    return {
        "recording": True,
        "pid": proc.pid,
        "output_file": output_file,
        "chunk_count": chunk_count,
        "last_label": last_label,
        "last_dba": last_dba,
        "last_centroid_hz": last_centroid_hz,
        "last_spectrum_bands": last_spectrum_bands,
        "elapsed_s": elapsed_s,
        "started_at": started_at,
        "recording_id": recording_id,
        "heavy_ml": heavy_ml,
        "enable_clap": heavy_ml == "clap",
        "enable_dasm": heavy_ml == "dasm",
        "display_db_offset": float(config.DISPLAY_DB_OFFSET),
    }


def _active_output_path() -> Path | None:
    """Return the collector ``-o`` path if a recording is active."""
    proc = _find_collector_process()
    if proc is None:
        return None
    try:
        cmd = proc.cmdline()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return None
    for i, part in enumerate(cmd):
        if part in ("-o", "--output") and i + 1 < len(cmd):
            return Path(cmd[i + 1]).resolve()
    return None
