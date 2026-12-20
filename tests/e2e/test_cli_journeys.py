"""The command line as a user meets it: each command a real subprocess on a
throwaway project, its exit code and its output checked."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import socket
import time
from pathlib import Path
from typing import Final

import httpx
import msgspec
import pytest
from conftest import REPO
from procs import FLIGHTDECK, Processes, cli, json_out

from flightdeck.cassette import FilesystemCassetteStore
from flightdeck.cli.diffview import locate
from flightdeck.contracts.ports import StepDraft

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

CORPUS: Final = "e2e"
HOSTILE: Final = "\x1b[2J\x1b]0;title\x07" + chr(0x202E)
"""Clears the screen, sets the terminal title and reverses the text, if printed raw."""


def test_doctor_reports_every_check_as_json(project: Path) -> None:
    run = cli(project, "doctor", "--json", timeout=120)
    assert run.returncode in (0, 4), run.stderr
    doc = json_out(run)
    assert doc["checks"]
    assert {"name", "ok", "detail", "fix"} <= set(doc["checks"][0])
    assert doc["problems"] == sum(not check["ok"] for check in doc["checks"])
    assert (run.returncode == 0) is (doc["problems"] == 0)


@pytest.fixture(scope="module")
def corpus(project: Path) -> Path:
    """Two trials of refunds-01 recorded in process by ``flightdeck record``."""
    run = cli(project, "record", "--corpus", CORPUS, "--task", "refunds-01", "--trials", "2", "--json")
    assert run.returncode == 0, run.stderr
    doc = json_out(run)
    assert (doc["trials"], doc["verdicts"]["errored"], doc["verdicts"]["diverged"]) == (2, 0, 0)
    return project / "cassettes" / CORPUS


def test_record_then_replay_the_whole_corpus_for_free(project: Path, corpus: Path) -> None:
    run = cli(project, "replay", "--corpus", CORPUS, "--all", "--json")
    assert run.returncode == 0, run.stderr
    doc = json_out(run)
    assert doc["mismatches"] == []
    assert doc["replayed"] == doc["matched"] == 2
    assert (doc["model_tokens"], doc["tool_side_effects"]) == (0, 0)
    assert json.loads((project / "results" / "replay-fidelity.json").read_text()) == doc


def hostile_copy(original: Path, root: Path) -> Path:
    """A copy of ``original`` whose first tool call carries terminal control characters."""
    store_root, ref = locate(original)
    reader = FilesystemCassetteStore(store_root).reader(ref)
    copy_ref = msgspec.structs.replace(ref, corpus="hostile")
    writer = FilesystemCassetteStore(root).writer(copy_ref)
    changed = False
    for record in reader.steps():
        request = reader.request_frame(record)
        key = record.key
        if not changed and record.request.method == "tools/call":
            body = HOSTILE.encode() + request.body
            request, key, changed = (
                msgspec.structs.replace(request, body=body),
                hashlib.sha256(body).hexdigest(),
                True,
            )
        draft = StepDraft(
            step=record.step, channel=record.channel, era=record.era, key=key, occurrence=record.occurrence,
            vt_ms=record.vt_ms, request=request, response=reader.response_frame(record), faults=record.faults,
        )  # fmt: skip
        writer.append(draft)
    path = writer.finish(
        lambda trajectory_hash, steps: msgspec.structs.replace(
            reader.manifest, corpus="hostile", trajectory_hash=trajectory_hash, steps=steps
        )
    )
    return Path(path)


def test_diff_prints_the_first_divergence_with_control_characters_escaped(
    project: Path, corpus: Path, tmp_path: Path
) -> None:
    original = corpus / "refunds" / "refunds-01" / "clean" / "s20261219-t0"
    hostile = hostile_copy(original, tmp_path / "cassettes")
    run = cli(project, "diff", str(hostile), str(original))
    assert run.returncode == 0, run.stderr
    assert "first divergence at row" in run.stdout
    assert "\\x1b[2J\\x1b]0;title\\x07\\u202e" in run.stdout
    assert not {"\x1b", "\x07", chr(0x202E)} & set(run.stdout + run.stderr)
    doc = json_out(cli(project, "diff", str(hostile), str(original), "--json"))
    assert doc["first_divergence"] is not None
    assert doc["rows"][doc["first_divergence"]]["op"] != "="
    same = json_out(cli(project, "diff", str(original), str(original), "--json"))
    assert same["first_divergence"] is None


def test_scan_names_the_file_and_rule_but_never_the_secret(project: Path, tmp_path: Path) -> None:
    secret = "gh" + "p_" + "Zq8rT2mW4kLx9Vb7Nc3Hd6Jf1Gs5Ap0Ye2Ru"
    planted = tmp_path / "scanned" / "notes" / "deploy.txt"
    planted.parent.mkdir(parents=True)
    planted.write_text(f"DEPLOY_TOKEN={secret}\n")
    (tmp_path / "scanned" / "clean.txt").write_text("nothing to see\n")
    run = cli(project, "scan", "--paths", str(tmp_path / "scanned"))
    assert run.returncode == 4, run.stderr
    assert f"{planted}: github_token" in run.stdout
    assert "clean.txt" not in run.stdout
    assert secret not in run.stdout + run.stderr
    doc = json_out(cli(project, "scan", "--paths", str(tmp_path / "scanned"), "--json"))
    assert doc == {"findings": [{"path": str(planted), "rule": "github_token"}]}
    planted.unlink()
    assert cli(project, "scan", "--paths", str(tmp_path / "scanned")).returncode == 0


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def raw_status(port: int, path: str) -> tuple[int, bytes]:
    """GET ``path`` exactly as written: an HTTP client would normalise ``..`` away."""
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode())
        data = b""
        while chunk := sock.recv(65536):
            data += chunk
    status = int(data.split(b" ", 2)[1])
    return status, data.partition(b"\r\n\r\n")[2]


def ui_dist(project: Path) -> Path:
    """ui/dist when it has been built; otherwise the UI's index.html alone, which
    carries the Content-Security-Policy the server must send."""
    built = REPO / "ui" / "dist"
    if (built / "index.html").is_file():
        return built
    dist = project / "ui-dist"
    (dist / "assets").mkdir(parents=True, exist_ok=True)
    shutil.copy(REPO / "ui" / "index.html", dist / "index.html")
    (dist / "assets" / "app.js").write_text("export {};\n")
    return dist


def wait_until_serving(url: str, timeout: float) -> httpx.Response:
    deadline = time.monotonic() + timeout
    while True:
        try:
            return httpx.get(url, timeout=5, trust_env=False)
        except httpx.TransportError:
            assert time.monotonic() < deadline, f"{url} did not answer in {timeout} s"
            time.sleep(0.2)


def test_ui_sends_its_csp_and_refuses_paths_outside_its_folders(procs: Processes, project: Path) -> None:
    dist, port = ui_dist(project), free_port()
    (project / "pyproject.toml").write_text("[project]\nname = 'outside the dist folder'\n")
    argv = [
        FLIGHTDECK,
        "--config",
        str(project / "flightdeck.toml"),
        "ui",
        "--port",
        str(port),
        "--dist",
        str(dist),
    ]
    server = procs.start("ui", argv)
    index = wait_until_serving(f"http://127.0.0.1:{port}/", 120)
    declared = re.search(
        r'http-equiv="Content-Security-Policy"\s+content="([^"]+)"', (dist / "index.html").read_text()
    )
    assert declared is not None
    assert index.status_code == 200
    assert index.headers["content-security-policy"] == declared.group(1)
    assert index.headers["x-content-type-options"] == "nosniff"
    assert index.headers["referrer-policy"] == "no-referrer"
    for path in ("/../pyproject.toml", "/%2e%2e/pyproject.toml", "/assets/../../pyproject.toml", "/.hidden"):
        status, body = raw_status(port, path)
        assert status in (400, 404), path
        assert b"outside the dist folder" not in body
    assert raw_status(port, "/index.html")[0] == 200
    server.interrupt()
