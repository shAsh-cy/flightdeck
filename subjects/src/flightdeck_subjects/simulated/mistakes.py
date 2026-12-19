"""Competence mistakes: a wrong argument, a skipped verification, or ending early.

A mistake that the situation does not allow (skipping a verification when the next
action is not one, changing the arguments of a call that has none) leaves the correct
action in place, so how often a model errs depends on what it is doing, as with a
real one.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Final

from flightdeck_subjects.simulated.decide import DONE, Action, CallStep, Finish, call_step
from flightdeck_subjects.simulated.ledger import Ledger

__all__ = ["MISTAKES", "make_mistake", "perturb_arguments", "perturb_value"]

MISTAKES: Final = ("wrong_argument", "skip_verification", "end_early")
EARLY: Final = Finish("done", "finished")
_DECIMAL: Final = re.compile(r"^-?\d+\.\d+$")
_TRAILING_DIGITS: Final = re.compile(r"(\d+)$")


def _perturb_text(text: str) -> str:
    if _DECIMAL.match(text):
        # One unit in the last place: "12.50" becomes "12.51", a plausible wrong amount.
        places = len(text.split(".")[1])
        return str(Decimal(text) + Decimal(1).scaleb(-places))
    match = _TRAILING_DIGITS.search(text)
    if match:
        # The neighbouring id or minute: "O-1001" becomes "O-1002".
        digits = match.group(1)
        return text[: match.start()] + str(int(digits) + 1).zfill(len(digits))
    return text + "x"


def perturb_value(value: object) -> object | None:
    """A plausible wrong value of the same kind, or None if there is none."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, int | float):
        return value + 1
    if isinstance(value, str):
        return _perturb_text(value)
    if isinstance(value, list) and len(value) > 1 and value != value[::-1]:
        return value[::-1]
    if isinstance(value, list) and len(value) == 1:
        inner = perturb_value(value[0])
        return None if inner is None else [inner]
    return None


def perturb_arguments(arguments: Mapping[str, object], u: float) -> dict[str, object] | None:
    """Change one argument, chosen by ``u``. None if no argument can be changed."""
    changeable = [k for k in sorted(arguments) if perturb_value(arguments[k]) is not None]
    if not changeable:
        return None
    key = changeable[min(int(u * len(changeable)), len(changeable) - 1)]
    return {**arguments, key: perturb_value(arguments[key])}


def make_mistake(kind: str, correct: Action, ledger: Ledger, u: float) -> Action:
    """The action a model making mistake ``kind`` takes instead of ``correct``."""
    if kind == "end_early":
        return EARLY
    if not isinstance(correct, CallStep):
        return correct
    if kind == "wrong_argument":
        changed = perturb_arguments(correct.arguments, u)
        return correct if changed is None else CallStep(correct.index, changed)
    if not ledger.script.is_verify(correct.index):
        return correct
    following = correct.index + 1
    return call_step(ledger, following) if following < len(ledger.script.steps) else DONE
