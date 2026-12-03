"""Login, demo link and logout routes."""


from __future__ import annotations

import logging

from fastapi import APIRouter, Form, Request
from fastapi.responses import (
    HTMLResponse,
    RedirectResponse,
)

from web import config
from web.auth import (  # noqa: E402  (after env setup)
    LOGIN_THROTTLE,
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    client_ip,
    login_page,
    make_session_cookie,
    request_is_https,
    verify_login,
    verify_viewer_share_token,
)

logger = logging.getLogger("noiserisk.web")
router = APIRouter()


# ---------------------------------------------------------------------------
# Auth routes
# ---------------------------------------------------------------------------

def _safe_post_login_path(next_path: str | None) -> str:
    """Allow only same-origin relative paths (block open redirects)."""
    if not next_path or not isinstance(next_path, str):
        return "/data"
    path = next_path.strip()
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/data"
    return path


def _set_session_cookie(resp: RedirectResponse, request: Request, token: str) -> None:
    # Secure (HTTPS-only) when the visitor came in over HTTPS, e.g. via the
    # Cloudflare tunnel; plain-HTTP access on the home network keeps working.
    resp.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        secure=request_is_https(request),
        max_age=SESSION_MAX_AGE,
    )


def _set_viewer_session_cookie(resp: RedirectResponse, request: Request) -> None:
    _set_session_cookie(resp, request, make_session_cookie(config.VIEWER_PASSWORD, "viewer"))


def _locked_out_page(request: Request, retry_after: int, *, role: str = "admin") -> HTMLResponse:
    minutes = max(1, (retry_after + 59) // 60)
    return login_page(
        error=f"Too many failed attempts. Try again in about {minutes} min.",
        role=role,
        status_code=429,
        headers={"Retry-After": str(retry_after)},
    )


@router.get("/login", response_class=HTMLResponse)
async def get_login():
    return login_page()


@router.post("/login")
async def post_login(
    request: Request,
    password: str = Form(...),
    role: str = Form("admin"),
):
    shown_role = role if role in ("admin", "viewer") else "admin"
    ip = client_ip(request)
    wait = LOGIN_THROTTLE.retry_after(ip)
    if wait:
        return _locked_out_page(request, wait, role=shown_role)
    matched = verify_login(role, password)
    if matched is None:
        if role == "viewer" and not config.VIEWER_PASSWORD:
            return login_page(
                error="Viewer login is not configured on this device.",
                role="viewer",
            )
        LOGIN_THROTTLE.record_failure(ip)
        return login_page(error="Incorrect password.", role=shown_role)
    LOGIN_THROTTLE.reset(ip)
    resp = RedirectResponse("/", status_code=303)
    _set_session_cookie(resp, request, make_session_cookie(password, matched))
    return resp


@router.get("/demo/{token}")
async def demo_viewer_login(token: str, request: Request, next: str | None = None):
    """Portfolio/demo magic link: set a viewer session and redirect (no password form)."""
    if not config.VIEWER_SHARE_TOKEN or not config.VIEWER_PASSWORD:
        return login_page(
            error="Viewer demo link is not configured on this device.",
            role="viewer",
        )
    ip = client_ip(request)
    wait = LOGIN_THROTTLE.retry_after(ip)
    if wait:
        return _locked_out_page(request, wait, role="viewer")
    if not verify_viewer_share_token(token):
        LOGIN_THROTTLE.record_failure(ip)
        return login_page(error="Invalid demo link.", role="viewer")
    resp = RedirectResponse(_safe_post_login_path(next), status_code=303)
    _set_viewer_session_cookie(resp, request)
    return resp


@router.get("/logout")
async def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp
