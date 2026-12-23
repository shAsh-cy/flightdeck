"""What differs between two recorded requests, or two answers, whose excerpts read the same.

An excerpt of a model request shows how many messages it has and the last one. Two requests
can agree in that and still differ: in the tools the model is offered, in an earlier message
or in a setting. A note says so in words, once for the narration and once per card.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from flightdeck.contracts.results import StepKind
from flightdeck.report.fields import FieldDifference, field_differences, fields_clause
from flightdeck.report.text import as_list, as_mapping, compact, decode_json
from flightdeck.report.views import StepFacts

MESSAGE_ID: Final[str] = "id"
_CARRIED: Final[Mapping[str, str]] = {
    "tool": "an earlier tool result",
    "assistant": "an earlier answer of the model",
}


@dataclass(frozen=True, slots=True)
class Note:
    clause: str
    """For the narration, naming both sides."""
    base: str
    """For the baseline's card."""
    cand: str


def _tools(request: Mapping[str, object]) -> dict[str, object]:
    functions = [as_mapping(as_mapping(tool).get("function")) for tool in as_list(request.get("tools"))]
    return {compact(function.get("name")): function for function in functions}


def _offer(tools: Mapping[str, object], own: Sequence[str], missing: Sequence[str]) -> str:
    parts = [f"with {', '.join(own)}"] if own else []
    parts += [f"without {', '.join(missing)}"] if missing else []
    count = "1 tool" if len(tools) == 1 else f"{len(tools)} tools"
    return f"{count} offered, {' and '.join(parts)}"


def _tool_offer(base: Mapping[str, object], cand: Mapping[str, object]) -> Note | None:
    left, right = _tools(base), _tools(cand)
    only_left = [name for name in left if name not in right]
    only_right = [name for name in right if name not in left]
    if not only_left and not only_right:
        return None
    clauses = [
        f"only the {side}'s model is offered {', '.join(names)}"
        for side, names in (("baseline", only_left), ("candidate", only_right))
        if names
    ]
    return Note(
        " and ".join(clauses), _offer(left, only_left, only_right), _offer(right, only_right, only_left)
    )


def _fields_note(where: str, fields: Sequence[FieldDifference]) -> Note | None:
    if not fields:
        return None
    first = fields[0]
    return Note(
        f"{where}: {fields_clause(fields)}",
        f"{where}: {first.path} is {first.base}",
        f"{where}: {first.path} is {first.cand}",
    )


def _tool_definitions(base: Mapping[str, object], cand: Mapping[str, object]) -> Note | None:
    left, right = _tools(base), _tools(cand)
    for name in left:
        note = _fields_note(f"the definition of {name}", field_differences(left[name], right.get(name)))
        if name in right and note is not None:
            return note
    return None


def _content_fields(message: Mapping[str, object]) -> Mapping[str, object]:
    """The message with JSON content opened, so the note names the field inside it."""
    content = message.get("content")
    opened = decode_json(content) if isinstance(content, str) else None
    return {**message, **opened} if isinstance(opened, dict) else message


def _messages(base: Mapping[str, object], cand: Mapping[str, object]) -> Note | None:
    """The first message that differs. What a tool or the model said earlier is carried in
    every later request, so that difference is an earlier step's and is named as such."""
    pairs = zip(as_list(base.get("messages")), as_list(cand.get("messages")), strict=False)
    for number, (left, right) in enumerate(pairs, start=1):
        if left == right:
            continue
        one, two = _content_fields(as_mapping(left)), _content_fields(as_mapping(right))
        fields = field_differences(one, two)
        opened = [field for field in fields if field.path != "content"]
        role = compact(one.get("role"))
        said = _CARRIED.get(role, f"the {role} message")
        return _fields_note(f"message {number}, {said}, differs", opened or fields)
    return None


def _settings(base: Mapping[str, object], cand: Mapping[str, object]) -> Note | None:
    left, right = (
        {key: value for key, value in side.items() if key not in ("messages", "tools", MESSAGE_ID)}
        for side in (base, cand)
    )
    return _fields_note("the request differs", field_differences(left, right))


_Finder = Callable[[Mapping[str, object], Mapping[str, object]], Note | None]
_MODEL_PARTS: Final[tuple[_Finder, ...]] = (_tool_offer, _tool_definitions, _messages, _settings)


def request_note(base: StepFacts, cand: StepFacts) -> Note | None:
    """What differs in two requests whose texts are the same; None when they are the same
    request, when the texts show the difference already, or when nothing readable differs."""
    if base.identity == cand.identity or base.request != cand.request:
        return None
    finders = _MODEL_PARTS if base.view.kind is StepKind.MODEL_CALL else (_settings,)
    found = (find(base.sent, cand.sent) for find in finders)
    return next((note for note in found if note is not None), None)


def answer_note(base: StepFacts, cand: StepFacts) -> Note | None:
    """What differs in two answers to the same request that read the same."""
    same_text = base.identity == cand.identity and base.response == cand.response
    if not same_text or base.response_digest == cand.response_digest:
        return None
    fields = field_differences(base.received, cand.received)
    if not fields:
        return None
    if [field.path for field in fields] == [MESSAGE_ID]:
        one, two = fields[0].base, fields[0].cand
        return Note(
            f"only the message id differs, {one} in the baseline and {two} in the candidate",
            f"message id {one}",
            f"message id {two}",
        )
    return _fields_note("the messages differ only outside it", fields)
