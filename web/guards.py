"""Shared auth guards for routes (login required, admin only, viewer read-only)."""


from __future__ import annotations

import logging

from fastapi import Request
from fastapi.responses import (
    JSONResponse,
    RedirectResponse,
)

from web.auth import (  # noqa: E402  (after env setup)
    is_admin,
    is_authenticated,
)

logger = logging.getLogger("noiserisk.web")


def _require_auth_page(request: Request) -> RedirectResponse | None:
    if not is_authenticated(request):
        return RedirectResponse("/login", status_code=303)
    return None


# ---------------------------------------------------------------------------
# Control API
# ---------------------------------------------------------------------------

def _wants_json(request: Request) -> bool:
    accept = (request.headers.get("accept") or "").lower()
    return "application/json" in accept


def _require_admin_json(request: Request) -> JSONResponse | None:
    if not is_authenticated(request):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    if not is_admin(request):
        return JSONResponse(
            {"ok": False, "error": "forbidden", "code": "viewer_readonly"},
            status_code=403,
        )
    return None


def _forbid_viewer_redirect(
    request: Request, *, page: str | None = None, tab: str | None = None
) -> RedirectResponse | None:
    """For form POSTs: send viewers back to the UI instead of mutating."""
    if not is_authenticated(request):
        return RedirectResponse("/login", status_code=303)
    if is_admin(request):
        return None
    # ``tab`` kept as alias for older call sites.
    dest = page or (tab if tab in ("record", "data", "settings") else None) or "record"
    return RedirectResponse(f"/{dest}?error=viewer_readonly", status_code=303)


# ---------------------------------------------------------------------------
# CLAP config APIs (prompts + triggers + catalog)
# ---------------------------------------------------------------------------

def _require_auth_json(request: Request) -> JSONResponse | None:
    if not is_authenticated(request):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    return None


def _require_admin_for_clap_write(request: Request) -> JSONResponse | None:
    denied = _require_auth_json(request)
    if denied:
        return denied
    return _require_admin_json(request)
