"""The scanner: same rules as the redactor, over cassette directories and files."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from flightdeck.contracts.config import RedactionConfig
from flightdeck.contracts.errors import InputLimitError
from flightdeck.redaction import Redactor, scan_paths
from flightdeck.redaction.fixtures import BENIGN, KNOWN_SECRETS
from flightdeck.redaction.scanner import Finding, Scanner

KEY = KNOWN_SECRETS[0].secret
PEM = next(f for f in KNOWN_SECRETS if f.rule == "pem_private_key")


def test_every_known_secret_fixture_is_found_in_a_text_file(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("\n".join(f.text for f in KNOWN_SECRETS))
    findings = scan_paths([path])
    assert sorted(f.rule for f in findings) == sorted(f.rule for f in KNOWN_SECRETS)
    assert all(f.path == str(path) and f.pointer == "" for f in findings)


def test_benign_fixtures_produce_no_findings(tmp_path: Path) -> None:
    (tmp_path / "benign.txt").write_text("\n".join(f.text for f in BENIGN))
    (tmp_path / "benign.json").write_text(json.dumps({f.name: f.text for f in BENIGN}))
    assert scan_paths([tmp_path]) == []


def test_redacted_output_is_clean(tmp_path: Path) -> None:
    redactor = Redactor.from_config(RedactionConfig(), bytes(range(32)))
    text = "\n".join(f.text for f in KNOWN_SECRETS)
    (tmp_path / "redacted.txt").write_text(redactor.redact_text(text))
    assert scan_paths([tmp_path]) == []


def test_text_findings_carry_line_numbers(tmp_path: Path) -> None:
    path = tmp_path / "log.log"
    path.write_text("first\nsecond\nkey " + KEY + "\n")
    assert scan_paths([path]) == [Finding(path=str(path), rule="openai_key", line=3)]


def test_json_findings_carry_a_pointer(tmp_path: Path) -> None:
    path = tmp_path / "data.json"
    path.write_text(json.dumps({"a": [{"b/c": "x " + KEY}], KEY: 1}))
    findings = scan_paths([path])
    assert sorted(f.pointer for f in findings) == sorted(["/" + KEY, "/a/0/b~1c"])
    assert {f.line for f in findings} == {None}


def test_jsonl_findings_carry_line_and_pointer(tmp_path: Path) -> None:
    path = tmp_path / "frames.jsonl"
    lines = [json.dumps({"ok": 1}), "", json.dumps({"x": {"y": KEY}}), "plain " + KEY]
    path.write_text("\n".join(lines))
    findings = scan_paths([path])
    assert [(f.line, f.pointer) for f in findings] == [(3, "/x/y"), (4, "")]


def test_cassette_bodies_are_unwrapped(tmp_path: Path) -> None:
    payload = json.dumps({"messages": [{"content": "use " + KEY}]})
    b64 = base64.b64encode(b"\xff\x00 " + KEY.encode()).decode()
    record = {
        "request": {"body": {"size": len(payload), "text": payload}},
        "response": {"body": {"size": 9, "b64": b64}},
    }
    path = tmp_path / "frames.jsonl"
    path.write_text(json.dumps(record) + "\n")
    findings = scan_paths([tmp_path])
    assert sorted(f.pointer for f in findings) == [
        "/request/body/text/messages/0/content",
        "/response/body/b64",
    ]


def test_base64_body_without_secrets_is_not_noise(tmp_path: Path) -> None:
    b64 = base64.b64encode(bytes([0, 200, 13, 255, 7]) * 200).decode()
    (tmp_path / "frames.jsonl").write_text(json.dumps({"body": {"size": 1024, "b64": b64}}) + "\n")
    assert scan_paths([tmp_path]) == []


def test_invalid_base64_body_is_scanned_as_text(tmp_path: Path) -> None:
    (tmp_path / "frames.jsonl").write_text(json.dumps({"body": {"size": 1, "b64": "!" + KEY}}) + "\n")
    assert [f.pointer for f in scan_paths([tmp_path])] == ["/body/b64"]


def test_body_without_payload_is_walked_normally(tmp_path: Path) -> None:
    (tmp_path / "frames.jsonl").write_text(json.dumps({"body": {"size": 1, "blob": "0" * 64}}) + "\n")
    assert scan_paths([tmp_path]) == []


def test_blob_files_without_suffix_are_scanned(tmp_path: Path) -> None:
    blobs = tmp_path / "corpus" / "blobs"
    blobs.mkdir(parents=True)
    (blobs / ("a" * 64)).write_bytes(PEM.text.encode())
    (tmp_path / "image.png").write_bytes(KEY.encode())
    findings = scan_paths([tmp_path])
    assert [(Path(f.path).name, f.rule, f.line) for f in findings] == [("a" * 64, "pem_private_key", 2)]


def test_symlinks_are_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text(KEY)
    scanned = tmp_path / "scanned"
    scanned.mkdir()
    (scanned / "link.txt").symlink_to(outside / "secret.txt")
    (scanned / "dir").symlink_to(outside)
    assert scan_paths([scanned, scanned / "link.txt"]) == []


def test_missing_paths_are_skipped(tmp_path: Path) -> None:
    assert scan_paths([tmp_path / "absent"]) == []


def test_oversized_file_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "big.txt"
    path.write_text("x" * 100)
    monkeypatch.setattr("flightdeck.redaction.scanner.MAX_SCAN_BYTES", 10)
    with pytest.raises(InputLimitError):
        Scanner.__new__(Scanner).scan_file(path)
