"""Typed exceptions for flightdeck_subjects.

Business errors of the tool servers are not exceptions: they are tool results
with ``isError: true``. These classes cover misuse and broken inputs.
"""

from __future__ import annotations


class SubjectError(Exception):
    """Base class for every error flightdeck_subjects raises on purpose."""


class UnknownTaskError(SubjectError, KeyError):
    """No task has this id."""


class UnknownSubjectError(SubjectError, KeyError):
    """No tool server has this subject name."""


class UnknownAgentError(SubjectError, KeyError):
    """No agent has this name."""


class StateFileError(SubjectError):
    """The state file is missing or is not a subject database."""


class AgentConfigError(SubjectError):
    """The agent configuration or its environment is invalid."""


class ModelProtocolError(SubjectError):
    """The model API answered with something the agent cannot use and will not retry."""


class MissingExtraError(SubjectError, ImportError):
    """An optional agent was asked for, but the extra that provides its library is not installed."""
