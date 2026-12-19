"""Copy site/data into ui/public/data so the static build ships it under data/."""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "site" / "data"
TARGET = ROOT / "ui" / "public" / "data"


def main() -> None:
    if TARGET.exists():
        shutil.rmtree(TARGET)
    TARGET.mkdir(parents=True)
    if SOURCE.exists():
        shutil.copytree(SOURCE, TARGET, dirs_exist_ok=True)


if __name__ == "__main__":
    main()
