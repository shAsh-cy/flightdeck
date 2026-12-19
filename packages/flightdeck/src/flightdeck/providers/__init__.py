"""Model provider adapters: simulated, local (llama.cpp), groq, openrouter."""

from flightdeck.providers.keys import ApiKey, KeySource
from flightdeck.providers.openai import OpenAICompatibleProvider, make_http_client
from flightdeck.providers.simulated import SimulatedProvider

__all__ = ["ApiKey", "KeySource", "OpenAICompatibleProvider", "SimulatedProvider", "make_http_client"]
