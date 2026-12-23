"""Filesystem cassette store: layout, formats, hash chain, input safety, gc."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import msgspec
import pytest

from flightdeck.canonical.hashing import hash_value, sha256_hex
from flightdeck.canonical.json import canonical
from flightdeck.cassette import FilesystemCassetteStore, key_for
from flightdeck.cassette import files as files_module
from flightdeck.cassette import store as store_module
from flightdeck.cassette.files import check_depth
from flightdeck.cassette.records import sealed_manifest
from flightdeck.cassette.spool import encode_draft, read_spool
from flightdeck.cassette.store import BlobStore, FilesystemTrajectoryReader
from flightdeck.contracts.cassette import (
    BLOB_THRESHOLD,
    GENESIS_HASH,
    FinalStatusValue,
    Manifest,
    StepRecord,
    TrialOutcome,
    Verdict,
)
from flightdeck.contracts.errors import CassetteError, InputLimitError
from flightdeck.contracts.ports import CassetteRef, StepDraft
from flightdeck_core.types import Channel, Direction, Era, Frame, FrameKind, InjectedFault

REF = CassetteRef(corpus="sim", subject="shop", task="t01", fault_plan="clean", seed=7, trial=0)
FAULT = InjectedFault(operator="truncate", channel=Channel.TOOL, target="lookup", params={"bytes": 10})


def request(n: int, body: bytes | None = None) -> Frame:
    payload = (
        body or json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"n": n}}).encode()
    )
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=payload,
        method="tools/call",
    )


def response(n: int, body: bytes | None = None, faults: tuple[InjectedFault, ...] = ()) -> Frame:
    payload = body or json.dumps({"jsonrpc": "2.0", "id": n, "result": {"n": n}}).encode()
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.RESPONSE,
        body=payload,
        headers=(("content-type", "application/json"),),
        faults=faults,
    )


def draft(step: int, req: Frame | None = None, resp: Frame | None = None, occurrence: int = 0) -> StepDraft:
    req = req or request(step)
    return StepDraft(
        step=step,
        channel=Channel.TOOL,
        era=Era.MCP_2025_11_25,
        key=key_for(Channel.TOOL, req),
        occurrence=occurrence,
        vt_ms=step * 10,
        request=req,
        response=resp if resp is not None else response(step),
        faults=resp.faults if resp is not None else (),
    )


def manifest(trajectory_hash: str, steps: int) -> Manifest:
    return Manifest(
        format_version=1,
        recorder_version="test",
        normalisation_rules="norm-tool-v1+norm-model-v1",
        redaction_rules="redact-v1",
        corpus=REF.corpus,
        subject=REF.subject,
        task=REF.task,
        agent="loop@000000000000",
        seed=REF.seed,
        trial=REF.trial,
        fault_plan=REF.fault_plan,
        fault_plan_hash="0" * 64,
        model="sim-1",
        provider="simulated",
        era=Era.MCP_2025_11_25,
        simulated=True,
        steps=steps,
        trajectory_hash=trajectory_hash,
        final_state_digest="0" * 64,
        outcome=TrialOutcome(verdict=Verdict.PASS, checker_passed=True, final_status=FinalStatusValue.DONE),
    )


def record(store: FilesystemCassetteStore, drafts: list[StepDraft], ref: CassetteRef = REF) -> Path:
    writer = store.writer(ref)
    for item in drafts:
        writer.append(item)
    return writer.finish(manifest)


@pytest.fixture
def store(tmp_path: Path) -> FilesystemCassetteStore:
    return FilesystemCassetteStore(tmp_path / "cassettes")


# ---------------------------------------------------------------- layout and formats


def test_finish_writes_the_contract_layout(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    directory = record(store, [draft(0), draft(1)])
    assert directory == tmp_path / "cassettes" / "sim" / "shop" / "t01" / "clean" / "s7-t0"
    assert sorted(p.name for p in directory.iterdir()) == ["frames.jsonl", "manifest.json"]
    assert store.exists(REF)


def test_frames_are_canonical_lines_chained_from_genesis(store: FilesystemCassetteStore) -> None:
    directory = record(store, [draft(0), draft(1), draft(2)])
    lines = (directory / "frames.jsonl").read_bytes().splitlines()
    assert len(lines) == 3
    prev = GENESIS_HASH
    for index, line in enumerate(lines):
        value = json.loads(line)
        assert canonical(value) == line
        assert value["step"] == index
        assert value["prev"] == prev
        stored = value.pop("hash")
        assert stored == hash_value(value)
        prev = stored
    written = msgspec.json.decode((directory / "manifest.json").read_bytes(), type=Manifest)
    assert written.trajectory_hash == prev
    assert (
        canonical(json.loads((directory / "manifest.json").read_bytes()))
        == (directory / "manifest.json").read_bytes()
    )


def test_bodies_are_exact_text_base64_or_blob(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    text = b'{"jsonrpc":"2.0", "id":0,  "result":{"z":1,"a":"\\u00e9"}}'
    binary = b"\xff\xfe\x00raw"
    large = b"x" * (BLOB_THRESHOLD + 1)
    directory = record(
        store,
        [
            draft(0, resp=response(0, text)),
            draft(1, resp=response(1, binary)),
            draft(2, resp=response(2, large)),
        ],
    )
    bodies = [
        json.loads(line)["response"]["body"]
        for line in (directory / "frames.jsonl").read_bytes().splitlines()
    ]
    assert bodies[0] == {"size": len(text), "text": text.decode()}
    assert set(bodies[1]) == {"size", "b64"}
    assert bodies[2] == {"size": len(large), "blob": sha256_hex(large)}
    assert (tmp_path / "cassettes" / "sim" / "blobs" / sha256_hex(large)).read_bytes() == large
    reader = store.reader(REF)
    assert [reader.response_frame(r).body for r in reader.steps()] == [text, binary, large]  # type: ignore[union-attr]


def test_body_at_the_threshold_stays_inline(store: FilesystemCassetteStore) -> None:
    exact = b"y" * BLOB_THRESHOLD
    directory = record(store, [draft(0, resp=response(0, exact))])
    assert "text" in json.loads((directory / "frames.jsonl").read_bytes())["response"]["body"]


def test_blobs_are_deduplicated(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    large = b"z" * (BLOB_THRESHOLD + 5)
    record(store, [draft(0, resp=response(0, large)), draft(1, resp=response(1, large))])
    record(store, [draft(0, resp=response(0, large))], REF.__replace__(trial=1))
    assert [p.name for p in (tmp_path / "cassettes" / "sim" / "blobs").iterdir()] == [sha256_hex(large)]


def test_writes_leave_no_temporary_files(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    record(store, [draft(0, resp=response(0, b"q" * (BLOB_THRESHOLD + 1)))])
    names = [p.name for p in (tmp_path / "cassettes").rglob("*")]
    assert not [name for name in names if name.startswith(".")]


def test_rerecording_replaces_the_cassette(store: FilesystemCassetteStore) -> None:
    record(store, [draft(0), draft(1)])
    record(store, [draft(0)])
    assert len(store.reader(REF).steps()) == 1


def test_empty_trajectory_has_the_genesis_hash(store: FilesystemCassetteStore) -> None:
    record(store, [])
    reader = store.reader(REF)
    assert reader.steps() == ()
    assert reader.manifest.trajectory_hash == GENESIS_HASH
    assert reader.verify_chain()


# ---------------------------------------------------------------- writer ordering


def test_drafts_in_any_order_are_written_in_step_order(store: FilesystemCassetteStore) -> None:
    record(store, [draft(2), draft(0), draft(1)])
    assert [r.step for r in store.reader(REF).steps()] == [0, 1, 2]


def test_gaps_are_rejected(store: FilesystemCassetteStore) -> None:
    with pytest.raises(CassetteError, match=r"missing \[1\]"):
        record(store, [draft(0), draft(2)])
    assert not store.exists(REF)


def test_steps_must_start_at_zero(store: FilesystemCassetteStore) -> None:
    with pytest.raises(CassetteError, match="contiguous"):
        record(store, [draft(1)])


def test_duplicate_steps_are_rejected(store: FilesystemCassetteStore) -> None:
    writer = store.writer(REF)
    writer.append(draft(0))
    with pytest.raises(CassetteError, match="twice"):
        writer.append(draft(0))


def test_a_writer_finishes_once(store: FilesystemCassetteStore) -> None:
    writer = store.writer(REF)
    writer.append(draft(0))
    writer.finish(manifest)
    with pytest.raises(CassetteError, match="already"):
        writer.finish(manifest)
    with pytest.raises(CassetteError, match="already"):
        writer.append(draft(1))


def test_manifest_must_describe_the_trajectory(store: FilesystemCassetteStore) -> None:
    writer = store.writer(REF)
    writer.append(draft(0))
    with pytest.raises(CassetteError, match="manifest"):
        writer.finish(lambda h, n: manifest(GENESIS_HASH, n))


def test_spool_drafts_merge_into_one_chain(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    spool = tmp_path / "tool.spool"
    spool.write_bytes(
        encode_draft(draft(1)) + b"\n" + encode_draft(draft(3, resp=response(3, b"\x00\xff", (FAULT,))))
    )
    writer = store.writer(REF)
    writer.append(draft(0))
    writer.append(draft(2))
    writer.add_spool(spool)
    writer.add_spool(tmp_path / "absent.spool")
    writer.finish(manifest)
    reader = store.reader(REF)
    assert [r.step for r in reader.steps()] == [0, 1, 2, 3]
    assert reader.steps()[3].faults == (FAULT,)
    assert reader.verify_chain()


def test_malformed_spool_is_rejected(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    path = tmp_path / "bad.spool"
    path.write_bytes(b'{"step": 0}\n')
    with pytest.raises(CassetteError, match="not a step draft"):
        store.writer(REF).add_spool(path)


def test_spool_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "deep.spool"
    path.write_bytes(b"[" * 70 + b"]" * 70 + b"\n")
    with pytest.raises(InputLimitError, match="deeper"):
        read_spool(path)
    path.write_bytes(encode_draft(draft(0)))
    monkeypatch.setattr("flightdeck.cassette.spool.MAX_LINE_BYTES", 10)
    with pytest.raises(InputLimitError, match="longer than 10"):
        read_spool(path)
    with pytest.raises(InputLimitError, match="spool line limit"):
        encode_draft(draft(0))


# ---------------------------------------------------------------- reader


def test_lookup_is_exact_on_channel_key_and_occurrence(store: FilesystemCassetteStore) -> None:
    same = request(5)
    record(store, [draft(0, same, occurrence=0), draft(1, same, occurrence=1), draft(2)])
    reader = store.reader(REF)
    key = key_for(Channel.TOOL, same)
    assert reader.lookup(Channel.TOOL, key, 0).step == 0  # type: ignore[union-attr]
    assert reader.lookup(Channel.TOOL, key, 1).step == 1  # type: ignore[union-attr]
    assert reader.lookup(Channel.TOOL, key, 2) is None
    assert reader.lookup(Channel.MODEL, key, 0) is None
    assert reader.lookup(Channel.TOOL, "0" * 64, 0) is None


def test_response_frames_carry_recorded_faults_and_headers(store: FilesystemCassetteStore) -> None:
    record(store, [draft(0, resp=response(0, faults=(FAULT,)))])
    reader = store.reader(REF)
    frame = reader.response_frame(reader.steps()[0])
    assert frame == response(0, faults=(FAULT,))


def test_notifications_have_no_response_frame(store: FilesystemCassetteStore) -> None:
    note = Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.NOTIFICATION,
        body=b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
    )
    writer = store.writer(REF)
    writer.append(
        StepDraft(
            step=0,
            channel=Channel.TOOL,
            era=Era.MCP_2025_11_25,
            key=key_for(Channel.TOOL, note),
            occurrence=0,
            vt_ms=0,
            request=note,
            response=None,
        )
    )
    writer.finish(manifest)
    reader = store.reader(REF)
    assert reader.response_frame(reader.steps()[0]) is None
    assert reader.request_frame(reader.steps()[0]) == note


def test_missing_cassette_is_an_error(store: FilesystemCassetteStore) -> None:
    assert not store.exists(REF)
    with pytest.raises(CassetteError, match="no cassette"):
        store.reader(REF)


def _frames(store: FilesystemCassetteStore, tmp_path: Path) -> Path:
    return tmp_path / "cassettes" / "sim" / REF.path() / "frames.jsonl"


def test_edited_record_breaks_the_chain(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    record(store, [draft(0), draft(1)])
    path = _frames(store, tmp_path)
    lines = path.read_bytes().splitlines()
    value = json.loads(lines[0])
    value["vt_ms"] = 999
    path.write_bytes(canonical(value) + b"\n" + lines[1] + b"\n")
    assert not store.reader(REF).verify_chain()


def test_rehashed_record_still_breaks_the_link(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    record(store, [draft(0), draft(1)])
    path = _frames(store, tmp_path)
    lines = path.read_bytes().splitlines()
    value = json.loads(lines[0])
    value["vt_ms"] = 999
    del value["hash"]
    value["hash"] = hash_value(value)
    path.write_bytes(canonical(value) + b"\n" + lines[1] + b"\n")
    assert not store.reader(REF).verify_chain()


def test_non_canonical_line_or_unknown_member_breaks_the_chain(
    store: FilesystemCassetteStore, tmp_path: Path
) -> None:
    record(store, [draft(0)])
    path = _frames(store, tmp_path)
    value = json.loads(path.read_bytes())
    path.write_bytes(json.dumps(value).encode() + b"\n")
    assert not store.reader(REF).verify_chain()
    value["extra"] = 1
    path.write_bytes(canonical(value) + b"\n")
    assert not store.reader(REF).verify_chain()


def test_manifest_naming_another_trajectory_breaks_the_chain(
    store: FilesystemCassetteStore, tmp_path: Path
) -> None:
    record(store, [draft(0)])
    path = tmp_path / "cassettes" / "sim" / REF.path() / "manifest.json"
    path.write_bytes(canonical(manifest("1" * 64, 1)))
    assert not store.reader(REF).verify_chain()


def test_an_edited_outcome_breaks_the_chain(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    """A pull request that turns a recorded fail into a pass is caught (manifest seal)."""
    record(store, [draft(0)])
    path = tmp_path / "cassettes" / "sim" / REF.path() / "manifest.json"
    assert store.reader(REF).verify_chain()
    value = json.loads(path.read_bytes())
    value["outcome"]["verdict"] = "fail" if value["outcome"]["verdict"] == "pass" else "pass"
    path.write_bytes(canonical(value))
    assert not store.reader(REF).verify_chain()


def test_a_manifest_without_a_seal_breaks_the_chain(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    record(store, [draft(0)])
    path = tmp_path / "cassettes" / "sim" / REF.path() / "manifest.json"
    value = json.loads(path.read_bytes())
    del value["seal"]
    path.write_bytes(canonical(value))
    assert not store.reader(REF).verify_chain()


def test_a_rewrite_removes_the_old_manifest_before_the_frames(
    store: FilesystemCassetteStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash after the frames are replaced leaves no manifest, never a stale one."""
    record(store, [draft(0)])
    directory = tmp_path / "cassettes" / "sim" / REF.path()
    real = store_module.atomic_write

    def crash_after_frames(path: Path, data: bytes) -> None:
        real(path, data)
        if path.name == "frames.jsonl":
            raise OSError("crash")

    monkeypatch.setattr(store_module, "atomic_write", crash_after_frames)
    with pytest.raises(OSError, match="crash"):
        record(store, [draft(0), draft(1)])
    assert not (directory / "manifest.json").exists()
    assert list(store.refs("sim")) == []


