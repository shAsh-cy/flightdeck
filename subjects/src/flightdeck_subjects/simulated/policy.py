"""SimulatedPolicy: the seeded, scripted model behind the OpenAI-compatible API."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Final

from flightdeck_subjects.contracts import FINAL_STATUS_TOOL, TaskSpec
from flightdeck_subjects.simulated.body import content_body, tool_call_body
from flightdeck_subjects.simulated.conversation import Conversation, parse_conversation
from flightdeck_subjects.simulated.decide import Action, Choice, Finish, correct_action
from flightdeck_subjects.simulated.ledger import Ledger, build_ledger
from flightdeck_subjects.simulated.mistakes import MISTAKES, make_mistake

__all__ = ["SimulatedModelError", "SimulatedPolicy", "make_policy"]

type Draw = Callable[[str], float]

# Purposes passed to draw(); each decision uses its own so they are independent.
DECISION: Final = "decision"
MISTAKE: Final = "mistake"
MISTAKE_ARGUMENT: Final = "mistake_argument"
DUPLICATE: Final = "duplicate"


class SimulatedModelError(ValueError):
    """The policy was asked about a task it does not know, or given invalid settings."""


def _rate(name: str, value: float) -> float:
    if not 0.0 <= value <= 1.0:
        raise SimulatedModelError(f"{name} must be in [0, 1], got {value}")
    return value


class SimulatedPolicy:
    """Walks a task's script and answers each chat completion request with one turn.

    It keeps no state between requests: every answer is a function of the task, the
    request and the draws, so replaying a request gives the same answer.
    """

    __slots__ = ("_duplicate_rate", "_tasks")

    def __init__(self, tasks: Mapping[str, TaskSpec], parallel_duplicate_rate: float = 0.3) -> None:
        self._tasks = dict(tasks)
        self._duplicate_rate = _rate("parallel_duplicate_rate", parallel_duplicate_rate)

    def respond(
        self, task_id: str, request: Mapping[str, object], draw: Draw, competence: float
    ) -> dict[str, object]:
        task = self._tasks.get(task_id)
        if task is None:
            raise SimulatedModelError(f"unknown task {task_id!r}")
        _rate("competence", competence)
        conversation = parse_conversation(request)
        ledger = build_ledger(task.script, conversation)
        action = self._act(correct_action(ledger, task.expected_status), ledger, draw, competence)
        return self._render(request, conversation, ledger, action, draw)

    @staticmethod
    def _act(choice: Choice, ledger: Ledger, draw: Draw, competence: float) -> Action:
        if draw(DECISION) < competence:
            return choice.correct
        if choice.forced_mistake is not None:
            return choice.forced_mistake
        u = draw(MISTAKE)
        kind = MISTAKES[min(int(u * len(MISTAKES)), len(MISTAKES) - 1)]
        return make_mistake(kind, choice.correct, ledger, draw(MISTAKE_ARGUMENT))

    def _render(
        self,
        request: Mapping[str, object],
        conversation: Conversation,
        ledger: Ledger,
        action: Action,
        draw: Draw,
    ) -> dict[str, object]:
        if isinstance(action, Finish):
            arguments = {"status": action.status, "summary": action.summary}
            if not conversation.offers(FINAL_STATUS_TOOL):
                return content_body(request, f"{action.status}: {action.summary}")
            return tool_call_body(request, conversation.turn, [(FINAL_STATUS_TOOL, arguments)])
        step = ledger.script.steps[action.index]
        calls = [(step.tool, action.arguments)]
        if step.purpose == "notify" and draw(DUPLICATE) < self._duplicate_rate:
            # Real models sometimes emit the same call twice in one turn; the agent's
            # per-turn deduplication (H13) is what makes that harmless.
            calls.append((step.tool, action.arguments))
        return tool_call_body(request, conversation.turn, calls)


def make_policy(tasks: Mapping[str, TaskSpec]) -> SimulatedPolicy:
    """The policy with default settings, as the suite exposes it."""
    return SimulatedPolicy(tasks)
