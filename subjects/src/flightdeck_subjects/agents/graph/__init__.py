"""The ``graph`` agent: the loop agent's behaviour as LangGraph state graphs.

One graph per tool server (refunds, catalog, calendar), each a ``model`` node and a
``tools`` node built with LangGraph's own graph API (``StateGraph``). The model and
the tools are reached through the loop agent's units: Chat Completions over httpx and
the MCP SDK client, with the same tool adapter, retries, budget and call limit, so
the harness behaviours H1 to H17 hold as they do for ``loop``. No LangChain model
wrapper is used.

LangGraph is an optional extra (``flightdeck-subjects[langgraph]``). Without it,
importing this package raises ``MissingExtraError``, an ImportError that names the
extra.
"""

from __future__ import annotations

from typing import Final

from flightdeck_subjects.agents.graph.agent import run_graph_agent
from flightdeck_subjects.agents.graph.build import SUBJECTS, build_graph

SOURCE_PACKAGES: Final = ("flightdeck_subjects.agents.loop",)
"""Other agent packages whose code this agent runs. Flightdeck's code identity of
``graph`` covers them as well as this package, so a change to the loop units it calls
gives the graph agent a new identity."""

__all__ = ["SOURCE_PACKAGES", "SUBJECTS", "build_graph", "run_graph_agent"]
