"""Record a gate result in docs/STATUS.md so an interrupted session can resume.

Usage: python scripts/status_gate.py <gate> <pass|fail> <seconds>
Replaces the gate's row in the table between the GATES markers.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATUS = ROOT / "docs" / "STATUS.md"
BEGIN, END = "<!-- GATES:BEGIN -->", "<!-- GATES:END -->"
HEADER = "| Gate | Result | Seconds | Commit | When (UTC) |\n|---|---|---|---|---|"


def commit() -> str:
    out = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    return out.stdout.strip() or "none"


def updated(text: str, gate: str, row: str) -> str:
    start, end = text.index(BEGIN) + len(BEGIN), text.index(END)
    rows = [r for r in text[start:end].strip().splitlines()[2:] if r and not r.startswith(f"| {gate} |")]
    rows = sorted([*rows, row])
    return text[:start] + "\n" + HEADER + "\n" + "\n".join(rows) + "\n" + text[end:]


def main(argv: list[str]) -> int:
    gate, result, seconds = argv
    when = datetime.now(tz=UTC).strftime("%Y-%m-%d %H:%M")
    row = f"| {gate} | {result} | {seconds} | {commit()} | {when} |"
    if STATUS.exists() and BEGIN in STATUS.read_text(encoding="utf-8"):
        STATUS.write_text(updated(STATUS.read_text(encoding="utf-8"), gate, row), encoding="utf-8")
    print(f"{gate}: {result} in {seconds}s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
