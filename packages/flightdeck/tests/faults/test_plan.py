"""Fault plan loading: size limit, TOML and struct errors, per-operator parameter checks, hash."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from flightdeck.contracts.errors import ConfigError, InputLimitError
from flightdeck.contracts.faultplan import ModelOperator, ToolOperator
from flightdeck.faults.params import OPERATOR_SPECS, int_param, mapping_param, operator_spec
from flightdeck.faults.plan import MAX_PLAN_BYTES, load_plan, parse_plan
from flightdeck_core.types import Channel, InjectedFault

ROOT = Path(__file__).resolve().parents[4]
PLANS = ROOT / "faultplans"


def plan_text(channel: str, operator: str, params: str = "", extra: str = "") -> bytes:
    text = f'id = "p"\n[[rules]]\nchannel = "{channel}"\noperator = "{operator}"\nprobability = 0.5\n'
    if params:
        text += f"params = {params}\n"
    return (text + extra).encode()


def test_specs_cover_exactly_the_contract_operators() -> None:
    tool = {name for channel, name in OPERATOR_SPECS if channel is Channel.TOOL}
    model = {name for channel, name in OPERATOR_SPECS if channel is Channel.MODEL}
    assert tool == {op.value for op in ToolOperator}
    assert model == {op.value for op in ModelOperator}


def test_load_plan_reads_file_and_hashes(tmp_path: Path) -> None:
    path = tmp_path / "p.toml"
    path.write_bytes(plan_text("tool", "truncate", '{ mode = "bytes", keep_fraction = 0.25 }'))
    loaded = load_plan(path)
    assert loaded.plan.rules[0].params == {"mode": "bytes", "keep_fraction": 0.25}
    assert len(loaded.plan_hash) == 64
    assert loaded.plan_hash == parse_plan(path.read_bytes()).plan_hash


def test_hash_changes_with_any_field() -> None:
    base = parse_plan(plan_text("tool", "latency")).plan_hash
    assert parse_plan(plan_text("tool", "latency", "{ min_ms = 5 }")).plan_hash != base
    assert parse_plan(plan_text("tool", "latency", extra='target = "x"\n')).plan_hash != base


def test_hash_ignores_toml_formatting() -> None:
    a = parse_plan(b'id = "p"\n[[rules]]\nchannel = "tool"\noperator = "latency"\nprobability = 0.5\n')
    b = parse_plan(b'id="p"\nrules=[{probability=0.5, operator="latency", channel="tool"}]\n')
    assert a.plan_hash == b.plan_hash


def test_oversized_plan_is_an_input_limit_error(tmp_path: Path) -> None:
    path = tmp_path / "big.toml"
    path.write_bytes(b'id = "p"\n' + b"#" * MAX_PLAN_BYTES)
    with pytest.raises(InputLimitError):
        load_plan(path)


def test_missing_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_plan(tmp_path / "absent.toml")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"id = ", "not valid TOML"),
        (b"\xff\xfe", "not valid TOML"),
        (b'id = "p"\nsurprise = 1\n', "surprise"),
        (b'id = "p"\n[[rules]]\nchannel = "radio"\noperator = "x"\nprobability = 0.1\n', "channel"),
        (b'id = "p"\n[[rules]]\nchannel = "tool"\noperator = "latency"\nprobability = nan\n', "probability"),
    ],
)
def test_malformed_plans_are_config_errors(data: bytes, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        parse_plan(data)


@pytest.mark.parametrize(
    ("channel", "operator", "params", "message"),
    [
        ("tool", "length_cutoff", "", "does not exist on the tool channel"),
        ("model", "truncate", "", "does not exist on the model channel"),
        ("tool", "no_such_operator", "", "does not exist"),
        ("tool", "latency", "{ jitter = 1 }", "no parameter 'jitter'"),
        ("tool", "server_error", "{ code = 1 }", "no parameter 'code'"),
        ("tool", "timeout_before_commit", "{ timeout_ms = true }", "integer"),
        ("tool", "timeout_before_commit", '{ timeout_ms = "1" }', "integer"),
        ("tool", "timeout_after_commit", "{ timeout_ms = -1 }", r"\[0, "),
        ("tool", "rate_limit", "{ retry_after_s = 0 }", "finite number"),
        ("tool", "rate_limit", "{ retry_after_s = inf }", "finite number"),
        ("tool", "rate_limit", '{ retry_after_s = "2" }', "number"),
        ("tool", "malformed", '{ mode = "garbled" }', "one of"),
        ("tool", "truncate", "{ keep_fraction = 1.0 }", "finite number"),
        ("tool", "drop_cursor", "{ mode = 1 }", "one of"),
        ("tool", "schema_drift", "{}", "non-empty renames or retype"),
        ("tool", "schema_drift", "{ renames = [1] }", "table of strings"),
        ("tool", "schema_drift", "{ renames = { a = 1 } }", "non-empty strings"),
        ("tool", "schema_drift", '{ renames = { a = "" } }', "non-empty strings"),
        ("tool", "schema_drift", '{ retype = { a = "integer" } }', "must map to one of"),
        ("tool", "stale_read", "{ n = 0 }", r"\[1, "),
        ("tool", "latency", "{ min_ms = 50, max_ms = 10 }", "min_ms must not exceed max_ms"),
        ("model", "server_error", "{ status = 502 }", "one of"),
        ("model", "server_error", "{ status = 500.0 }", "one of"),
        ("model", "length_cutoff", "{ keep_fraction = -0.1 }", "finite number"),
    ],
)
def test_parameter_validation(channel: str, operator: str, params: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message) as info:
        parse_plan(plan_text(channel, operator, params))
    assert "rule 0" in str(info.value)


@pytest.mark.parametrize(
    ("channel", "operator", "params"),
    [
        ("tool", "schema_drift", '{ retype = { price_minor = "string" } }'),
        ("tool", "latency", "{ min_ms = 10, max_ms = 10 }"),
        ("tool", "rate_limit", "{ retry_after_s = 2 }"),
        ("model", "server_error", "{ status = 503 }"),
        ("model", "malformed_tool_call", ""),
    ],
)
def test_valid_parameters_load(channel: str, operator: str, params: str) -> None:
    assert parse_plan(plan_text(channel, operator, params)).plan.rules[0].operator == operator


def test_getters_apply_defaults_and_recheck_values() -> None:
    fault = InjectedFault(operator="timeout_before_commit", channel=Channel.TOOL, target="t")
    assert int_param(fault, "timeout_ms") == 30_000
    drift = InjectedFault(operator="schema_drift", channel=Channel.TOOL, target="t")
    assert mapping_param(drift, "renames") == {}
    bad = InjectedFault(operator="stale_read", channel=Channel.TOOL, target="t", params={"n": math.pi})
    with pytest.raises(ConfigError):
        int_param(bad, "n")
    with pytest.raises(ConfigError, match="no parameter"):
        int_param(fault, "n")


def test_operator_spec_rejects_cross_channel_names() -> None:
    assert operator_spec(Channel.MODEL, "timeout").name == "timeout"
    with pytest.raises(ConfigError):
        operator_spec(Channel.TOOL, "timeout")


def test_every_repository_plan_loads() -> None:
    names = sorted(path.stem for path in PLANS.glob("*.toml"))
    expected = {"clean", "mixed-10", "mixed-30"}
    expected |= {f"tool-{op.value}-30" for op in ToolOperator}
    expected |= {f"model-{op.value}-30" for op in ModelOperator}
    assert set(names) == expected
    for name in names:
        loaded = load_plan(PLANS / f"{name}.toml")
        assert loaded.plan.id == name
    assert load_plan(PLANS / "clean.toml").plan.rules == ()


def test_a_deeply_nested_plan_is_an_input_limit_not_a_crash() -> None:
    plan = ("x = " + "[" * 5000 + "]" * 5000 + "\n").encode()
    with pytest.raises(InputLimitError, match="nests too deeply"):
        parse_plan(plan)
