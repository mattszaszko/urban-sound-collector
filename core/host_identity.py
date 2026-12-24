"""Hostname and device identity helpers for multi-Pi deployments."""

from __future__ import annotations

import os
import socket
from urllib.parse import urlsplit


def hostname() -> str:
    """Return the machine hostname."""
    return socket.gethostname().strip() or "pi-unknown"


def default_device_id() -> str:
    """Return DEVICE_ID from the environment, or the Pi hostname."""
    explicit = os.environ.get("DEVICE_ID", "").strip()
    return explicit or hostname()


def sensor_name(public_url: str, fallback: str = "") -> str:
    """Name for the browser tab, from the public address: ``https://sensor-01.…`` → "Sensor 01"."""
    try:
        host = urlsplit(public_url.strip()).hostname or ""
    except ValueError:
        host = ""
    name = host.split(".")[0].replace("-", " ").strip() if "." in host and not host[0].isdigit() else ""
    return name[:1].upper() + name[1:] if name else fallback or "Sensor"
