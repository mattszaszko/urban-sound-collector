"""Recording control, status, settings and live-log routes."""


from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from typing import AsyncIterator

from fastapi import APIRouter, Form, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)

from core.audio_constants import (
    CAPTURE_STARTUP_DISCARD_SECONDS,
)
from core.audio_writer import (
    normalize_audio_format,
)
from core.capture_alsa import CaptureDeviceError, check_capture_device_available
from core.host_identity import hostname
from core.site import SiteError, save_site, validate_site
from core.yamnet_preprocess import DEFAULT_GATE_SENSITIVITY_DB
from web import config
from web.auth import (  # noqa: E402  (after env setup)
    is_admin,
    is_authenticated,
)
from web.collector import (
    _duration_to_timeout,
    _find_collector_process,
    _get_status,
    _sanitize_recording_name,
    _schedule_immediate_poweroff,
    _set_audio_format,
    _set_display_db_offset,
    _status_series,
    _stop_collector,
    _utc_now,
)
from web.guards import _forbid_viewer_redirect, _require_admin_json, _wants_json
from web.system_health import _system_telemetry

logger = logging.getLogger("noiserisk.web")
router = APIRouter()


@router.post("/api/start")
async def api_start(
    request: Request,
    hours: float = Form(8.0),
    minutes: float = Form(0.0),
    continuous: str = Form(""),
    recording_name: str = Form("recording"),
    device_id: str = Form(config.DEFAULT_DEVICE_ID),
    alsa_device: str = Form(config.DEFAULT_ALSA_DEVICE),
    gate_sensitivity_db: float = Form(DEFAULT_GATE_SENSITIVITY_DB),
    enable_clap: str = Form(""),
    enable_dasm: str = Form(""),
    heavy_ml: str = Form(""),
    record_audio: str = Form(""),
    audio_format: str = Form(""),
    site: str = Form(""),
):
    wants_json = _wants_json(request)
    if not is_authenticated(request):
        if wants_json:
            return JSONResponse(
                {"ok": False, "code": "unauthorized", "error": "Sign in required"},
                status_code=401,
            )
        return RedirectResponse("/login", status_code=303)
    if not is_admin(request):
        if wants_json:
            return JSONResponse(
                {
                    "ok": False,
                    "code": "viewer_readonly",
                    "error": "Disabled for viewers",
                },
                status_code=403,
            )
        return RedirectResponse("/record?error=viewer_readonly", status_code=303)

    if _find_collector_process():
        if wants_json:
            return JSONResponse(
                {
                    "ok": False,
                    "code": "already_recording",
                    "error": "A recording is already active. Stop it before starting a new one.",
                },
                status_code=409,
            )
        return RedirectResponse("/record?error=already_recording", status_code=303)

    try:
        check_capture_device_available(alsa_device)
    except CaptureDeviceError as exc:
        message = str(exc)
        if wants_json:
            return JSONResponse(
                {
                    "ok": False,
                    "code": "no_capture_device",
                    "error": message,
                },
                status_code=400,
            )
        return RedirectResponse("/record?error=no_capture_device", status_code=303)

    # Optional "where is the device?" record, saved next to the new recording.
    site_record = None
    if site.strip():
        try:
            site_record = validate_site(json.loads(site))
        except (ValueError, SiteError) as exc:
            message = str(exc) if isinstance(exc, SiteError) else "Invalid site."
            if wants_json:
                return JSONResponse(
                    {"ok": False, "code": "site_invalid", "error": message},
                    status_code=400,
                )
            return RedirectResponse("/record?error=site_invalid", status_code=303)

    config.RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)

    safe_name = _sanitize_recording_name(recording_name)
    output = config.RECORDINGS_DIR / f"{safe_name}-{_utc_now()}.jsonl"
    continuous_on = continuous in {"1", "true", "on", "yes"}
    duration = None if continuous_on else _duration_to_timeout(hours, minutes)
    # Prefer exclusive heavy_ml selector; fall back to legacy enable_clap checkbox.
    heavy = (heavy_ml or "").strip().lower()
    if heavy in {"clap", "dasm", "off", ""}:
        clap_on = heavy == "clap"
        dasm_on = heavy == "dasm"
    else:
        clap_on = enable_clap in {"1", "true", "on", "yes"}
        dasm_on = enable_dasm in {"1", "true", "on", "yes"}
    if clap_on and dasm_on:
        if wants_json:
            return JSONResponse(
                {
                    "ok": False,
                    "code": "heavy_ml_exclusive",
                    "error": "CLAP and DASM cannot both be enabled.",
                },
                status_code=400,
            )
        return RedirectResponse("/record?error=heavy_ml_exclusive", status_code=303)
    audio_on = record_audio in {"1", "true", "on", "yes"}
    fmt = normalize_audio_format(audio_format or config.AUDIO_FORMAT)
    cmd = [
        config.PYTHON, str(config.MAIN_PY),
        "--device-id", device_id,
        "--alsa-device", alsa_device,
        "--backend", "arecord",
        "--quiet",
        "-o", str(output),
        "--yamnet-gate-sensitivity-db", str(gate_sensitivity_db),
    ]
    if clap_on:
        cmd.append("--enable-clap")
    if dasm_on:
        cmd.append("--enable-dasm")
    if audio_on:
        cmd.extend(["--record-audio", "--audio-format", fmt])
    # Continuous runs until Stop; otherwise GNU timeout wraps the collector.
    full_cmd = cmd if continuous_on else ["timeout", str(duration)] + cmd

    if site_record is not None:
        save_site(output, site_record)
    subprocess.Popen(
        full_cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,  # detach from web server process group
    )
    if wants_json:
        return JSONResponse(
            {
                "ok": True,
                "code": "started",
                "message": "Collector process started",
                "output_file": str(output),
                "continuous": continuous_on,
                "timeout": duration,
                "enable_clap": clap_on,
                "enable_dasm": dasm_on,
                "heavy_ml": "clap" if clap_on else ("dasm" if dasm_on else "off"),
                "record_audio": audio_on,
                "audio_format": fmt if audio_on else None,
                "startup_discard_s": float(CAPTURE_STARTUP_DISCARD_SECONDS),
                "site": site_record,
            }
        )
    return RedirectResponse("/record", status_code=303)


