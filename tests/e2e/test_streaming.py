"""A streamed model call against ``flightdeck gateway`` as a user runs it: a real
process on loopback, an httpx streaming client, record and then strict replay."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from procs import Gateway, Processes, start_gateway

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

CORPUS = "e2e-stream"
REQUEST = {
    "model": "simulated-v1",
    "messages": [{"role": "user", "content": "Refund order O-1001 in full."}],
    "stream": True,
    "stream_options": {"include_usage": True},
}


def stream_once(gateway: Gateway) -> tuple[list[bytes], str]:
    """Send REQUEST and read the answer as it arrives: (raw body chunks, content type)."""
    url = f"{gateway.doc['model_base_url']}/chat/completions"
    with (
        httpx.Client(timeout=60, trust_env=False) as client,
        client.stream("POST", url, content=json.dumps(REQUEST).encode()) as response,
    ):
        assert response.status_code == 200, response.read()
        return list(response.iter_raw()), response.headers["content-type"]


def chunks_of(raw: bytes) -> list[dict[str, object]]:
    events = raw.decode().split("\n\n")
    assert events[-2:] == ["data: [DONE]", ""]
    decoded = [json.loads(event.removeprefix("data: ")) for event in events[:-2]]
    assert {chunk["object"] for chunk in decoded} == {"chat.completion.chunk"}
    return decoded


def test_a_streamed_call_is_recorded_and_replayed_byte_for_byte(procs: Processes, project: Path) -> None:
    recording = start_gateway(procs, project, "--task", "refunds-01", "--corpus", CORPUS)
    recorded, content_type = stream_once(recording)
    final = json.dumps({"status": "failed", "summary": "stopped after one call"})
    recorded_result = recording.finish(final)
    recording.proc.interrupt()
    assert content_type.startswith("text/event-stream")
    body = b"".join(recorded)
    chunks = chunks_of(body)
    assert chunks[-1]["choices"] == []
    assert recorded_result["model_forwards"] == 1, recorded_result
    usage = chunks[-1]["usage"]
    assert isinstance(usage, dict)
    assert recorded_result["live_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]

    replaying = start_gateway(procs, project, "--task", "refunds-01", "--corpus", CORPUS, "--mode", "replay")
    replayed, _ = stream_once(replaying)
    result = replaying.finish(final)
    replaying.proc.interrupt()
    assert b"".join(replayed) == body
    assert (result["matched"], result["model_forwards"], result["live_tokens"]) == (True, 0, 0), result
    assert result["trajectory_hash"] == recorded_result["trajectory_hash"]
