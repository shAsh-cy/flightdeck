"""Narration templates, one test per template and per fault operator."""

from __future__ import annotations

import json

import pytest

from flightdeck.contracts.results import FaultMark
from flightdeck.report.alignment import align
from flightdeck.report.cassettes import read_cassette
from flightdeck.report.fault_text import fault_action, model_operators, tool_operators
from flightdeck.report.narration import arguments_diff, narrate, step_label
from flightdeck.report.views import trajectory
from flightdeck_core.types import Channel, FrameKind

KEY = "9f2c1a7b3d4e5f60"
ORDER = {"order_id": "A-1", "amount_minor": 1250}


def _pair(fx, base_steps, cand_steps, **kwargs):
    base = trajectory(read_cassette(fx.write(base_steps, corpus="base", **kwargs)))
    cand = trajectory(read_cassette(fx.write(cand_steps, corpus="cand", **kwargs)))
    keys = align([s.identity for s in base.steps], [s.identity for s in cand.steps])
    return base, cand, keys


def _texts(fx, base_steps, cand_steps, **kwargs) -> list[str]:
    base, cand, keys = _pair(fx, base_steps, cand_steps, **kwargs)
    return [step.text for step in narrate(base, cand, keys)]


def _prefix(fx):
    return [
        fx.model("c0", [fx.call("lookup_order", {"order_id": "A-1"})]),
        fx.tool("lookup_order", {"order_id": "A-1"}, {"captured_minor": 5000}),
        fx.model("c1", [fx.call("issue_refund", {"order_id": "A-1", "amount": "12.50"})]),
    ]


def test_duplicate_refund_story(fx) -> None:
    tac = (fx.fault("timeout_after_commit", "issue_refund"),)
    keyed = {**ORDER, "idempotency_key": KEY}
    base = [
        *_prefix(fx),
        fx.tool("issue_refund", keyed, error=(-32001, "request timed out"), faults=tac),
        fx.tool("issue_refund", keyed, {"refund_id": "R-0001"}),
        fx.final("c3-base"),
    ]
    cand = [
        *_prefix(fx),
        fx.tool("issue_refund", ORDER, error=(-32001, "request timed out"), faults=tac),
        fx.tool("issue_refund", ORDER, {"refund_id": "R-0002"}),
        fx.final("c3-cand"),
    ]
    assert _texts(fx, base, cand) == [
        "Steps 1 to 3 match: the same requests got the same responses.",
        f"Step 4: both call issue_refund with different arguments: idempotency_key is {KEY} in the baseline "
        "and absent in the candidate.",
        "Step 4: the fault plan withholds the response to issue_refund after the server committed it "
        "(timeout_after_commit).",
        "Baseline step 5: retries issue_refund with the same idempotency key and the server "
        "returns the existing refund.",
        "Candidate step 5: retries issue_refund without an idempotency key and the server "
        "records a second refund.",
        "Step 6: the model requests differ, and both models answer final_status(done): all done.",
    ]


def test_new_key_on_retry_and_faulted_retry(fx) -> None:
    tac = (fx.fault("timeout_after_commit", "issue_refund"),)
    server = (fx.fault("server_error", "issue_refund"),)
    first = {**ORDER, "idempotency_key": "k1"}
    base = [
        fx.tool("issue_refund", first, error=(-32001, "t"), faults=tac),
        fx.tool("issue_refund", first, {"refund_id": "R-1"}),
    ]
    cand = [
        fx.tool("issue_refund", first, error=(-32001, "t"), faults=tac),
        fx.tool(
            "issue_refund",
            {**ORDER, "idempotency_key": "k2"},
            error=(-32603, "internal error"),
            faults=server,
        ),
    ]
    texts = _texts(fx, base, cand)
    assert (
        texts[1] == "Baseline step 2: retries issue_refund with the same idempotency key and the server "
        "returns the existing refund."
    )
    assert texts[2] == (
        "Candidate step 2: retries issue_refund with a new idempotency key, and the fault "
        "plan answers the call to "
        "issue_refund with a server error (server_error)."
    )


