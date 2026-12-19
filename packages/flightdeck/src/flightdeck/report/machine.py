"""A one-line description of the machine a measurement ran on."""

from __future__ import annotations

import os
import platform
from collections.abc import Callable
from pathlib import Path

type FileReader = Callable[[str], str | None]
KIB_PER_GIB = 1024 * 1024


def read_text(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _field(text: str | None, name: str) -> str | None:
    for line in (text or "").splitlines():
        key, _, value = line.partition(":")
        if key.strip() == name:
            return value.strip()
    return None


def cpu_model(cpuinfo: str | None) -> str:
    return _field(cpuinfo, "model name") or platform.processor() or "unknown CPU"


def memory(meminfo: str | None) -> str:
    total = _field(meminfo, "MemTotal")
    if total is None or not total.split()[0].isdigit():
        return "unknown memory"
    return f"{int(total.split()[0]) / KIB_PER_GIB:.1f} GiB memory"


def describe_machine(read: FileReader = read_text) -> str:
    system = f"{platform.system()} {platform.release()} {platform.machine()}"
    return (
        f"{cpu_model(read('/proc/cpuinfo'))}, {os.cpu_count()} logical CPUs, "
        f"{memory(read('/proc/meminfo'))}, {system}, Python {platform.python_version()}"
    )
