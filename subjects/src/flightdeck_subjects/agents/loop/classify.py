"""Turn MCP errors and results into outcomes (docs/SUBJECTS.md section 2.3)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Final

from mcp.types import CallToolResult, TextContent

from flightdeck_subjects.agents.loop.outcomes import CallOutcome, ErrorKind, Failure, Success

ERROR_KINDS: Final[Mapping[int, ErrorKind]] = {
    -32001: "timeout",
    -32029: "rate_limit",
    -32603: "server_error",
    -32000: "server_error",
    -32700: "malformed",
}


def classify_error(code: int, message: str, data: object) -> Failure:
    kind = ERROR_KINDS.get(code, "protocol")
    retry_after = data.get("retry_after_s") if isinstance(data, Mapping) else None
    seconds = float(retry_after) if isinstance(retry_after, int | float) else None
    return Failure(kind, message, seconds if kind == "rate_limit" else None)


def _text(result: CallToolResult) -> str:
    return "".join(block.text for block in result.content if isinstance(block, TextContent))


def classify_result(result: CallToolResult) -> CallOutcome:
    if result.is_error:
        return Failure("tool", _text(result) or "tool error")
    content: object = result.structured_content
    if content is None:
        try:
            content = json.loads(_text(result))
        except ValueError:
            return Failure("malformed", "result is not valid JSON")
    if not isinstance(content, dict):
        return Failure("malformed", "result is not a JSON object")
    return Success({str(key): value for key, value in content.items()})
