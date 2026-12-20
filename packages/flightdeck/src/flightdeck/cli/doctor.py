"""``flightdeck doctor``: what the machine has, and the exact command for what it lacks."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, Protocol

import msgspec

LLAMA_RELEASE: Final = "b13525"
MODEL_FILE: Final = "Qwen3.5-4B-Q4_K_M.gguf"
"""docs/ADR/0008-local-model.md."""


class Probe(Protocol):
    """What doctor asks the machine. Tests substitute their own answers."""

    @property
    def home(self) -> Path: ...

    def which(self, name: str) -> str | None: ...

    def output(self, argv: Sequence[str]) -> str | None:
        """stdout of a short command, or None if it cannot run."""
        ...

    def python(self) -> tuple[int, int]: ...


class SystemProbe:
    @property
    def home(self) -> Path:
        return Path.home()

    def which(self, name: str) -> str | None:
        return shutil.which(name)

    def output(self, argv: Sequence[str]) -> str | None:
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=10, check=False)  # noqa: S603 - fixed argv
        except OSError:
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    def python(self) -> tuple[int, int]:
        return sys.version_info[:2]


class Finding(msgspec.Struct, frozen=True, kw_only=True):
    name: str
    ok: bool
    detail: str
    fix: str = ""


def check_uv(probe: Probe) -> Finding:
    found = probe.which("uv") or _existing(probe.home / ".local/bin/uv")
    return Finding(
        name="uv",
        ok=found is not None,
        detail=found or "not found",
        fix="curl -LsSf https://astral.sh/uv/install.sh | sh",
    )


def check_python(probe: Probe) -> Finding:
    major, minor = probe.python()
    return Finding(
        name="python",
        ok=(major, minor) == (3, 13),
        detail=f"{major}.{minor}",
        fix="uv python install 3.13 && uv sync --frozen",
    )


def check_node(probe: Probe) -> Finding:
    version = probe.output(["node", "--version"]) if probe.which("node") else None
    major = _major(version)
    return Finding(
        name="node",
        ok=major is not None and major >= 20,
        detail=version or "not found",
        fix="install Node 20 or newer, for example: nvm install 20",
    )


def check_llama_server(probe: Probe) -> Finding:
    root = probe.home / ".local/opt/llama.cpp"
    found = (
        next((p for p in sorted(root.rglob("llama-server")) if p.is_file()), None) if root.is_dir() else None
    )
    archive = f"llama-{LLAMA_RELEASE}-bin-ubuntu-x64.tar.gz"
    return Finding(
        name="llama-server",
        ok=found is not None,
        detail=str(found) if found else f"not found under {root}",
        fix=(
            f"mkdir -p {root} && curl -L -o /tmp/{archive} "
            f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_RELEASE}/{archive} "
            f"&& tar -xzf /tmp/{archive} -C {root}"
        ),
    )


def check_model(probe: Probe) -> Finding:
    path = probe.home / ".local/share/flightdeck/models" / MODEL_FILE
    return Finding(
        name="local model",
        ok=path.is_file(),
        detail=str(path) if path.is_file() else f"{path} not found",
        fix=(
            f"mkdir -p {path.parent} && curl -L -o {path} "
            f"https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF/resolve/main/{MODEL_FILE}"
        ),
    )


def check_chromium(probe: Probe) -> Finding:
    cache = probe.home / ".cache/ms-playwright"
    found = sorted(cache.glob("chromium-*")) if cache.is_dir() else []
    return Finding(
        name="playwright chromium",
        ok=bool(found),
        detail=str(found[-1]) if found else f"not found under {cache}",
        fix="npx --prefix ui playwright install chromium",
    )


def check_salt(salt_file: Path) -> Finding:
    if not salt_file.is_file():
        return Finding(
            name="redaction salt",
            ok=False,
            detail=f"{salt_file} not found",
            fix=(
                f"mkdir -p {salt_file.parent} && "
                f"python3 -c 'import secrets; print(secrets.token_hex(32))' > {salt_file} "
                f"&& chmod 600 {salt_file}"
            ),
        )
    private = salt_file.stat().st_mode & 0o077 == 0
    return Finding(
        name="redaction salt",
        ok=private,
        detail=f"{salt_file}" + ("" if private else " is readable by other users"),
        fix=f"chmod 600 {salt_file}",
    )


def run_checks(probe: Probe, salt_file: Path) -> list[Finding]:
    machine: tuple[Callable[[Probe], Finding], ...] = (
        check_uv,
        check_python,
        check_node,
        check_llama_server,
        check_model,
        check_chromium,
    )
    return [*(check(probe) for check in machine), check_salt(salt_file)]


def _existing(path: Path) -> str | None:
    return str(path) if path.is_file() else None


def _major(version: str | None) -> int | None:
    if not version:
        return None
    head = version.lstrip("v").split(".", maxsplit=1)[0]
    return int(head) if head.isdigit() else None


__all__ = ["Finding", "Probe", "SystemProbe", "run_checks"]
