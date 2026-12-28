#!/usr/bin/env bash
# Remove customers' WiFi networks from this Pi; keep yours. See docs/WIFI-SETUP.md.
#
#   sudo scripts/forget_wifi.sh                  # show what goes, ask, then remove
#   sudo scripts/forget_wifi.sh --yes            # don't ask
#   sudo scripts/forget_wifi.sh --keep "My SSID" # add a network to the ones to keep
set -euo pipefail

KEEP_FILE="${BLISSPLOT_KEEP_FILE:-/etc/blissplot-wifi/keep}"
YES=0

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
case "${1:-}" in
  "") ;;
  --yes) YES=1 ;;
  --keep)
    [[ -n "${2:-}" ]] || die "--keep needs a network name."
    [[ -f "$KEEP_FILE" ]] || die "$KEEP_FILE is missing. Run install_wifi_setup.sh first."
    grep -qxF -- "$2" "$KEEP_FILE" || printf '%s\n' "$2" >> "$KEEP_FILE"
    echo "Kept networks:"; sed 's/^/  /' "$KEEP_FILE"
    exit 0 ;;
  *) die "Unknown option: $1" ;;
esac
# Without this list every network, yours included, would go.
[[ -s "$KEEP_FILE" ]] || die "$KEEP_FILE is missing or empty. Run install_wifi_setup.sh first."

active="$(nmcli -t -f UUID connection show --active)"
uuids=() names=() last_uuid="" last_name=""
while IFS=: read -r uuid type; do
  [[ "$type" == 802-11-wireless ]] || continue
  [[ "$(nmcli -e no -g 802-11-wireless.mode connection show uuid "$uuid")" == ap ]] && continue
  ssid="$(nmcli -e no -g 802-11-wireless.ssid connection show uuid "$uuid")"
  if grep -qxF -- "$ssid" "$KEEP_FILE"; then
    echo "Keep:   $ssid"
  elif grep -qxF -- "$uuid" <<<"$active"; then
    last_uuid="$uuid" last_name="$ssid"
  else
    uuids+=("$uuid"); names+=("$ssid")
  fi
done < <(nmcli -t -f UUID,TYPE connection show)
# The network in use goes last: removing it can cut off this session.
if [[ -n "$last_uuid" ]]; then uuids+=("$last_uuid"); names+=("$last_name (in use)"); fi

if (( ${#uuids[@]} == 0 )); then
  echo "No customer networks saved."
  exit 0
fi
printf 'Remove: %s\n' "${names[@]}"
if [[ -n "$last_uuid" ]]; then
  echo "This Pi is on a network that will be removed, so this session may drop."
fi
if (( ! YES )); then
  read -r -p "Remove these networks? [y/N] " answer
  [[ "$answer" == [yY] ]] || { echo "Nothing removed."; exit 1; }
fi
for uuid in "${uuids[@]}"; do
  nmcli connection delete uuid "$uuid"
done
rm -f /run/blissplot-wifi/last-attempt
echo "Done."
