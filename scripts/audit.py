"""Dependency audits. Reports advisories; does not block on ones without a fix.

Writes results to .flightdeck-local/audit.txt; docs/STATUS.md lists open ones.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".flightdeck-local" / "audit.txt"
UV = next((p for p in (Path.home() / ".local/bin/uv",) if p.exists()), Path("uv"))


def run(cmd: list[str]) -> str:
    done = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
    return f"$ {' '.join(cmd)}\nexit {done.returncode}\n{done.stdout}{done.stderr}\n"


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    report = run([str(UV), "audit", "--frozen"]) + run(["npm", "--prefix", "ui", "audit", "--omit=optional"])
    OUT.write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
