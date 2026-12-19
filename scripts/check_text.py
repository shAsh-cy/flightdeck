"""Scan public text for words and characters the project does not publish.

Checks tracked files (or the paths given): no em dashes, no emojis, no
marketing words, no mention of AI assistance or tool attribution lines.
Recorded cassettes and generated lockfiles are excluded: they are data.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT_SUFFIXES = {
    ".md",
    ".py",
    ".ts",
    ".tsx",
    ".css",
    ".toml",
    ".yml",
    ".yaml",
    ".html",
    ".sql",
    ".txt",
    ".sh",
}
EXCLUDED_PREFIXES = (
    "cassettes/",
    "ui/package-lock.json",
    "uv.lock",
    "site/data/",
    "results/",
    "docs/screenshots/",
)
EXCLUDED_FILES = {"scripts/check_text.py", "scripts/commit_msg_check.py", "tests/test_repo_scripts.py"}

EMOJI = re.compile(
    "[\U0001f300-\U0001faff\U00002600-\U000027bf\U0001f000-\U0001f2ff\U0001f900-\U0001f9ff⭐⭕✅❌]"
)
BANNED = re.compile(
    r"\b(blazing(ly)?|seamless(ly)?|revolutionary|game[- ]chang\w*|cutting[- ]edge|supercharge\w*|"
    r"effortless(ly)?|world[- ]class|next[- ]gen\w*)\b"
    r"|\b(claude|anthropic|copilot|chatgpt)\b|generated (with|by)\b|\bai[- ](generated|assisted)\b"
    r"|co-authored-by:",
    re.IGNORECASE,
)
EM_DASH = "—"


def tracked_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout
    return [line for line in out.splitlines() if line]


def problems_in(rel: str, text: str) -> list[str]:
    found = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if EM_DASH in line:
            found.append(f"{rel}:{lineno}: em dash")
        if EMOJI.search(line):
            found.append(f"{rel}:{lineno}: emoji")
        match = BANNED.search(line)
        if match:
            found.append(f"{rel}:{lineno}: banned phrase {match.group(0)!r}")
    return found


def main(argv: list[str]) -> int:
    paths = argv or tracked_files()
    problems: list[str] = []
    for rel in paths:
        if rel.startswith(EXCLUDED_PREFIXES) or rel in EXCLUDED_FILES:
            continue
        path = ROOT / rel
        if path.suffix not in TEXT_SUFFIXES or not path.is_file():
            continue
        problems.extend(problems_in(rel, path.read_text(encoding="utf-8", errors="replace")))
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
