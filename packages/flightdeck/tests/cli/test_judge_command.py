"""``flightdeck judge`` and ``judge-agreement`` on recorded trajectories, with the real
provider adapter, key rules and quota ledger in front of a fake OpenAI-compatible server."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import httpx
import msgspec
import pytest
from real_project import REPO, make_repo

from flightdeck.cli import compose
from flightdeck.cli.main import main
from flightdeck.contracts.exit_codes import ExitCode
from flightdeck.report.judge import JUDGE_KIND, PROMPT_ID, JudgeEntry, JudgeStatus, judge_file, judge_settings

type Capture = pytest.CaptureFixture[str]

CASSETTES = (
    "calendar/calendar-04/mixed-30/s20261219-t2",
    "catalog/catalog-04/tool-latency-30/s20261219-t0",
    "catalog/catalog-02/mixed-30/s20261219-t0",
)
"""The first three trajectories of cassettes/sim by hash, so the labelling set's order."""
TIGHT = """
[providers.tight]
kind = "openai"
model = "tight-model"
base_url = "http://127.0.0.1:9/v1"
limits = { requests_per_day = 1 }
"""


class FakeServer:
    """An OpenAI-compatible chat completions endpoint answering from a list, in order."""

    def __init__(self, *answers: str | int | Exception) -> None:
        self.answers = list(answers)
        self.bodies: list[dict[str, object]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        self.bodies.append(json.loads(request.content))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer, json={"error": {"message": "context too long"}})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": answer}}]})


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    config = make_repo(tmp_path / "repo", tmp_path / "salt")
    with config.open("a") as handle:
        handle.write(TIGHT)
    for relative in CASSETTES:
        shutil.copytree(
            REPO / "cassettes" / "sim" / relative, tmp_path / "repo" / "cassettes" / "sim" / relative
        )
    return config


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch) -> object:
    def install(server: FakeServer) -> FakeServer:
        client = httpx.AsyncClient(transport=httpx.MockTransport(server))
        monkeypatch.setattr(compose, "make_http_client", lambda config: client)
        return server

    return install


def judge(config: Path, capsys: Capture, *args: str) -> tuple[int, dict[str, object], str]:
    code = main(["--config", str(config), "judge", *args, "--json"])
    captured = capsys.readouterr()
    return code, json.loads(captured.out.strip().splitlines()[-1]), captured.err


def judge_path(config: Path) -> Path:
    return config.parent / ".flightdeck-local" / "judge-labels.json"


def written(config: Path) -> dict[str, object]:
    return json.loads(judge_path(config).read_text())


def test_judge_labels_and_records_unparseable_answers(repo: Path, serve, capsys: Capture) -> None:
    server = serve(FakeServer("pass", " Fail.", "The agent passed."))
    code, out, err = judge(repo, capsys)
    assert code == ExitCode.OK
    assert out == {
        "out": str(judge_path(repo)), "prompt_id": PROMPT_ID, "model": "qwen3.5-4b-q4_k_m",
        "asked": 3, "labelled": 2, "unparseable": 1, "errors": 0,
    }  # fmt: skip
    assert "no calibration for local yet" in err
    assert "[3/3]" in err
    document = written(repo)
    assert document["kind"] == JUDGE_KIND
    assert document["settings"]["prompt_id"] == PROMPT_ID
    assert [(e["status"], e["label"]) for e in document["entries"]] == [
        ("labelled", "pass"), ("labelled", "fail"), ("unparseable", None),
    ]  # fmt: skip
    assert document["entries"][2]["answer"] == "The agent passed."
    ids = [e["trajectory_id"] for e in document["entries"]]
    assert ids == sorted(ids)
    for body in server.bodies:
        assert (body["temperature"], body["seed"], body["max_tokens"]) == (0, 20261219, 8)
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
    calibration = json.loads((repo.parent / ".flightdeck-local" / "calibration.json").read_text())
    assert set(calibration) == {"seconds_per_judge_call"}
    assert set(calibration["seconds_per_judge_call"]) == {"local"}


