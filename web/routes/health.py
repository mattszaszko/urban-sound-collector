"""Token-protected device status for the all-devices overview (dashboard.blissplot.com)."""


from __future__ import annotations

import hashlib
import hmac
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from web import config
from web.auth import LOGIN_THROTTLE, client_ip
from web.system_health import device_health

logger = logging.getLogger("noiserisk.web")
router = APIRouter()

_NO_STORE = {"Cache-Control": "no-store"}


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


@router.get("/api/health")
def get_health(request: Request):
    """Read-only status, authorised by ``Authorization: Bearer <HEALTH_TOKEN>``.

    No token configured: 404 (the endpoint does not exist). Wrong or missing
    token: 401, counted in the same IP lockout as the login form."""
    expected = config.HEALTH_TOKEN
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
        logger.warning("Rejected /api/health request from %s", ip)
        return JSONResponse(
            {"ok": False, "error": "unauthorized"},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer", **_NO_STORE},
        )
    return JSONResponse(device_health(), headers=_NO_STORE)