@router.post("/api/stop")
async def api_stop(request: Request):
    blocked = _forbid_viewer_redirect(request, page="record")
    if blocked:
        return blocked

    _stop_collector()
    return RedirectResponse("/record", status_code=303)


@router.post("/api/shutdown")
async def api_shutdown(request: Request):
    denied = _require_admin_json(request)
    if denied:
        return denied

    stopped_recording = _stop_collector()
    _schedule_immediate_poweroff()

    return JSONResponse(
        {
            "ok": True,
            "stopped_recording": stopped_recording,
            "hostname": hostname(),
            "message": (
                "Shutdown started. Keep this page open until it reports the "
                "Pi is offline, then unplug power."
            ),
        }
    )


@router.get("/api/status")
async def api_status(request: Request):
    if not is_authenticated(request):
        return HTMLResponse("", status_code=401)
    return JSONResponse(_get_status())


@router.get("/api/system")
async def api_system(request: Request):
    if not is_authenticated(request):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    return JSONResponse(_system_telemetry())


@router.get("/api/status/series")
async def api_status_series(request: Request):
    if not is_authenticated(request):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    raw = request.query_params.get("window_s", "120")
    try:
        window_s = int(raw)
    except (TypeError, ValueError):
        window_s = 120
    return JSONResponse(_status_series(window_s=window_s))


@router.get("/api/settings/display-db-offset")
async def api_get_display_db_offset(request: Request):
    if not is_authenticated(request):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    return JSONResponse(
        {"ok": True, "display_db_offset": float(config.DISPLAY_DB_OFFSET)}
    )


@router.put("/api/settings/display-db-offset")
async def api_put_display_db_offset(request: Request):
    denied = _require_admin_json(request)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": "bad_request"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "bad_request"}, status_code=400)
    raw = body.get("display_db_offset", body.get("offset"))
    try:
        offset = _set_display_db_offset(float(raw))
    except (TypeError, ValueError):
        return JSONResponse(
            {"ok": False, "error": "bad_request", "message": "Invalid offset"},
            status_code=400,
        )
    return JSONResponse({"ok": True, "display_db_offset": offset})


@router.get("/api/settings/audio-format")
async def api_get_audio_format(request: Request):
    if not is_authenticated(request):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    return JSONResponse({"ok": True, "audio_format": config.AUDIO_FORMAT})


@router.put("/api/settings/audio-format")
async def api_put_audio_format(request: Request):
    denied = _require_admin_json(request)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": "bad_request"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "bad_request"}, status_code=400)
    raw = body.get("audio_format", body.get("format"))
    text = str(raw or "").strip().lower()
    if text not in {"flac", "wav"}:
        return JSONResponse(
            {
                "ok": False,
                "error": "bad_request",
                "message": "audio_format must be flac or wav",
            },
            status_code=400,
        )
    fmt = _set_audio_format(text)
    return JSONResponse({"ok": True, "audio_format": fmt})


# ---------------------------------------------------------------------------
# Live log tail via Server-Sent Events
# ---------------------------------------------------------------------------

@router.get("/api/log-stream")
async def log_stream(request: Request):
    if not is_authenticated(request):
        return HTMLResponse("", status_code=401)

    async def event_generator() -> AsyncIterator[str]:
        import asyncio

        config.LOGS_DIR.mkdir(parents=True, exist_ok=True)

        current_log: Path | None = None
        file_pos = 0

        while True:
            if await request.is_disconnected():
                break

            # Pick the newest log file
            logs = sorted(
                config.LOGS_DIR.glob("*.log"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            newest = logs[0] if logs else None

            if newest != current_log:
                current_log = newest
                file_pos = 0

            if current_log and current_log.exists():
                with current_log.open(encoding="utf-8", errors="replace") as f:
                    f.seek(file_pos)
                    new_lines = f.readlines()
                    file_pos = f.tell()

                for line in new_lines:
                    line = line.rstrip()
                    if line:
                        yield f"data: {json.dumps(line)}\n\n"

            await asyncio.sleep(3)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
