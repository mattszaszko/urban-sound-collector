"""Recording download, Inspect overview, report and delete routes."""


from __future__ import annotations

import logging
from typing import Any, Iterator

from fastapi import APIRouter, Form, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from starlette.concurrency import run_in_threadpool

from core.export_filter import export_filename, iter_filtered_jsonl
from core.recording_overview import (
    DEFAULT_LOUD_THRESHOLD_LAFMAX,
    DEFAULT_SERIES_WINDOW_S,
    created_at_to_ms,
)
from core.site import SiteError
from web.auth import (  # noqa: E402  (after env setup)
    is_authenticated,
    verify_login,
)
from web.file_response import SnapshotFileResponse
from web.guards import _forbid_viewer_redirect, _require_admin_json
from web.recordings import (
    _build_report_ndjson,
    _delete_recording_by_name,
    _overview_building_payload,
    _query_flag,
    _recording_overview_payload,
    _recording_overview_series_payload,
    _repair_flac_if_needed,
    _report_error_payload,
    _safe_recordings_path,
    measurement_download,
    measurement_preview_ndjson,
    measurement_selection,
    set_recording_sites,
)

logger = logging.getLogger("noiserisk.web")
router = APIRouter()


@router.get("/recordings/{filename}")
async def download_recording(filename: str, request: Request):
    if not is_authenticated(request):
        return RedirectResponse("/login", status_code=303)
    path = _safe_recordings_path(filename)
    if path is None or not path.exists() or not path.is_file():
        return HTMLResponse("Not found", status_code=404)

    # Audio (or any non-JSONL) — serve for playback or download.
    if path.suffix.lower() != ".jsonl":
        suffix = path.suffix.lower()
        if suffix == ".flac":
            # Unfinalized FLACs (hard stop) have total_samples=0 and won't seek in browsers.
            # Every seek re-requests the file, so only do repair work when the header
            # actually lacks a length (and never on the event loop).
            await run_in_threadpool(_repair_flac_if_needed, path)
            media = "audio/flac"
        elif suffix == ".wav":
            media = "audio/wav"
        else:
            media = "application/octet-stream"
        force_download = _query_flag(request, "download", default=False)
        # Omit filename= so browsers can stream/play inline (Range seeks work).
        if force_download:
            return SnapshotFileResponse(
                path,
                filename=path.name,
                media_type=media,
            )
        return SnapshotFileResponse(path, media_type=media)

    include_spectrum = _query_flag(request, "spectrum", default=True)
    include_yamnet_preprocess = _query_flag(
        request, "yamnet_preprocess", default=True
    )
    download_name = export_filename(
        filename,
        include_spectrum=include_spectrum,
        include_yamnet_preprocess=include_yamnet_preprocess,
    )

    # Full export: the original file, up to its size when the download started.
    if include_spectrum and include_yamnet_preprocess:
        return SnapshotFileResponse(
            path,
            filename=download_name,
            media_type="application/octet-stream",
        )

    def _stream() -> Iterator[str]:
        yield from iter_filtered_jsonl(
            path,
            include_spectrum=include_spectrum,
            include_yamnet_preprocess=include_yamnet_preprocess,
        )

    headers = {
        "Content-Disposition": f'attachment; filename="{download_name}"',
    }
    return StreamingResponse(
        _stream(),
        media_type="application/x-ndjson",
        headers=headers,
    )


@router.get("/api/recordings/{filename}/overview")
async def api_recording_overview(filename: str, request: Request):
    if not is_authenticated(request):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    if not filename.lower().endswith(".jsonl"):
        return JSONResponse({"ok": False, "error": "bad_request"}, status_code=400)
    path = _safe_recordings_path(filename)
    if path is None or not path.exists() or not path.is_file():
        return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)

    raw_thr = request.query_params.get("loud_threshold", str(DEFAULT_LOUD_THRESHOLD_LAFMAX))
    try:
        thr = float(raw_thr)
    except (TypeError, ValueError):
        thr = DEFAULT_LOUD_THRESHOLD_LAFMAX
    thr = max(50.0, min(80.0, thr))
    building = await run_in_threadpool(_overview_building_payload, path)
    if building is not None:
        return JSONResponse(building)
    payload = await run_in_threadpool(_recording_overview_payload, path, loud_threshold=thr)
    return JSONResponse(payload)


