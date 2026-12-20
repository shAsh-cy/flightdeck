"""Loading and validating fault plans (TOML, flightdeck.contracts.faultplan)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import msgspec

from flightdeck.canonical.hashing import hash_value
from flightdeck.contracts.errors import ConfigError, InputLimitError
from flightdeck.contracts.faultplan import FaultPlan
from flightdeck.faults.params import operator_spec

__all__ = ["MAX_PLAN_BYTES", "LoadedPlan", "load_plan", "parse_plan", "validate_plan"]

MAX_PLAN_BYTES: Final = 64 * 1024
"""Plans are small hand-written files; anything larger is a mistake or hostile input."""


@dataclass(frozen=True, slots=True)
class LoadedPlan:
    plan: FaultPlan
    plan_hash: str
    """sha256 hex of the canonical JSON of the plan's builtins, defaults included."""


def load_plan(path: Path) -> LoadedPlan:
    """Read, parse and validate the plan at ``path``.

    Raises InputLimitError if the file is over MAX_PLAN_BYTES and ConfigError for
    anything else wrong with it.
    """
    try:
        with path.open("rb") as handle:
            # Read one byte past the limit so an oversized file is detected without
            # trusting a stat that could race with a writer.
            data = handle.read(MAX_PLAN_BYTES + 1)
    except OSError as exc:
        raise ConfigError(f"cannot read fault plan {path}: {exc}") from exc
    return parse_plan(data, source=str(path))


def parse_plan(data: bytes, source: str = "<plan>") -> LoadedPlan:
    """Parse and validate plan bytes. See load_plan for the errors raised."""
    if len(data) > MAX_PLAN_BYTES:
        raise InputLimitError(f"fault plan {source} is larger than {MAX_PLAN_BYTES} bytes")
    try:
        raw = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"fault plan {source} is not valid TOML: {exc}") from exc
    except RecursionError:
        raise InputLimitError(f"fault plan {source} nests too deeply") from None
    try:
        plan = msgspec.convert(raw, FaultPlan)
    except msgspec.ValidationError as exc:
        raise ConfigError(f"fault plan {source}: {exc}") from exc
    validate_plan(plan, source)
    return LoadedPlan(plan=plan, plan_hash=hash_value(msgspec.to_builtins(plan)))


def validate_plan(plan: FaultPlan, source: str = "<plan>") -> None:
    """Check every rule's operator against its channel and its parameters against the operator."""
    for index, rule in enumerate(plan.rules):
        try:
            operator_spec(rule.channel, rule.operator).validate(rule.params)
        except ConfigError as exc:
            raise ConfigError(f"fault plan {source}, rule {index}: {exc}") from exc
