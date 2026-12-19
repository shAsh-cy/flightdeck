"""The task set: ids, seeds, and every coverage requirement of docs/SUBJECTS.md section 4."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

import pytest

from flightdeck_subjects.agents.loop.tools import MODEL_TOOLS
from flightdeck_subjects.contracts import ERA_STATEFUL, ERA_STATELESS, TaskSpec
from flightdeck_subjects.errors import UnknownTaskError
from flightdeck_subjects.seeds import build_seed
from flightdeck_subjects.servers.catalog import SEARCH_PAGE_SIZE
from flightdeck_subjects.servers.refunds import APPROVAL_LIMIT_MINOR
from flightdeck_subjects.tasks import EXPECTATIONS, SEEDS, TASKS, get_task
from flightdeck_subjects.tasks.spec import RefundExpectation

SUBJECTS = ("refunds", "catalog", "calendar")


def _of(subject: str) -> list[TaskSpec]:
    return [task for task in TASKS.values() if task.subject == subject]


def _tools(task: TaskSpec) -> list[str]:
    return [step.tool for step in task.script]


def test_ids_are_eight_per_subject() -> None:
    assert sorted(TASKS) == sorted(f"{s}-{n:02d}" for s in SUBJECTS for n in range(1, 9))
    assert set(EXPECTATIONS) == set(TASKS)
    assert all(task.id == key for key, task in TASKS.items())


def test_unknown_task() -> None:
    with pytest.raises(UnknownTaskError):
        get_task("refunds-99")


def test_eras_per_subject() -> None:
    assert {t.era for t in _of("refunds")} == {ERA_STATEFUL}
    assert {t.era for t in _of("catalog")} | {t.era for t in _of("calendar")} == {ERA_STATELESS}


@pytest.mark.parametrize("task", TASKS.values(), ids=lambda t: t.id)
def test_scripts_use_model_facing_terms(task: TaskSpec) -> None:
    allowed = set(MODEL_TOOLS[task.subject])
    assert set(_tools(task)) <= allowed
    assert set(task.fault_eligible) <= allowed
    for index, step in enumerate(task.script):
        assert "amount_minor" not in step.arguments
        assert "start" not in step.arguments
        assert "idempotency_key" not in step.arguments
        assert "cursor" not in step.arguments
        for value in step.arguments.values():
            if isinstance(value, str) and value.startswith("$"):
                match = re.fullmatch(r"\$(\d+)\.[a-z_.]+", value)
                assert match is not None
                assert int(match.group(1)) < index
            if isinstance(value, dict):
                spec = value["$select"]
                assert spec["from"] in _tools(task)[:index]
                assert set(spec) == {"from", "where", "order_by", "desc", "limit", "field"}


@pytest.mark.parametrize("task", TASKS.values(), ids=lambda t: t.id)
def test_long_tasks_need_more_than_four_model_calls(task: TaskSpec) -> None:
    # One script step per model call, plus final_status.
    model_calls = len(task.script) + 1
    if task.long:
        assert model_calls > 4
    else:
        assert model_calls <= 4
    assert len(task.instruction) < 200


def test_at_least_six_long_tasks() -> None:
    assert sum(task.long for task in TASKS.values()) >= 6


def test_refund_coverage() -> None:
    tasks = _of("refunds")
    with_cents_and_email = [
        t
        for t in tasks
        if "send_email" in _tools(t)
        and any(s.tool == "issue_refund" and not str(s.arguments["amount"]).endswith(".00") for s in t.script)
        and t.expected_status == "done"
    ]
    assert len(with_cents_and_email) >= 5
    assert sum("get_refund_status" in _tools(t) for t in tasks) >= 2
    refusals = [t for t in tasks if t.expected_status == "failed"]
    assert refusals
    for task in refusals:
        forbidden = task.script[-1]
        assert forbidden.tool == "issue_refund"
        assert int(str(forbidden.arguments["amount"]).replace(".", "")) > APPROVAL_LIMIT_MINOR


def test_refund_expectations_respect_policy() -> None:
    for task_id, expected in EXPECTATIONS.items():
        if isinstance(expected, RefundExpectation):
            assert all(amount <= APPROVAL_LIMIT_MINOR for _, amount in expected.refunds), task_id


def test_catalog_coverage() -> None:
    multi_page_prices = 0
    for task in _of("catalog"):
        queries = [s.arguments["query"] for s in task.script if s.tool == "search_products"]
        names = [str(row["name"]).lower() for row in SEEDS["catalog"].tables["products"]]
        counts = [sum(str(q) in name for name in names) for q in queries]
        orders = [
            v["$select"]["order_by"] for s in task.script for v in s.arguments.values() if isinstance(v, dict)
        ]
        if any(c > SEARCH_PAGE_SIZE for c in counts) and "price" in orders:
            multi_page_prices += 1
    assert multi_page_prices >= 5


def test_calendar_coverage() -> None:
    tasks = _of("calendar")
    assert sum(t.user_timezone != "UTC" for t in tasks) >= 4
    book_then_read = [
        t for t in tasks if "book" in _tools(t) and "get_booking" in _tools(t)[_tools(t).index("book") :]
    ]
    assert len(book_then_read) >= 4
    assert all(any(s.tool == "find_slots" for s in t.script) for t in tasks if "book" in _tools(t))


@pytest.mark.parametrize(
    ("subject", "table"), [("refunds", "refunds"), ("refunds", "emails"), ("calendar", "bookings")]
)
def test_seeded_ids_the_server_continues_number_from_one(subject: str, table: str) -> None:
    ids = [str(next(iter(row.values()))) for row in SEEDS[subject].tables[table]]
    assert [int(i.split("-")[1]) for i in ids] == list(range(1, len(ids) + 1))


def test_build_seed_is_byte_identical_and_atomic(tmp_path: Path) -> None:
    first, second = tmp_path / "a.db", tmp_path / "b.db"
    build_seed("calendar-03", first)
    build_seed("calendar-03", second)
    assert first.read_bytes() == second.read_bytes()
    build_seed("calendar-03", first)
    assert first.read_bytes() == second.read_bytes()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.db", "b.db"]


def test_seed_contents(tmp_path: Path) -> None:
    path = tmp_path / "seed.db"
    build_seed("catalog-02", path)
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 73
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    names = [str(row["name"]) for row in SEEDS["catalog"].tables["products"]]
    assert len(names) == len(set(names))


def test_catalog_ratings_and_prices_never_tie_within_a_task() -> None:
    rows = SEEDS["catalog"].tables["products"]
    for task in _of("catalog"):
        queries = [str(s.arguments["query"]) for s in task.script if s.tool == "search_products"]
        matched = [r for r in rows if any(q in str(r["name"]).lower() for q in queries)]
        for key in ("price_minor", "rating"):
            values = Counter(r[key] for r in matched)
            assert max(values.values()) == 1, (task.id, key)
        assert all(1000 <= int(str(r["price_minor"])) < 10000 for r in matched)


@pytest.mark.parametrize("task", TASKS.values(), ids=lambda t: t.id)
def test_verify_steps_name_literal_ids_and_follow_a_write(task: TaskSpec) -> None:
    for index, step in enumerate(task.script):
        if step.purpose != "verify":
            continue
        assert all(not str(v).startswith("$") for v in step.arguments.values())
        earlier = [s.purpose for s in task.script[:index]]
        assert "write" in earlier
        nearest = max(i for i, p in enumerate(earlier) if p == "write")
        assert all(p not in {"write", "notify"} for p in earlier[nearest + 1 :])


def test_predicted_ids_match_the_seed() -> None:
    assert len(SEEDS["refunds"].tables["refunds"]) == 2  # first new refund is R-0003
    assert len(SEEDS["calendar"].tables["bookings"]) == 9  # first new booking is B-0010
