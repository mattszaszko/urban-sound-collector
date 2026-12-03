"""Sound labels settings API."""


from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Request
from fastapi.responses import (
    JSONResponse,
)

from web import config
from web.auth import (  # noqa: E402  (after env setup)
    is_admin,
)
from web.guards import _require_admin_json, _require_auth_json
from web.labels import (  # noqa: E402
    labels_payload,
    save_labels,
)

logger = logging.getLogger("noiserisk.web")
router = APIRouter()


def _yamnet_catalog_rows() -> list[dict]:
    try:
        with (config.CONFIG_DIR / "yamnet_label_catalog.json").open(encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    return [r for r in (data.get("labels") or []) if isinstance(r, dict)]


@router.get("/api/labels")
async def api_labels_get(request: Request):
    denied = _require_auth_json(request)
    if denied:
        return denied
    payload = labels_payload(
        config.RECORDINGS_DIR,
        catalog=_yamnet_catalog_rows(),
        editable=is_admin(request),
    )
    return JSONResponse(payload)


@router.put("/api/labels")
async def api_labels_put(request: Request):
    denied = _require_admin_json(request)
    if denied:
        return denied
    try:
        body = await request.json()
        clean = save_labels(body)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True, "settings": clean})