def test_an_existing_file_needs_resume(repo: Path, serve, capsys: Capture) -> None:
    serve(FakeServer("pass", "pass", "fail"))
    assert judge(repo, capsys)[0] == ExitCode.OK
    code, out, _ = judge(repo, capsys)
    assert code == ExitCode.ERROR
    assert "pass --resume" in str(out["message"])
    code, out, _ = judge(repo, capsys, "--resume")
    assert (code, out["asked"], out["labelled"]) == (ExitCode.OK, 0, 3)
    code, out, _ = judge(repo, capsys, "--resume", "--model", "another-model")
    assert code == ExitCode.ERROR
    assert "other settings (model)" in str(out["message"])


def test_http_errors_are_retried_on_resume(repo: Path, serve, capsys: Capture) -> None:
    serve(FakeServer("pass", 400, "fail"))
    code, out, _ = judge(repo, capsys)
    assert code == ExitCode.ERROR
    assert (out["error"], out["errors"], out["labelled"]) == ("judge_incomplete", 1, 2)
    assert [e["status"] for e in written(repo)["entries"]].count("error") == 1
    server = serve(FakeServer("fail"))
    code, out, _ = judge(repo, capsys, "--resume")
    assert (code, out["asked"], out["labelled"], out["errors"]) == (ExitCode.OK, 1, 3, 0)
    assert len(server.bodies) == 1


def test_a_provider_failure_stops_and_keeps_answers(repo: Path, serve, capsys: Capture) -> None:
    serve(FakeServer("pass", httpx.ConnectError("refused")))
    code, out, _ = judge(repo, capsys)
    assert code == ExitCode.ERROR
    assert out["error"] == "ProviderError"
    assert [e["label"] for e in written(repo)["entries"]] == ["pass"]
    serve(FakeServer("fail", "pass"))
    code, out, _ = judge(repo, capsys, "--resume")
    assert (code, out["asked"], out["labelled"]) == (ExitCode.OK, 2, 3)


def test_estimate_comes_from_calibration(repo: Path, serve, capsys: Capture) -> None:
    calibration = repo.parent / ".flightdeck-local" / "calibration.json"
    calibration.parent.mkdir(parents=True)
    calibration.write_text(
        json.dumps({"seconds_per_trial": {"local": 5.0}, "seconds_per_judge_call": {"local": 120.0}})
    )
    serve(FakeServer("pass", "pass"))
    code, _, err = judge(repo, capsys, "--limit", "2")
    assert code == ExitCode.OK
    assert "estimated duration: 4 min for 2 judge calls (calibration)" in err
    saved = json.loads(calibration.read_text())
    assert saved["seconds_per_trial"] == {"local": 5.0}
    assert saved["seconds_per_judge_call"]["local"] < 120.0


def test_quota_stops_the_run_resumably(repo: Path, serve, capsys: Capture) -> None:
    serve(FakeServer("pass", "pass"))
    code, out, _ = judge(repo, capsys, "--provider", "tight")
    assert code == ExitCode.RESUMABLE
    assert out["error"] == "quota_exhausted"
    assert [e["label"] for e in written(repo)["entries"]] == ["pass"]
    assert written(repo)["settings"]["provider"] == "tight"


