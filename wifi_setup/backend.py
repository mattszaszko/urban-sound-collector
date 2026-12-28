"""Talks to Comitup (the service that switches WiFi) over D-Bus, or fakes it on a PC."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Protocol

log = logging.getLogger("blissplot.wifi")

BUS_NAME = "com.github.davesteele.comitup"
BUS_PATH = "/com/github/davesteele/comitup"


@dataclass(frozen=True)
class Network:
    ssid: str
    secured: bool
    level: int  # signal, 1-4


class Backend(Protocol):
    def networks(self) -> list[Network]: ...
    def ap_name(self) -> str: ...
    def connect(self, ssid: str, password: str) -> None: ...


def parse_points(points: list[dict[str, Any]]) -> list[Network]:
    """Comitup's access points as networks: strongest first, one per name."""
    best: dict[str, tuple[float, bool]] = {}
    for point in points:
        ssid = str(point.get("ssid", ""))
        try:
            strength = float(point.get("strength", 0))
        except ValueError:
            strength = 0.0
        if ssid.strip() and (ssid not in best or strength > best[ssid][0]):
            best[ssid] = (strength, str(point.get("security")) != "unencrypted")
    ranked = sorted(best.items(), key=lambda item: -item[1][0])
    return [
        Network(ssid, secured, min(4, max(1, int(strength // 25) + 1)))
        for ssid, (strength, secured) in ranked
    ]


class ComitupBackend:
    def _call(self, method: str, *args: str) -> Any:
        import dbus  # python3-dbus, installed with Comitup; only exists on the Pi

        service = dbus.SystemBus().get_object(BUS_NAME, BUS_PATH)
        return service.get_dbus_method(method, BUS_NAME)(*args)

    def networks(self) -> list[Network]:
        return parse_points(self._call("access_points"))

    def ap_name(self) -> str:
        return str(self._call("get_info")["apname"])

    def connect(self, ssid: str, password: str) -> None:
        self._call("connect", ssid, password)


class FakeBackend:
    """For designing and testing on a PC. Connecting only logs the network name."""

    def networks(self) -> list[Network]:
        time.sleep(0.3)
        return parse_points([
            {"ssid": "Ziggo4829173", "strength": "88", "security": "encrypted"},
            {"ssid": "KPN-Thuis-2.4", "strength": "64", "security": "encrypted"},
            {"ssid": "Café <b>Noord</b> & Zn.", "strength": "41", "security": "unencrypted"},
            {"ssid": "Een heel lange netwerknaam 12345", "strength": "12", "security": "encrypted"},
        ])

    def ap_name(self) -> str:
        return "blissplot-123"

    def connect(self, ssid: str, password: str) -> None:
        log.info("Fake mode: would connect to %r", ssid)
