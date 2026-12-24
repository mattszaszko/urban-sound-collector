"""HTML page routes (single Jinja template with per-page state)."""


from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import (
    HTMLResponse,
    RedirectResponse,
    Response,
)
from jinja2 import Environment, FileSystemLoader

from core.host_identity import hostname, sensor_name
from core.yamnet_preprocess import DEFAULT_GATE_SENSITIVITY_DB
from web import config
from web.auth import (  # noqa: E402  (after env setup)
    get_role,
    is_authenticated,
)
from web.collector import _default_recording_name, _get_status
from web.guards import _require_auth_page
from web.recordings import _disk_usage_summary, _list_recordings, _safe_recordings_path

logger = logging.getLogger("noiserisk.web")
router = APIRouter()


_WEB_DIR = Path(__file__).resolve().parents[1]  # web/ (this file is web/routes/pages.py)
_STATIC_DIR = _WEB_DIR / "static"
_jinja_env = Environment(
    loader=FileSystemLoader(str(_WEB_DIR / "templates")),
    autoescape=True,
)


def _asset_version() -> str:
    """Changes whenever a static file changes, so browsers fetch fresh CSS/JS after an update."""
    try:
        newest = max(p.stat().st_mtime for p in _STATIC_DIR.rglob("*") if p.is_file())
    except ValueError:
        return "0"
    return str(int(newest))


_jinja_env.globals["asset_version"] = _asset_version()


# The UI JavaScript is kept in several source files (web/static/js/NN-*.js) but
# served as ONE script, concatenated in file order. That keeps the original
# single-script semantics: functions are hoisted across all files and every
# top-level declaration exists before start-up code runs.
_JS_DIR = _STATIC_DIR / "js"
_js_bundle_cache: tuple[tuple, str] | None = None


def js_bundle() -> str:
    global _js_bundle_cache
    files = sorted(_JS_DIR.glob("*.js"))
    key = tuple((f.name, f.stat().st_mtime_ns) for f in files)
    if _js_bundle_cache is None or _js_bundle_cache[0] != key:
        parts = [f"/* ===== {f.name} ===== */\n{f.read_text(encoding='utf-8')}" for f in files]
        _js_bundle_cache = (key, "\n;\n".join(parts))
    return _js_bundle_cache[1]


@router.get("/assets/app.js")
async def app_js_bundle() -> Response:
    return Response(
        js_bundle(),
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=86400"},
    )


def _render(template_name: str, **ctx) -> HTMLResponse:
    t = _jinja_env.get_template(template_name)
    return HTMLResponse(t.render(**ctx))


_SETTINGS_PAGES = {
    "settings-system",
    "settings-recording",
    "settings-ml",
    "settings-data",
    "settings-labels",
}

# After the sensor's name in the browser tab.
_PAGE_TITLES = {
    "record": "Record",
    "data": "Data",
    "analyze": "Inspect",
    "report": "Report",
    "settings-system": "System Health",
    "settings-recording": "Recording Options",
    "settings-ml": "ML Settings",
    "settings-data": "Data settings",
    "settings-labels": "Sound labels",
}


def _sensor_name() -> str:
    return sensor_name(config.PUBLIC_URL, config.DEFAULT_DEVICE_ID)


_LEGACY_TAB_PATHS = {
    "record": "/record",
    "run": "/record",
    "data": "/data",
    "settings": "/settings/system",
    "prompts": "/settings/ml",
    "triggers": "/settings/ml",
}


def _path_for_legacy_tab(tab: str | None) -> str:
    if not tab:
        return "/record"
    return _LEGACY_TAB_PATHS.get(str(tab).strip().lower(), "/record")


# ---------------------------------------------------------------------------
# Main UI
# ---------------------------------------------------------------------------

def _index_context(
    request: Request,
    *,
    active_page: str | None = None,
    analyze_recording: str | None = None,
    report_recordings: list[str] | None = None,
) -> dict:
    status = _get_status()
    recordings = _list_recordings()
    error = request.query_params.get("error", "")
    report_list = list(report_recordings or [])
    if analyze_recording:
        page = "analyze"
    elif report_list:
        page = "report"
    elif active_page in ("record", "data") or active_page in _SETTINGS_PAGES:
        page = active_page
    elif active_page == "settings":
        page = "settings-system"
    else:
        page = "record"
    # Sidebar: Inspect/Report under Data; settings subpages keep their own nav id.
    if page in ("analyze", "report", "data"):
        nav_active = "data"
    else:
        nav_active = page
    return dict(
        request=request,
        status=status,
        recordings=recordings,
        disk=_disk_usage_summary(config.RECORDINGS_DIR),
        default_device_id=config.DEFAULT_DEVICE_ID,
        default_alsa_device=config.DEFAULT_ALSA_DEVICE,
        default_recording_name=_default_recording_name(),
        default_gate_sensitivity_db=DEFAULT_GATE_SENSITIVITY_DB,
        display_db_offset=config.DISPLAY_DB_OFFSET,
        audio_format=config.AUDIO_FORMAT,
        device_id=config.DEFAULT_DEVICE_ID,
        pi_hostname=hostname(),
        sensor_name=_sensor_name(),
        page_titles=_PAGE_TITLES,
        site_label=config.SITE_LABEL,
        public_url=config.PUBLIC_URL,
        site_timezone=config.SITE_TIMEZONE,
        user_role=get_role(request) or "viewer",
        error=error,
        active_page=page,
        nav_active=nav_active,
        settings_nav_open=page in _SETTINGS_PAGES,
        analyze_recording=analyze_recording,
        report_recordings=report_list,
    )


