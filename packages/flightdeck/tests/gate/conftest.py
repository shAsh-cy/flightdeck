"""Make the shared fakes in this directory importable as ``gate_fakes``.

Tests run with --import-mode=importlib, which does not put test directories on
sys.path, and the fakes are plain helpers rather than fixtures.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
