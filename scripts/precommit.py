"""pre-commit hook body. Standard library only.

Checks what is staged, not the working tree: a file staged and then cleaned in the
working tree is still checked as it will be committed. Blocks local-only files,
files over 1 MB outside cassette blobs, banned text in staged public files, and
unredacted secrets in staged cassettes, results and site data.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent


def _load_check_text() -> ModuleType:
    """scripts/check_text.py, which owns the banned-text rules; scripts is not a package."""
    spec = importlib.util.spec_from_file_location("check_text", ROOT / "scripts" / "check_text.py")
    if spec is None or spec.loader is None:
        raise SystemExit("pre-commit: cannot load scripts/check_text.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_text = _load_check_text()

LOCAL_ONLY = ("OWNER_GUIDE.md", ".flightdeck-local/")
SCANNED = ("cassettes/", "results/", "site/data/")
MAX_BYTES = 1024 * 1024


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout


def staged() -> list[str]:
    out = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").decode()
    return [name for name in out.split("\0") if name]


def staged_bytes(rel: str) -> bytes:
    return git("show", f":{rel}")


def text_problems(files: list[str], blobs: dict[str, bytes]) -> list[str]:
    found: list[str] = []
    for rel in files:
        if rel.startswith(check_text.EXCLUDED_PREFIXES) or rel in check_text.EXCLUDED_FILES:
            continue
        if Path(rel).suffix in check_text.TEXT_SUFFIXES:
            found.extend(check_text.problems_in(rel, blobs[rel].decode("utf-8", errors="replace")))
    return found


def scan(files: list[str], blobs: dict[str, bytes]) -> int:
    """Run the secret scanner over a copy of the staged files. No scanner, no commit."""
    targets = [rel for rel in files if rel.startswith(SCANNED)]
    if not targets:
        return 0
    scanner = ROOT / ".venv/bin/flightdeck"
    if not scanner.exists():
        sys.stderr.write("pre-commit: cassettes, results or site data are staged but .venv/bin/flightdeck\n")
        sys.stderr.write("pre-commit: is missing, so they cannot be scanned; run make setup\n")
        return 1
    with tempfile.TemporaryDirectory(prefix="flightdeck-precommit-") as tmp:
        for rel in targets:
            copy = Path(tmp) / rel
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(blobs[rel])
        return subprocess.run(
            [str(scanner), "--config", str(ROOT / "flightdeck.toml"), "scan", "--paths", *targets],
            cwd=tmp,
            check=False,
        ).returncode


def main() -> int:
    files = staged()
    blobs = {rel: staged_bytes(rel) for rel in files}
    problems = [f"local-only file staged: {f}" for f in files if f.startswith(LOCAL_ONLY)]
    problems += [f"{f} is over 1 MB" for f in files if len(blobs[f]) > MAX_BYTES and "/blobs/" not in f]
    problems += text_problems(files, blobs)
    for problem in problems:
        sys.stderr.write(f"pre-commit: {problem}\n")
    scan_rc = scan(files, blobs)
    return 1 if problems or scan_rc else 0


if __name__ == "__main__":
    sys.exit(main())