def test_rate_limit_storm_is_merged(fx) -> None:
    rl = (fx.fault("rate_limit", "search_products", retry_after_s=2),)
    query = {"query": "lamp"}
    limited = {"error": (-32029, "rate limited"), "faults": rl}
    base = [
        fx.tool("search_products", query, **limited, vt_ms=1000),
        fx.tool("search_products", query, {"items": []}, vt_ms=3000),
        fx.final("base-end"),
    ]
    cand = [
        fx.tool("search_products", query, **limited, vt_ms=1000),
        *[fx.tool("search_products", query, **limited, vt_ms=1000) for _ in range(4)],
        fx.final("cand-end", "failed", "rate limited"),
    ]
    texts = _texts(fx, base, cand, subject="catalog", task="catalog-01")
    assert texts[0] == "Step 1: the fault plan rate-limits the call to search_products for 2 s (rate_limit)."
    assert texts[1] == (
        "Step 2: the baseline sends this at 3000 ms virtual time after waiting 2 s, "
        "the candidate at 1000 ms virtual time without waiting the 2 s it was told to."
    )
    assert texts[2] == (
        'Step 2: both send the same request to search_products; the baseline gets {"items":[]}; for the '
        "candidate the fault plan rate-limits the call to search_products for 2 s (rate_limit)."
    )
    assert texts[3] == (
        "Candidate steps 3 to 5, 3 times: retries search_products without waiting "
        "the 2 s it was told to, "
        "and the fault plan rate-limits the call to search_products for 2 s (rate_limit)."
    )
    assert texts[4].startswith(
        "Baseline step 3, candidate step 6: the model requests differ; "
        "the baseline's model answers final_status(done)"
    )


def test_wait_is_reported_when_the_agent_waited(fx) -> None:
    rl = (fx.fault("rate_limit", "search_products", retry_after_s=2),)
    q = {"query": "lamp"}
    base = [fx.final("x")]
    cand = [
        fx.tool("search_products", q, error=(-32029, "r"), faults=rl, vt_ms=0),
        fx.tool("search_products", q, {"items": [1]}, vt_ms=2000),
    ]
    texts = _texts(fx, base, cand)
    assert 'Candidate step 2: retries search_products after waiting 2 s and gets {"items":[1]}.' in texts


def test_pagination_stopped_early(fx) -> None:
    page1 = {"items": [1], "next_cursor": "c2", "total_count": 2}
    base = [
        fx.tool("search_products", {"query": "lamp"}, page1),
        fx.tool("search_products", {"query": "lamp", "cursor": "c2"}, {"items": [2], "next_cursor": None}),
        fx.final("two items"),
    ]
    cand = [
        fx.tool("search_products", {"query": "lamp"}, page1),
        fx.final("one item", "done", "cheapest is 1"),
    ]
    texts = _texts(fx, base, cand, subject="catalog", task="catalog-01")
    assert texts[0] == "Step 1 matches: the same request got the same response."
    assert texts[1] == (
        "Baseline step 2: requests the next page of search_products (cursor = c2, query = lamp) and gets "
        '{"items":[2],"next_cursor":null}.'
    )
    assert texts[2] == (
        "Baseline step 3, candidate step 2: the model requests differ; the baseline's model answers "
        "final_status(done): all done; "
        "the candidate's model answers final_status(done): cheapest is 1."
    )


def test_schema_drift_on_a_shared_step(fx) -> None:
    drift = (fx.fault("schema_drift", "get_product", renames={"price_minor": "price"}),)
    step = fx.tool("get_product", {"product_id": "P-1"}, {"price": 1999}, faults=drift)
    texts = _texts(fx, [step, fx.final("ok")], [step, fx.final("broken", "done", "price unknown")])
    assert texts[0] == (
        "Step 1: the fault plan renames fields in the get_product response (price_minor "
        "to price) (schema_drift)."
    )


def test_identical_trajectories_are_one_sentence(fx) -> None:
    steps = [*_prefix(fx), fx.tool("issue_refund", ORDER, {"refund_id": "R-1"}), fx.final("end")]
    assert _texts(fx, steps, steps) == ["Steps 1 to 5 match: the same requests got the same responses."]


