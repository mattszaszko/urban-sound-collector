"""Syntax-check the inline JavaScript in web/templates/index.html with Node.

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


def main(argv: list[str]) -> int:
    template = Path(argv[1]) if len(argv) > 1 else DEFAULT_TEMPLATE
    node = shutil.which("node")
    if node is None:
        print("node not found on PATH", file=sys.stderr)
        return 2
    js = extract_js(template.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "template.js"
        target.write_text(js, encoding="utf-8")
        result = subprocess.run([node, "--check", str(target)], capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr or result.stdout, file=sys.stderr)
        print(f"JavaScript syntax error in {template}", file=sys.stderr)
        return 1
    print(f"OK: inline JavaScript in {template.name} parses")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
