"""Per-device copies of settings that are edited in the web UI.

The web UI used to save CLAP prompts/triggers/embeddings and the DASM window
straight into tracked files under ``config/``, so every ``git pull`` on the Pi
could collide with the user's own edits. These files now live in the untracked
``config/local/`` folder. The first time one is needed, it is seeded from the
tracked default (which on an existing Pi still contains its local edits), so
nothing is lost.

``python -m core.user_config`` seeds all of them explicitly and prints what it did.

DASM prompts and embeddings stay tracked on purpose: they are baked on a PC and
reach the Pi through git.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SHIPPED_DIR = REPO_ROOT / "config"
ENV_LOCAL_DIR = "USC_LOCAL_CONFIG_DIR"

# Files the web UI writes on the device.
EDITABLE_FILES = (
    "clap_prompts.json",
    "clap_triggers.json",
    "clap_prompt_embeddings.npz",
    "dasm_window.json",
)


def local_dir() -> Path:
    override = os.environ.get(ENV_LOCAL_DIR)
    return Path(override) if override else SHIPPED_DIR / "local"


def shipped_path(name: str) -> Path:
    return SHIPPED_DIR / name


def _seed(name: str, target: Path) -> bool:
    """Copy the shipped file to ``target`` if it is missing. Returns True if copied."""
    source = shipped_path(name)
    if target.exists() or not source.is_file():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    os.close(fd)
    try:
        shutil.copy2(source, tmp)
        if target.exists():  # another process (collector/web UI) won the race
            return False
        os.replace(tmp, target)
        return True
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def user_config_path(name: str) -> Path:
    """Path of the device's own copy of ``name`` (seeded from the default on first use)."""
    target = local_dir() / name
    _seed(name, target)
    return target


def seed_all() -> list[str]:
    """Create any missing local copies; return the names that were copied."""
    copied = []
    for name in EDITABLE_FILES:
        if _seed(name, local_dir() / name):
            copied.append(name)
    return copied


def main() -> int:
    copied = seed_all()
    target = local_dir()
    for name in EDITABLE_FILES:
        path = target / name
        if name in copied:
            state = "copied from config/ (keeps any edits made on this device)"
        elif path.exists():
            state = "already present"
        else:
            state = "no default to copy (created when first saved)"
        print(f"{path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path}: {state}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