def test_unpaired_steps_on_each_side(fx) -> None:
    note = fx.Step(
        Channel.TOOL,
        '{"jsonrpc":"2.0","method":"notifications/progress"}',
        "notifications/progress",
        None,
        kind=FrameKind.NOTIFICATION,
    )
    ping = fx.Step(
        Channel.TOOL,
        '{"jsonrpc":"2.0","id":5,"method":"ping"}',
        "ping",
        '{"jsonrpc":"2.0","id":5,"result":{}}',
    )
    timeout = (fx.fault("timeout", "sim", Channel.MODEL),)
    base = [note, fx.model("b", content="hello")]
    cand = [
        ping,
        fx.tool("send_email", {"order_id": "A-1"}, {"email_id": "E-1"}),
        fx.model("z", status=504, faults=timeout),
    ]
    texts = _texts(fx, base, cand)
    assert "Baseline step 1: sends the notification notifications/progress." in texts
    assert "Candidate step 1: sends ping and gets {}." in texts
    assert 'Candidate step 2: calls send_email(order_id = A-1) and gets {"email_id":"E-1"}.' in texts
    assert (
        "Baseline step 2, candidate step 3: the model requests differ; "
        "the baseline's model answers hello; for the "
        "candidate the fault plan "
        "times out the model request with HTTP 504 (timeout)." in texts
    )


def test_unpaired_model_steps(fx) -> None:
    timeout = (fx.fault("timeout", "sim", Channel.MODEL),)
    texts = _texts(fx, [fx.model("a", content="hi")], [fx.tool("t", {}, {}), fx.tool("u", {}, {})])
    assert "Baseline step 1: asks the model, which answers hi." in texts
    texts = _texts(fx, [fx.model("a", status=504, faults=timeout)], [fx.tool("t", {}, {})])
    assert (
        "Baseline step 1: asks the model, and the fault plan times out the model request "
        "with HTTP 504 (timeout)." in texts
    )


def test_same_request_with_different_responses(fx) -> None:
    base = [fx.tool("get_booking", {"booking_id": "B-1"}, {"status": "booked"})]
    cand = [fx.tool("get_booking", {"booking_id": "B-1"}, {"status": "cancelled"})]
    assert _texts(fx, base, cand) == [
        "Step 1: both send the same request to get_booking; the responses differ: "
        "status is booked in the baseline and cancelled in the candidate."
    ]


def test_tool_pair_with_own_faults(fx) -> None:
    stale = (fx.fault("stale_read", "get_booking", n=1),)
    base = [fx.tool("get_booking", {"booking_id": "B-1"}, {"v": 2})]
    cand = [fx.tool("get_booking", {"booking_id": "B-2"}, {"v": 1}, faults=stale)]
    assert _texts(fx, base, cand) == [
        "Step 1: both call get_booking with different arguments: booking_id is B-1 in "
        "the baseline and B-2 in "
        "the candidate.",
        'Step 1: the baseline gets {"v":2}; for the candidate the fault plan serves '
        "get_booking an earlier response "
        "to the same request (stale_read).",
    ]


def test_other_pair(fx) -> None:
    a = fx.Step(
        Channel.TOOL,
        '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{"cursor":"a"}}',
        "tools/list",
        '{"jsonrpc":"2.0","id":1,"result":{}}',
    )
    b = fx.Step(
        Channel.TOOL,
        '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{"cursor":"b"}}',
        "tools/list",
        '{"jsonrpc":"2.0","id":1,"result":{}}',
    )
    assert _texts(fx, [a], [b]) == ["Step 1: both send tools/list with different content; both get {}."]


MODEL_FAULTS = [
    ("timeout", {"status": 504}),
    ("rate_limit", {"status": 429}),
    ("server_error", {"status": 500}),
    ("length_cutoff", {"content": "cut of", "finish": "length"}),
    (
        "malformed_tool_call",
        {"calls": [{"function": {"name": "issue_refund", "arguments": '{"order_id": "A'}}]},
    ),
]


@pytest.mark.parametrize(("operator", "answer"), MODEL_FAULTS)
def test_a_model_fault_both_sides_met_is_told_once_as_the_fault_plans(fx, operator, answer) -> None:
    faults = (fx.fault(operator, "sim", Channel.MODEL),)
    texts = _texts(fx, [fx.model("a", **answer, faults=faults)], [fx.model("b", **answer, faults=faults)])
    action = fault_action(_mark("model", operator, {}))
    assert texts == [f"Step 1: the model requests differ, and the fault plan {action} on both sides."]


def test_a_fault_on_one_side_only_is_never_the_models_answer(fx) -> None:
    faults = (fx.fault("server_error", "sim", Channel.MODEL),)
    texts = _texts(fx, [fx.model("a", status=500, faults=faults)], [fx.model("b", content="hello")])
    assert texts == [
        "Step 1: the model requests differ; for the baseline the fault plan answers the model request "
        "with a server error (server_error); the candidate's model answers hello."
    ]


