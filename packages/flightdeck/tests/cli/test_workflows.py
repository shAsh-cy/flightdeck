"""The GitHub files run commands that exist: the gate Action's own script runs here with a
stand-in for uv, and what it was asked to run goes through the real CLI parser."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from flightdeck.cli.main import build_parser
from flightdeck.contracts.exit_codes import ExitCode

REPO = Path(__file__).resolve().parents[4]
WORKFLOWS = REPO / ".github" / "workflows"
ACTION = REPO / ".github" / "actions" / "flightdeck-gate" / "action.yml"
FAKE_UV = """#!/bin/sh
for arg in "$@"; do printf '%s\\n' "$arg" >> "$UV_LOG"; done
echo '{}'
exit "$UV_EXIT"
"""


def load(path: Path) -> dict[str, object]:
    document = yaml.safe_load(path.read_text())
    assert isinstance(document, dict)
    return document


def gate_step() -> tuple[str, dict[str, str]]:
    """The Action's gate script and its environment with every input at its default."""
    action = load(ACTION)
    [step] = [s for s in action["runs"]["steps"] if s.get("id") == "gate"]  # type: ignore[index]
    env = {}
    for name, expression in step["env"].items():
        match = re.search(r"inputs\.([a-z-]+)", expression)
        assert match, expression
        env[name] = str(action["inputs"][match.group(1)]["default"])  # type: ignore[index]
    return step["run"], env


def run_gate_step(tmp_path: Path, exit_code: int, **inputs: str) -> tuple[int, str, list[str], str]:
    """(exit code, job log, the arguments uv got, the decision output)."""
    script, env = gate_step()
    fake = tmp_path / "bin" / "uv"
    fake.parent.mkdir()
    fake.write_text(FAKE_UV)
    fake.chmod(0o755)
    log, output = tmp_path / "uv.log", tmp_path / "output"
    env |= {"PATH": f"{fake.parent}{os.pathsep}{os.environ['PATH']}", "UV_LOG": str(log)}
    env |= {"UV_EXIT": str(exit_code), "RUNNER_TEMP": str(tmp_path), "GITHUB_OUTPUT": str(output)}
    # The flags GitHub runs `shell: bash` with.
    argv = ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script]
    done = subprocess.run(argv, env=env | inputs, capture_output=True, text=True, check=False)
    assert output.exists(), done.stderr
    return done.returncode, done.stdout, log.read_text().splitlines(), output.read_text().strip()


pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in for uv is a shell script")


@pytest.mark.parametrize(
    ("exit_code", "job", "decision"),
    [
        (ExitCode.OK, 0, "pass"),
        (ExitCode.REGRESSION, 1, "regression"),
        (ExitCode.INCONCLUSIVE, 0, "inconclusive"),
        (ExitCode.ERROR, 1, "error"),
        (ExitCode.USAGE, 1, "error"),
    ],
)
def test_the_action_maps_every_exit_code(tmp_path: Path, exit_code: int, job: int, decision: str) -> None:
    code, log, _, output = run_gate_step(tmp_path, int(exit_code))
    assert (code, output) == (job, f"decision={decision}")
    assert ("::notice" in log) == (decision == "inconclusive")


def test_the_action_runs_a_command_the_cli_accepts(tmp_path: Path) -> None:
    _, _, argv, _ = run_gate_step(tmp_path, 0, MODEL="org/model $(id)")
    assert argv[:3] == ["run", "--frozen", "flightdeck"]
    parsed = build_parser().parse_args(argv[3:])
    assert (parsed.command, parsed.baseline, parsed.candidate) == ("gate", "loop", "loop")
    assert (parsed.strategy, parsed.provider, parsed.json) == ("sequential-impact", "simulated", True)
    assert parsed.model == "org/model $(id)", "an input is data, never script text"
    script, _ = gate_step()
    assert "${{" not in script


def test_the_action_takes_the_keys_its_providers_name() -> None:
    config = (REPO / "flightdeck.toml").read_text()
    _, env = gate_step()
    assert set(re.findall(r'api_key_env = "(\w+)"', config)) <= set(env)


def test_workflow_flightdeck_commands_parse() -> None:
    commands = [
        line.split("flightdeck ", 1)[1]
        for path in sorted(WORKFLOWS.glob("*.yml"))
        for line in path.read_text().splitlines()
        if "run --frozen flightdeck " in line
    ]
    assert commands
    for command in commands:
        assert build_parser().parse_args(command.split()).command == command.split()[0]


def test_jobs_that_build_the_ui_fetch_the_whole_history() -> None:
    """vite.config.ts and the report ask git for the last commit that changed results/."""
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for name, job in load(path)["jobs"].items():  # type: ignore[attr-defined]
            runs = " ".join(str(step.get("run", "")) for step in job["steps"])
            if not re.search(r"make (setup|check|full)|npm run build|flightdeck report", runs):
                continue
            [checkout] = [s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout@")]
            assert checkout["with"]["fetch-depth"] == 0, f"{path.name}: {json.dumps(name)}"


def test_pages_deploys_the_committed_data_with_minimal_permissions() -> None:
    pages = load(WORKFLOWS / "pages.yml")
    assert pages["permissions"] == {"contents": "read"}
    jobs = pages["jobs"]
    assert isinstance(jobs, dict)
    assert jobs["deploy"]["permissions"] == {"pages": "write", "id-token": "write"}
    runs = [str(step.get("run", "")) for step in jobs["build"]["steps"]]
    assert "python3 scripts/sync_site_data.py" in runs
    assert not any("report" in run for run in runs)
