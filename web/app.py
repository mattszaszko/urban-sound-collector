"""FastAPI web interface for the Urban Sound Collector.

Creates the app, its startup (lifespan) and static files, and includes the
routers from ``web/routes/``. Shared logic lives in ``web/config.py``,
``web/collector.py``, ``web/recordings.py``, ``web/system_health.py`` and
``web/guards.py``.
"""


from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from web import config
from web.auth import (  # noqa: E402  (after env setup)
    check_startup_secrets,
)
from web.collector import _active_output_path
from web.labels import (
    start_backfill as start_label_backfill,
)
from web.recordings import OVERVIEW_STORE
from web.routes import auth as auth_routes  # noqa: E402
from web.routes import control as control_routes  # noqa: E402
from web.routes import health as health_routes  # noqa: E402
from web.routes import labels as labels_routes  # noqa: E402
from web.routes import ml as ml_routes  # noqa: E402
from web.routes import pages as pages_routes  # noqa: E402
from web.routes import recordings as recordings_routes  # noqa: E402
from web.routes.pages import _STATIC_DIR

# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
logger = logging.getLogger("noiserisk.web")


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Startup: refuse default secrets, then start the background cache builder."""
    check_startup_secrets()
    start_label_backfill(
        config.RECORDINGS_DIR,
        active_path=_active_output_path,
        overview_store=OVERVIEW_STORE,
    )
    yield


app = FastAPI(title="blissplot", lifespan=_lifespan)
if _STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

app.include_router(auth_routes.router)
app.include_router(pages_routes.router)
app.include_router(control_routes.router)
app.include_router(recordings_routes.router)
app.include_router(labels_routes.router)
app.include_router(ml_routes.router)
app.include_router(health_routes.router)


if __name__ == "__main__":
    uvicorn.run("web.app:app", host="0.0.0.0", port=config.PORT, reload=False)
