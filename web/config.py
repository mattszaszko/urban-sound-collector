"""Paths and settings from .env, loaded once at startup.

Other modules use ``config.NAME`` (not ``from web.config import NAME``) so
runtime changes (display offset, audio format) and test patches are seen everywhere."""


from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from core.audio_writer import (
    DEFAULT_AUDIO_FORMAT,
    normalize_audio_format,
)
from core.host_identity import default_device_id
from core.report import DEFAULT_SITE_TIMEZONE
from core.user_config import user_config_path

logger = logging.getLogger("noiserisk.web")


load_dotenv(Path(__file__).parent.parent / ".env")

# ---------------------------------------------------------------------------
# Paths (relative to repo root)
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).parent.parent.resolve()
RECORDINGS_DIR = REPO_ROOT / "recordings"
LOGS_DIR = REPO_ROOT / "logs"
ENV_PATH = REPO_ROOT / ".env"
MAIN_PY = REPO_ROOT / "main.py"
VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"
VENV_PYTHON_WIN = REPO_ROOT / ".venv" / "Scripts" / "python.exe"

# Fall back to system python if venv not present (useful for dev on PC)
if VENV_PYTHON.exists():
    PYTHON = str(VENV_PYTHON)
elif VENV_PYTHON_WIN.exists():
    PYTHON = str(VENV_PYTHON_WIN)
else:
    PYTHON = sys.executable

CONFIG_DIR = REPO_ROOT / "config"
# UI-edited settings live in untracked config/local/ (seeded from config/ on first use).
CLAP_PROMPTS_PATH = user_config_path("clap_prompts.json")
CLAP_TRIGGERS_PATH = user_config_path("clap_triggers.json")
DASM_PROMPTS_PATH = CONFIG_DIR / "dasm_prompts.json"
DASM_WINDOW_PATH = user_config_path("dasm_window.json")
DASM_EMBEDDINGS_PATH = CONFIG_DIR / "dasm_query_embeddings.npz"
YAMNET_CATALOG_PATH = CONFIG_DIR / "yamnet_label_catalog.json"

# ---------------------------------------------------------------------------
# Config from .env
# ---------------------------------------------------------------------------
PASSWORD = os.environ.get("USC_PASSWORD", "changeme")
VIEWER_PASSWORD = os.environ.get("USC_VIEWER_PASSWORD", "").strip()
VIEWER_SHARE_TOKEN = os.environ.get("USC_VIEWER_SHARE_TOKEN", "").strip()
SECRET_KEY = os.environ.get("SECRET_KEY", "change-me-please")
PORT = int(os.environ.get("PORT", "8080"))
DEFAULT_DEVICE_ID = default_device_id()
DEFAULT_ALSA_DEVICE = os.environ.get(
    "ALSA_DEVICE", "plughw:CARD=sndrpigooglevoi,DEV=0"
)
SITE_LABEL = os.environ.get("SITE_LABEL", "").strip()
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip()
# Bearer token for GET /api/health (all-devices overview); empty = endpoint off (404).
HEALTH_TOKEN = os.environ.get("HEALTH_TOKEN", "").strip()
# Bearer token for GET /api/summary (public 15-minute summary); empty = not public (404).
SUMMARY_TOKEN = os.environ.get("SUMMARY_TOKEN", "").strip()
SITE_TIMEZONE = os.environ.get("SITE_TIMEZONE", DEFAULT_SITE_TIMEZONE).strip() or DEFAULT_SITE_TIMEZONE


def _parse_display_db_offset(raw: object) -> float:
    try:
        return max(-40.0, min(40.0, float(raw)))
    except (TypeError, ValueError):
        return 0.0


DISPLAY_DB_OFFSET = _parse_display_db_offset(os.environ.get("DISPLAY_DB_OFFSET", "0"))
AUDIO_FORMAT = normalize_audio_format(
    os.environ.get("AUDIO_FORMAT", DEFAULT_AUDIO_FORMAT)
)

os.environ["SECRET_KEY"] = SECRET_KEY
os.environ["USC_PASSWORD"] = PASSWORD
os.environ["DISPLAY_DB_OFFSET"] = str(DISPLAY_DB_OFFSET)
os.environ["AUDIO_FORMAT"] = AUDIO_FORMAT
if VIEWER_PASSWORD:
    os.environ["USC_VIEWER_PASSWORD"] = VIEWER_PASSWORD
else:
    os.environ.pop("USC_VIEWER_PASSWORD", None)
if VIEWER_SHARE_TOKEN:
    os.environ["USC_VIEWER_SHARE_TOKEN"] = VIEWER_SHARE_TOKEN
else:
    os.environ.pop("USC_VIEWER_SHARE_TOKEN", None)

