"""The subjects contract: final status and tool envelope encodings are stable."""

from __future__ import annotations

import json

from flightdeck_subjects.contracts import FinalStatus, ToolEnvelope


def test_final_status_json() -> None:
    assert json.loads(FinalStatus(status="done", summary="ok").to_json()) == {
        "status": "done",
        "summary": "ok",
    }


def test_tool_envelope_is_compact_sorted_json() -> None:
    text = ToolEnvelope(ok=False, error={"kind": "timeout", "message": "t", "retry_after_s": None}).to_json()
    assert text.startswith('{"complete":true,"error":{')
    assert " " not in text.replace('"t"', "")