def test_consistent_forgery_is_caught_at_lookup(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    """A record whose request was swapped and whose chain was recomputed still
    cannot be served: its request does not produce its key (I1)."""
    original = request(1)
    record(store, [draft(0, original)])
    path = _frames(store, tmp_path)
    value = json.loads(path.read_bytes())
    value["request"]["body"] = {"size": 2, "text": "{}"}
    del value["hash"]
    value["hash"] = hash_value(value)
    path.write_bytes(canonical(value) + b"\n")
    # A consistent forger recomputes the manifest's seal too.
    (path.parent / "manifest.json").write_bytes(canonical(sealed_manifest(manifest(value["hash"], 1))))
    reader = store.reader(REF)
    assert reader.verify_chain()
    with pytest.raises(CassetteError, match="does not match its key"):
        reader.lookup(Channel.TOOL, key_for(Channel.TOOL, original), 0)


def test_truncated_frames_file_is_rejected(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    record(store, [draft(0)])
    path = _frames(store, tmp_path)
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(CassetteError, match="truncated"):
        store.reader(REF)


def test_malformed_record_and_manifest_are_rejected(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    record(store, [draft(0)])
    path = _frames(store, tmp_path)
    good = path.read_bytes()
    path.write_bytes(b'{"step": "zero"}\n')
    with pytest.raises(CassetteError, match="not a step record"):
        store.reader(REF)
    path.write_bytes(good)
    (path.parent / "manifest.json").write_bytes(b"[]")
    with pytest.raises(CassetteError, match="not a valid manifest"):
        store.reader(REF)


def test_duplicate_coordinates_are_rejected(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    with pytest.raises(CassetteError, match="repeats the coordinates"):
        record(store, [draft(0, request(1)), draft(1, request(1))])
    record(store, [draft(0, request(1)), draft(1, request(2))])
    path = _frames(store, tmp_path)
    lines = path.read_bytes().splitlines()
    second = json.loads(lines[1])
    second["key"] = json.loads(lines[0])["key"]
    path.write_bytes(lines[0] + b"\n" + canonical(second) + b"\n")
    with pytest.raises(CassetteError, match="repeats the coordinates"):
        store.reader(REF)


def test_tampered_or_missing_blob_is_an_error(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    large = b"b" * (BLOB_THRESHOLD + 1)
    record(store, [draft(0, resp=response(0, large))])
    blob = tmp_path / "cassettes" / "sim" / "blobs" / sha256_hex(large)
    blob.write_bytes(b"c" * len(large))
    reader = store.reader(REF)
    with pytest.raises(CassetteError, match="does not match its hash"):
        reader.response_frame(reader.steps()[0])
    blob.unlink()
    with pytest.raises(CassetteError, match="missing"):
        reader.response_frame(reader.steps()[0])


def test_body_size_mismatch_is_an_error(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    record(store, [draft(0)])
    path = _frames(store, tmp_path)
    value = json.loads(path.read_bytes())
    value["response"]["body"]["size"] = 1
    path.write_bytes(canonical(value) + b"\n")
    reader = store.reader(REF)
    with pytest.raises(CassetteError, match="declares 1"):
        reader.response_frame(reader.steps()[0])


# ---------------------------------------------------------------- input safety


@pytest.mark.parametrize(
    "field",
    [
        {"subject": ".."},
        {"task": "a/b"},
        {"fault_plan": "/abs"},
        {"corpus": ""},
        {"task": ".hidden"},
        {"subject": "blobs"},
    ],
)
def test_unsafe_reference_components_are_refused(
    store: FilesystemCassetteStore, field: dict[str, str]
) -> None:
    ref = REF.__replace__(**field)
    with pytest.raises(InputLimitError):
        store.writer(ref)
    with pytest.raises(InputLimitError):
        store.exists(ref)


def test_symlink_escaping_the_root_is_refused(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "cassettes" / "sim").mkdir(parents=True)
    (tmp_path / "cassettes" / "sim" / "shop").symlink_to(outside, target_is_directory=True)
    with pytest.raises(InputLimitError, match="outside"):
        store.writer(REF)


@pytest.mark.parametrize("nofollow", [getattr(os, "O_NOFOLLOW", 0), 0], ids=["unix", "windows"])
def test_symlinked_cassette_file_is_refused(
    store: FilesystemCassetteStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, nofollow: int
) -> None:
    # Windows has no O_NOFOLLOW, so there the link is looked for before opening.
    flags = files_module._READ_FLAGS & ~files_module._NOFOLLOW | nofollow
    monkeypatch.setattr(files_module, "_READ_FLAGS", flags)
    monkeypatch.setattr(files_module, "_NOFOLLOW", nofollow)
    record(store, [draft(0)])
    path = _frames(store, tmp_path)
    copy = tmp_path / "copy.jsonl"
    copy.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(copy)
    with pytest.raises(InputLimitError, match="symlink"):
        store.reader(REF)


def test_oversized_frames_and_lines_are_refused(
    store: FilesystemCassetteStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record(store, [draft(0), draft(1)])
    monkeypatch.setattr("flightdeck.cassette.store.MAX_LINE_BYTES", 50)
    with pytest.raises(InputLimitError, match=r"frames\.jsonl:1 is longer than 50"):
        store.reader(REF)
    monkeypatch.setattr("flightdeck.cassette.store.MAX_MANIFEST_BYTES", 50)
    with pytest.raises(InputLimitError, match=r"manifest\.json is larger than 50"):
        store.reader(REF)
    monkeypatch.setattr("flightdeck.cassette.store.MAX_MANIFEST_BYTES", 10_000)
    monkeypatch.setattr("flightdeck.cassette.store.MAX_FRAMES_BYTES", 100)
    with pytest.raises(InputLimitError, match=r"frames\.jsonl is larger than 100"):
        store.reader(REF)


def test_deeply_nested_record_is_refused(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    record(store, [draft(0)])
    path = _frames(store, tmp_path)
    path.write_bytes(b"[" * 65 + b"]" * 65 + b"\n")
    with pytest.raises(InputLimitError, match="deeper than 64"):
        store.reader(REF)


def test_brackets_inside_strings_do_not_count_as_depth(store: FilesystemCassetteStore) -> None:
    nested = json.dumps({"text": "[" * 500 + '\\"{' * 100}).encode()
    record(store, [draft(0, resp=response(0, nested))])
    assert store.reader(REF).verify_chain()


@pytest.mark.parametrize(
    ("data", "deepest"),
    [
        (b'["\\\\", ["x"]]', 2),  # an escaped backslash does not escape the closing quote
        (b'{"a": "\\"[[[["}', 1),  # an escaped quote does not end the string
        (b'[["\\\\\\"]"]]', 2),  # backslash pair, then an escaped quote
    ],
)
def test_depth_reads_escapes_as_json_does(data: bytes, deepest: int) -> None:
    check_depth(data, limit=deepest)
    with pytest.raises(InputLimitError):
        check_depth(data, limit=deepest - 1)


@pytest.mark.parametrize(
    "hostile",
    [
        b'"' + b'\\"' * 500_000,  # escaped quotes with no closing quote
        b'"' + b'\\"' * 500_000 + b"\\",  # the same, ending in a lone backslash
    ],
)
def test_depth_check_is_linear_on_unterminated_strings(hostile: bytes) -> None:
    """Before the fix 80 KB of this took minutes; 1 MB must now take well under a second."""
    started = time.monotonic()
    check_depth(hostile)
    assert time.monotonic() - started < 2.0


def test_writer_refuses_records_the_reader_would_refuse(
    store: FilesystemCassetteStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("flightdeck.cassette.store.MAX_LINE_BYTES", 50)
    with pytest.raises(CassetteError, match="larger than 50"):
        record(store, [draft(0)])
    monkeypatch.setattr("flightdeck.cassette.store.MAX_LINE_BYTES", 10_000)
    monkeypatch.setattr("flightdeck.cassette.store.MAX_FRAMES_BYTES", 100)
    with pytest.raises(CassetteError, match="larger than 100"):
        record(store, [draft(0)])


def test_blob_references_must_be_sha256_hex(tmp_path: Path) -> None:
    blobs = BlobStore(tmp_path / "blobs")
    for bad in ("../x", "A" * 64, "0" * 63, "/etc/passwd"):
        with pytest.raises(InputLimitError):
            blobs.get(bad)


def test_reader_rejects_a_non_regular_frames_file(tmp_path: Path) -> None:
    directory = tmp_path / "c"
    directory.mkdir()
    (directory / "manifest.json").write_bytes(canonical(manifest(GENESIS_HASH, 0)))
    os.mkfifo(directory / "frames.jsonl")
    with pytest.raises(InputLimitError, match="not a regular file"):
        FilesystemTrajectoryReader(directory, BlobStore(tmp_path / "blobs"))


# ---------------------------------------------------------------- listing and gc


def test_refs_lists_complete_cassettes_in_order(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    second = REF.__replace__(task="t02", seed=-3, trial=4)
    record(store, [draft(0)], second)
    record(store, [draft(0)])
    incomplete = tmp_path / "cassettes" / "sim" / "shop" / "t03" / "clean" / "s1-t0"
    incomplete.mkdir(parents=True)
    (tmp_path / "cassettes" / "sim" / "shop" / "t04" / "clean" / "odd").mkdir(parents=True)
    (tmp_path / "cassettes" / "sim" / "shop" / "t04" / "clean" / "odd" / "manifest.json").write_text("{}")
    assert list(store.refs("sim")) == [REF, second]
    assert list(store.refs("other")) == []


def test_gc_removes_only_unreferenced_blobs(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    kept = b"k" * (BLOB_THRESHOLD + 1)
    dropped = b"d" * (BLOB_THRESHOLD + 1)
    record(store, [draft(0, resp=response(0, kept)), draft(1, req=request(1, b"r" * (BLOB_THRESHOLD + 1)))])
    other = REF.__replace__(trial=9)
    record(store, [draft(0, resp=response(0, dropped))], other)
    blobs = tmp_path / "cassettes" / "sim" / "blobs"
    (blobs / "README").write_text("not a blob")
    assert store.gc("sim") == 0
    record(store, [draft(0)], other)
    assert store.gc("sim") == 1
    assert sorted(p.name for p in blobs.iterdir()) == sorted(
        ["README", sha256_hex(kept), sha256_hex(b"r" * (BLOB_THRESHOLD + 1))]
    )
    assert store.gc("sim") == 0


def test_gc_deletes_nothing_when_a_cassette_is_unreadable(
    store: FilesystemCassetteStore, tmp_path: Path
) -> None:
    record(store, [draft(0, resp=response(0, b"u" * (BLOB_THRESHOLD + 1)))])
    _frames(store, tmp_path).write_bytes(b"garbage\n")
    with pytest.raises(CassetteError):
        store.gc("sim")
    assert len(list((tmp_path / "cassettes" / "sim" / "blobs").iterdir())) == 1


def test_gc_of_an_empty_corpus(store: FilesystemCassetteStore) -> None:
    assert store.gc("sim") == 0


def test_step_records_decode_with_the_contract_struct(store: FilesystemCassetteStore) -> None:
    directory = record(store, [draft(0)])
    line = (directory / "frames.jsonl").read_bytes().splitlines()[0]
    assert isinstance(msgspec.json.decode(line, type=StepRecord), StepRecord)


def test_missing_frames_file_is_an_error(store: FilesystemCassetteStore, tmp_path: Path) -> None:
    record(store, [draft(0)])
    _frames(store, tmp_path).unlink()
    with pytest.raises(CassetteError, match="missing"):
        store.reader(REF)


@pytest.mark.parametrize(
    ("body", "message"),
    [({"size": 1, "b64": "!!"}, "invalid base64"), ({"size": 1}, "neither text, b64 nor blob")],
)
def test_malformed_bodies_are_errors(
    store: FilesystemCassetteStore, tmp_path: Path, body: dict[str, object], message: str
) -> None:
    record(store, [draft(0)])
    path = _frames(store, tmp_path)
    value = json.loads(path.read_bytes())
    value["response"]["body"] = body
    path.write_bytes(canonical(value) + b"\n")
    reader = store.reader(REF)
    with pytest.raises(CassetteError, match=message):
        reader.response_frame(reader.steps()[0])
