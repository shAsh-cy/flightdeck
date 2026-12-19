"""Process mode: ``python -m flightdeck_subjects.agents.loop --task ID``.

Reads OPENAI_BASE_URL, OPENAI_API_KEY (optional), AGENT_MODEL and
AGENT_MCP_COMMAND (a JSON argv list) from the environment and prints the final
status JSON as the last line of stdout.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from collections.abc import Mapping, Sequence

from flightdeck_subjects.agents.loop.loop import run_loop_agent
from flightdeck_subjects.contracts import AgentConfig
from flightdeck_subjects.errors import AgentConfigError
from flightdeck_subjects.tasks import get_task

log = logging.getLogger("flightdeck_subjects.agents.loop")


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name)
    if not value:
        raise AgentConfigError(f"{name} is not set")
    return value


def config_from_env(env: Mapping[str, str], era: str) -> AgentConfig:
    try:
        command = json.loads(_required(env, "AGENT_MCP_COMMAND"))
    except ValueError:
        raise AgentConfigError("AGENT_MCP_COMMAND must be a JSON list of strings") from None
    if not isinstance(command, list) or not all(isinstance(part, str) for part in command):
        raise AgentConfigError("AGENT_MCP_COMMAND must be a JSON list of strings")
    return AgentConfig(
        model_base_url=_required(env, "OPENAI_BASE_URL"),
        model=_required(env, "AGENT_MODEL"),
        mcp_server=command,
        era=era,
        api_key=env.get("OPENAI_API_KEY") or "unused",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the loop agent on one task.")
    parser.add_argument("--task", required=True, help="task id, for example refunds-01")
    args = parser.parse_args(argv)
    try:
        task = get_task(args.task)
        final = asyncio.run(run_loop_agent(task, config_from_env(os.environ, task.era)))
    except Exception:  # process boundary: report and exit non-zero
        logging.basicConfig(stream=sys.stderr)
        log.exception("loop agent failed on task %s", args.task)
        return 1
    sys.stdout.write(final.to_json() + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
