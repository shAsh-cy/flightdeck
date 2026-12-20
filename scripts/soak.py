"""Soak run: replay the corpus many times in one process, drive many faulted tool calls
through the stdio proxy, then collect garbage, and check that nothing grows or leaks.

Runs in a temporary copy of the project (configuration, fault plans and the recorded
corpus), so the run store, cassettes and results of the repository are not touched.
Writes one JSON document to ``--out`` and exits 1 if a check fails.

    uv run python scripts/soak.py --rounds 20 --tool-calls 10000 --out results/soak.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import httpx
from mcp import Client, MCPError, StdioServerParameters

REPO: Final = Path(__file__).resolve().parents[1]
FLIGHTDECK: Final = str(Path(sys.executable).parent / "flightdeck")
CORPUS: Final = "sim"
TOOL_TASK: Final = "refunds-01"
TOOL_PLAN: Final = "mixed-30"
SAMPLE_EVERY: Final = 500
FINAL_STATUS: Final = b'{"status": "done", "summary": "soak"}'
GROWTH_LIMIT: Final = 0.10
"""Resident memory may grow at most this fraction from the end of the first quarter of a
phase to its end. The first quarter is warm-up: caches, imports and pools fill there."""
_PROXY_VARIABLES: Final = frozenset({"http_proxy", "https_proxy", "all_proxy", "no_proxy"})


@dataclass(frozen=True, slots=True)
class Sample:
    at: int
    rss_kib: int
    fds: int
    threads: int

    def doc(self) -> dict[str, int]:
        return {"at": self.at, "rss_kib": self.rss_kib, "fds": self.fds, "threads": self.threads}


def sample(pid: int, at: int) -> Sample:
    status = Path(f"/proc/{pid}/status").read_text().splitlines()
    fields = dict(line.split(":", 1) for line in status if ":" in line)
    return Sample(
        at=at,
        rss_kib=int(fields["VmRSS"].split()[0]),
        fds=sum(1 for _ in Path(f"/proc/{pid}/fd").iterdir()),
        threads=int(fields["Threads"].strip()),
    )


def children(pid: int) -> list[int]:
    """Live child processes of ``pid`` (zombies included: they are a leak too)."""
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                stat = (entry / "stat").read_text()
            except OSError:
                continue
            if int(stat.rsplit(")", 1)[1].split()[1]) == pid:
                found.append(int(entry.name))
    return found


def stable(samples: Sequence[Sample]) -> dict[str, object]:
    """Growth of memory, descriptors and threads after the warm-up quarter."""
    warm = samples[max(0, len(samples) // 4 - 1)]
    last = samples[-1]
    growth = (last.rss_kib - warm.rss_kib) / warm.rss_kib
    return {
        "rss_growth_after_warmup": round(growth, 4),
        "fd_growth_after_warmup": last.fds - warm.fds,
        "thread_growth_after_warmup": last.threads - warm.threads,
        "ok": growth <= GROWTH_LIMIT and last.fds <= warm.fds and last.threads <= warm.threads,
    }


def make_project(root: Path) -> Path:
    project = root / "project"
    shutil.copytree(REPO / "faultplans", project / "faultplans")
    shutil.copytree(REPO / "cassettes" / CORPUS, project / "cassettes" / CORPUS)
    text = (REPO / "flightdeck.toml").read_text()
    salt = 'salt_file = "~/.config/flightdeck/redaction-salt"'
    if salt not in text:
        raise SystemExit("flightdeck.toml no longer names the default salt file")
    (project / "flightdeck.toml").write_text(text.replace(salt, f'salt_file = "{root / "salt"}"'))
    return project


# ---------------------------------------------------------------- phase 1: replay


def replay_rounds(project: Path, rounds: int) -> dict[str, object]:
    """``rounds`` strict replays of the corpus in this process: one assembly and one
    event loop for all of them, as a long-lived gate process would hold."""
    from flightdeck.cli import compose  # noqa: PLC0415 - imported after the project exists

    request = compose.Request(config_path=project / "flightdeck.toml", provider="simulated", corpus=CORPUS)
    asm = compose.assemble(request)
    with asm.store:
        per_round, samples = asyncio.run(_replay_all(asm, rounds))
    exact = all(r["matched"] == r["replayed"] and r["model_tokens"] == 0 for r in per_round)
    return {
        "rounds": per_round,
        "samples": [s.doc() for s in samples],
        "every_round_exact": exact,
        "child_processes_after": len(children(os.getpid())),
        "resources": stable(samples[1:]),
    }


async def _replay_all(
    asm: Any, rounds: int
) -> tuple[list[dict[str, object]], list[Sample]]:  # Any: compose.Assembly
    from flightdeck.runner.fidelity import FidelityContext, replay_corpus  # noqa: PLC0415
    from flightdeck.runner.store import NewRun, RunKind  # noqa: PLC0415

    context = FidelityContext(cassette_dir="cassettes", simulated=True, command="soak")
    factory = asm.factory
    per_round: list[dict[str, object]] = []
    samples = [sample(os.getpid(), 0)]
    for index in range(1, rounds + 1):
        run = asm.store.create_run(
            NewRun(suite=asm.config.project.suite, kind=RunKind.RUN, agent=factory.agent_id,
                   model=factory.model, provider=factory.provider, simulated=factory.simulated,
                   config={"command": "soak-replay", "round": index})
        )  # fmt: skip
        started = time.monotonic()
        report = await replay_corpus(asm.store, asm.harness, asm.cassettes, factory, run.run_id, context)
        per_round.append({
            "round": index, "replayed": report.replayed, "matched": report.matched,
            "model_tokens": report.model_tokens, "tool_side_effects": report.tool_side_effects,
            "seconds": round(time.monotonic() - started, 1),
        })  # fmt: skip
        samples.append(sample(os.getpid(), index))
        print(f"replay round {index}: {report.matched}/{report.replayed} matched", file=sys.stderr)
    return per_round, samples


# ---------------------------------------------------------------- phase 2: tool calls


def clean_env() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if name.lower() not in _PROXY_VARIABLES}


def start_gateway(project: Path, logs: Path) -> tuple[subprocess.Popen[bytes], dict[str, object]]:
    argv = [FLIGHTDECK, "--config", str(project / "flightdeck.toml"), "gateway", "--json",
            "--task", TOOL_TASK, "--plan", TOOL_PLAN, "--corpus", "soak"]  # fmt: skip
    gateway = subprocess.Popen(
        argv, cwd=project, env=clean_env(), stdout=subprocess.PIPE,
        stderr=(logs / "gateway.err").open("wb"), start_new_session=True,
    )  # fmt: skip
    assert gateway.stdout is not None
    doc = json.loads(gateway.stdout.readline())
    return gateway, doc


async def drive(project: Path, doc: dict[str, object], calls: int, gateway_pid: int) -> dict[str, object]:
    state = Path(str(doc["state"]))
    server = [sys.executable, "-m", "flightdeck_subjects.servers.refunds", "--state", str(state)]
    proxy = ["--config", str(project / "flightdeck.toml"), "proxy", "--hub", str(doc["hub"]),
             "--token", str(doc["token"]), "--", *server]  # fmt: skip
    outcomes = {"ok": 0, "tool_error": 0, "protocol_error": 0}
    gateway_samples: list[Sample] = []
    proxy_samples: list[Sample] = []
    params = StdioServerParameters(command=FLIGHTDECK, args=proxy, env=clean_env(), cwd=str(project))
    async with Client(params) as client:
        proxy_pid = await asyncio.to_thread(_proxy_pid)
        for index in range(calls):
            name, arguments = _call(index)
            try:
                result = await client.call_tool(name, arguments)
                outcomes["tool_error" if result.is_error else "ok"] += 1
            except MCPError:
                outcomes["protocol_error"] += 1
            if (index + 1) % SAMPLE_EVERY == 0:
                gateway_samples.append(sample(gateway_pid, index + 1))
                proxy_samples.append(sample(proxy_pid, index + 1))
                print(f"tool calls: {index + 1}", file=sys.stderr)
    return {
        "calls": calls,
        "outcomes": outcomes,
        "gateway": {"samples": [s.doc() for s in gateway_samples], "resources": stable(gateway_samples)},
        "proxy": {"samples": [s.doc() for s in proxy_samples], "resources": stable(proxy_samples)},
        "proxy_pid": proxy_pid,
    }


def _proxy_pid() -> int:
    """The proxy the client just started, a child of this process."""
    return next(p for p in children(os.getpid()) if "proxy" in Path(f"/proc/{p}/cmdline").read_text())


def _call(index: int) -> tuple[str, dict[str, object]]:
    """Mostly distinct reads, so most calls are first attempts the fault plan can draw on
    (a repeated identical request is a retry, which is never faulted); a repeated read
    every third call and a refund every 50 calls, so retries and writes happen too."""
    order = f"O-{1001 + index % 5}"
    if index % 50 == 49:
        return "issue_refund", {"order_id": order, "amount_minor": 100, "idempotency_key": f"soak-{index}"}
    if index % 3 == 0:
        return "list_refunds", {"order_id": order}
    return "lookup_order", {"order_id": f"O-{100_000 + index}"}


def tool_calls(project: Path, logs: Path, calls: int) -> dict[str, object]:
    gateway, doc = start_gateway(project, logs)
    try:
        report = asyncio.run(drive(project, doc, calls, gateway.pid))
        finish = httpx.post(
            f"{doc['hub']}/hub/{doc['token']}/finish", content=FINAL_STATUS, timeout=300, trust_env=False
        )
        report["finish"] = {"status": finish.status_code, "result": finish.json()}
        # Relative to the temporary project: its absolute path is machine-local noise.
        report["cassette"] = Path(str(doc["cassette"])).relative_to(project).as_posix()
    finally:
        gateway.send_signal(signal.SIGINT)
        report_code = gateway.wait(60)
    deadline = time.monotonic() + 10
    while Path(f"/proc/{report['proxy_pid']}").exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    report["gateway_exit"] = report_code
    report["proxy_exited"] = not Path(f"/proc/{report['proxy_pid']}").exists()
    return report


# ---------------------------------------------------------------- phase 3: gc


def collect(project: Path, keep: int) -> dict[str, object]:
    """``flightdeck gc --keep KEEP``: afterwards at most KEEP runs per suite plus the
    baseline run remain, and no trial is left without its run."""
    argv = [FLIGHTDECK, "--config", str(project / "flightdeck.toml"), "gc", "--keep", str(keep), "--json"]
    done = subprocess.run(argv, cwd=project, capture_output=True, text=True, check=False, env=clean_env())
    import sqlite3  # noqa: PLC0415

    db = sqlite3.connect(project / ".flightdeck-local" / "runs.sqlite")
    runs = db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    orphans = db.execute(
        "SELECT COUNT(*) FROM trials WHERE run_id NOT IN (SELECT run_id FROM runs)"
    ).fetchone()[0]
    db.close()
    return {
        "exit": done.returncode,
        "result": json.loads(done.stdout),
        "runs_left": runs,
        "orphan_trials": orphans,
        "ok": done.returncode == 0 and int(runs) <= keep + 1 and int(orphans) == 0,
    }


def _flags(args: argparse.Namespace) -> list[tuple[str, object]]:
    return [("rounds", args.rounds), ("tool-calls", args.tool_calls), ("keep", args.keep)]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--tool-calls", type=int, default=10_000)
    parser.add_argument("--keep", type=int, default=5, help="runs per suite kept by gc in the soak project")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="flightdeck-soak-") as tmp:
        project = make_project(Path(tmp))
        logs = Path(tmp) / "logs"
        logs.mkdir()
        replay = replay_rounds(project, int(args.rounds))
        tools = tool_calls(project, logs, int(args.tool_calls))
        gc = collect(project, int(args.keep))
    checks = {
        "replay_exact_every_round": replay["every_round_exact"],
        "replay_resources_stable": replay["resources"]["ok"],  # type: ignore[index]
        "replay_no_child_processes_left": replay["child_processes_after"] == 0,
        "tool_calls_all_answered": sum(tools["outcomes"].values()) == int(args.tool_calls),  # type: ignore[attr-defined]
        "gateway_resources_stable": tools["gateway"]["resources"]["ok"],  # type: ignore[index]
        "proxy_resources_stable": tools["proxy"]["resources"]["ok"],  # type: ignore[index]
        "proxy_exited": tools["proxy_exited"],
        "gc_kept_policy": gc["ok"],
    }
    doc = {
        "command": "python scripts/soak.py " + " ".join(f"--{k} {v}" for k, v in _flags(args)),
        "seconds": round(time.monotonic() - started),
        "load_average_at_end": list(os.getloadavg()),
        "growth_limit": GROWTH_LIMIT,
        "replay": replay,
        "tool_calls": tools,
        "gc": gc,
        "checks": checks,
        "ok": all(checks.values()),
    }
    args.out.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    print(json.dumps(checks, indent=2))
    return 0 if doc["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
