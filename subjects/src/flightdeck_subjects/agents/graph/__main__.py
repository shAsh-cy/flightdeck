"""Process mode: ``python -m flightdeck_subjects.agents.graph --task ID``.

Configured from the same environment variables as the loop agent (OPENAI_BASE_URL,
OPENAI_API_KEY, AGENT_MODEL, AGENT_MCP_COMMAND); prints the final status JSON as the
last line of stdout.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from collections.abc import Sequence

from flightdeck_subjects.agents.graph.agent import run_graph_agent
from flightdeck_subjects.agents.loop.__main__ import config_from_env
from flightdeck_subjects.contracts import FinalStatus
from flightdeck_subjects.tasks import get_task

log = logging.getLogger("flightdeck_subjects.agents.graph")


def run_task(task_id: str) -> FinalStatus:
    task = get_task(task_id)
    return asyncio.run(run_graph_agent(task, config_from_env(os.environ, task.era)))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the graph agent on one task.")
    parser.add_argument("--task", required=True, help="task id, for example catalog-03")
    task_id = str(parser.parse_args(argv).task)
    try:
        final = run_task(task_id)
    except Exception:  # process boundary: report and exit non-zero
        logging.basicConfig(stream=sys.stderr)
        log.exception("graph agent failed on task %s", task_id)
        return 1
    sys.stdout.write(final.to_json() + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
