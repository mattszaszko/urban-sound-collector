#!/usr/bin/env bash
# Update this Pi to the latest code on GitHub and restart the web UI.
#
#   ~/urban-sound-collector/scripts/update.sh            # pull + restart if needed
#   ~/urban-sound-collector/scripts/update.sh --restart  # restart even if nothing changed
#
# Works the same over SSH or in Raspberry Pi Connect's browser shell.
# A running recording is never stopped: recordings are separate processes.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICE="urban-sound-web"
PORT="${PORT:-8080}"
PIP="$REPO/.venv/bin/pip"
FORCE_RESTART=0
[[ "${1:-}" == "--restart" ]] && FORCE_RESTART=1

cd "$REPO"
say() { printf '\n== %s\n' "$*"; }

say "Checking for local changes"
if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "This Pi has uncommitted changes to tracked files; not updating:" >&2
  git status --short --untracked-files=no >&2
  echo "Inspect them with 'git diff' (or discard with 'git checkout -- .') and run again." >&2
  exit 1
fi
echo "Clean."

say "Pulling from GitHub"
OLD="$(git rev-parse HEAD)"
git pull --ff-only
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

  CHANGED="$(git diff --name-only "$OLD" "$NEW")"
  for req in web/requirements-web.txt requirements.txt; do
    if grep -qx "$req" <<<"$CHANGED"; then
      say "Installing updated dependencies from $req"
      "$PIP" install -q -r "$req"
    fi
  done
fi

say "Restarting the web UI ($SERVICE)"
sudo systemctl restart "$SERVICE"

printf 'Waiting for it to answer'
for _ in $(seq 1 60); do
  if curl -fsS -o /dev/null "http://127.0.0.1:${PORT}/login"; then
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
