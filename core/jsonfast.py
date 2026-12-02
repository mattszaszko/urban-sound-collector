"""Fast JSON decoding for recording files.

Parsing JSONL dominates report, Inspect and backfill time on the Pi. ``orjson``
is about 2x faster on our lines and returns identical objects; the standard
library is used when it isn't installed. Both raise ``ValueError`` subclasses
on bad input.
"""

from __future__ import annotations

import json
from typing import Any

try:  # pragma: no cover - exercised implicitly when installed
    import orjson as _orjson
except ImportError:  # pragma: no cover
    _orjson = None

BACKEND = "orjson" if _orjson is not None else "json"


def loads(data: str | bytes) -> Any:
    """Decode one JSON document (a JSONL line)."""
    if _orjson is not None:
        return _orjson.loads(data)
    return json.loads(data)
