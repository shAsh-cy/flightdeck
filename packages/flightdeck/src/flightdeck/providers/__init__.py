"""Model provider adapters: simulated, local (llama.cpp), groq, openrouter."""

from flightdeck.providers.keys import ApiKey, KeySource
from flightdeck.providers.openai import OpenAICompatibleProvider, make_http_client
from flightdeck.providers.sampling import Sampling, TrialProvider, sampling_temperature
from flightdeck.providers.simulated import SimulatedProvider

__all__ = [
    "ApiKey",
    "KeySource",
    "OpenAICompatibleProvider",
    "Sampling",
    "SimulatedProvider",
    "TrialProvider",
    "make_http_client",
    "sampling_temperature",
]
