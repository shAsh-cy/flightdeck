"""pre-commit hook body. Standard library only.

Blocks local-only files, files over 1 MB outside cassette blobs, banned text in
staged public files, and (once the scanner exists) unredacted secrets in staged
cassettes.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL_ONLY = ("OWNER_GUIDE.md", ".flightdeck-local/")
MAX_BYTES = 1024 * 1024


def staged() -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [line for line in out.splitlines() if line]


def main() -> int:
    files = staged()
    problems = [f"local-only file staged: {f}" for f in files if f.startswith(LOCAL_ONLY)]
    for rel in files:
        path = ROOT / rel
        if path.is_file() and path.stat().st_size > MAX_BYTES and "/blobs/" not in rel:
            problems.append(f"{rel} is over 1 MB")
    for problem in problems:
        sys.stderr.write(f"pre-commit: {problem}\n")
    text_rc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_text.py"), *files], cwd=ROOT, check=False
    ).returncode
    scan_rc = 0
    cassettes = [f for f in files if f.startswith("cassettes/")]
    scanner = ROOT / ".venv/bin/flightdeck"
    if cassettes and scanner.exists():
        scan_rc = subprocess.run(
            [str(scanner), "scan", "--paths", *cassettes], cwd=ROOT, check=False
        ).returncode
    return 1 if problems or text_rc or scan_rc else 0


if __name__ == "__main__":
    sys.exit(main())
