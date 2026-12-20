"""Builders for small cassettes written to a temporary directory."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import msgspec
import pytest

from flightdeck.canonical.hashing import hash_value, sha256_hex
from flightdeck.canonical.json import canonical
from flightdeck.contracts.cassette import (
    FORMAT_VERSION,
    GENESIS_HASH,
    Body,
    FinalStatusValue,
    Manifest,
    Message,
    StepRecord,
    TrialOutcome,
    Verdict,
)
from flightdeck_core.types import Channel, Era, FrameKind, InjectedFault

CHAT = "POST /v1/chat/completions"


def dumps(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


@dataclass(frozen=True)
class Step:
    channel: Channel
    request: str
    method: str | None
    response: str | None
    status: int | None = None
    faults: tuple[InjectedFault, ...] = ()
    vt_ms: int = 0
    kind: FrameKind = FrameKind.REQUEST
    key: str | None = None
    blob: bytes | None = None
    headers: tuple[tuple[str, str], ...] = ()


def fault(operator: str, target: str, channel: Channel = Channel.TOOL, **params: object) -> InjectedFault:
    return InjectedFault(operator=operator, channel=channel, target=target, params=dict(params))


def tool(
    name: str,
    args: dict[str, object],
    result: object = None,
    *,
    error: tuple[int, str] | None = None,
    tool_error: str | None = None,
    faults: tuple[InjectedFault, ...] = (),
    vt_ms: int = 0,
) -> Step:
    request = dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
    )
    if error is not None:
        response = dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": error[0], "message": error[1]}})
    elif tool_error is not None:
        body = {"content": [{"type": "text", "text": tool_error}], "isError": True}
        response = dumps({"jsonrpc": "2.0", "id": 1, "result": body})
    else:
        body = {
            "content": [{"type": "text", "text": dumps(result)}],
            "structuredContent": result,
            "isError": False,
        }
        response = dumps({"jsonrpc": "2.0", "id": 1, "result": body})
    return Step(Channel.TOOL, request, "tools/call", response, faults=faults, vt_ms=vt_ms)


def call(name: str, args: dict[str, object]) -> dict[str, object]:
    return {"id": "c", "type": "function", "function": {"name": name, "arguments": dumps(args)}}


def model(
    conv: str,
    calls: list[dict[str, object]] | None = None,
    *,
    content: str | None = None,
    usage: tuple[int, int] | None = (10, 5),
    status: int = 200,
    finish: str | None = None,
    faults: tuple[InjectedFault, ...] = (),
    raw_response: str | None = None,
) -> Step:
    request = dumps(
        {"model": "sim", "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": conv}]}
    )
    if raw_response is not None:
        return Step(Channel.MODEL, request, CHAT, raw_response, status=status, faults=faults)
    if status >= 400:
        response = dumps({"error": {"message": "upstream said no", "type": "server_error"}})
        return Step(Channel.MODEL, request, CHAT, response, status=status, faults=faults)
    message: dict[str, object] = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = calls
    reason = finish or ("tool_calls" if calls else "stop")
    body: dict[str, object] = {"choices": [{"index": 0, "message": message, "finish_reason": reason}]}
    if usage is not None:
        body["usage"] = {"prompt_tokens": usage[0], "completion_tokens": usage[1]}
    return Step(Channel.MODEL, request, CHAT, dumps(body), status=status, faults=faults)


def final(
    conv: str, status: str = "done", summary: str = "all done", usage: tuple[int, int] | None = (10, 5)
) -> Step:
    return model(conv, [call("final_status", {"status": status, "summary": summary})], usage=usage)


def outcome(verdict: Verdict = Verdict.PASS, **flags: object) -> TrialOutcome:
    passed = verdict is Verdict.PASS
    fields: dict[str, object] = {"checker_passed": passed, "final_status": FinalStatusValue.DONE}
    fields.update(flags)
    return msgspec.convert({"verdict": verdict.value, **fields}, TrialOutcome)


def _body(text: str, blob: bytes | None, blobs: Path) -> Body:
    if blob is not None:
        digest = sha256_hex(blob)
        blobs.mkdir(parents=True, exist_ok=True)
        (blobs / digest).write_bytes(blob)
        return Body(size=len(blob), blob=digest)
    return Body(size=len(text.encode()), text=text)


@dataclass
class Corpus:
    root: Path
    written: list[Path] = field(default_factory=list)

    def write(
        self,
        steps: list[Step],
        *,
        corpus: str = "base",
        subject: str = "refunds",
        task: str = "refunds-01",
        plan: str = "clean",
        seed: int = 1,
        trial: int = 0,
        result: TrialOutcome | None = None,
        simulated: bool = True,
        model_id: str = "sim",
        provider: str = "simulated",
    ) -> Path:
        directory = self.root / corpus / subject / task / plan / f"s{seed}-t{trial}"
        directory.mkdir(parents=True, exist_ok=True)
        records = self._records(steps, self.root / corpus / "blobs")
        lines = "".join(canonical(r).decode() + "\n" for r in records)
        (directory / "frames.jsonl").write_text(lines, encoding="utf-8")
        manifest = Manifest(
            format_version=FORMAT_VERSION,
            recorder_version="0.1.0",
            normalisation_rules="norm-v1",
            redaction_rules="redact-v1",
            corpus=corpus,
            subject=subject,
            task=task,
            agent="loop@abc",
            seed=seed,
            trial=trial,
            fault_plan=plan,
            fault_plan_hash="p",
            model=model_id,
            provider=provider,
            era=Era.MCP_2025_11_25,
            simulated=simulated,
            steps=len(records),
            trajectory_hash=records[-1].hash if records else GENESIS_HASH,
            final_state_digest="d",
            outcome=result or outcome(),
        )
        (directory / "manifest.json").write_bytes(canonical(manifest))
        self.written.append(directory)
        return directory

    @staticmethod
    def _records(steps: list[Step], blobs: Path) -> list[StepRecord]:
        records: list[StepRecord] = []
        prev = GENESIS_HASH
        seen: dict[str, int] = {}
        for index, step in enumerate(steps):
            key = step.key if step.key is not None else sha256_hex(f"{step.channel}\0{step.request}".encode())
            occurrence = seen.get(key, 0)
            seen[key] = occurrence + 1
            response = None
            if step.response is not None:
                response = Message(
                    kind=FrameKind.RESPONSE,
                    body=_body(step.response, None, blobs),
                    status=step.status,
                    headers=step.headers,
                )
            request = Message(kind=step.kind, body=_body(step.request, step.blob, blobs), method=step.method)
            draft = StepRecord(
                step=index,
                channel=step.channel,
                era=Era.OPENAI_CHAT if step.channel is Channel.MODEL else Era.MCP_2025_11_25,
                key=key,
                occurrence=occurrence,
                vt_ms=step.vt_ms,
                request=request,
                prev=prev,
                hash="",
                response=response,
                faults=step.faults,
            )
            builtins = msgspec.to_builtins(draft)
            del builtins["hash"]
            record = msgspec.structs.replace(draft, hash=hash_value(builtins))
            records.append(record)
            prev = record.hash
        return records


class Fx:
    """What tests use: the step builders and a corpus under the test's tmp_path."""

    tool = staticmethod(tool)
    model = staticmethod(model)
    final = staticmethod(final)
    call = staticmethod(call)
    fault = staticmethod(fault)
    outcome = staticmethod(outcome)
    Step = Step
    CHAT = CHAT

    def __init__(self, root: Path) -> None:
        self.corpus = Corpus(root)
        self.root = root

    def write(self, steps: list[Step], **kwargs: object) -> Path:
        return self.corpus.write(steps, **kwargs)  # type: ignore[arg-type]


@pytest.fixture
def fx(tmp_path: Path) -> Fx:
    return Fx(tmp_path / "corpora")
