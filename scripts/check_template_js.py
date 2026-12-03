"""Syntax-check the web UI JavaScript (inline in index.html + web/static/js) with Node.

The whole UI lives in one Jinja template, so a single JS syntax error breaks
every page. Jinja expressions are replaced with ``null`` before checking.

Usage: python scripts/check_template_js.py [path/to/template.html]
Exit code 0 when the script blocks parse, 1 otherwise (2 if Node is missing).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_TEMPLATE = REPO / "web" / "templates" / "index.html"


def extract_js(html: str) -> str:
    blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S)
    js = "\n;\n".join(blocks)
    js = re.sub(r"\{\{.*?\}\}", "null", js)
    return re.sub(r"\{%.*?%\}", "", js)


STATIC_JS = REPO / "web" / "static" / "js"


def _node_check(node: str, path: Path) -> str | None:
    result = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
    return None if result.returncode == 0 else (result.stderr or result.stdout)


def main(argv: list[str]) -> int:
    template = Path(argv[1]) if len(argv) > 1 else DEFAULT_TEMPLATE
    node = shutil.which("node")
    if node is None:
        print("node not found on PATH", file=sys.stderr)
        return 2
    failures = 0
    js = extract_js(template.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "template.js"
        target.write_text(js, encoding="utf-8")
        err = _node_check(node, target)
    if err:
        print(err, f"JavaScript syntax error in inline scripts of {template}", file=sys.stderr)
        failures += 1
    files = sorted(STATIC_JS.glob("*.js")) if len(argv) <= 1 else []
    for path in files:
        err = _node_check(node, path)
        if err:
            print(err, f"JavaScript syntax error in {path}", file=sys.stderr)
            failures += 1
    if files and not failures:
        # The browser gets these files as ONE script (web/routes/pages.py), so
        # also check the concatenation (catches e.g. a const declared twice).
        bundle = "\n;\n".join(p.read_text(encoding="utf-8") for p in files)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bundle.js"
            target.write_text(bundle, encoding="utf-8")
            err = _node_check(node, target)
        if err:
            print(err, "JavaScript syntax error in the combined app.js", file=sys.stderr)
            failures += 1
    if failures:
        return 1
    print(f"OK: inline JavaScript in {template.name} and {len(files)} static JS files (and their bundle) parse")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
