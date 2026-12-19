"""Per-package coverage gate: line and branch coverage must each be at least 80%.

Reads coverage.py's JSON report. Usage: python scripts/coverage_gate.py coverage.json [threshold]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PACKAGES = {
    "flightdeck-core": "packages/core/src/",
    "flightdeck": "packages/flightdeck/src/",
    "flightdeck-subjects": "subjects/src/",
}


def package_totals(files: dict[str, dict[str, dict[str, int]]], prefix: str) -> tuple[int, int, int, int]:
    stmts = covered = branches = covered_branches = 0
    for name, data in files.items():
        if not name.startswith(prefix):
            continue
        summary = data["summary"]
        stmts += summary["num_statements"]
        covered += summary["covered_lines"]
        branches += summary.get("num_branches", 0)
        covered_branches += summary.get("covered_branches", 0)
    return stmts, covered, branches, covered_branches


def pct(part: int, whole: int) -> float:
    return 100.0 if whole == 0 else 100.0 * part / whole


def main(argv: list[str]) -> int:
    report = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    threshold = float(argv[1]) if len(argv) > 1 else 80.0
    failed = False
    for package, prefix in PACKAGES.items():
        stmts, covered, branches, covered_branches = package_totals(report["files"], prefix)
        line, branch = pct(covered, stmts), pct(covered_branches, branches)
        ok = line >= threshold and branch >= threshold
        failed |= not ok
        status = "ok" if ok else "FAIL"
        print(f"{package:22} line {line:6.2f}%  branch {branch:6.2f}%  ({stmts} statements)  {status}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
