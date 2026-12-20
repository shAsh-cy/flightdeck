"""A temporary repository that runs the real components: the subjects suite, the
simulated provider, the cassette store, the fault stages and the gateway.

The gate is narrowed in its flightdeck.toml (plan clean, one trial per key) so a
whole gate run takes seconds; everything else is the repository's configuration.
"""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Sequence
from pathlib import Path

from flightdeck.cli import compose
from flightdeck.contracts.cassette import Mode
from flightdeck.runner.batch import Batch
from flightdeck.runner.plan import grid
from flightdeck.runner.store import NewRun, RunKind

REPO = Path(__file__).resolve().parents[4]
README = "# Test\n\n<!-- RESULTS:BEGIN -->\n<!-- RESULTS:END -->\n"
NARROW_GATE = """[gate]
alpha = 0.05
beta = 0.20
min_effect = 0.20
reference_success = 0.80
budget_trials = 60
fixed_n = 1
fault_plans = ["clean"]
seed = 20261219
trials_per_key = 1
"""


def make_repo(root: Path, salt: Path) -> Path:
    """flightdeck.toml, README.md and the real fault plans under ``root``. Returns the config."""
    root.mkdir(parents=True, exist_ok=True)
    text = (REPO / "flightdeck.toml").read_text()
    text = text.replace('fault_plans = "faultplans"', f'fault_plans = "{REPO / "faultplans"}"')
    # The salt must live outside the repository the config sits in.
    text = text.replace('salt_file = "~/.config/flightdeck/redaction-salt"', f'salt_file = "{salt}"')
    start = text.index("[gate]")
    end = text.index("[retention]")
    text = text[:start] + NARROW_GATE + "\n" + text[end:]
    config = root / "flightdeck.toml"
    config.write_text(text)
    (root / "README.md").write_text(README)
    return config


def copy_subjects(root: Path) -> None:
    """The mutant runner patches a copy of ``<repo>/subjects``."""
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")
    shutil.copytree(REPO / "subjects", root / "subjects", ignore=ignore)


def record_baseline(config: Path, tasks: Sequence[str] | None, plans: Sequence[str], trials: int) -> str:
    """Record ``tasks`` (all when None) x ``plans`` x ``trials`` into the sim corpus as a
    baseline run, the way ``record --all`` does for the full corpus. Returns the run id."""
    asm = compose.assemble(compose.Request(config_path=config, provider="simulated", workers=4))
    with asm.store:
        chosen = sorted(asm.factory.tasks) if tasks is None else list(tasks)
        run = asm.store.create_run(
            NewRun(
                suite=asm.config.project.suite,
                kind=RunKind.RECORD,
                agent=asm.factory.agent_id,
                model=asm.factory.model,
                provider=asm.factory.provider,
                simulated=True,
                config={"command": "record", "corpus": "sim", "scope": "test"},
            )
        )
        specs = [asm.factory.spec(run.run_id, key, Mode.RECORD) for key in grid(chosen, plans, trials)]
        asyncio.run(Batch(asm.store, asm.harness, run.run_id).execute(specs))
        asm.store.mark_baseline(run.run_id)
        return run.run_id
