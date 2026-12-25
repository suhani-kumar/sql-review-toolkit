"""Render docs/assets/demo.svg from a real sql-review run on examples/demo/cleanup.py.

Run from the repository root: .venv/bin/python scripts/render_demo.py
The text is the tool's actual output; only the colors are added here.
"""

import re
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

SOURCE = "examples/demo/cleanup.py"
PATTERN = r"^## Query|HIGH\]|Status:.*NOT ANALYZED"
OUTPUT = Path("docs/assets/demo.svg")

NBSP = "\u00a0"  # SVG collapses ordinary leading spaces, which would lose the indentation
WIDTH, LINE, TOP, LEFT = 860, 21, 62, 24
TEXT, DIM, GREEN, RED, AMBER, BLUE = "#d6deeb", "#7f8ea3", "#7fd1a0", "#ff7b72", "#f0b95b", "#82aaff"


def color(line: str) -> str:
    if "[HIGH]" in line:
        return RED
    if "NOT ANALYZED" in line:
        return AMBER
    return BLUE if line.startswith("## ") else TEXT


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        report_path = Path(tmp) / "report.md"
        run = subprocess.run(
            [sys.executable, "-m", "sql_review", SOURCE, "--fail-on", "high", "-o", str(report_path)],
            capture_output=True,
            text=True,
        )
        report = report_path.read_text() if report_path.exists() else ""
        message = (run.stdout + run.stderr).strip().replace(str(report_path), "report.md")
    if run.returncode != 1:
        sys.exit(f"expected exit 1 from the demo, got {run.returncode}: {run.stderr}")

    rows = [(f"$ cat {SOURCE}", GREEN)]
    rows += [(line, TEXT) for line in Path(SOURCE).read_text().splitlines()]
    rows += [("", TEXT), (f"$ sql-review {SOURCE} --fail-on high -o report.md; echo \"exit $?\"", GREEN)]
    rows += [(line, DIM) for line in message.splitlines()]
    rows += [(f"exit {run.returncode}", DIM), ("", TEXT)]
    rows += [(f"$ grep -E '{PATTERN}' report.md", GREEN)]
    rows += [(line, color(line)) for line in report.splitlines() if re.search(PATTERN, line)]

    height = TOP + LINE * len(rows) + 8
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" width="{WIDTH}" height="{height}">',
        f'<rect width="{WIDTH}" height="{height}" rx="10" fill="#0f1724"/>',
        f'<path d="M0 38H{WIDTH}" stroke="#263349"/>',
        f'<text x="{LEFT}" y="25" fill="{DIM}" font-family="ui-monospace,Menlo,Consolas,monospace" '
        'font-size="13">sql-review</text>',
        '<g font-family="ui-monospace,SFMono-Regular,Menlo,Consolas,monospace" font-size="14">',
    ]
    for i, (line, fill) in enumerate(rows):
        parts.append(f'<text x="{LEFT}" y="{TOP + i * LINE}" fill="{fill}">{escape(line).replace(" ", NBSP)}</text>')
    OUTPUT.write_text("\n".join([*parts, "</g>", "</svg>", ""]))


if __name__ == "__main__":
    main()
