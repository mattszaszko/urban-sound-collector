#!/usr/bin/env bash
# Install (or refresh) the blissplot WiFi setup page on this Pi. See docs/WIFI-SETUP.md.
#
#   sudo scripts/install_wifi_setup.sh --check       # only check, change nothing
#   sudo scripts/install_wifi_setup.sh               # install; run again to refresh after an update
#   sudo scripts/install_wifi_setup.sh --name blissplot-02 --password 'label-password'
#   sudo scripts/install_wifi_setup.sh --uninstall   # remove; saved WiFi networks stay
#
# Do this with the Pi physically at hand: it changes how the Pi manages WiFi.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LIB=/usr/local/lib/blissplot-wifi
ETC=/etc/blissplot-wifi
CONF=/etc/comitup.conf
DROPIN=/etc/systemd/system/comitup-web.service.d/blissplot.conf
# A fixed user, not systemd's DynamicUser: on Raspberry Pi OS (Trixie) D-Bus drops the
# connection of a dynamic user, so the page could not reach Comitup.
SVC_USER=blissplot-wifi
MODE=install NAME="" PASSWORD=""

say() { printf '\n== %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

while (( $# )); do
  case "$1" in
    --check) MODE=check ;;
    --uninstall) MODE=uninstall ;;
    --name) NAME="${2:?--name needs a value}"; shift ;;
    --password) PASSWORD="${2:?--password needs a value}"; shift ;;
    *) die "Unknown option: $1" ;;
  esac
  shift
done
[[ $EUID -eq 0 ]] || die "Run this with sudo."

# SSIDs of the saved networks this Pi can join (not its own setup network).
saved_networks() {
  local uuid type
  while IFS=: read -r uuid type; do
    [[ "$type" == 802-11-wireless ]] || continue
    [[ "$(nmcli -e no -g 802-11-wireless.mode connection show uuid "$uuid")" == ap ]] && continue
    nmcli -e no -g 802-11-wireless.ssid connection show uuid "$uuid"
  done < <(nmcli -t -f UUID,TYPE connection show)
}

# The same call the page makes, as the same user.
page_reaches_comitup() {
  systemd-run --wait --pipe -q -p User="$SVC_USER" -p CapabilityBoundingSet=CAP_NET_BIND_SERVICE \
    -p NoNewPrivileges=yes busctl --system call com.github.davesteele.comitup \
    /com/github/davesteele/comitup com.github.davesteele.comitup get_info
}

if [[ "$MODE" == uninstall ]]; then
  say "Removing the WiFi setup page"
  rm -f "$DROPIN"
  rmdir --ignore-fail-on-non-empty "$(dirname "$DROPIN")" 2>/dev/null || true
  if dpkg -s comitup >/dev/null 2>&1; then apt-get purge -y comitup; fi
  rm -rf "$LIB" "$ETC"
  rm -f "$CONF"
  if id "$SVC_USER" >/dev/null 2>&1; then userdel "$SVC_USER"; fi
  systemctl daemon-reload
  while IFS=: read -r uuid type; do
    if [[ "$type" == 802-11-wireless && "$(nmcli -e no -g 802-11-wireless.mode connection show uuid "$uuid")" == ap ]]; then
      nmcli connection delete uuid "$uuid"
    fi
  done < <(nmcli -t -f UUID,TYPE connection show)
  echo "Done. Saved WiFi networks are untouched. Reboot to start clean."
  exit 0
fi

say "Checking this Pi"
# In a subshell: os-release sets NAME, which would overwrite ours.
# shellcheck disable=SC1091
codename="$(. /etc/os-release && echo "${VERSION_CODENAME:-unknown}")"
case "$codename" in
  bookworm|trixie) echo "OS: $codename" ;;
  *) die "This script is written for Bookworm and Trixie, this is $codename." ;;
esac
systemctl is-active --quiet NetworkManager || die "NetworkManager is not running; it has to manage the WiFi."
[[ -d /sys/class/net/wlan0 ]] || die "No wlan0 WiFi device found."
[[ "$(nmcli -g GENERAL.STATE device show wlan0)" != "10 "* ]] || die "NetworkManager does not manage wlan0."
for unit in systemd-resolved dhcpcd dnsmasq; do
  if systemctl is-active --quiet "$unit"; then
    die "$unit is running and conflicts with the setup network. Sort that out first."
  fi
done
port80="$(ss -Hltnp 'sport = :80')"
if [[ -n "$port80" ]] && ! systemctl is-active --quiet comitup-web; then
  die "Something already uses port 80: $port80"
fi
if command -v raspi-config >/dev/null; then
  country="$(raspi-config nonint get_wifi_country 2>/dev/null || true)"
  [[ -n "$country" ]] || die "No WiFi country set. Run: sudo raspi-config (Localisation, WLAN Country)."
  echo "WiFi country: $country"
