# WiFi setup page

When the sensor can't join a WiFi network it knows, it opens its own network, `blissplot-NNNN`. The customer
joins it with a phone, picks their WiFi on a page in Dutch or English, and the sensor connects.

[Comitup](https://github.com/davesteele/comitup) does the switching. We replace only its web page, through a
systemd override of `comitup-web.service`; the page (`wifi_setup/`) talks to Comitup over D-Bus.

**Status:** the page is tested on a PC. The install script and the real WiFi switching still have to be tested on a Pi.

## Preview on a PC

```powershell
python -m wifi_setup.server --fake
```

Open http://127.0.0.1:8090. Connecting is pretend; go back to the first page to see the failed-attempt message.

## Install on a Pi

Have the Pi in front of you, with a screen and keyboard or an Ethernet cable. Your own WiFi must already be saved.
Save your phone's hotspot too, as a way in at a customer (`sudo nmtui`).

```bash
sudo ~/urban-sound-collector/scripts/install_wifi_setup.sh --check   # changes nothing
sudo ~/urban-sound-collector/scripts/install_wifi_setup.sh
```

It prints the setup network's name and password. Put them on the sensor, then make the customer's page on your PC:

```powershell
python scripts/make_wifi_guide.py --name blissplot-4821 --password k7mpx3w9ta
```

Run the install again after an update to the page; the name and password stay the same.
`--uninstall` removes everything except the saved WiFi networks.

## After picking up a sensor

```bash
sudo ~/urban-sound-collector/scripts/forget_wifi.sh
```

This removes customer networks. It keeps the networks that were saved at the first install
(`/etc/blissplot-wifi/keep`); add one with `--keep "Name"`.

## Test list for the first Pi

- [ ] First setup with an iPhone and with an Android phone; does the page open by itself?
- [ ] Wrong password: the setup network returns, the page names the failed network, a retry works
- [ ] Router off and on: the sensor reconnects by itself
- [ ] Power cut while on the customer's WiFi
- [ ] A running recording continues through a WiFi loss
- [ ] Dashboard, Cloudflare tunnel and Raspberry Pi Connect come back
- [ ] `forget_wifi.sh` keeps your own networks
- [ ] `--uninstall`, reboot, and the Pi is back on your WiFi

## Good to know

- While its setup network is up, the sensor retries known networks about every 3 minutes (6 after a failed attempt),
  but not while a phone is connected to it.
- Hidden networks, WPA3-only networks, networks with a login page and networks with a username don't work.
- Names containing a colon are cut off in the list; the customer can type the full name instead.
- A Pi that starts without internet can have the wrong time. Start recordings once it is online.
- Comitup is GPL-2.0-or-later. When you hand a sensor to someone for keeps, include its licence and a way to get
  its source. The setup page is a separate program.

- The page runs as the system user `blissplot-wifi`, without root rights. The installer checks that this user can
  reach Comitup. If it can't, the page shows "Searching for networks didn't work".

Problems: `sudo journalctl -u comitup -u comitup-web -n 100` and `/var/log/comitup.log`.
