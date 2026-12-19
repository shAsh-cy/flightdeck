"""The chat.completion body the simulated model returns.

Usage is estimated as ceil(characters / 4) of the compact JSON of the request and of
the response's choices. These are estimated tokens of the simulated model, not counts
from any tokenizer.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from typing import Final

__all__ = ["MODEL_ID", "content_body", "tool_call_body"]

MODEL_ID: Final = "simulated-v1"


def _compact(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _tokens(text: str) -> int:
    return math.ceil(len(text) / 4)


def _body(request: Mapping[str, object], message: dict[str, object], finish_reason: str) -> dict[str, object]:
    request_text = _compact(request)
    choices: list[object] = [
        {"index": 0, "message": message, "finish_reason": finish_reason, "logprobs": None}
    ]
    prompt, completion = _tokens(request_text), _tokens(_compact(choices))
    return {
        # Derived from the request so a replayed request gets the same id.
        "id": "chatcmpl-sim-" + hashlib.sha256(request_text.encode()).hexdigest()[:24],
        "object": "chat.completion",
        "created": 0,
        "model": MODEL_ID,
        "choices": choices,
        "usage": {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
        },
    }


def tool_call_body(
    request: Mapping[str, object], turn: int, calls: Sequence[tuple[str, Mapping[str, object]]]
) -> dict[str, object]:
    """An assistant turn that calls ``calls`` (name, arguments) in order."""
    tool_calls = [
        {
            "id": f"call_{turn}_{i}",
            "type": "function",
            "function": {"name": name, "arguments": _compact(arguments)},
        }
        for i, (name, arguments) in enumerate(calls)
    ]
    return _body(request, {"role": "assistant", "content": None, "tool_calls": tool_calls}, "tool_calls")


def content_body(request: Mapping[str, object], text: str) -> dict[str, object]:
    """An assistant turn that answers in text and calls nothing."""
    return _body(request, {"role": "assistant", "content": text}, "stop")