fi
mapfile -t NETWORKS < <(saved_networks | sort -u)
(( ${#NETWORKS[@]} )) || die "No WiFi saved in NetworkManager. Save your own first, or you can't get back in: sudo nmtui"
echo "Saved networks:"
printf '  %s\n' "${NETWORKS[@]}"

# A second run keeps the name and password that are printed on the sensor.
if [[ -f "$LIB/installed" && -f "$CONF" ]]; then
  [[ -n "$NAME" ]] || NAME="$(sed -n 's/^ap_name: //p' "$CONF")"
  [[ -n "$PASSWORD" ]] || PASSWORD="$(sed -n 's/^ap_password: //p' "$CONF")"
fi
[[ -n "$NAME" ]] || NAME="blissplot-$(shuf -i 1000-9999 -n 1)"
# No characters that look alike (0/o, 1/l/i).
[[ -n "$PASSWORD" ]] || PASSWORD="$(python3 -c 'import secrets; print("".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(10)))')"
[[ "$NAME" =~ ^[A-Za-z0-9-]{1,32}$ ]] || die "The name may only have letters, digits and dashes (at most 32)."
[[ "$PASSWORD" =~ ^[A-Za-z0-9-]{8,63}$ ]] || die "The password needs 8-63 letters, digits or dashes."

if [[ "$MODE" == check ]]; then
  say "All checks passed. Nothing was changed."
  exit 0
fi

say "Installing the setup page"
install -d -m 755 "$LIB" "$ETC"
if ! id "$SVC_USER" >/dev/null 2>&1; then
  useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$SVC_USER"
fi
rm -rf "$LIB/wifi_setup"
cp -r "$REPO/wifi_setup" "$LIB/wifi_setup"
find "$LIB/wifi_setup" -name __pycache__ -prune -exec rm -rf {} +
chown -R root:root "$LIB"
chmod -R u=rwX,go=rX "$LIB"

# Comitup calls this with HOTSPOT, CONNECTING or CONNECTED. Success clears the failed-attempt message.
cat > "$LIB/on-state-change" <<'HOOK'
#!/bin/sh
[ "$1" = CONNECTED ] && rm -f /run/blissplot-wifi/last-attempt
exit 0
HOOK
chmod 755 "$LIB/on-state-change"

# Networks saved now are yours: forget_wifi.sh never removes them.
if [[ ! -f "$ETC/keep" ]]; then
  printf '%s\n' "${NETWORKS[@]}" > "$ETC/keep"
fi

# Written before the package is installed, so the first start already uses it.
( umask 077; cat > "$CONF" <<EOF
# Written by urban-sound-collector/scripts/install_wifi_setup.sh
ap_name: $NAME
ap_password: $PASSWORD
primary_wifi_device: wlan0
enable_appliance_mode: 0
external_callback: $LIB/on-state-change
EOF
)
chmod 600 "$CONF"

install -d -m 755 "$(dirname "$DROPIN")"
cat > "$DROPIN" <<EOF
# blissplot page instead of Comitup's own, without root rights.
[Service]
ExecStart=
ExecStart=/usr/bin/python3 -m wifi_setup.server
WorkingDirectory=$LIB
Environment=PYTHONDONTWRITEBYTECODE=1
User=$SVC_USER
Group=$SVC_USER
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
RuntimeDirectory=blissplot-wifi
RuntimeDirectoryPreserve=yes
EOF

say "Installing Comitup"
if ! dpkg -s comitup >/dev/null 2>&1; then
  apt-get update
fi
DEBIAN_FRONTEND=noninteractive apt-get install -y -o Dpkg::Options::=--force-confold comitup
touch "$LIB/installed"
systemctl daemon-reload
systemctl enable comitup
systemctl stop comitup-web comitup
rm -rf /run/blissplot-wifi /run/private/blissplot-wifi   # left by the first version's dynamic user
systemctl start comitup

say "Waiting for WiFi"
online=0
for _ in $(seq 1 45); do
  if systemctl is-active --quiet comitup && nmcli -t -f DEVICE,STATE device | grep -qx 'wlan0:connected' \
     && [[ "$(nmcli -e no -g GENERAL.CONNECTION device show wlan0)" != "$NAME"-* ]]; then
    online=1
    break
  fi
  sleep 2
done
if (( online )); then
  echo "Connected to: $(nmcli -e no -g GENERAL.CONNECTION device show wlan0)"
else
  echo "Not on WiFi yet. Look for the network $NAME, or run: sudo journalctl -u comitup -n 50" >&2
fi

say "Checking that the setup page can reach Comitup"
reachable=0
for _ in 1 2 3; do
  if page_reaches_comitup >/dev/null; then reachable=1; break; fi
  sleep 3
done
(( reachable )) || die "The setup page can't reach Comitup, so customers could not connect. Don't use this sensor yet."
echo "OK"

say "Put this on the sensor"
echo "Setup network: $NAME"
echo "Password:      $PASSWORD"
echo "Setup page:    http://10.41.0.1"
echo
echo "Customer guide, on your PC:"
echo "  python scripts/make_wifi_guide.py --name $NAME --password $PASSWORD"
(( online ))
