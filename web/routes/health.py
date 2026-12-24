"""Token-protected device status and live levels for the all-devices page (dashboard.blissplot.com)."""


from __future__ import annotations

import hashlib
import hmac
import logging
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core.public_summary import PublicSummary
from web import config
from web.auth import LOGIN_THROTTLE, client_ip
from web.collector import _active_output_path, active_wall_correction_db, live_series
from web.system_health import device_health

logger = logging.getLogger("noiserisk.web")
router = APIRouter()

_NO_STORE = {"Cache-Control": "no-store"}
_PUBLIC_SUMMARY = PublicSummary()


def _token_matches(given: str, expected: str) -> bool:
    # Digest compare so a length mismatch cannot raise from compare_digest.
    return hmac.compare_digest(
        hashlib.sha256(given.encode("utf-8")).digest(),
        hashlib.sha256(expected.encode("utf-8")).digest(),
    )


def _bearer_token(request: Request) -> str:
    header = (request.headers.get("authorization") or "").strip()
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer":
        return ""
    return token.strip()


def _token_error(request: Request, expected: str) -> JSONResponse | None:
    """None when the request carries ``Authorization: Bearer <expected>``.

    No token configured: 404 (the endpoint does not exist). Wrong or missing
    token: 401, counted in the same IP lockout as the login form."""
    if not expected:
        return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)
    ip = client_ip(request)
    wait = LOGIN_THROTTLE.retry_after(ip)
    if wait:
        return JSONResponse(
            {"ok": False, "error": "too_many_attempts"},
            status_code=429,
            headers={"Retry-After": str(wait), **_NO_STORE},
        )
    token = _bearer_token(request)
    if not token or not _token_matches(token, expected):
        LOGIN_THROTTLE.record_failure(ip)
        logger.warning("Rejected %s request from %s", request.url.path, ip)
        return JSONResponse(
            {"ok": False, "error": "unauthorized"},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer", **_NO_STORE},
        )
    return None


@router.get("/api/health")
def get_health(request: Request):
    """Read-only device status."""
    return _token_error(request, config.HEALTH_TOKEN) or JSONResponse(device_health(), headers=_NO_STORE)


@router.get("/api/live")
def get_live(request: Request):
    """The last two minutes of the running recording: time, level and sound label only."""
    return _token_error(request, config.HEALTH_TOKEN) or JSONResponse(live_series(), headers=_NO_STORE)


@router.get("/api/summary")
def get_summary(request: Request):
    """15-minute averages for the public page, at least 15 minutes old. Its own token
    (``SUMMARY_TOKEN``), which opens nothing else; without it this Pi isn't public."""
    denied = _token_error(request, config.SUMMARY_TOKEN)
    if denied:
        return denied
    # The same corrections as in the reports: calibration, and the wall when on the façade.
    offset = float(config.DISPLAY_DB_OFFSET) + (active_wall_correction_db() or 0.0)
    body = _PUBLIC_SUMMARY.summary(_active_output_path(), offset_db=offset, now=time.time())
    return JSONResponse(body, headers=_NO_STORE)