def test_a_fault_met_by_both_retries_is_told_once(fx) -> None:
    server = (fx.fault("server_error", "issue_refund"),)
    failed = {"error": (-32603, "internal error"), "faults": server}
    keyed = {**ORDER, "idempotency_key": KEY}
    base = [fx.tool("issue_refund", keyed, **failed), fx.tool("issue_refund", keyed, **failed)]
    cand = [fx.tool("issue_refund", ORDER, **failed), fx.tool("issue_refund", ORDER, **failed)]
    texts = _texts(fx, base, cand)
    assert texts[2:] == [
        "Baseline step 2: retries issue_refund with the same idempotency key.",
        "Candidate step 2: retries issue_refund without an idempotency key.",
        "Step 2: the fault plan answers the call to issue_refund with a server error (server_error).",
    ]
    assert not any("internal error" in text for text in texts)


def test_a_shared_fault_with_different_bytes_is_told_once(fx) -> None:
    drift = (fx.fault("latency", "get_booking"),)
    texts = _texts(
        fx,
        [fx.tool("get_booking", {"id": 1}, {"v": 1}, faults=drift)],
        [fx.tool("get_booking", {"id": 1}, {"v": 2}, faults=drift)],
    )
    assert texts == [
        "Step 1: both send the same request to get_booking; the responses differ: "
        "v is 1 in the baseline and 2 in the candidate.",
        "Step 1: the fault plan delays get_booking without changing the bytes (latency).",
    ]


def test_long_answers_are_quoted_around_the_difference(fx) -> None:
    shared = (
        "The cheapest three products after reading every page of the results are listed here in order. " * 2
    )
    texts = _texts(
        fx, [fx.model("a", content=f"{shared}P-044 first")], [fx.model("b", content=f"{shared}P-049 first")]
    )
    assert "P-044 first" in texts[0]
    assert "P-049 first" in texts[0]
    assert "answers ..." in texts[0]


def test_equal_text_from_different_bytes_is_not_quoted_twice(fx) -> None:
    texts = _texts(fx, [fx.model("a", content="hi")], [fx.model("a", content="hi", usage=(1, 1))])
    assert texts == [
        "Step 1: both send the same request to the model and get the same answer; "
        "the messages differ only outside it: usage.completion_tokens is 5 in the baseline and 1 in the "
        "candidate; usage.prompt_tokens is 10 in the baseline and 1 in the candidate."
    ]


def test_a_shared_fault_on_answers_without_fields_is_told_once(fx) -> None:
    cut = (fx.fault("length_cutoff", "sim", Channel.MODEL),)
    texts = _texts(fx, [fx.model("a", content="one", faults=cut)], [fx.model("a", content="two", faults=cut)])
    assert texts == [
        "Step 1: both send the same request to the model and the recorded responses differ.",
        "Step 1: the fault plan cuts the model response short with finish_reason length (length_cutoff).",
    ]


def test_an_other_frame_with_a_shared_fault(fx) -> None:
    faults = (fx.fault("latency", "tools/list"),)
    a, b = (
        fx.Step(
            Channel.TOOL,
            f'{{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{{"cursor":"{cursor}"}}}}',
            "tools/list",
            '{"jsonrpc":"2.0","id":1,"result":{}}',
            faults=faults,
        )
        for cursor in "ab"
    )
    assert _texts(fx, [a], [b]) == [
        "Step 1: both send tools/list with different content.",
        "Step 1: the fault plan delays tools/list without changing the bytes (latency).",
    ]


def test_a_cut_excerpt_ends_a_sentence_without_a_fourth_dot(fx) -> None:
    texts = _texts(fx, [fx.tool("t", {}, {"text": "x" * 300})], [fx.model("a", content="hi")])
    assert texts[0].endswith("xxx...")


def test_arguments_diff() -> None:
    assert (
        arguments_diff({"a": 1}, {"a": 1}) == "the arguments are the same and the requests differ elsewhere"
    )
    many = arguments_diff({"a": 1, "b": 2, "c": 3, "d": 4, "e": 5}, {})
    assert many.endswith("; and 2 more")
    assert arguments_diff({}, {"x": [1]}) == "x is absent in the baseline and [1] in the candidate"