@router.get("/", response_class=HTMLResponse)
async def index(request: Request):
    denied = _require_auth_page(request)
    if denied:
        return denied
    # Legacy ?tab= → path routes (preserve error=).
    tab = request.query_params.get("tab")
    error = request.query_params.get("error")
    path = _path_for_legacy_tab(tab) if tab else "/record"
    if error:
        return RedirectResponse(f"{path}?error={error}", status_code=303)
    return RedirectResponse(path, status_code=303)


@router.get("/record", response_class=HTMLResponse)
async def page_record(request: Request):
    denied = _require_auth_page(request)
    if denied:
        return denied
    return _render(
        "index.html", **_index_context(request, active_page="record")
    )


@router.get("/data", response_class=HTMLResponse)
async def page_data(request: Request):
    denied = _require_auth_page(request)
    if denied:
        return denied
    return _render("index.html", **_index_context(request, active_page="data"))


@router.get("/settings", response_class=HTMLResponse)
async def page_settings(request: Request):
    denied = _require_auth_page(request)
    if denied:
        return denied
    return RedirectResponse("/settings/system", status_code=303)


@router.get("/settings/system", response_class=HTMLResponse)
async def page_settings_system(request: Request):
    denied = _require_auth_page(request)
    if denied:
        return denied
    return _render(
        "index.html",
        **_index_context(request, active_page="settings-system"),
    )


@router.get("/settings/recording", response_class=HTMLResponse)
async def page_settings_recording(request: Request):
    denied = _require_auth_page(request)
    if denied:
        return denied
    return _render(
        "index.html",
        **_index_context(request, active_page="settings-recording"),
    )


@router.get("/settings/ml", response_class=HTMLResponse)
async def page_settings_ml(request: Request):
    denied = _require_auth_page(request)
    if denied:
        return denied
    return _render(
        "index.html",
        **_index_context(request, active_page="settings-ml"),
    )


@router.get("/settings/data", response_class=HTMLResponse)
async def page_settings_data(request: Request):
    denied = _require_auth_page(request)
    if denied:
        return denied
    return _render(
        "index.html",
        **_index_context(request, active_page="settings-data"),
    )


@router.get("/settings/labels", response_class=HTMLResponse)
async def page_settings_labels(request: Request):
    denied = _require_auth_page(request)
    if denied:
        return denied
    return _render(
        "index.html",
        **_index_context(request, active_page="settings-labels"),
    )


@router.get("/help/dasm-bake", response_class=HTMLResponse)
async def help_dasm_bake(request: Request):
    """Step-by-step explainer: PC bake → git → Pi pull for DASM embeddings."""
    if not is_authenticated(request):
        return RedirectResponse("/login", status_code=303)
    return _render("help_dasm_bake.html", sensor_name=_sensor_name())


@router.get("/analyze/{filename}", response_class=HTMLResponse)
async def analyze_recording_page(filename: str, request: Request):
    if not is_authenticated(request):
        return RedirectResponse("/login", status_code=303)
    if not filename.lower().endswith(".jsonl"):
        return RedirectResponse("/data?error=bad_request", status_code=303)
    path = _safe_recordings_path(filename)
    if path is None or not path.exists() or not path.is_file():
        return RedirectResponse("/data?error=not_found", status_code=303)
    return _render(
        "index.html",
        **_index_context(request, analyze_recording=path.name),
    )


@router.get("/report", response_class=HTMLResponse)
async def report_page(request: Request):
    if not is_authenticated(request):
        return RedirectResponse("/login", status_code=303)
    raw = request.query_params.get("recordings") or request.query_params.get("runs", "")
    names = [n.strip() for n in raw.split(",") if n.strip()]
    safe: list[str] = []
    for name in names[:32]:
        if not name.lower().endswith(".jsonl"):
            continue
        path = _safe_recordings_path(name)
        if path is not None and path.is_file():
            safe.append(path.name)
    if not safe:
        return RedirectResponse("/data?error=bad_request", status_code=303)
    return _render(
        "index.html", **_index_context(request, report_recordings=safe)
    )
