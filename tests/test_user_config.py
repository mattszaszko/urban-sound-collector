"""Tests for per-device copies of UI-edited settings (config/local/)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import user_config


class UserConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.shipped = tmp / "config"
        self.shipped.mkdir()
        (self.shipped / "clap_prompts.json").write_text('{"edited": true}', encoding="utf-8")
        self._patches = [
            mock.patch.object(user_config, "SHIPPED_DIR", self.shipped),
            mock.patch.dict(os.environ, {user_config.ENV_LOCAL_DIR: str(tmp / "local")}),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def test_seeds_from_shipped_copy_once(self) -> None:
        path = user_config.user_config_path("clap_prompts.json")
        self.assertEqual(path.read_text(encoding="utf-8"), '{"edited": true}')
        path.write_text('{"mine": 1}', encoding="utf-8")
        (self.shipped / "clap_prompts.json").write_text('{"new default": 1}', encoding="utf-8")
        # Existing local copy is never overwritten by a newer default.
        self.assertEqual(
            user_config.user_config_path("clap_prompts.json").read_text(encoding="utf-8"),
            '{"mine": 1}',
        )

    def test_missing_default_is_not_created(self) -> None:
        path = user_config.user_config_path("clap_triggers.json")
        self.assertFalse(path.exists())

    def test_seed_all_reports_copies(self) -> None:
        self.assertEqual(user_config.seed_all(), ["clap_prompts.json"])
        self.assertEqual(user_config.seed_all(), [])


if __name__ == "__main__":
    unittest.main()
