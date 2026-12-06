"""Export measured sites for the noiserisk map.

Writes one ``<address_id>.measurement.json`` per site (all recordings with the
same address in their site record), format ``noiserisk.measurement/1``.

    python scripts/export_measurements.py --out exports/measurements
    python scripts/export_measurements.py --out D:/map --address 0344200000123456
    python scripts/export_measurements.py --out out --recordings D:/pi-03 --offset pi-03=1.5

Levels use the calibration offset from .env (DISPLAY_DB_OFFSET) unless
``--offset DEVICE=DB`` gives one for a device (for recordings copied from
another Pi). Exits with 1 when a site was refused.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _parse_offsets(items: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for item in items:
        device, sep, value = item.partition("=")
        if not sep or not device.strip():
            raise SystemExit(f"--offset needs DEVICE=DB, got {item!r}")
        try:
            out[device.strip()] = float(value)
        except ValueError:
            raise SystemExit(f"--offset {item!r}: {value!r} is not a number") from None
    return out


def main(argv: list[str] | None = None) -> int:
    from core.report.export import export_measurements, summarize
    from web import config

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", required=True, help="Folder to write the .measurement.json files to.")
    parser.add_argument("--recordings", default=str(config.RECORDINGS_DIR), help="Recordings folder.")
    parser.add_argument("--address", default=None, help="Export only this BAG address ID.")
    parser.add_argument(
        "--offset", action="append", default=[], metavar="DEVICE=DB",
        help="Calibration offset for one device (repeatable). Default: DISPLAY_DB_OFFSET from .env.",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)

    is_growing = lambda p: False  # noqa: E731
    if Path(args.recordings).resolve() == config.RECORDINGS_DIR.resolve():
        from web.recordings import _is_active_recording

        is_growing = _is_active_recording

    results = export_measurements(
        Path(args.recordings),
        Path(args.out),
        address_id=args.address,
        default_offset_db=float(config.DISPLAY_DB_OFFSET),
        device_offsets=_parse_offsets(args.offset),
        timezone_name=config.SITE_TIMEZONE,
        is_growing=is_growing,
    )
    if not results:
        print("No recordings with a site record found" + (f" for {args.address}." if args.address else "."))
        return 0
    print(summarize(results))
    print(f"Folder: {Path(args.out).resolve()}")
    return 1 if any(r.error for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
