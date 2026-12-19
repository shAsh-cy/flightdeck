"""Operator parameters: names, types, defaults and which channel each operator belongs to.

Plans are validated against these specs when they load, and operators read their
parameters through the typed getters below, so a default lives in exactly one place.
docs/FAULTS.md is the reference for what each parameter means.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Protocol

from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.faultplan import ModelOperator, ToolOperator
from flightdeck_core.types import Channel, InjectedFault

__all__ = [
    "OPERATOR_SPECS",
    "OperatorSpec",
    "float_param",
    "int_param",
    "mapping_param",
    "operator_spec",
    "str_param",
]


class ParamSpec(Protocol):
    """One parameter of one operator."""

    @property
    def default(self) -> object: ...

    def check(self, name: str, value: object) -> None:
        """Raise ConfigError if ``value`` is not acceptable for this parameter."""
        ...


@dataclass(frozen=True, slots=True)
class IntParam:
    default: int
    minimum: int
    maximum: int

    def check(self, name: str, value: object) -> None:
        # bool is a subclass of int; TOML true must not pass as 1.
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"parameter {name!r} must be an integer")
        if not self.minimum <= value <= self.maximum:
            raise ConfigError(f"parameter {name!r} must be in [{self.minimum}, {self.maximum}]")


@dataclass(frozen=True, slots=True)
class NumberParam:
    default: float
    minimum: float
    maximum: float

    def check(self, name: str, value: object) -> None:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ConfigError(f"parameter {name!r} must be a number")
        # TOML allows nan and inf, which have no canonical JSON form for the plan hash.
        if not math.isfinite(value) or not self.minimum <= value <= self.maximum:
            raise ConfigError(
                f"parameter {name!r} must be a finite number in [{self.minimum}, {self.maximum}]"
            )


@dataclass(frozen=True, slots=True)
class ChoiceParam:
    default: str | int
    choices: tuple[str | int, ...]

    def check(self, name: str, value: object) -> None:
        # The type check keeps 500.0 from passing as the status 500.
        if type(value) is not type(self.default) or value not in self.choices:
            raise ConfigError(f"parameter {name!r} must be one of {list(self.choices)}")


@dataclass(frozen=True, slots=True)
class MappingParam:
    """A table of field name to string. ``values`` restricts the strings when given."""

    values: tuple[str, ...] = ()

    @property
    def default(self) -> object:
        return {}

    def check(self, name: str, value: object) -> None:
        if not isinstance(value, dict):
            raise ConfigError(f"parameter {name!r} must be a table of strings")
        for key, item in value.items():
            if not isinstance(item, str) or not key or not item:
                raise ConfigError(f"parameter {name!r} must map non-empty names to non-empty strings")
            if self.values and item not in self.values:
                raise ConfigError(f"parameter {name!r}: {key!r} must map to one of {list(self.values)}")


type CrossCheck = Callable[[Mapping[str, object]], None]


def _no_cross_check(params: Mapping[str, object]) -> None:
    del params


@dataclass(frozen=True, slots=True)
class OperatorSpec:
    channel: Channel
    name: str
    params: Mapping[str, ParamSpec]
    cross_check: CrossCheck = _no_cross_check
    """Checks that involve more than one parameter."""

    def validate(self, params: Mapping[str, object]) -> None:
        for name, value in params.items():
            spec = self.params.get(name)
            if spec is None:
                raise ConfigError(f"operator {self.name!r} has no parameter {name!r}")
            spec.check(name, value)
        self.cross_check(params)


def _latency(params: Mapping[str, object]) -> None:
    low = params.get("min_ms", LATENCY_MIN.default)
    high = params.get("max_ms", LATENCY_MAX.default)
    if isinstance(low, int) and isinstance(high, int) and low > high:
        raise ConfigError("latency: min_ms must not exceed max_ms")


def _drift_not_empty(params: Mapping[str, object]) -> None:
    if not params.get("renames") and not params.get("retype"):
        raise ConfigError("schema_drift needs a non-empty renames or retype table")


TIMEOUT_MS: Final = IntParam(default=30_000, minimum=0, maximum=3_600_000)
RETRY_AFTER_S: Final = NumberParam(default=1.0, minimum=0.001, maximum=3600.0)
LATENCY_MIN: Final = IntParam(default=100, minimum=0, maximum=3_600_000)
LATENCY_MAX: Final = IntParam(default=2_000, minimum=0, maximum=3_600_000)
KEEP_FRACTION: Final = NumberParam(default=0.5, minimum=0.0, maximum=0.99)
RETYPE_TARGETS: Final = ("string", "null")
MALFORMED_MODES: Final = ("invalid_json", "wrong_types")


def _spec(
    channel: Channel, name: str, params: Mapping[str, ParamSpec], cross: CrossCheck = _no_cross_check
) -> tuple[tuple[Channel, str], OperatorSpec]:
    return (channel, name), OperatorSpec(channel, name, MappingProxyType(dict(params)), cross)


_TOOL: Final = Channel.TOOL
_MODEL: Final = Channel.MODEL

OPERATOR_SPECS: Final[Mapping[tuple[Channel, str], OperatorSpec]] = MappingProxyType(
    dict(
        [
            _spec(_TOOL, ToolOperator.TIMEOUT_BEFORE_COMMIT, {"timeout_ms": TIMEOUT_MS}),
            _spec(_TOOL, ToolOperator.TIMEOUT_AFTER_COMMIT, {"timeout_ms": TIMEOUT_MS}),
            _spec(_TOOL, ToolOperator.RATE_LIMIT, {"retry_after_s": RETRY_AFTER_S}),
            _spec(_TOOL, ToolOperator.SERVER_ERROR, {}),
            _spec(
                _TOOL,
                ToolOperator.MALFORMED,
                {"mode": ChoiceParam("invalid_json", MALFORMED_MODES)},
            ),
            _spec(
                _TOOL,
                ToolOperator.TRUNCATE,
                {"mode": ChoiceParam("items", ("items", "bytes")), "keep_fraction": KEEP_FRACTION},
            ),
            _spec(_TOOL, ToolOperator.DROP_CURSOR, {"mode": ChoiceParam("remove", ("remove", "repeat"))}),
            _spec(
                _TOOL,
                ToolOperator.SCHEMA_DRIFT,
                {"renames": MappingParam(), "retype": MappingParam(RETYPE_TARGETS)},
                _drift_not_empty,
            ),
            _spec(_TOOL, ToolOperator.STALE_READ, {"n": IntParam(default=1, minimum=1, maximum=1000)}),
            _spec(_TOOL, ToolOperator.LATENCY, {"min_ms": LATENCY_MIN, "max_ms": LATENCY_MAX}, _latency),
            _spec(_MODEL, ModelOperator.RATE_LIMIT, {"retry_after_s": RETRY_AFTER_S}),
            _spec(_MODEL, ModelOperator.SERVER_ERROR, {"status": ChoiceParam(500, (500, 503))}),
            _spec(_MODEL, ModelOperator.TIMEOUT, {"timeout_ms": TIMEOUT_MS}),
            _spec(_MODEL, ModelOperator.LENGTH_CUTOFF, {"keep_fraction": KEEP_FRACTION}),
            _spec(_MODEL, ModelOperator.MALFORMED_TOOL_CALL, {}),
        ]
    )
)


def operator_spec(channel: Channel, operator: str) -> OperatorSpec:
    """The spec of ``operator`` on ``channel``. ConfigError if it does not belong there."""
    spec = OPERATOR_SPECS.get((channel, operator))
    if spec is None:
        raise ConfigError(f"operator {operator!r} does not exist on the {channel.value} channel")
    return spec


def _value(fault: InjectedFault, name: str) -> object:
    spec = operator_spec(fault.channel, fault.operator)
    param = spec.params.get(name)
    if param is None:
        raise ConfigError(f"operator {fault.operator!r} has no parameter {name!r}")
    value = fault.params.get(name, param.default)
    # Faults can also arrive from a recorded cassette, so values are checked on read too.
    param.check(name, value)
    return value


def int_param(fault: InjectedFault, name: str) -> int:
    value = _value(fault, name)
    assert isinstance(value, int)  # guaranteed by the spec check
    return value


def float_param(fault: InjectedFault, name: str) -> float:
    value = _value(fault, name)
    assert isinstance(value, int | float)  # guaranteed by the spec check
    return float(value)


def str_param(fault: InjectedFault, name: str) -> str:
    return str(_value(fault, name))


def mapping_param(fault: InjectedFault, name: str) -> dict[str, str]:
    value = _value(fault, name)
    assert isinstance(value, dict)  # guaranteed by the spec check
    return {str(key): str(item) for key, item in value.items()}
