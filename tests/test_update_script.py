"""scripts/update.sh against throwaway git repos, with sudo, curl and pip faked."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "update.sh"


def _bash() -> tuple[str, list[str]] | None:
    """Bash and the folders it needs on PATH. On Windows: Git's, never WSL's."""
    if os.name != "nt":
        found = shutil.which("bash")
        return (found, []) if found else None
    git = shutil.which("git")
    for root in Path(git).resolve().parents if git else ():
        exe = root / "usr" / "bin" / "bash.exe"
        if exe.exists():
            return str(exe), [str(exe.parent), str(root / "mingw64" / "bin")]
    return None


BASH = _bash()

# The fake web UI answers unless the checked-out app.txt says "broken".
STUBS = {
    "sudo": 'echo "sudo $*" >> "$CALLS"',
    "curl": '! grep -q broken app.txt',
    "sleep": "exit 0",
    "seq": "echo 1 2",  # two tries instead of 60
    "pgrep": "exit 1",
}
PIP = 'echo "pip $(cat requirements.txt)" >> "$CALLS"\n! grep -q uninstallable requirements.txt'


def _write_script(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(f"#!/usr/bin/env bash\n{body}\n".encode())
    path.chmod(0o755)


@unittest.skipUnless(BASH and shutil.which("git"), "bash and git needed")
class UpdateScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.calls = self.tmp / "calls.log"
        self.dev, self.pi = self.tmp / "dev", self.tmp / "pi"
        self.dev.mkdir()
        self.git(self.dev, "init", "-q", "-b", "master")
        (self.dev / "scripts").mkdir()
        (self.dev / "scripts" / "update.sh").write_bytes(SCRIPT.read_bytes())
        self.release(**{"app.txt": "v1", "requirements.txt": "dep==1", "notes.txt": "original", ".gitignore": ".venv/"})
        self.git(self.tmp, "clone", "-q", "dev", "pi")
        for name, body in STUBS.items():
            _write_script(self.tmp / "stubs" / name, body)
        _write_script(self.pi / ".venv" / "bin" / "pip", PIP)
        self.v1 = self.head()

    def git(self, cwd: Path, *args: str) -> str:
        base = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
        return subprocess.run([*base, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def release(self, **files: str) -> str:
        for name, text in files.items():
            (self.dev / name).write_bytes((text + "\n").encode())
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-q", "-m", "release")
        return self.git(self.dev, "rev-parse", "HEAD")

    def head(self) -> str:
        return self.git(self.pi, "rev-parse", "HEAD")

    def update(self, *args: str) -> tuple[int, str, list[str]]:
        exe, dirs = BASH
        path = os.pathsep.join([str(self.tmp / "stubs"), *dirs, os.environ["PATH"]])
        self.calls.write_text("")
        r = subprocess.run(
            [exe, "scripts/update.sh", *args],
            cwd=self.pi,
            env={**os.environ, "PATH": path, "CALLS": self.calls.as_posix()},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            timeout=120,
        )
        calls = [c for c in self.calls.read_text().splitlines() if "journalctl" not in c]
        return r.returncode, r.stdout, calls

    RESTART = "sudo systemctl restart urban-sound-web"

    def test_good_update_is_kept(self) -> None:
        new = self.release(**{"app.txt": "v2", "requirements.txt": "dep==2"})
        code, out, calls = self.update()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.head(), new)
        self.assertEqual(calls, ["pip dep==2", self.RESTART])
        self.assertNotIn("FAILED", out)

    def test_version_that_does_not_start_is_rolled_back(self) -> None:
        self.release(**{"app.txt": "broken", "requirements.txt": "dep==2"})
        (self.pi / "notes.txt").write_bytes(b"edited on this Pi\n")
        code, out, calls = self.update()
        self.assertEqual(code, 1, out)
        self.assertEqual(self.head(), self.v1)
        self.assertEqual(calls, ["pip dep==2", self.RESTART, "pip dep==1", self.RESTART])
        self.assertIn("The previous version is running again", out)
        self.assertEqual((self.pi / "notes.txt").read_bytes(), b"edited on this Pi\n")

        # Once a fixed version is out, the next update goes through as usual.
        fixed = self.release(**{"app.txt": "v3"})
        code, out, _ = self.update()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.head(), fixed)

    def test_failed_dependency_install_is_rolled_back(self) -> None:
        self.release(**{"app.txt": "v2", "requirements.txt": "uninstallable"})
        code, out, calls = self.update()
        self.assertEqual(code, 1, out)
        self.assertEqual(self.head(), self.v1)
        self.assertEqual(calls, ["pip uninstallable", "pip dep==1", self.RESTART])
        self.assertIn("Installing the dependencies failed", out)

    def test_previous_version_also_broken_is_reported(self) -> None:
        self.release(**{"app.txt": "broken too"})
        _write_script(self.tmp / "stubs" / "curl", "exit 1")
        code, out, _ = self.update()
        self.assertEqual(code, 1, out)
        self.assertEqual(self.head(), self.v1)
        self.assertIn("does not start either", out)
        self.assertNotIn("is running again", out)

    def test_failed_restart_without_new_code_has_nothing_to_roll_back(self) -> None:
        _write_script(self.tmp / "stubs" / "curl", "exit 1")
        code, out, calls = self.update("--restart")
        self.assertEqual(code, 1, out)
        self.assertEqual(calls, [self.RESTART])
        self.assertIn("no previous version", out)


if __name__ == "__main__":
    unittest.main()
