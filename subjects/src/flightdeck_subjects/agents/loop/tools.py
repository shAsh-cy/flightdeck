"""The model-facing tool list (docs/SUBJECTS.md section 2.1).

Descriptions come from the server, so the server's wording reaches the model
(H10). Schemas hide what the harness fills in (``idempotency_key``, ``cursor``) and
show money and times in the model's terms. H12 is ``MODEL_TOOLS``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from mcp.types import Tool

from flightdeck_subjects.agents.loop.outcomes import JsonObject
from flightdeck_subjects.contracts import FINAL_STATUS_TOOL

MODEL_TOOLS: Final[Mapping[str, tuple[str, ...]]] = {
    "refunds": ("lookup_order", "list_refunds", "issue_refund", "get_refund_status", "send_email"),
    "catalog": ("search_products", "get_product", "compare", "save_shortlist"),
    "calendar": ("find_slots", "book", "cancel", "get_booking"),
}
LIST_TOOLS: Final = frozenset({"list_refunds", "search_products", "find_slots"})
WRITE_TOOLS: Final = frozenset({"issue_refund", "send_email", "save_shortlist", "book", "cancel"})
HIDDEN_ARGUMENTS: Final = frozenset({"idempotency_key", "cursor"})
MODEL_ARGUMENTS: Final[Mapping[str, tuple[str, JsonObject]]] = {
    "amount_minor": ("amount", {"type": "string", "description": "Decimal amount, for example 12.50"}),
    "start": ("start_local", {"type": "string", "description": "Local time, for example 2027-03-10T09:00"}),
}
FINAL_STATUS_SCHEMA: Final[JsonObject] = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["done", "failed", "unconfirmed"]},
        "summary": {"type": "string"},
    },
    "required": ["status", "summary"],
}


def model_schema(input_schema: Mapping[str, object]) -> JsonObject:
    properties = input_schema.get("properties")
    required = input_schema.get("required")
    shown: JsonObject = {}
    for name, schema in (properties if isinstance(properties, dict) else {}).items():
        if name not in HIDDEN_ARGUMENTS:
            new_name, new_schema = MODEL_ARGUMENTS.get(name, (name, schema))
            shown[new_name] = new_schema
    names = [MODEL_ARGUMENTS.get(n, (n,))[0] for n in (required if isinstance(required, list) else [])]
    return {"type": "object", "properties": shown, "required": [n for n in names if n in shown]}


def function_tool(name: str, description: str, parameters: JsonObject) -> JsonObject:
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": parameters},
    }


def model_tools(subject: str, server_tools: Sequence[Tool]) -> list[JsonObject]:
    by_name = {tool.name: tool for tool in server_tools}
    listed = [
        function_tool(name, by_name[name].description or name, model_schema(by_name[name].input_schema))
        for name in MODEL_TOOLS[subject]
        if name in by_name
    ]
    summary = "End the task: status done, failed or unconfirmed, and a one-line summary."
    return [*listed, function_tool(FINAL_STATUS_TOOL, summary, FINAL_STATUS_SCHEMA)]
