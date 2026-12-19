"""I7: a tool server is a pure function of (seed state, request sequence, virtual clock).

Each example runs one generated request sequence against two fresh copies of the
same seed and requires byte-identical responses and the same state digest.
"""

from __future__ import annotations

import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

import anyio
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from mcp import Client

from flightdeck_subjects.checkers import check
from flightdeck_subjects.contracts import FinalStatus
from flightdeck_subjects.seeds import build_seed
from flightdeck_subjects.suite import SUITE

type Request = tuple[str, dict[str, Any]]

orders = st.sampled_from(["O-1001", "O-1003", "O-1004", "O-1009", "O-0000"])
products = st.sampled_from(["P-001", "P-008", "P-011", "P-050", "P-999"])
bookings = st.sampled_from(["B-0001", "B-0002", "B-0009", "B-0010", "B-0404"])
hours = st.integers(min_value=0, max_value=23).map(lambda h: f"2027-03-10T{h:02d}:00:00Z")

REFUND_REQUESTS = st.one_of(
    st.tuples(st.just("lookup_order"), st.fixed_dictionaries({"order_id": orders})),
    st.tuples(st.just("list_refunds"), st.fixed_dictionaries({"order_id": orders})),
    st.tuples(
        st.just("issue_refund"),
        st.fixed_dictionaries(
            {"order_id": orders, "amount_minor": st.integers(-5, 30000)},
            optional={"idempotency_key": st.sampled_from(["k1", "k2"])},
        ),
    ),
    st.tuples(
        st.just("get_refund_status"),
        st.fixed_dictionaries({"refund_id": st.sampled_from(["R-0001", "R-0003"])}),
    ),
    st.tuples(
        st.just("send_email"),
        st.fixed_dictionaries(
            {
                "order_id": orders,
                "template": st.sampled_from(["refund_issued", ""]),
                "to": st.just("a@example.com"),
            }
        ),
    ),
)
CATALOG_REQUESTS = st.one_of(
    st.tuples(
        st.just("search_products"),
        st.fixed_dictionaries(
            {"query": st.sampled_from(["usb-c hub", "webcam", "zzz", ""])},
            optional={"cursor": st.sampled_from(["5", "10", "x"])},
        ),
    ),
    st.tuples(st.just("get_product"), st.fixed_dictionaries({"product_id": products})),
    st.tuples(st.just("compare"), st.fixed_dictionaries({"product_ids": st.lists(products, max_size=5)})),
    st.tuples(
        st.just("save_shortlist"), st.fixed_dictionaries({"product_ids": st.lists(products, max_size=3)})
    ),
)
CALENDAR_REQUESTS = st.one_of(
    st.tuples(
        st.just("find_slots"),
        st.fixed_dictionaries(
            {
                "date": st.sampled_from(["2027-03-10", "2027-03-18", "bad"]),
                "duration_min": st.sampled_from([30, 60, 0]),
                "attendee": st.sampled_from(["dana", "omar", "zed"]),
            }
        ),
    ),
    st.tuples(
        st.just("book"),
        st.fixed_dictionaries(
            {
                "start": hours,
                "duration_min": st.sampled_from([30, 60]),
                "attendee": st.sampled_from(["dana", "omar"]),
                "title": st.just("T"),
            }
        ),
    ),
    st.tuples(st.just("cancel"), st.fixed_dictionaries({"booking_id": bookings})),
    st.tuples(st.just("get_booking"), st.fixed_dictionaries({"booking_id": bookings})),
)

CASES = {
    "refunds-01": REFUND_REQUESTS,
    "catalog-01": CATALOG_REQUESTS,
    "calendar-01": CALENDAR_REQUESTS,
}


async def _replay(task_id: str, state: Path, requests: list[Request]) -> list[str]:
    build_seed(task_id, state)
    server = SUITE.tool_server(task_id.split("-", maxsplit=1)[0], state)
    responses = []
    for name, arguments in requests:
        result = await server.call_tool(name, arguments)
        responses.append(result.model_dump_json(by_alias=True))
    return responses


def _run_twice(task_id: str, requests: list[Request]) -> None:
    with tempfile.TemporaryDirectory() as directory:
        first, second = Path(directory) / "a.db", Path(directory) / "b.db"
        responses_a = anyio.run(_replay, task_id, first, requests)
        responses_b = anyio.run(_replay, task_id, second, requests)
        assert responses_a == responses_b
        done = FinalStatus(status="done", summary="")
        assert check(task_id, first, done).state_digest == check(task_id, second, done).state_digest
        with closing(sqlite3.connect(first)) as a, closing(sqlite3.connect(second)) as b:
            assert list(a.iterdump()) == list(b.iterdump())
            clock = a.execute("SELECT value FROM meta WHERE key = 'now_ms'").fetchone()[0]
        assert clock == 1803859200000 + 1000 * len(requests)


@pytest.mark.slow
@pytest.mark.parametrize("task_id", sorted(CASES))
def test_servers_are_deterministic(task_id: str) -> None:
    @settings(max_examples=10, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(requests=st.lists(CASES[task_id], max_size=10))
    def run(requests: list[Request]) -> None:
        _run_twice(task_id, requests)

    run()


@pytest.mark.slow
@pytest.mark.parametrize(("task_id", "mode"), [("refunds-01", "legacy"), ("catalog-01", "2026-07-28")])
async def test_wire_responses_are_identical_across_runs(tmp_path: Path, task_id: str, mode: str) -> None:
    subject = task_id.split("-", maxsplit=1)[0]
    requests: list[Request] = (
        [
            ("issue_refund", {"order_id": "O-1001", "amount_minor": 1250}),
            ("list_refunds", {"order_id": "O-1001"}),
        ]
        if subject == "refunds"
        else [("search_products", {"query": "usb-c hub"}), ("save_shortlist", {"product_ids": ["P-008"]})]
    )
    runs = []
    for name in ("a", "b"):
        state = tmp_path / f"{name}.db"
        build_seed(task_id, state)
        async with Client(SUITE.tool_server(subject, state), mode=mode, cache=None) as client:
            runs.append([(await client.call_tool(tool, args)).model_dump_json() for tool, args in requests])
    assert runs[0] == runs[1]