@router.get("/api/recordings/{filename}/overview/series")
async def api_recording_overview_series(filename: str, request: Request):
    """Full-resolution slim points for a ~2 min window around ``t`` / ``t_ms``."""
    if not is_authenticated(request):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    if not filename.lower().endswith(".jsonl"):
        return JSONResponse({"ok": False, "error": "bad_request"}, status_code=400)
    path = _safe_recordings_path(filename)
    if path is None or not path.exists() or not path.is_file():
        return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)

    raw_window = request.query_params.get("window_s", str(DEFAULT_SERIES_WINDOW_S))
    try:
        window_s = float(raw_window)
    except (TypeError, ValueError):
        window_s = float(DEFAULT_SERIES_WINDOW_S)
    window_s = max(30.0, min(900.0, window_s))

    center_ms: float | None = None
    raw_ms = request.query_params.get("t_ms")
    if raw_ms is not None and str(raw_ms).strip() != "":
        try:
            center_ms = float(raw_ms)
        except (TypeError, ValueError):
            center_ms = None
    if center_ms is None:
        raw_t = request.query_params.get("t")
        center_ms = created_at_to_ms(raw_t) if raw_t else None
    if center_ms is None or not (center_ms == center_ms):  # NaN guard
        return JSONResponse(
            {"ok": False, "error": "bad_request", "message": "Missing or invalid t / t_ms"},
            status_code=400,
        )

    building = await run_in_threadpool(_overview_building_payload, path)
    if building is not None:
        return JSONResponse(building)
    payload = await run_in_threadpool(
        _recording_overview_series_payload,
        path,
        center_ms=center_ms,
        window_s=window_s,
    )
    return JSONResponse(payload)


@router.post("/api/recordings/report")
async def api_recordings_report(request: Request):
    if not is_authenticated(request):
        return JSONResponse(
            _report_error_payload(code="unauthorized", message="Sign in required"),
            status_code=401,
        )
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse(
            _report_error_payload(code="bad_request", message="Invalid JSON body"),
            status_code=400,
        )
    if not isinstance(body, dict):
        return JSONResponse(
            _report_error_payload(code="bad_request", message="Invalid request body"),
            status_code=400,
        )

    files_raw = body.get("files") or []
    if not isinstance(files_raw, list) or not files_raw:
        return JSONResponse(
            _report_error_payload(code="no_files", message="No recordings selected"),
            status_code=400,
        )
    if len(files_raw) > 32:
        return JSONResponse(
            _report_error_payload(
                code="too_many_files",
                message="Too many recordings (max 32). Select fewer files.",
            ),
            status_code=400,
        )

    files: list[str] = []
    for raw_name in files_raw:
        if not isinstance(raw_name, str):
            return JSONResponse(
                _report_error_payload(
                    code="bad_request",
                    message="Each file name must be a string",
                ),
                status_code=400,
            )
        name = raw_name.strip()
        if not name.lower().endswith(".jsonl"):
            return JSONResponse(
                _report_error_payload(
                    code="bad_request",
                    message=f"Not a JSONL recording: {name}",
                    file=name,
                ),
                status_code=400,
            )
        files.append(name)

    min_conf = body.get("min_confidence")
    try:
        min_confidence = float(min_conf) if min_conf is not None else None
    except (TypeError, ValueError):
        min_confidence = None

    def _opt_nonneg_int(raw: Any) -> int | None:
        if raw is None or raw == "":
            return None
        try:
            return max(0, int(raw))
        except (TypeError, ValueError):
            return None

    def _opt_float(raw: Any) -> float | None:
        if raw is None or raw == "":
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    min_event_chunks = _opt_nonneg_int(body.get("min_event_chunks"))
    max_gap_chunks = _opt_nonneg_int(body.get("max_gap_chunks"))
    threshold_mode_raw = body.get("threshold_mode")
    threshold_mode = (
        str(threshold_mode_raw).strip().lower()
        if isinstance(threshold_mode_raw, str) and threshold_mode_raw.strip()
        else None
    )
    if threshold_mode not in {None, "rolling", "absolute", "l90_offset"}:
        threshold_mode = None
    threshold_db = _opt_float(body.get("threshold_db"))
    l90_offset_db = _opt_float(body.get("l90_offset_db"))
    rolling_offset_db = _opt_float(body.get("rolling_offset_db"))
    split_dip_db = _opt_float(body.get("split_dip_db"))

    return StreamingResponse(
        _build_report_ndjson(
            files,
            min_confidence=min_confidence,
            min_event_chunks=min_event_chunks,
            max_gap_chunks=max_gap_chunks,
            threshold_mode=threshold_mode,
            threshold_db=threshold_db,
            l90_offset_db=l90_offset_db,
            rolling_offset_db=rolling_offset_db,
            split_dip_db=split_dip_db,
        ),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/api/recordings/site")
async def api_recordings_site(request: Request):
    """Admin-only: set the site ("where was the device?") for one or more recordings.

    Body: {"files": [...], "site": {...}}; "site": null removes it.
    """
    denied = _require_admin_json(request)
    if denied:
        return denied
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": "bad_request"}, status_code=400)
    if not isinstance(body, dict) or "site" not in body:
        return JSONResponse({"ok": False, "error": "bad_request"}, status_code=400)
    files_raw = body.get("files") or []
    if not isinstance(files_raw, list) or not files_raw or len(files_raw) > 64:
        return JSONResponse(
            {"ok": False, "error": "no_files", "message": "Select between 1 and 64 recordings."},
            status_code=400,
        )
    names = [str(n).strip() for n in files_raw if isinstance(n, str) and n.strip()]
    if len(names) != len(files_raw):
        return JSONResponse({"ok": False, "error": "bad_request"}, status_code=400)
    try:
        result = set_recording_sites(names, body.get("site"))
    except SiteError as exc:
        return JSONResponse(
            {"ok": False, "error": "site_invalid", "message": str(exc)}, status_code=400
        )
    return JSONResponse(result, status_code=200 if result.get("ok") else 404)


# Map export files hold exact addresses: admin only, never cached, always a download.
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


async def _measurement_names(request: Request) -> list[str] | None | JSONResponse:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "bad_request"}, status_code=400, headers=_NO_STORE)
    try:
        return measurement_selection(body.get("files"))
    except ValueError as exc:
        return JSONResponse(
            {"ok": False, "error": "bad_selection", "message": str(exc)}, status_code=400, headers=_NO_STORE
        )