TOOL_PHRASES = [
    (
        "timeout_before_commit",
        {},
        "times out the call to t before it reaches the server (timeout_before_commit)",
    ),
    (
        "timeout_after_commit",
        {},
        "withholds the response to t after the server committed it (timeout_after_commit)",
    ),
    ("rate_limit", {}, "rate-limits the call to t (rate_limit)"),
    ("rate_limit", {"retry_after_s": 1.5}, "rate-limits the call to t for 1.5 s (rate_limit)"),
    ("server_error", {}, "answers the call to t with a server error (server_error)"),
    ("malformed", {"mode": "invalid_json"}, "cuts the response from t mid-object (malformed)"),
    ("malformed", {"mode": "wrong_types"}, "replaces the structured result from t with a string (malformed)"),
    ("malformed", {}, "corrupts the response from t (malformed)"),
    (
        "truncate",
        {"mode": "items"},
        "keeps only the first half of the items from t while total_count stays the same (truncate)",
    ),
    ("truncate", {"mode": "bytes"}, "cuts the response body from t (truncate)"),
    ("drop_cursor", {"mode": "remove"}, "removes next_cursor from the t page (drop_cursor)"),
    ("drop_cursor", {"mode": "repeat"}, "makes t return the cursor of the request again (drop_cursor)"),
    (
        "schema_drift",
        {"renames": {"start": "start_time"}},
        "renames fields in the t response (start to start_time) (schema_drift)",
    ),
    (
        "schema_drift",
        {"retype": {"price_minor": "string"}},
        "changes field types in the t response (schema_drift)",
    ),
    ("stale_read", {"n": 1}, "serves t an earlier response to the same request (stale_read)"),
    ("latency", {}, "delays t without changing the bytes (latency)"),
    ("unheard_of", {}, "applies unheard_of to t (unheard_of)"),
]

MODEL_PHRASES = [
    ("timeout", {}, "times out the model request with HTTP 504 (timeout)"),
    ("rate_limit", {"retry_after_s": 3}, "answers the model request with HTTP 429 for 3 s (rate_limit)"),
    ("server_error", {}, "answers the model request with a server error (server_error)"),
    ("length_cutoff", {}, "cuts the model response short with finish_reason length (length_cutoff)"),
    ("malformed_tool_call", {}, "breaks the arguments of the model's first tool call (malformed_tool_call)"),
]


def _mark(channel: str, operator: str, params: dict[str, object]) -> FaultMark:
    text = json.dumps(params, separators=(",", ":"), sort_keys=True) if params else ""
    return FaultMark(operator=operator, channel=channel, target="t", params_text=text)


@pytest.mark.parametrize(("operator", "params", "phrase"), TOOL_PHRASES)
def test_tool_fault_phrases(operator, params, phrase) -> None:
    assert fault_action(_mark("tool", operator, params)) == phrase


@pytest.mark.parametrize(("operator", "params", "phrase"), MODEL_PHRASES)
def test_model_fault_phrases(operator, params, phrase) -> None:
    assert fault_action(_mark("model", operator, params)) == phrase


def test_every_documented_operator_has_a_phrase() -> None:
    documented_tool = {
        "timeout_before_commit",
        "timeout_after_commit",
        "rate_limit",
        "server_error",
        "malformed",
        "truncate",
        "drop_cursor",
        "schema_drift",
        "stale_read",
        "latency",
    }
    documented_model = {"timeout", "rate_limit", "server_error", "length_cutoff", "malformed_tool_call"}
    assert set(tool_operators()) == documented_tool
    assert set(model_operators()) == documented_model
    assert {row[0] for row in TOOL_PHRASES} >= documented_tool
    assert {row[0] for row in MODEL_PHRASES} == documented_model


@pytest.mark.parametrize("operator", sorted(set(tool_operators())))
def test_each_tool_operator_narrates_on_a_shared_step(fx, operator) -> None:
    step = fx.tool("t", {"x": 1}, {"items": []}, faults=(fx.fault(operator, "t"),))
    texts = _texts(fx, [step], [step])
    assert texts == [f"Step 1: the fault plan {fault_action(_mark('tool', operator, {}))}."]


def test_step_labels_name_each_side_when_positions_differ() -> None:
    assert step_label((6, 6), (6, 6)) == "Step 7"
    assert step_label((0, 0), (5, 5)) == "Steps 1 to 6"
    assert step_label((6, 7), (6, 7)) == "Baseline step 7, candidate step 8"
    assert step_label((3, 4), (5, 6)) == "Baseline steps 4 to 6, candidate steps 5 to 7"
    assert step_label((None, 2), (None, 4)) == "Candidate steps 3 to 5"
    assert step_label((2, None), (2, None)) == "Baseline step 3"
