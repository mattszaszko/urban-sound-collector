#!/usr/bin/env bash
# Update this Pi to the latest code on GitHub and restart the web UI.
#
#   ~/urban-sound-collector/scripts/update.sh            # pull + restart if needed
#   ~/urban-sound-collector/scripts/update.sh --restart  # restart even if nothing changed
#   ~/urban-sound-collector/scripts/update.sh --deps     # (re)install requirements even if unchanged
#
# Works the same over SSH or in Raspberry Pi Connect's browser shell.
# A running recording is never stopped: recordings are separate processes.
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
for req in web/requirements-web.txt requirements.txt; do
  if [[ "$FORCE_DEPS" -eq 1 ]] || grep -qx "$req" <<<"$CHANGED"; then
    say "Installing dependencies from $req"
    "$PIP" install -q -r "$req"
  fi
done

# The WiFi setup page runs from its own root-owned copy, so a pull alone doesn't change it.
if [[ -f /usr/local/lib/blissplot-wifi/installed ]] && grep -qE '^(wifi_setup/|scripts/install_wifi_setup\.sh$)' <<<"$CHANGED"; then
  say "The WiFi setup page changed"
  echo "Refresh it when you have the Pi at hand: sudo $REPO/scripts/install_wifi_setup.sh"
fi

say "Restarting the web UI ($SERVICE)"
sudo systemctl restart "$SERVICE"

printf 'Waiting for it to answer'
for _ in $(seq 1 60); do
  if curl -fs -o /dev/null "http://127.0.0.1:${PORT}/login"; then
    echo " ok."
    break
  fi
  printf '.'
  sleep 1
done
if ! curl -fsS -o /dev/null "http://127.0.0.1:${PORT}/login"; then
  echo
  echo "The web UI did not come back within 60 s. Last log lines:" >&2
  sudo journalctl -u "$SERVICE" -n 30 --no-pager >&2 || true
  exit 1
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
