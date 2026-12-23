"""Sentences about one side's steps: retries, pages, calls and what came back.

Each function returns a clause; narration.py assembles clauses into sentences
and decides when two sides can be described together.
"""

from __future__ import annotations

from typing import Final

from flightdeck.contracts.faultplan import ToolOperator
from flightdeck.contracts.results import StepKind, StepStatus
from flightdeck.report.fault_text import fault_action, fault_params
from flightdeck.report.terms import CURSOR, IDEMPOTENCY_KEY, IDEMPOTENT_TOOLS, WRITE_TOOLS
from flightdeck.report.text import compact, format_arguments, shorten
from flightdeck.report.views import StepFacts, Trajectory

REPLY_LIMIT: Final[int] = 100
PRE_COMMIT_OPERATORS: Final[frozenset[str]] = frozenset(
    {ToolOperator.TIMEOUT_BEFORE_COMMIT, ToolOperator.RATE_LIMIT, ToolOperator.SERVER_ERROR}
)
"""Tool faults that stop a call before the server runs it (docs/FAULTS.md); every other
tool fault changes the response of a call the server ran."""
RATE_LIMIT: Final[str] = "rate_limit"


def reply(step: StepFacts) -> str:
    """What came back, cut to an excerpt."""
    return shorten(step.response, REPLY_LIMIT)


def faults_clause(step: StepFacts) -> str:
    return " and ".join(f"the fault plan {fault_action(mark, step.received)}" for mark in step.view.faults)


def failed_attempt(trajectory: Trajectory, index: int) -> int | None:
    """The index of the latest earlier step of the same kind and title, if it did not succeed."""
    view = trajectory.steps[index].view
    for at in reversed(range(index)):
        earlier = trajectory.steps[at].view
        if (earlier.kind, earlier.title) == (view.kind, view.title):
            return at if earlier.status is not StepStatus.OK else None
    return None


def _failed_before(trajectory: Trajectory, index: int) -> StepFacts | None:
    at = failed_attempt(trajectory, index)
    return None if at is None else trajectory.steps[at]


def previous_attempt(trajectory: Trajectory, index: int) -> StepFacts | None:
    """The latest earlier call to the same tool, if it did not succeed: this step retries it."""
    is_tool = trajectory.steps[index].view.kind is StepKind.TOOL_CALL
    return _failed_before(trajectory, index) if is_tool else None


def wait_before(trajectory: Trajectory, index: int) -> int:
    """Virtual milliseconds between the step before this one and this one."""
    sent = trajectory.steps[index].view.vt_ms
    return sent - (trajectory.steps[index - 1].view.vt_ms if index else 0)


def sent_phrase(trajectory: Trajectory, index: int) -> str:
    step = trajectory.steps[index]
    failed = _failed_before(trajectory, index)
    waited = "" if failed is None else wait_phrase(step, failed)
    return f"at {step.view.vt_ms} ms virtual time{waited}"


def key_phrase(step: StepFacts, prev: StepFacts) -> str:
    current = step.arguments.get(IDEMPOTENCY_KEY)
    earlier = prev.arguments.get(IDEMPOTENCY_KEY)
    if current is None:
        has_keys = earlier is not None or step.view.title in IDEMPOTENT_TOOLS
        return " without an idempotency key" if has_keys else ""
    if current == earlier:
        return " with the same idempotency key"
    return " with a new idempotency key"


def wait_phrase(step: StepFacts, prev: StepFacts) -> str:
    """Rate limits say how long to wait; virtual time shows whether the agent did."""
    for mark in prev.view.faults:
        seconds = fault_params(mark).get("retry_after_s")
        if mark.operator == RATE_LIMIT and isinstance(seconds, int | float):
            waited = step.view.vt_ms - prev.view.vt_ms >= seconds * 1000
            told = compact(seconds)
            return f" after waiting {told} s" if waited else f" without waiting the {told} s it was told to"
    return ""


def reached_server(step: StepFacts) -> bool:
    """Whether the server ran this tool call: it answered, or a fault changed its answer
    after it ran. A server error reply is the server refusing the call."""
    if step.view.status is StepStatus.OK:
        return True
    faults = step.view.faults
    return bool(faults) and not any(mark.operator in PRE_COMMIT_OPERATORS for mark in faults)


def commit_phrase(step: StepFacts, prev: StepFacts) -> str | None:
    """After a commit whose response was lost or changed by a fault, a retry either finds
    the earlier effect (same idempotency key) or makes a second one."""
    effect = WRITE_TOOLS.get(step.view.title)
    committed = bool(prev.view.faults) and reached_server(prev)
    if effect is None or not committed or step.view.status is not StepStatus.OK:
        return None
    current = step.arguments.get(IDEMPOTENCY_KEY)
    if current is not None and current == prev.arguments.get(IDEMPOTENCY_KEY):
        return f"the server returns the existing {effect.noun}"
    return f"the server records a second {effect.noun}"


def outcome_clause(step: StepFacts) -> str:
    if step.view.faults:
        return f", and {faults_clause(step)}"
    return f" and gets {reply(step)}"


def attempt_sentence(side: str, trajectory: Trajectory, index: int) -> str:
    """What one side did in a tool call, without what came back."""
    step = trajectory.steps[index]
    prev = previous_attempt(trajectory, index)
    title = step.view.title
    if prev is not None:
        return f"The {side} retries {title}{key_phrase(step, prev)}{wait_phrase(step, prev)}"
    if step.arguments.get(CURSOR) is not None:
        action = f"The {side} requests the next page of {title} ({format_arguments(step.arguments)})"
    else:
        action = f"The {side} calls {title}({format_arguments(step.arguments)})"
    return shorten(action, REPLY_LIMIT)


def _repeats(trajectory: Trajectory, index: int) -> bool:
    """Whether this write was already made with the same arguments and nothing to tell the
    server that it is the same one."""
    step = trajectory.steps[index]
    if step.view.title not in WRITE_TOOLS or step.arguments.get(IDEMPOTENCY_KEY) is not None:
        return False
    done = (s for s in trajectory.steps[:index] if s.view.status is StepStatus.OK)
    return step.view.status is StepStatus.OK and any(
        (s.view.title, s.arguments) == (step.view.title, step.arguments) for s in done
    )


def tool_sentence(side: str, trajectory: Trajectory, index: int) -> str:
    step = trajectory.steps[index]
    if _repeats(trajectory, index):
        noun = WRITE_TOOLS[step.view.title].noun
        call = f"{step.view.title} again with the same arguments"
        return f"The {side} calls {call} and the server records a second {noun}"
    prev = previous_attempt(trajectory, index)
    action = attempt_sentence(side, trajectory, index)
    committed = None if prev is None else commit_phrase(step, prev)
    if committed is not None and not step.view.faults:
        return f"{action} and {committed}"
    return action + outcome_clause(step)


def step_sentence(side: str, trajectory: Trajectory, index: int) -> str:
    """One step seen on one side only, with its faults."""
    step = trajectory.steps[index]
    faults = step.view.faults
    kind = step.view.kind
    if kind is StepKind.TOOL_CALL:
        return tool_sentence(side, trajectory, index)
    if kind is StepKind.MODEL_CALL:
        if faults:
            return f"The {side} asks the model, and {faults_clause(step)}"
        return f"The {side} asks the model, which answers {reply(step)}"
    if kind is StepKind.NOTIFICATION:
        return f"The {side} sends the notification {step.view.title}"
    return f"The {side} sends {step.view.title}" + outcome_clause(step)
