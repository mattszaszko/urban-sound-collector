"""Tests for the collector's JSONL writer (batched fsync)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import main


class JsonlWriterFsyncTests(unittest.TestCase):
    def _write(self, interval: float, lines: int, clock: list[float]) -> int:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rec.jsonl"
            with mock.patch.object(main.time, "monotonic", side_effect=lambda: clock[0]), \
                 mock.patch.object(main.os, "fsync") as fsync:
                writer = main.JsonlWriter(path, fsync_interval_s=interval)
                for i in range(lines):
                    clock[0] += 1.0  # one chunk per second
                    writer.write_line('{"i": %d}' % i)
                writes_before_close = fsync.call_count
                writer.close()
                self.assertGreater(fsync.call_count, writes_before_close)  # close always syncs
                self.assertEqual(len(path.read_text().splitlines()), lines)
            return writes_before_close

    def test_batches_fsync(self) -> None:
        self.assertEqual(self._write(5.0, 60, [0.0]), 12)

    def test_zero_interval_syncs_every_line(self) -> None:
        self.assertEqual(self._write(0.0, 10, [0.0]), 10)

    def test_env_override(self) -> None:
        with mock.patch.dict(os.environ, {"USC_FSYNC_INTERVAL_S": "2"}):
            self.assertEqual(main._fsync_interval_from_env(), 2.0)
        with mock.patch.dict(os.environ, {"USC_FSYNC_INTERVAL_S": "nonsense"}):
            self.assertEqual(main._fsync_interval_from_env(), main.DEFAULT_FSYNC_INTERVAL_S)


if __name__ == "__main__":
    unittest.main()