def test_hosted_keys_and_the_simulated_model_are_checked_first(
    repo: Path, serve, capsys: Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = serve(FakeServer())
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    code, out, _ = judge(repo, capsys, "--provider", "groq")
    assert code == ExitCode.ERROR
    assert "GROQ_API_KEY is not set" in str(out["message"])
    code, out, _ = judge(repo, capsys, "--provider", "simulated")
    assert code == ExitCode.ERROR
    assert "cannot judge text" in str(out["message"])
    assert server.bodies == []
    assert not judge_path(repo).exists()


def test_bad_scope_is_refused(repo: Path, capsys: Capture) -> None:
    code, out, _ = judge(repo, capsys, "--limit", "0")
    assert (code, out["error"]) == (ExitCode.ERROR, "ConfigError")
    code, out, _ = judge(repo, capsys, "--corpus", "empty")
    assert code == ExitCode.ERROR
    assert "no recorded trajectories" in str(out["message"])


# ---------------------------------------------------------------- judge files and owner labels


def owner_labels(n: int, label: str = "pass") -> list[dict[str, str]]:
    return [{"trajectory_id": f"{i:064x}", "label": label, "note": ""} for i in range(n)]


def write_judge(path: Path, labels: list[str | None]) -> None:
    config = compose.provider_config(compose.load_config(REPO / "flightdeck.toml"), "local", None)
    entries = {
        f"{i:064x}": JudgeEntry(
            trajectory_id=f"{i:064x}",
            status=JudgeStatus.UNPARSEABLE if label is None else JudgeStatus.LABELLED,
            label=label,
        )
        for i, label in enumerate(labels)
    }
    path.write_bytes(msgspec.json.encode(judge_file(judge_settings("local", config, "sim"), entries)))


def agreement(config: Path, capsys: Capture, owner: Path, judged: Path) -> tuple[int, dict[str, object]]:
    code = main(["--config", str(config), "judge-agreement", str(owner), "--judge", str(judged), "--json"])
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_agreement_reads_the_judge_file(repo: Path, capsys: Capture) -> None:
    owner, judged = repo.parent / "owner.json", repo.parent / "judge.json"
    owner.write_text(json.dumps(owner_labels(42)))
    write_judge(judged, ["pass"] * 30 + ["fail"] * 10 + [None, None])
    code, out = agreement(repo, capsys, owner, judged)
    assert code == ExitCode.OK
    assert out == {"kappa": 0.0, "n": 40, "judge_unparseable": 2, "prompt_id": PROMPT_ID}


def test_a_judge_file_is_never_taken_for_owner_labels(repo: Path, capsys: Capture) -> None:
    owner, judged = repo.parent / "owner.json", repo.parent / "judge.json"
    owner.write_text(json.dumps(owner_labels(40)))
    write_judge(judged, ["pass"] * 40)
    code, out = agreement(repo, capsys, judged, judged)
    assert code == ExitCode.ERROR
    assert "is a judge file written by flightdeck judge, not owner labels" in str(out["message"])
    code, out = agreement(repo, capsys, owner, owner)
    assert code == ExitCode.ERROR
    assert "is not a judge file" in str(out["message"])
    code = main(["--config", str(repo), "label-export", str(judged), "--json"])
    assert code == ExitCode.ERROR
    assert "is a judge file" in capsys.readouterr().out
    assert not (repo.parent / ".flightdeck-local" / "labels.json").exists()


def test_agreement_refuses_a_judge_file_for_other_label_values(repo: Path, capsys: Capture) -> None:
    owner, judged = repo.parent / "owner.json", repo.parent / "judge.json"
    owner.write_text(json.dumps(owner_labels(40)))
    write_judge(judged, ["pass"] * 40)
    document = json.loads(judged.read_text())
    document["settings"]["label_values"] = ["good", "bad"]
    judged.write_text(json.dumps(document))
    code, out = agreement(repo, capsys, owner, judged)
    assert code == ExitCode.ERROR
    assert "was written for labels" in str(out["message"])


def test_agreement_still_needs_thirty_owner_labels(repo: Path, capsys: Capture) -> None:
    owner, judged = repo.parent / "owner.json", repo.parent / "judge.json"
    owner.write_text(json.dumps(owner_labels(29)))
    write_judge(judged, ["pass"] * 100)
    code, out = agreement(repo, capsys, owner, judged)
    assert code == ExitCode.ERROR
    assert "needs at least 30" in str(out["message"])
    owner.write_text(json.dumps(owner_labels(40)))
    write_judge(judged, ["pass"] * 25 + [None] * 15)
    code, out = agreement(repo, capsys, owner, judged)
    assert code == ExitCode.ERROR
    assert "labelled 25 of the owner's trajectories (15 answers unparseable); need 30" in str(out["message"])


def test_judge_never_writes_over_owner_labels(repo: Path, serve, capsys: Capture) -> None:
    server = serve(FakeServer("pass", "pass", "pass"))
    owner = repo.parent / "owner.json"
    owner.write_text(json.dumps(owner_labels(3)))
    before = owner.read_bytes()
    code, out, _ = judge(repo, capsys, "--out", str(owner))
    assert (code, server.bodies) == (ExitCode.ERROR, [])
    code, out, _ = judge(repo, capsys, "--out", str(owner), "--resume")
    assert code == ExitCode.ERROR
    assert "is not a judge file" in str(out["message"])
    assert (owner.read_bytes(), server.bodies) == (before, [])
