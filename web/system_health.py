"""System health telemetry (CPU, memory, temperature, disk, network, Pi throttling)."""


from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil

from core.host_identity import hostname
from web import config
from web.recordings import _disk_usage_summary, _format_bytes

logger = logging.getLogger("noiserisk.web")


def _level_from_pct(pct: float | None, *, warn: float, critical: float) -> str:
    if pct is None:
        return "unknown"
    if pct >= critical:
        return "critical"
    if pct >= warn:
        return "warn"
    return "ok"


def _level_from_temp_c(temp_c: float | None) -> str:
    """Pi soft limit ~80°C; sustained ≥85°C is a hard throttle zone."""
    if temp_c is None:
        return "unknown"
    if temp_c >= 80.0:
        return "critical"
    if temp_c >= 70.0:
        return "warn"
    return "ok"


def _read_cpu_temp_c() -> float | None:
    """Best-effort CPU/SoC temperature (°C). Prefer psutil, then sysfs, then vcgencmd."""
    try:
        sensors = psutil.sensors_temperatures(fahrenheit=False)
    except (AttributeError, OSError):
        sensors = None
    if sensors:
        preferred = (
            "cpu_thermal",
            "cpu-thermal",
            "soc_thermal",
            "rp1_adc",
            "coretemp",
            "k10temp",
        )
        for name in preferred:
            entries = sensors.get(name) or []
            for entry in entries:
                current = getattr(entry, "current", None)
                if current is not None:
                    try:
                        return round(float(current), 1)
                    except (TypeError, ValueError):
                        pass
        for entries in sensors.values():
            for entry in entries or []:
                current = getattr(entry, "current", None)
                if current is not None:
                    try:
                        return round(float(current), 1)
                    except (TypeError, ValueError):
                        pass

    thermal_root = Path("/sys/class/thermal")
    if thermal_root.is_dir():
        for zone in sorted(thermal_root.glob("thermal_zone*")):
            type_path = zone / "type"
            temp_path = zone / "temp"
            try:
                zone_type = type_path.read_text(encoding="utf-8").strip().lower()
            except OSError:
                zone_type = ""
            if zone_type and "thermal" not in zone_type and "cpu" not in zone_type and "soc" not in zone_type:
                # Still try cpu_thermal-style names; otherwise read first zone later.
                if zone_type not in {"cpu-thermal", "cpu_thermal", "soc-thermal", "soc_thermal"}:
                    continue
            try:
                milli = float(temp_path.read_text(encoding="utf-8").strip())
                if milli > 1000:
                    return round(milli / 1000.0, 1)
                return round(milli, 1)
            except (OSError, ValueError):
                continue
        # Fallback: first readable zone.
        for zone in sorted(thermal_root.glob("thermal_zone*")):
            try:
                milli = float((zone / "temp").read_text(encoding="utf-8").strip())
                if milli > 1000:
                    return round(milli / 1000.0, 1)
                return round(milli, 1)
            except (OSError, ValueError):
                continue

    vcgencmd = shutil.which("vcgencmd")
    if vcgencmd:
        try:
            result = subprocess.run(
                [vcgencmd, "measure_temp"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            raw = (result.stdout or "").strip()
            # e.g. temp=52.3'C
            if "temp=" in raw:
                num = raw.split("temp=", 1)[1].split("'", 1)[0]
                return round(float(num), 1)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    return None


def _pi_throttle_status() -> dict[str, Any] | None:
    """Parse ``vcgencmd get_throttled`` when available (Raspberry Pi)."""
    vcgencmd = shutil.which("vcgencmd")
    if not vcgencmd:
        return None
    try:
        result = subprocess.run(
            [vcgencmd, "get_throttled"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    raw = (result.stdout or "").strip()
    # e.g. throttled=0x50000
    if "throttled=" not in raw:
        return None
    hex_part = raw.split("throttled=", 1)[1].strip()
    try:
        flags = int(hex_part, 0)
    except ValueError:
        return None

    def bit(n: int) -> bool:
        return bool(flags & (1 << n))

    now = {
        "under_voltage": bit(0),
        "freq_capped": bit(1),
        "throttled": bit(2),
        "soft_temp_limit": bit(3),
    }
    since_boot = {
        "under_voltage": bit(16),
        "freq_capped": bit(17),
        "throttled": bit(18),
        "soft_temp_limit": bit(19),
    }
    active = [k for k, v in now.items() if v]
    historical = [k for k, v in since_boot.items() if v]
    if active:
        level = "critical"
    elif historical:
        level = "warn"
    else:
        level = "ok"
    return {
        "raw": hex_part,
        "flags": flags,
        "now": now,
        "since_boot": since_boot,
        "active": active,
        "historical": historical,
        "level": level,
    }


def _default_network_iface() -> str | None:
    """Return the interface used by the default IPv4 route, if known."""
    try:
        result = subprocess.run(
            ["ip", "-4", "route", "show", "default"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        result = None
    if result is not None and result.returncode == 0:
        match = re.search(r"\bdev\s+(\S+)", result.stdout or "")
        if match:
            return match.group(1)

    # /proc/net/route: destination 00000000 = default
    try:
        text = Path("/proc/net/route").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "00000000":
            return parts[0]
    return None


def _signal_pct_from_dbm(dbm: float) -> float:
    """Map typical Wi‑Fi RSSI (−90…−30 dBm) onto 0–100 for the meter bar."""
    return round(max(0.0, min(100.0, (float(dbm) + 90.0) / 60.0 * 100.0)), 1)


def _level_from_wifi_dbm(dbm: float | None) -> str:
    if dbm is None:
        return "unknown"
    if dbm < -70.0:
        return "critical"
    if dbm < -60.0:
        return "warn"
    return "ok"


def _level_from_ping_ms(ping_ms: float | None, *, ping_ok: bool) -> str:
    if not ping_ok or ping_ms is None:
        return "critical"
    if ping_ms >= 200.0:
        return "critical"
    if ping_ms >= 80.0:
        return "warn"
    return "ok"


def _wifi_link_info(iface: str) -> dict[str, Any]:
    """Best-effort SSID + RSSI for a wireless interface."""
    info: dict[str, Any] = {
        "ssid": None,
        "signal_dbm": None,
        "kind": "wifi",
    }
    iw = shutil.which("iw")
    if iw:
        try:
            result = subprocess.run(
                [iw, "dev", iface, "link"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            out = result.stdout or ""
            ssid_m = re.search(r"^\s*SSID:\s*(.+)\s*$", out, re.MULTILINE)
            if ssid_m:
                info["ssid"] = ssid_m.group(1).strip() or None
            sig_m = re.search(r"signal:\s*(-?\d+(?:\.\d+)?)\s*dBm", out, re.I)
            if sig_m:
                info["signal_dbm"] = round(float(sig_m.group(1)), 1)
            if "Not connected" in out:
                info["kind"] = "wifi"
            if info["signal_dbm"] is not None or info["ssid"] is not None:
                return info
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass

    # /proc/net/wireless — level is often dBm (negative) on modern kernels.
    try:
        text = Path("/proc/net/wireless").read_text(encoding="utf-8")
    except OSError:
        text = ""
    for line in text.splitlines():
        if not line.strip().startswith(f"{iface}:"):
            continue
        # wlan0: 0000  60.  -50.  -256  ...
        nums = re.findall(r"-?\d+(?:\.\d+)?", line.split(":", 1)[1])
        if len(nums) >= 2:
            level = float(nums[1])
            # Some drivers report level as quality-like positive; prefer dBm.
            if level < 0:
                info["signal_dbm"] = round(level, 1)
            elif info["signal_dbm"] is None and level <= 100:
                # Treat 0–100 quality as a pseudo percentage later via signal_pct.
                info["signal_pct_hint"] = round(level, 1)
        break

    iwconfig = shutil.which("iwconfig")
    if iwconfig and info["ssid"] is None:
        try:
            result = subprocess.run(
                [iwconfig, iface],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            out = (result.stdout or "") + (result.stderr or "")
            essid_m = re.search(r'ESSID:"([^"]*)"', out)
            if essid_m:
                info["ssid"] = essid_m.group(1) or None
            if info["signal_dbm"] is None:
                sig_m = re.search(
                    r"Signal level[=:](-?\d+(?:\.\d+)?)\s*dBm", out, re.I
                )
                if sig_m:
                    info["signal_dbm"] = round(float(sig_m.group(1)), 1)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    return info


def _iface_kind(iface: str | None) -> str:
    if not iface:
        return "unknown"
    name = iface.lower()
    if name.startswith(("wl", "wlan", "wifi")):
        return "wifi"
    if name.startswith(("en", "eth", "usb")):
        return "ethernet"
    # sysfs type: 1 = ethernet, 801 = wifi
    try:
        type_raw = Path(f"/sys/class/net/{iface}/type").read_text(encoding="utf-8")
        type_n = int(type_raw.strip())
        if type_n == 801:
            return "wifi"
        if type_n == 1:
            return "ethernet"
    except (OSError, ValueError):
        pass
    return "unknown"


def _ping_rtt_ms(host: str = "1.1.1.1") -> tuple[bool, float | None]:
    """One ICMP echo; returns (ok, rtt_ms)."""
    if os.name == "nt":
        cmd = ["ping", "-n", "1", "-w", "1000", host]
    else:
        cmd = ["ping", "-c", "1", "-W", "1", host]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, None
    out = (result.stdout or "") + (result.stderr or "")
    match = re.search(r"time[=<](\d+(?:\.\d+)?)\s*ms", out, re.I)
    if match:
        return True, round(float(match.group(1)), 1)
    return result.returncode == 0, None


def _network_status() -> dict[str, Any]:
    """Wi‑Fi RSSI when available, plus a quick public ping for internet reachability."""
    iface = _default_network_iface()
    kind = _iface_kind(iface)
    ssid = None
    signal_dbm = None
    signal_pct: float | None = None

    if iface and kind == "wifi":
        link = _wifi_link_info(iface)
        ssid = link.get("ssid")
        signal_dbm = link.get("signal_dbm")
        if signal_dbm is not None:
            signal_pct = _signal_pct_from_dbm(float(signal_dbm))
        elif link.get("signal_pct_hint") is not None:
            signal_pct = float(link["signal_pct_hint"])

    ping_ok, ping_ms = _ping_rtt_ms()

    wifi_level = _level_from_wifi_dbm(signal_dbm if signal_dbm is not None else None)
    ping_level = _level_from_ping_ms(ping_ms, ping_ok=ping_ok)

    # Prefer radio strength when on Wi‑Fi; otherwise judge by internet RTT.
    if kind == "wifi" and signal_dbm is not None:
        level = wifi_level
        # Offline internet still marks critical even with a strong AP signal.
        if not ping_ok:
            level = "critical"
        elif ping_level == "warn" and level == "ok":
            level = "warn"
    else:
        level = ping_level

    if signal_pct is None and ping_ok and ping_ms is not None:
        # Invert latency onto the bar (0 ms → full, 200 ms+ → empty).
        signal_pct = round(max(0.0, min(100.0, (1.0 - min(ping_ms, 200.0) / 200.0) * 100.0)), 1)
    elif signal_pct is None and not ping_ok:
        signal_pct = 0.0

    note_bits: list[str] = []
    if iface:
        note_bits.append(iface)
    if kind == "wifi" and ssid:
        note_bits.append(ssid)
    elif kind == "ethernet":
        note_bits.append("ethernet")
    if signal_dbm is not None:
        note_bits.append(f"{signal_dbm:.0f} dBm")
    if ping_ok and ping_ms is not None:
        note_bits.append(f"{ping_ms:.0f} ms to net")
    elif not ping_ok:
        note_bits.append("no internet reply")

    if signal_dbm is not None:
        value_text = f"{signal_dbm:.0f} dBm"
    elif ping_ok and ping_ms is not None:
        value_text = f"{ping_ms:.0f} ms"
    elif not ping_ok:
        value_text = "Offline"
    else:
        value_text = "—"

    return {
        "ok": bool(ping_ok or signal_dbm is not None),
        "iface": iface,
        "kind": kind,
        "ssid": ssid,
        "signal_dbm": signal_dbm,
        "signal_pct": signal_pct,
        "ping_ms": ping_ms,
        "ping_ok": ping_ok,
        "level": level,
        "value_text": value_text,
        "note": " · ".join(note_bits) if note_bits else "Network status unavailable",
    }


# Prime non-blocking CPU percent samples (first call is often 0.0).
try:
    psutil.cpu_percent(interval=None)
    psutil.cpu_percent(interval=None, percpu=True)
except Exception:  # noqa: BLE001
    pass


def _system_telemetry() -> dict[str, Any]:
    """Snapshot CPU / RAM / temp / disk / network / throttle for the Settings health card."""
    try:
        cpu_pct = float(psutil.cpu_percent(interval=None))
    except Exception:  # noqa: BLE001
        cpu_pct = None
    try:
        per_cpu = [float(x) for x in psutil.cpu_percent(interval=None, percpu=True)]
    except Exception:  # noqa: BLE001
        per_cpu = []

    mem_pct = None
    mem_used_label = None
    mem_total_label = None
    mem_available_label = None
    try:
        mem = psutil.virtual_memory()
        mem_pct = round(float(mem.percent), 1)
        mem_used_label = _format_bytes(int(mem.used))
        mem_total_label = _format_bytes(int(mem.total))
        mem_available_label = _format_bytes(int(mem.available))
    except Exception:  # noqa: BLE001
        pass

    load_1 = load_5 = load_15 = None
    try:
        load_1, load_5, load_15 = os.getloadavg()
    except (AttributeError, OSError):
        pass

    uptime_s = None
    try:
        uptime_s = max(0, int(time.time() - psutil.boot_time()))
    except Exception:  # noqa: BLE001
        pass

    temp_c = _read_cpu_temp_c()
    throttle = _pi_throttle_status()
    disk = _disk_usage_summary(config.RECORDINGS_DIR)
    network = _network_status()

    cpu_level = _level_from_pct(cpu_pct, warn=70.0, critical=90.0)
    mem_level = _level_from_pct(mem_pct, warn=75.0, critical=90.0)
    temp_level = _level_from_temp_c(temp_c)
    throttle_level = (throttle or {}).get("level", "unknown")
    network_level = network.get("level", "unknown")

    rank = {"ok": 0, "unknown": 0, "warn": 1, "critical": 2}
    overall = "ok"
    for lvl in (
        cpu_level,
        mem_level,
        temp_level,
        disk.get("level"),
        throttle_level,
        network_level,
    ):
        if rank.get(str(lvl), 0) > rank.get(overall, 0):
            overall = str(lvl)

    return {
        "ok": True,
        "hostname": hostname(),
        "cpu_percent": round(cpu_pct, 1) if cpu_pct is not None else None,
        "cpu_count": psutil.cpu_count() or None,
        "cpu_per_core": [round(x, 1) for x in per_cpu],
        "cpu_level": cpu_level,
        "memory_percent": mem_pct,
        "memory_used_label": mem_used_label,
        "memory_total_label": mem_total_label,
        "memory_available_label": mem_available_label,
        "memory_level": mem_level,
        "load_1": round(load_1, 2) if load_1 is not None else None,
        "load_5": round(load_5, 2) if load_5 is not None else None,
        "load_15": round(load_15, 2) if load_15 is not None else None,
        "uptime_s": uptime_s,
        "temp_c": temp_c,
        "temp_level": temp_level,
        "throttle": throttle,
        "disk": disk,
        "network": network,
        "overall_level": overall,
    }


# ---------------------------------------------------------------------------
# Device status for the all-devices overview (GET /api/health)
# ---------------------------------------------------------------------------

_WEB_STARTED_AT = time.time()
_APP_VERSION: str | None = None


def _app_version() -> str:
    """Short git hash of the checkout, read once (``unknown`` without git)."""
    global _APP_VERSION
    if _APP_VERSION is None:
        version = "unknown"
        try:
            out = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=str(config.REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if out.returncode == 0 and out.stdout.strip():
                version = out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
        _APP_VERSION = version
    return _APP_VERSION


def _recording_health() -> dict[str, Any]:
    """Is a recording running, its file name, start time and last write age.

    Uses the process table and file metadata only; never reads the recording."""
    from web.collector import _find_collector_process  # avoid import cycles

    proc = _find_collector_process()
    if proc is None:
        return {"running": False, "name": None, "started_at": None, "last_write_age_s": None}
    name = None
    started_at = None
    last_write_age_s = None
    try:
        cmd = proc.cmdline()
        started_at = datetime.fromtimestamp(proc.create_time(), timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        cmd = []
    for i, part in enumerate(cmd):
        if part in ("-o", "--output") and i + 1 < len(cmd):
            path = Path(cmd[i + 1])
            name = path.name
            try:
                last_write_age_s = max(0, int(time.time() - path.stat().st_mtime))
            except OSError:
                pass
            break
    return {
        "running": True,
        "name": name,
        "started_at": started_at,
        "last_write_age_s": last_write_age_s,
    }


def device_health() -> dict[str, Any]:
    """Small status snapshot for the dashboard.blissplot.com overview. Blocking:
    call from a sync route (thread pool)."""
    from web.collector import active_wall_correction_db  # avoid import cycles
    from web.labels import backfill_status

    try:
        uptime_s = max(0, int(time.time() - psutil.boot_time()))
    except Exception:  # noqa: BLE001
        uptime_s = None
    disk = _disk_usage_summary(config.RECORDINGS_DIR)
    backfill = backfill_status()
    return {
        "ok": True,
        "device_id": config.DEFAULT_DEVICE_ID,
        "site_label": config.SITE_LABEL or None,
        "public_url": config.PUBLIC_URL or None,
        "version": _app_version(),
        "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "uptime_s": uptime_s,
        "web_uptime_s": max(0, int(time.time() - _WEB_STARTED_AT)),
        "recording": _recording_health(),
        "disk": {
            "free_bytes": disk.get("free_bytes"),
            "total_bytes": disk.get("total_bytes"),
            "free_pct": disk.get("free_pct"),
            "level": disk.get("level"),
        },
        "cpu_temp_c": _read_cpu_temp_c(),
        "calibration_offset_db": float(config.DISPLAY_DB_OFFSET),
        "wall_correction_db": active_wall_correction_db(),
        "backfill": {
            "running": bool(backfill.get("running")),
            "done": int(backfill.get("done") or 0),
            "total": int(backfill.get("total") or 0),
        },
    }
