"""Scan committed cassettes, site data and results for unredacted secrets.

Delegates to ``flightdeck scan``, which uses the same versioned rule set as the
redactor. Exits non-zero on any match. When none of the paths hold any file
there is nothing to scan, and it says so.
"""

from __future__ import annotations

import sys
from pathlib import Path

from flightdeck.cli.main import main

ROOT = Path(__file__).resolve().parent.parent
PATHS = ("cassettes", "site/data", "results")


def main_scan(extra: list[str]) -> int:
    present = [p for p in PATHS if (ROOT / p).exists() and any(f.is_file() for f in (ROOT / p).rglob("*"))]
    if not present:
        print("scan: no cassettes, site data or results yet; nothing to scan")
        return 0
    return main(["scan", "--paths", *present, *extra])


if __name__ == "__main__":
    sys.exit(main_scan(sys.argv[1:]))
