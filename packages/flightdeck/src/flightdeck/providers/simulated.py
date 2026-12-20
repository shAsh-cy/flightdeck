"""The simulated model behind the Provider port.

The policy itself lives in flightdeck_subjects and is passed in; this adapter
only supplies its seeded draws, so the same (plan, seed, subject, task, trial,
turn, attempt) always produces the same response (docs/SUBJECTS.md section 5).
A request with ``"stream": true`` gets the same completion as an event stream of
chunks (flightdeck_core.chatstream.completion_stream), with the usage chunk only
when ``stream_options.include_usage`` asks for it, as an OpenAI-compatible server does.
"""

from __future__ import annotations

from typing import Final

import msgspec

from flightdeck.canonical.seeds import uniform
from flightdeck.contracts.ports import SimulatedPolicy
from flightdeck.providers.http import EVENT_STREAM_HEADERS, decode_object, error_body, response_frame
from flightdeck_core.chatstream import completion_stream, wants_usage
from flightdeck_core.types import Context, Frame

__all__ = ["SimulatedProvider"]

_ENCODER: Final = msgspec.json.Encoder()


def _turn_index(request: dict[str, object]) -> int:
    """The number of assistant messages so far: the model's own turn counter."""
    messages = request.get("messages")
    if not isinstance(messages, list):
        return 0
    return sum(1 for message in messages if isinstance(message, dict) and message.get("role") == "assistant")


class SimulatedProvider:
    """Implements flightdeck.contracts.ports.Provider for one trial with the simulated model."""

    __slots__ = ("_competence", "_plan_hash", "_policy", "_seed", "_subject", "_task", "_task_id", "_trial")

    def __init__(  # noqa: PLR0913 - the seed coordinates are separate values by design (ADR 0004)
        self,
        policy: SimulatedPolicy,
        *,
        plan_hash: str,
        seed: int,
        subject: str,
        task: str,
        trial: int,
        competence: float,
        task_id: str,
    ) -> None:
        self._policy = policy
        self._plan_hash = plan_hash
        self._seed = seed
        self._subject = subject
        self._task = task
        self._trial = trial
        self._competence = competence
        self._task_id = task_id

    @property
    def name(self) -> str:
        return "simulated"

    async def complete(self, ctx: Context, request: Frame) -> Frame:
        payload = decode_object(request.body)
        if payload is None:
            message = "request body must be a JSON object"
            return response_frame(400, error_body(message, "invalid_request_error", "invalid_json"))
        turn = _turn_index(payload)

        def draw(purpose: str) -> float:
            return uniform(
                self._plan_hash,
                self._seed,
                self._subject,
                self._task,
                self._trial,
                "model",
                turn,
                ctx.occurrence,
                purpose,
            )

        body = self._policy.respond(self._task_id, payload, draw, self._competence)
        if payload.get("stream") is True:
            stream = completion_stream(body, include_usage=wants_usage(payload))
            return response_frame(200, stream, EVENT_STREAM_HEADERS)
        return response_frame(200, _ENCODER.encode(body))

    async def aclose(self) -> None:
        """Nothing to release: the policy holds no connections."""
