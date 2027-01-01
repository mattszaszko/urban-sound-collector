#!/usr/bin/env bash
# Update this Pi to the latest code on GitHub and restart the web UI.
#
#   ~/urban-sound-collector/scripts/update.sh            # pull + restart if needed
#   ~/urban-sound-collector/scripts/update.sh --restart  # restart even if nothing changed
#   ~/urban-sound-collector/scripts/update.sh --deps     # (re)install requirements even if unchanged
#
# Works the same over SSH or in Raspberry Pi Connect's browser shell.
# A running recording is never stopped: recordings are separate processes.
# If the new version can't be installed or doesn't start, the previous one is put back.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICE="urban-sound-web"
PORT="${PORT:-8080}"
PY="$REPO/.venv/bin/python"
PIP="$REPO/.venv/bin/pip"
FORCE_RESTART=0
FORCE_DEPS=0
for arg in "$@"; do
  case "$arg" in
    --restart) FORCE_RESTART=1 ;;
    --deps) FORCE_DEPS=1; FORCE_RESTART=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

cd "$REPO"
say() { printf '\n== %s\n' "$*"; }

say "Tidying local changes"
# Settings edited in the web UI now live in config/local/. Copy any that are
# missing there (from config/, which may still hold this Pi's edits) first.
if [[ -f core/user_config.py && -x "$PY" ]]; then
  "$PY" -m core.user_config | sed 's/^/  /'
fi
for f in $(git diff --name-only); do
  if git diff --quiet --ignore-cr-at-eol -- "$f"; then
    # Only Windows line endings differ: restore the original.
    git checkout -- "$f"
    echo "  $f: restored (only line endings differed)"
  elif [[ "$f" == config/* && -f "config/local/${f#config/}" ]] && cmp -s "$f" "config/local/${f#config/}"; then
    # The edit is safely kept in config/local/; reset the tracked default.
    git checkout -- "$f"
    echo "  $f: your edits are kept in config/local/; default restored"
  fi
done
if git diff --quiet && git diff --cached --quiet; then
  echo "  Clean."
else
  echo "  Keeping other local changes (git refuses the update if it would overwrite them):"
  git status --short --untracked-files=no | sed 's/^/  /'
fi

say "Pulling from GitHub"
OLD="$(git rev-parse HEAD)"
if ! git pull --ff-only; then
  echo >&2
  echo "The update could not be applied (see git's message above)." >&2
  echo "Nothing was changed. If it mentions local changes, inspect them with 'git diff'." >&2
  exit 1
fi
NEW="$(git rev-parse HEAD)"

if [[ "$OLD" == "$NEW" ]]; then
  echo "Already up to date ($(git log -1 --format='%h %s'))."
  if [[ "$FORCE_RESTART" -eq 0 ]]; then
    echo "Nothing to restart. Use --restart to restart the web UI anyway."
    exit 0
  fi
else
  echo "Updated $(git rev-parse --short "$OLD") -> $(git rev-parse --short "$NEW"):"
  git log --format='  %h %s' "$OLD..$NEW"
fi

CHANGED="$(git diff --name-only "$OLD" "$NEW")"

# Install the requirements files that differ between the two versions (all with --deps).
# Tries every file, and fails if any of them failed.
install_deps() {
  local req failed=0
  for req in web/requirements-web.txt requirements.txt; do
    if [[ "$FORCE_DEPS" -eq 1 ]] || grep -qx "$req" <<<"$CHANGED"; then
      say "Installing dependencies from $req"
      "$PIP" install -q -r "$req" || failed=1
    fi
  done
  return "$failed"
}

# Restart the web UI and wait up to 60 s for it to answer.
restart_web() {
  say "Restarting the web UI ($SERVICE)"
  sudo systemctl restart "$SERVICE" || return 1
  printf 'Waiting for it to answer'
  for _ in $(seq 1 60); do
    if curl -fs -m 5 -o /dev/null "http://127.0.0.1:${PORT}/login"; then
      echo " ok."
      return 0
    fi
    printf '.'
    sleep 1
  done
  echo
  echo "The web UI did not come back within 60 s. Last log lines:" >&2
  sudo journalctl -u "$SERVICE" -n 30 --no-pager >&2 || true
  return 1
}

# Put the previous version back after a failed update. Always exits with an error.
roll_back() {
  local why="$1" deps_ok=1
  if [[ "$OLD" == "$NEW" ]]; then
    echo "$why There is no previous version to go back to: the code did not change." >&2
    exit 1
  fi
  say "$why Going back to $(git rev-parse --short "$OLD")"
  # --keep leaves other local changes alone (and refuses rather than overwrite them).
  if ! git reset -q --keep "$OLD"; then
    echo "Could not put the previous code back (see git's message above)." >&2
    exit 1
  fi
  install_deps || deps_ok=0
  if ! restart_web; then
    echo "UPDATE FAILED, and the previous version does not start either. This Pi needs a look." >&2
    exit 1
  fi
  echo >&2
  echo "UPDATE FAILED: $why" >&2
  echo "The previous version is running again: $(git log -1 --format='%h %s')" >&2
  if [[ "$deps_ok" -eq 0 ]]; then
    echo "Its dependencies could not all be reinstalled. Once online, run: $REPO/.venv/bin/pip install -r requirements.txt -r web/requirements-web.txt" >&2
  fi
  echo "Fix $(git rev-parse --short "$NEW") on GitHub before updating again." >&2
  exit 1
}

install_deps || roll_back "Installing the dependencies failed."
restart_web || roll_back "The web UI did not start."

# The WiFi setup page runs from its own root-owned copy, so a pull alone doesn't change it.
if [[ -f /usr/local/lib/blissplot-wifi/installed ]] && grep -qE '^(wifi_setup/|scripts/install_wifi_setup\.sh$)' <<<"$CHANGED"; then
  say "The WiFi setup page changed"
  echo "Refresh it when you have the Pi at hand: sudo $REPO/scripts/install_wifi_setup.sh"
fi

say "Status"
echo "Version:   $(git log -1 --format='%h %s (%cr)')"
if pgrep -af "python.*main.py" >/dev/null; then
  echo "Recording: running (not interrupted)"
else
  echo "Recording: none"
fi
shopt -s nullglob
jsonl=(recordings/*.jsonl)
overviews=(recordings/*.overview.json)
echo "Caches:    ${#overviews[@]} of ${#jsonl[@]} recordings have an Inspect overview."
if (( ${#overviews[@]} < ${#jsonl[@]} )); then
  echo "           The rest are being built in the background (see Settings -> Sound labels)."
  echo "           Avoid large reports until that finishes."
fi
