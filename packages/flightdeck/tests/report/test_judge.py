"""The judge: prompt, strict parsing, the judge file, resume, and a run against a fake
OpenAI-compatible server behind the real provider adapter."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path

import httpx
import msgspec
import pytest

from flightdeck.contracts.config import Limits, ProviderConfig
from flightdeck.contracts.errors import ConfigError, InputLimitError, ProviderError
from flightdeck.contracts.ports import Reservation
from flightdeck.contracts.results import LABEL_VALUES
from flightdeck.providers import OpenAICompatibleProvider
from flightdeck.report import judge as judge_module
from flightdeck.report.cassettes import read_cassette
from flightdeck.report.judge import (
    JUDGE_KIND,
    JUDGE_SEED,
    MAX_TOKENS,
    PROMPT_ID,
    JudgeEntry,
    JudgeFile,
    JudgeItem,
    JudgeRun,
    JudgeStatus,
    answer_entry,
    estimate_seconds,
    is_judge_file,
    judge_file,
    judge_items,
    judge_settings,
    parse_answer,
    prompt_sha256,
    read_judge_file,
    request_body,
    resume_entries,
    step_lines,
    task_text,
    to_judge,
)
from flightdeck.report.labels import label_set
from flightdeck.report.views import trajectory
from flightdeck_core.types import Channel, Direction, Frame, FrameKind

PINNED_PROMPT_SHA256 = "49a779715bbcad0ecbd848113ecb755e11b90190c6cfb22cb3e55a6330b62bdf"
"""Changing the prompt changes every answer: bump PROMPT_ID, then update this hash."""

LOCAL = ProviderConfig(
    kind="openai",
    model="judge-model",
    base_url="http://127.0.0.1:18080/v1",
    extra_body={"chat_template_kwargs": {"enable_thinking": False}},
)
SETTINGS = judge_settings("local", LOCAL, "sim")


def chat(content: object, status: int = 200) -> Frame:
    body = json.dumps({"choices": [{"index": 0, "message": {"role": "assistant", "content": content}}]})
    return Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.RESPONSE,
        body=body.encode(),
        status=status,
    )


def item(n: int) -> JudgeItem:
    return JudgeItem(
        trajectory_id=f"{n:064x}", task=f"task {n}", steps=("model: x()", "tool x: {}"), summary="done"
    )


def entry(n: int, status: JudgeStatus, label: str | None = None) -> JudgeEntry:
    return JudgeEntry(trajectory_id=item(n).trajectory_id, status=status, label=label)


# ---------------------------------------------------------------- the prompt and request


def test_the_prompt_is_versioned_and_pinned() -> None:
    assert PROMPT_ID == "judge-v1"
    assert prompt_sha256() == PINNED_PROMPT_SHA256, "the prompt changed: bump PROMPT_ID and the pin"
    assert SETTINGS.prompt_id == PROMPT_ID
    assert SETTINGS.prompt_sha256 == PINNED_PROMPT_SHA256


def test_request_is_deterministic() -> None:
    body = request_body(item(1), SETTINGS)
    assert body == request_body(item(1), SETTINGS)
    sent = json.loads(body)
    assert {k: sent[k] for k in ("model", "temperature", "seed", "max_tokens", "stream")} == {
        "model": "judge-model",
        "temperature": 0,
        "seed": JUDGE_SEED,
        "max_tokens": MAX_TOKENS,
        "stream": False,
    }
    system, user = sent["messages"]
    assert system["role"] == "system"
    assert "pass or fail" in system["content"]
    assert user["content"].startswith("Task: task 1\n\nSteps:\nmodel: x()\ntool x: {}\n\nFinal summary: done")


def test_items_are_the_labelling_set_in_the_same_order(fx) -> None:
    dirs = [
        fx.write(
            [fx.model(f"Refund order {i}", [fx.call("refund", {"id": i})]),
             fx.tool("refund", {"id": i}, {"ok": 1}), fx.final("c", summary=f"refunded {i}")],
            corpus="sim", task=f"refunds-{i:02d}",
        )
        for i in range(4)
    ]  # fmt: skip
    items = judge_items(reversed(dirs), limit=3)
    labels = label_set(dirs, limit=3)
    assert [i.trajectory_id for i in items] == [entry.trajectory.id for entry in labels.items]
    assert [i.summary for i in items] == [entry.final_summary for entry in labels.items]
    first = items[0]
    assert first.task.startswith("Refund order ")
    assert first.steps[0].startswith("model: refund(")
    assert first.steps[1] == 'tool refund: {"ok":1}'
    assert first.steps[2].startswith("model: final_status(done): refunded")


def test_task_text_without_a_model_request(fx) -> None:
    directory = fx.write([fx.tool("t", {}, {})])
    assert task_text(read_cassette(directory)) == "(no task message recorded)"
    no_user = fx.Step(Channel.MODEL, '{"messages": [{"role": "system", "content": "s"}]}', fx.CHAT, "{}")
    later = fx.model("a later user message")
    directory = fx.write([no_user, later], task="refunds-02")
    assert task_text(read_cassette(directory)) == "(no task message recorded)"


def test_step_lines_are_capped(fx, monkeypatch: pytest.MonkeyPatch) -> None:
    directory = fx.write([fx.tool("t", {"n": n}, {"n": n}) for n in range(5)])
    monkeypatch.setattr(judge_module, "MAX_STEP_LINES", 2)
    lines = step_lines(trajectory(read_cassette(directory)))
    assert lines == ('tool t: {"n":0}', 'tool t: {"n":1}', "(3 more steps not shown)")


# ---------------------------------------------------------------- strict parsing


@pytest.mark.parametrize(
    ("content", "label"),
    [("pass", "pass"), ("fail", "fail"), (" PASS\n", "pass"), ("Fail.", "fail"), ("pass.", "pass")],
)
def test_exact_answers_are_labels(content: str, label: str) -> None:
    assert parse_answer(content) == label


@pytest.mark.parametrize(
    "content",
    ["", "passed", "pass because the refund was made", "**pass**", "pass..", "fail!", "pass or fail", "yes",
     "<think>pass</think>", "'pass'"],
)  # fmt: skip
def test_anything_else_is_unparseable(content: str) -> None:
    assert parse_answer(content) is None


def test_answer_entries() -> None:
    labelled = answer_entry("a", chat(" Pass "), 12.345)
    assert (labelled.status, labelled.label, labelled.answer, labelled.seconds) == (
        JudgeStatus.LABELLED, "pass", " Pass ", 12.3,
    )  # fmt: skip
    vague = answer_entry("a", chat("I think it passes\x1b[2J"), 1.0)
    assert (vague.status, vague.label) == (JudgeStatus.UNPARSEABLE, None)
    assert vague.answer == "I think it passes\\x1b[2J"
    empty = answer_entry("a", chat(None), 1.0)
    assert (empty.status, empty.label) == (JudgeStatus.UNPARSEABLE, None)
    assert '"content": null' in empty.answer
    not_json = Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.RESPONSE,
        body=b"pass",
        status=200,
    )
    assert answer_entry("a", not_json, 1.0).status is JudgeStatus.UNPARSEABLE
    failed = answer_entry("a", chat("pass", status=400), 1.0)
    assert (failed.status, failed.label) == (JudgeStatus.ERROR, None)
    assert failed.answer.startswith("HTTP 400: ")
    assert len(answer_entry("a", chat("x" * 500), 1.0).answer) == judge_module.ANSWER_LIMIT


# ---------------------------------------------------------------- the judge file and resume


def test_the_judge_file_round_trips(tmp_path: Path) -> None:
    entries = {
        "b": JudgeEntry(trajectory_id="b", status=JudgeStatus.UNPARSEABLE, answer="maybe"),
        "a": JudgeEntry(trajectory_id="a", status=JudgeStatus.LABELLED, label="fail"),
    }
    written = judge_file(SETTINGS, entries)
    assert [e.trajectory_id for e in written.entries] == ["a", "b"]
    path = tmp_path / "judge.json"
    path.write_bytes(msgspec.json.encode(written))
    assert is_judge_file(path.read_bytes())
    assert read_judge_file(path) == written
    assert json.loads(path.read_text())["kind"] == JUDGE_KIND
    assert json.loads(path.read_text())["settings"]["label_values"] == list(LABEL_VALUES)


def test_reading_refuses_other_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "judge.json"
    with pytest.raises(ConfigError, match="no judge file"):
        read_judge_file(path)
    path.write_text(json.dumps([{"trajectory_id": "0" * 64, "label": "pass", "note": ""}]))
    assert not is_judge_file(path.read_bytes())
    with pytest.raises(ConfigError, match="is not a judge file"):
        read_judge_file(path)
    path.write_text(json.dumps({"kind": JUDGE_KIND, "entries": []}))
    with pytest.raises(ConfigError, match="settings"):
        read_judge_file(path)
    path.write_text("{not json")
    assert not is_judge_file(path.read_bytes())
    monkeypatch.setattr(judge_module, "MAX_JUDGE_FILE_BYTES", 3)
    with pytest.raises(InputLimitError):
        read_judge_file(path)


def test_resume_keeps_answers_and_retries_errors() -> None:
    assert resume_entries(None, SETTINGS) == {}
    entries = {
        e.trajectory_id: e
        for e in (
            entry(1, JudgeStatus.LABELLED, "pass"),
            entry(2, JudgeStatus.UNPARSEABLE),
            entry(3, JudgeStatus.ERROR),
        )
    }
    done = resume_entries(judge_file(SETTINGS, entries), SETTINGS)
    assert done == entries
    assert [i.trajectory_id for i in to_judge([item(n) for n in range(1, 5)], done)] == [
        item(3).trajectory_id,
        item(4).trajectory_id,
    ]


def test_resume_refuses_other_settings() -> None:
    other = judge_settings("local", msgspec.structs.replace(LOCAL, model="other", extra_body={}), "sim")
    with pytest.raises(ConfigError, match=r"other settings \(extra_body, model\)"):
        resume_entries(judge_file(other, {}), SETTINGS)


def test_estimate_respects_request_limits() -> None:
    assert estimate_seconds(10, 60.0, Limits()) == 600.0
    assert estimate_seconds(10, 1.0, Limits(requests_per_minute=2)) == 300.0
    assert estimate_seconds(10, 1.0, Limits(requests_per_day=10)) == 86400.0


# ---------------------------------------------------------------- a run against a fake server


class FakeQuota:
    def __init__(self) -> None:
        self.reserved = 0

    def reserve(self, provider: str, model: str, estimated_tokens: int) -> Reservation:
        self.reserved += 1
        return Reservation(
            provider=provider, model=model, estimated_tokens=estimated_tokens, id=self.reserved
        )

    def settle(self, reservation: Reservation, used_tokens: int, *, succeeded: bool) -> None:
        del reservation, used_tokens, succeeded

    def close(self) -> None:
        pass


class FakeServer:
    """An OpenAI-compatible chat completions endpoint: answers by the task line of the prompt."""

    def __init__(self, answers: dict[str, str | Exception]) -> None:
        self.answers = answers
        self.bodies: list[dict[str, object]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        self.bodies.append(body)
        task = body["messages"][1]["content"].splitlines()[0].removeprefix("Task: ")
        answer = self.answers[task]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": answer}}]})


def provider_for(server: FakeServer) -> OpenAICompatibleProvider:
    async def no_sleep(seconds: float) -> None:
        del seconds

    class NoKey:
        def load(self, config: ProviderConfig) -> None:
            del config

    return OpenAICompatibleProvider(
        name="local",
        config=LOCAL,
        client=httpx.AsyncClient(transport=httpx.MockTransport(server)),
        quota=FakeQuota(),
        sleep=no_sleep,
        allowed_hosts=("127.0.0.1",),
        key_source=NoKey(),
    )


def run_judge(
    server: FakeServer, items: list[JudgeItem], done: dict[str, JudgeEntry] | None = None
) -> tuple[list[JudgeFile], Callable[[], JudgeFile]]:
    saved: list[JudgeFile] = []
    ticks = iter(float(n) for n in range(100))
    runner = JudgeRun(
        provider=provider_for(server),
        settings=SETTINGS,
        timer=lambda: next(ticks),
        save=saved.append,
        progress=lambda text: None,
    )
    return saved, lambda: asyncio.run(runner.run(items, done or {}))


def test_a_run_saves_after_every_answer() -> None:
    server = FakeServer({"task 1": "pass", "task 2": "FAIL", "task 3": "it depends"})
    saved, go = run_judge(server, [item(1), item(2), item(3)])
    result = go()
    assert [len(s.entries) for s in saved] == [0, 1, 2, 3]
    assert saved[-1] == result
    assert [(e.status, e.label) for e in result.entries] == [
        (JudgeStatus.LABELLED, "pass"), (JudgeStatus.LABELLED, "fail"), (JudgeStatus.UNPARSEABLE, None),
    ]  # fmt: skip
    assert {e.seconds for e in result.entries} == {1.0}
    sent = server.bodies[0]
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}
    assert (sent["temperature"], sent["seed"]) == (0, JUDGE_SEED)


def test_a_provider_failure_keeps_what_was_answered() -> None:
    server = FakeServer({"task 1": "pass", "task 2": httpx.ConnectError("refused")})
    saved, go = run_judge(server, [item(1), item(2)])
    with pytest.raises(ProviderError):
        go()
    assert [e.label for e in saved[-1].entries] == ["pass"]


def test_a_resumed_run_keeps_earlier_entries() -> None:
    earlier = {item(1).trajectory_id: entry(1, JudgeStatus.LABELLED, "fail")}
    server = FakeServer({"task 2": "pass"})
    _, go = run_judge(server, [item(2)], earlier)
    result = go()
    assert [e.label for e in result.entries] == ["fail", "pass"]
    assert len(server.bodies) == 1