@router.post("/api/measurements/preview")
async def api_measurements_preview(request: Request):
    """Admin-only: which sites the map export holds, and which are refused and why.

    Body: {"files": [...]} for the ticked recordings, or {} for every recording
    with a site. Streams NDJSON progress lines (the summaries are built and
    cached here), then {"stage": "done", "sites": [...], ...}.
    """
    denied = _require_admin_json(request)
    if denied:
        return denied
    names = await _measurement_names(request)
    if isinstance(names, JSONResponse):
        return names
    return StreamingResponse(
        measurement_preview_ndjson(names),
        media_type="application/x-ndjson",
        headers={**_NO_STORE, "X-Accel-Buffering": "no"},
    )


@router.post("/api/measurements/download")
async def api_measurements_download(request: Request):
    """Admin-only: the map export as a download, built in memory (nothing is written).

    One site: ``<address_id>.measurement.json``; several: ``measurements-<date>.zip``.
    When every site is refused: 422 with the preview (reasons).
    """
    denied = _require_admin_json(request)
    if denied:
        return denied
    names = await _measurement_names(request)
    if isinstance(names, JSONResponse):
        return names
    result = await run_in_threadpool(measurement_download, names)
    if isinstance(result, dict):
        return JSONResponse(
            {**result, "ok": False, "error": "nothing_to_export"}, status_code=422, headers=_NO_STORE
        )
    data, file_name, media_type = result
    return Response(
        content=data,
        media_type=media_type,
        headers={**_NO_STORE, "Content-Disposition": f'attachment; filename="{file_name}"'},
    )


@router.post("/api/recordings/delete")
async def api_recordings_delete(
    request: Request,
    filename: str = Form(...),
):
    blocked = _forbid_viewer_redirect(request, page="data")
    if blocked:
        return blocked

    result = _delete_recording_by_name(filename)
    if result.get("status") == "deleted":
        return RedirectResponse("/data", status_code=303)
    err = result.get("error") or "bad_request"
    return RedirectResponse(f"/data?error={err}", status_code=303)


@router.post("/api/recordings/delete-bulk")
async def api_recordings_delete_bulk(request: Request):
    """Admin-only bulk delete.

    Deleting a single selected file trusts the existing admin session (no
    password re-type). Deleting two or more requires re-typing the admin
    password as an extra confirmation step.
    """
    denied = _require_admin_json(request)
    if denied:
        return denied

    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": "bad_request"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "bad_request"}, status_code=400)

    files_raw = body.get("files") or []
    if not isinstance(files_raw, list) or not files_raw:
        return JSONResponse(
            {"ok": False, "error": "no_files", "message": "No recordings selected"},
            status_code=400,
        )
    if len(files_raw) > 64:
        return JSONResponse(
            {
                "ok": False,
                "error": "too_many_files",
                "message": "Too many recordings (max 64). Select fewer files.",
            },
            status_code=400,
        )

    # Unique non-empty names (same filtering as the delete loop below).
    unique_names = []
    seen_names: set[str] = set()
    for raw_name in files_raw:
        if not isinstance(raw_name, str):
            continue
        name = raw_name.strip()
        if not name or name in seen_names:
            continue
        seen_names.add(name)
        unique_names.append(name)

    require_password = len(unique_names) >= 2
    if require_password:
        password = body.get("password")
        if not isinstance(password, str) or verify_login("admin", password) is None:
            return JSONResponse(
                {
                    "ok": False,
                    "error": "bad_password",
                    "message": "Incorrect admin password",
                },
                status_code=403,
            )

    deleted: list[str] = []
    failed: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_name in files_raw:
        if not isinstance(raw_name, str):
            failed.append({"name": str(raw_name), "error": "bad_request"})
            continue
        name = raw_name.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        result = _delete_recording_by_name(name)
        if result.get("status") == "deleted":
            deleted.append(name)
        else:
            failed.append(
                {
                    "name": name,
                    "error": str(result.get("error") or "bad_request"),
                }
            )

    return JSONResponse(
        {
            "ok": len(failed) == 0,
            "deleted": deleted,
            "failed": failed,
            "deleted_count": len(deleted),
            "failed_count": len(failed),
        }
    )
