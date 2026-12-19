"""The simulated model: a seeded, scripted policy behind the OpenAI-compatible API.

Results produced with it are labelled "simulated model, not a measurement of any LLM".
Behaviour: docs/SUBJECTS.md section 5. This package imports only the standard library
and flightdeck_subjects.contracts.
"""

from flightdeck_subjects.simulated.body import MODEL_ID
from flightdeck_subjects.simulated.policy import SimulatedModelError, SimulatedPolicy, make_policy

__all__ = ["MODEL_ID", "SimulatedModelError", "SimulatedPolicy", "make_policy"]
