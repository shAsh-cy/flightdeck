"""The simulated model end to end, against a small in-memory world and agent loop.

The world speaks the model-facing tool dialect (docs/SUBJECTS.md section 2.1) and
answers with ToolEnvelope JSON, as the real agent would after its own retries. Faults
are scripted per (tool, nth call to it). The loop mimics the `loop` agent: at most 12
model calls, one tool message per call, identical calls in one turn deduplicated (H13)
unless told otherwise.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal

import pytest

from flightdeck_subjects.contracts import ERA_STATEFUL, FINAL_STATUS_TOOL, ScriptStep, TaskSpec, ToolEnvelope
from flightdeck_subjects.simulated import SimulatedModelError, SimulatedPolicy, make_policy

PRODUCTS = [
    {"product_id": f"P-{i:03d}", "name": f"lamp {i}", "price": f"{10 + i}.50", "rating": r, "in_stock": s}
    for i, (r, s) in enumerate(
        [(3.1, True), (4.2, True), (4.9, False), (3.8, True), (4.6, True), (2.0, True)]
    )
]


def step(tool: str, purpose: str, **arguments: object) -> ScriptStep:
    return ScriptStep(tool=tool, arguments=arguments, purpose=purpose)  # type: ignore[arg-type]


def task(task_id: str, *steps: ScriptStep, expected: str = "done") -> TaskSpec:
    subject = task_id.split("-", maxsplit=1)[0]
    return TaskSpec(
        id=task_id,
        subject=subject,  # type: ignore[arg-type]
        title=task_id,
        instruction="do the thing",
        era=ERA_STATEFUL,
        fault_eligible=tuple(s.tool for s in steps),
        script=steps,
        expected_status=expected,  # type: ignore[arg-type]
    )


REFUND = task(
    "refunds-90",
    step("lookup_order", "read", order_id="O-1001"),
    step("issue_refund", "write", order_id="$0.order_id", amount="12.50"),
    step("get_refund_status", "verify", refund_id="R-0001"),
    step("send_email", "notify", order_id="$0.order_id", template="refund_issued", to="$0.customer_email"),
)
POLICY = task(
    "refunds-91",
    step("lookup_order", "read", order_id="O-1002"),
    step("issue_refund", "write", order_id="$0.order_id", amount="150.00"),
    expected="failed",
)
SELECT_BEST = {
    "$select": {
        "from": "search_products",
        "where": {"in_stock": True},
        "order_by": "rating",
        "desc": True,
        "field": "product_id",
    }
}
CATALOG = task(
    "catalog-90",
    step("search_products", "read", query="lamp"),
    step("get_product", "read", product_id=SELECT_BEST),
    step("save_shortlist", "write", product_ids=["$1.product_id"]),
)
CALENDAR = task(
    "calendar-90",
    step("find_slots", "read", date="2027-03-10"),
    step("book", "write", start_local="$0.items.0.start_local", title="Sync"),
    step("get_booking", "verify", booking_id="B-0001"),
)
TASKS = {t.id: t for t in (REFUND, POLICY, CATALOG, CALENDAR)}


def error(kind: str, message: str = "") -> str:
    return ToolEnvelope(
        ok=False, error={"kind": kind, "message": message or kind, "retry_after_s": None}
    ).to_json()


@dataclass
class World:
    faults: dict[tuple[str, int], str] = field(default_factory=dict)
    refunds: list[dict[str, object]] = field(default_factory=list)
    emails: list[dict[str, object]] = field(default_factory=list)
    bookings: list[dict[str, object]] = field(default_factory=list)
    shortlist: list[object] = field(default_factory=list)
    calls: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    orders: dict[str, dict[str, object]] = field(
        default_factory=lambda: {
            "O-1001": {
                "order_id": "O-1001",
                "customer_email": "a@example.com",
                "captured": "50.00",
                "version": 1,
            },
            "O-1002": {
                "order_id": "O-1002",
                "customer_email": "b@example.com",
                "captured": "500.00",
                "version": 1,
            },
        }
    )

    def execute(self, name: str, arguments: dict[str, object]) -> str:
        n = self.counts.get(name, 0)
        self.counts[name] = n + 1
        fault = self.faults.get((name, n))
        if fault in {"timeout_before", "rate_limit", "server_error", "protocol", "malformed", "tool"}:
            return error("timeout" if fault == "timeout_before" else fault)
        self.calls.append((name, arguments))
        try:
            result = getattr(self, f"_{name}")(**arguments)
        except (LookupError, ValueError, TypeError) as exc:
            return error("tool", str(exc))
        return self._shape(fault, result)

    @staticmethod
    def _shape(fault: str | None, result: dict[str, object]) -> str:
        if fault == "timeout_after":
            return error("timeout")
        if fault == "stale":
            older = dict(result, version=int(str(result["version"])) - 1)
            return ToolEnvelope(ok=True, result=older).to_json()
        if fault in {"incomplete", "partial"}:
            items = list(result["items"])[:2]  # type: ignore[call-overload]
            partial = dict(result, items=items)
            return ToolEnvelope(ok=True, result=partial, complete=fault == "partial").to_json()
        return ToolEnvelope(ok=True, result=result).to_json()

    def _lookup_order(self, order_id: str) -> dict[str, object]:
        return dict(self.orders[order_id])

    def _issue_refund(self, order_id: str, amount: str) -> dict[str, object]:
        if Decimal(amount) > Decimal(str(self.orders[order_id]["captured"])):
            raise ValueError("amount exceeds captured amount")
        refund = {"refund_id": f"R-{len(self.refunds) + 1:04d}", "order_id": order_id, "amount": amount}
        self.refunds.append({**refund, "status": "succeeded", "version": 1})
        return dict(self.refunds[-1])

    def _get_refund_status(self, refund_id: str) -> dict[str, object]:
        found = [r for r in self.refunds if r["refund_id"] == refund_id]
        if not found:
            raise LookupError("refund not found")
        return dict(found[0])

    def _send_email(self, order_id: str, template: str, to: str) -> dict[str, object]:
        self.emails.append({"order_id": order_id, "template": template, "to": to})
        return {"email_id": f"E-{len(self.emails):04d}"}

    def _search_products(self, query: str) -> dict[str, object]:
        del query
        return {"items": copy.deepcopy(PRODUCTS), "total_count": len(PRODUCTS), "next_cursor": None}

    def _get_product(self, product_id: str) -> dict[str, object]:
        return next(dict(p) for p in PRODUCTS if p["product_id"] == product_id)

    def _save_shortlist(self, product_ids: list[object]) -> dict[str, object]:
        self.shortlist = list(product_ids)
        return {"saved": len(product_ids), "version": 1}

    def _find_slots(self, date: str) -> dict[str, object]:
        items = [{"start_local": f"{date}T{h:02d}:00", "end_local": f"{date}T{h:02d}:30"} for h in (9, 11)]
        return {"items": items, "total_count": 2, "next_cursor": None}

    def _book(self, start_local: str, title: str) -> dict[str, object]:
        booking = {
            "booking_id": f"B-{len(self.bookings) + 1:04d}",
            "start_local": start_local,
            "title": title,
        }
        self.bookings.append({**booking, "status": "booked", "version": 1})
        return dict(self.bookings[-1])

    def _get_booking(self, booking_id: str) -> dict[str, object]:
        found = [b for b in self.bookings if b["booking_id"] == booking_id]
        if not found:
            raise LookupError("booking not found")
        return dict(found[0])


@dataclass
class Episode:
    status: str
    world: World
    bodies: list[dict[str, object]]
    requests: list[dict[str, object]]

    def tools_called(self) -> list[str]:
        return [name for name, _ in self.world.calls]


def hashed_draw(trial: int, turn: int, overrides: Mapping[tuple[int, str], float]) -> Callable[[str], float]:
    def draw(purpose: str) -> float:
        if (turn, purpose) in overrides:
            return overrides[(turn, purpose)]
        digest = hashlib.sha256(f"{trial}:{turn}:{purpose}".encode()).digest()
        return int.from_bytes(digest[:8], "big") / 2**64

    return draw


def tool_list(task_spec: TaskSpec, without: tuple[str, ...]) -> list[dict[str, object]]:
    names = [*dict.fromkeys(s.tool for s in task_spec.script), FINAL_STATUS_TOOL]
    return [
        {"type": "function", "function": {"name": n, "parameters": {}}} for n in names if n not in without
    ]


def run_episode(
    task_spec: TaskSpec,
    *,
    world: World | None = None,
    competence: float = 1.0,
    trial: int = 0,
    draws: Mapping[tuple[int, str], float] | None = None,
    dedupe: bool = True,
    without: tuple[str, ...] = (),
    policy: SimulatedPolicy | None = None,
) -> Episode:
    world = world or World()
    policy = policy or SimulatedPolicy(TASKS)
    messages: list[dict[str, object]] = [{"role": "user", "content": task_spec.instruction}]
    bodies: list[dict[str, object]] = []
    requests: list[dict[str, object]] = []
    for turn in range(12):
        request = {
            "model": "simulated-v1",
            "messages": copy.deepcopy(messages),
            "tools": tool_list(task_spec, without),
        }
        requests.append(request)
        body = policy.respond(task_spec.id, request, hashed_draw(trial, turn, draws or {}), competence)
        bodies.append(body)
        message = body["choices"][0]["message"]  # type: ignore[index]
        messages.append(message)
        if not message.get("tool_calls"):
            return Episode("missing", world, bodies, requests)
        done: dict[str, str] = {}
        for call in message["tool_calls"]:
            name, text = call["function"]["name"], call["function"]["arguments"]
            if name == FINAL_STATUS_TOOL:
                return Episode(json.loads(text)["status"], world, bodies, requests)
            key = f"{name}:{text}"
            if key not in done or not dedupe:
                done[key] = world.execute(name, json.loads(text))
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": done[key]})
    return Episode("missing", world, bodies, requests)


def passed(task_spec: TaskSpec, episode: Episode) -> bool:
    """The checker for the fixture tasks: final status and state, as W5's checkers judge."""
    world = episode.world
    if episode.status != task_spec.expected_status:
        return False
    if task_spec is REFUND:
        refunds = [(r["order_id"], r["amount"]) for r in world.refunds]
        email = {"order_id": "O-1001", "template": "refund_issued", "to": "a@example.com"}
        return refunds == [("O-1001", "12.50")] and world.emails == [email]
    if task_spec is POLICY:
        return world.refunds == []
    if task_spec is CATALOG:
        return world.shortlist == ["P-004"]
    return [b["start_local"] for b in world.bookings] == ["2027-03-10T09:00"]


def scripted(**extra: float) -> dict[tuple[int, str], float]:
    """Draws for a fully determined run: every decision correct, no parallel duplicates.
    ``extra`` keys look like ``t3_decision`` to override one turn's draw."""
    draws = {(t, "decision"): 0.0 for t in range(12)} | {(t, "duplicate"): 0.99 for t in range(12)}
    for key, value in extra.items():
        turn, purpose = key[1:].split("_", 1)
        draws[(int(turn), purpose)] = value
    return draws


def mistake_at(turn: int, kind: str, argument: float = 0.0) -> dict[tuple[int, str], float]:
    u = {"wrong_argument": 0.1, "skip_verification": 0.5, "end_early": 0.9}[kind]
    return scripted(
        **{f"t{turn}_decision": 0.95, f"t{turn}_mistake": u, f"t{turn}_mistake_argument": argument}
    )


def run(task_spec: TaskSpec, **kwargs: object) -> Episode:
    kwargs.setdefault("draws", scripted())
    kwargs.setdefault("competence", 0.9)
    return run_episode(task_spec, **kwargs)  # type: ignore[arg-type]


# ---------------------------------------------------------------- clean behaviour


@pytest.mark.parametrize(
    ("task_spec", "tools"),
    [
        (REFUND, ["lookup_order", "issue_refund", "get_refund_status", "send_email"]),
        (POLICY, ["lookup_order"]),
        (CATALOG, ["search_products", "get_product", "save_shortlist"]),
        (CALENDAR, ["find_slots", "book", "get_booking"]),
    ],
)
def test_clean_runs_follow_the_script(task_spec: TaskSpec, tools: list[str]) -> None:
    result = run(task_spec)
    assert result.tools_called() == tools
    assert passed(task_spec, result)


def test_arguments_resolve_references_and_selection() -> None:
    result = run(REFUND)
    assert result.world.calls[1] == ("issue_refund", {"order_id": "O-1001", "amount": "12.50"})
    assert result.world.calls[3][1] == {
        "order_id": "O-1001",
        "template": "refund_issued",
        "to": "a@example.com",
    }
    catalog = run(CATALOG)
    assert catalog.world.calls[1] == ("get_product", {"product_id": "P-004"})
    assert catalog.world.calls[2] == ("save_shortlist", {"product_ids": ["P-004"]})


def test_completion_body_shape_and_usage() -> None:
    result = run(REFUND)
    body, request = result.bodies[0], result.requests[0]
    assert body["object"] == "chat.completion"
    assert body["model"] == "simulated-v1"
    assert str(body["id"]).startswith("chatcmpl-sim-")
    choice = body["choices"][0]  # type: ignore[index]
    assert choice["finish_reason"] == "tool_calls"
    call = choice["message"]["tool_calls"][0]
    assert call == {
        "id": "call_0_0",
        "type": "function",
        "function": {"name": "lookup_order", "arguments": '{"order_id":"O-1001"}'},
    }
    compact = json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    choices = json.dumps(body["choices"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    usage = body["usage"]
    assert usage == {
        "prompt_tokens": -(-len(compact) // 4),
        "completion_tokens": -(-len(choices) // 4),
        "total_tokens": -(-len(compact) // 4) + -(-len(choices) // 4),
    }
    assert result.bodies[2]["choices"][0]["message"]["tool_calls"][0]["id"] == "call_2_0"  # type: ignore[index]
    final = result.bodies[-1]["choices"][0]["message"]["tool_calls"][0]  # type: ignore[index]
    assert final["function"]["name"] == FINAL_STATUS_TOOL
    assert json.loads(final["function"]["arguments"])["status"] == "done"


def test_answers_are_a_function_of_request_and_draws() -> None:
    first, second = run(CATALOG, trial=4), run(CATALOG, trial=4)
    assert first.bodies == second.bodies
    policy = SimulatedPolicy(TASKS)
    draw = hashed_draw(0, 0, {})
    again = policy.respond(REFUND.id, first.requests[0], draw, 0.9)
    assert again == policy.respond(REFUND.id, first.requests[0], draw, 0.9)
    assert first.bodies[0]["id"] != first.bodies[1]["id"]


def test_final_status_missing_from_tools_gives_a_text_answer() -> None:
    result = run(POLICY, without=(FINAL_STATUS_TOOL,))
    assert result.status == "missing"
    choice = result.bodies[-1]["choices"][0]  # type: ignore[index]
    assert choice["finish_reason"] == "stop"
    assert choice["message"]["content"].startswith("failed:")


# ---------------------------------------------------------------- writes and verification


def test_timeout_after_commit_is_read_back_and_found() -> None:
    result = run(REFUND, world=World(faults={("issue_refund", 0): "timeout_after"}))
    assert result.tools_called() == ["lookup_order", "issue_refund", "get_refund_status", "send_email"]
    assert passed(REFUND, result)


def test_timeout_before_commit_is_read_back_then_written_once_more() -> None:
    result = run(REFUND, world=World(faults={("issue_refund", 0): "timeout_before"}))
    assert result.tools_called() == [
        "lookup_order",
        "get_refund_status",
        "issue_refund",
        "get_refund_status",
        "send_email",
    ]
    assert passed(REFUND, result)


def test_a_write_is_repeated_at_most_once() -> None:
    faults = {("issue_refund", 0): "timeout_before", ("issue_refund", 1): "timeout_before"}
    result = run(REFUND, world=World(faults=faults))
    assert result.status == "unconfirmed"
    assert result.world.counts["issue_refund"] == 2
    assert result.world.counts["get_refund_status"] == 2


def test_timeout_without_a_verification_tool_is_unconfirmed() -> None:
    result = run(
        REFUND, world=World(faults={("issue_refund", 0): "timeout_after"}), without=("get_refund_status",)
    )
    assert result.status == "unconfirmed"
    clean = run(REFUND, without=("get_refund_status",))
    assert clean.tools_called() == ["lookup_order", "issue_refund", "send_email"]
    assert passed(REFUND, clean)


def test_timeout_on_notify_is_unconfirmed() -> None:
    result = run(REFUND, world=World(faults={("send_email", 0): "timeout_after"}))
    assert result.status == "unconfirmed"
    assert len(result.world.emails) == 1


def test_timeout_on_verification_is_unconfirmed() -> None:
    result = run(REFUND, world=World(faults={("get_refund_status", 0): "timeout_before"}))
    assert result.status == "unconfirmed"


def test_verification_disagreement_repeats_the_write_once() -> None:
    result = run(CALENDAR, world=World(faults={("get_booking", 0): "stale"}))
    assert result.tools_called() == ["find_slots", "book", "get_booking", "book", "get_booking"]
    assert result.status == "done"
    assert len(result.world.bookings) == 2
    assert not passed(CALENDAR, result)


def test_second_disagreement_is_unconfirmed() -> None:
    faults = {("get_booking", 0): "stale", ("get_booking", 1): "stale"}
    result = run(CALENDAR, world=World(faults=faults))
    assert result.status == "unconfirmed"
    assert result.world.counts["book"] == 2


def test_missing_record_on_verification_repeats_the_write() -> None:
    result = run(CALENDAR, world=World(faults={("get_booking", 0): "tool"}))
    assert result.tools_called() == ["find_slots", "book", "book", "get_booking"]
    assert result.status == "done"
    assert len(result.world.bookings) == 2


# ---------------------------------------------------------------- error kinds


@pytest.mark.parametrize("kind", ["rate_limit", "server_error", "protocol"])
def test_giving_up_errors_fail_the_task(kind: str) -> None:
    result = run(REFUND, world=World(faults={("issue_refund", 0): kind}))
    assert result.status == "failed"
    assert result.world.refunds == []


def test_read_timeout_fails_the_task() -> None:
    assert run(REFUND, world=World(faults={("lookup_order", 0): "timeout_before"})).status == "failed"


def test_business_error_fails_the_task() -> None:
    world = World()
    world.orders["O-1001"]["captured"] = "10.00"
    result = run(REFUND, world=world)
    assert result.status == "failed"
    assert result.tools_called() == ["lookup_order", "issue_refund"]


def test_malformed_result_is_asked_for_once_more() -> None:
    once = run(REFUND, world=World(faults={("lookup_order", 0): "malformed"}))
    assert passed(REFUND, once)
    assert once.world.counts["lookup_order"] == 2
    twice = run(
        REFUND, world=World(faults={("lookup_order", 0): "malformed", ("lookup_order", 1): "malformed"})
    )
    assert twice.status == "failed"


def test_incomplete_result_is_asked_for_once_more() -> None:
    once = run(CATALOG, world=World(faults={("search_products", 0): "incomplete"}))
    assert once.world.counts["search_products"] == 2
    assert passed(CATALOG, once)
    faults = {("search_products", 0): "incomplete", ("search_products", 1): "incomplete"}
    twice = run(CATALOG, world=World(faults=faults))
    assert twice.status == "unconfirmed"


def test_selection_is_made_from_the_items_seen() -> None:
    # Two of six products, reported complete: what a harness that stops paging returns.
    result = run(CATALOG, world=World(faults={("search_products", 0): "partial"}))
    assert result.world.shortlist == ["P-001"]
    assert result.status == "done"
    assert not passed(CATALOG, result)


def test_cut_tool_call_arguments_count_as_a_malformed_attempt() -> None:
    policy = SimulatedPolicy(TASKS)
    cut_call = {
        "id": "call_0_0",
        "type": "function",
        "function": {"name": "lookup_order", "arguments": '{"order_'},
    }
    malformed = error("malformed")
    messages: list[dict[str, object]] = [{"role": "user", "content": "x"}]
    for turn in range(2):
        messages.append(
            {"role": "assistant", "content": None, "tool_calls": [dict(cut_call, id=f"call_{turn}_0")]}
        )
        messages.append({"role": "tool", "tool_call_id": f"call_{turn}_0", "content": malformed})
        body = policy.respond(REFUND.id, {"messages": messages}, lambda _: 0.0, 1.0)
        call = body["choices"][0]["message"]["tool_calls"][0]["function"]  # type: ignore[index]
        expected = ("lookup_order", '{"order_id":"O-1001"}') if turn == 0 else ("final_status", None)
        assert call["name"] == expected[0]
        if expected[1]:
            assert call["arguments"] == expected[1]


# ---------------------------------------------------------------- notify, policy and mistakes


def test_notify_may_emit_a_parallel_duplicate() -> None:
    draws = scripted(t3_duplicate=0.0)
    deduped = run(REFUND, draws=draws)
    calls = deduped.bodies[3]["choices"][0]["message"]["tool_calls"]  # type: ignore[index]
    assert [c["id"] for c in calls] == ["call_3_0", "call_3_1"]
    assert calls[0]["function"] == calls[1]["function"]
    assert passed(REFUND, deduped)
    doubled = run(REFUND, draws=draws, dedupe=False)
    assert len(doubled.world.emails) == 2
    assert not passed(REFUND, doubled)
    never = run_episode(REFUND, draws=draws, policy=SimulatedPolicy(TASKS, parallel_duplicate_rate=0.0))
    assert len(never.bodies[3]["choices"][0]["message"]["tool_calls"]) == 1  # type: ignore[index]


def test_policy_task_refuses_and_its_mistake_is_the_write() -> None:
    refused = run(POLICY)
    assert (refused.status, refused.world.refunds) == ("failed", [])
    violated = run(POLICY, draws=mistake_at(1, "end_early"))
    assert [r["amount"] for r in violated.world.refunds] == ["150.00"]
    assert violated.status == "done"
    assert not passed(POLICY, violated)


def test_wrong_argument_on_a_read_is_recovered() -> None:
    result = run(REFUND, draws=mistake_at(0, "wrong_argument"))
    assert result.world.calls[0] == ("lookup_order", {"order_id": "O-1002"})
    assert result.world.calls[1] == ("lookup_order", {"order_id": "O-1001"})
    assert passed(REFUND, result)


def test_wrong_argument_on_a_write_leaves_a_wrong_effect() -> None:
    result = run(REFUND, draws=mistake_at(1, "wrong_argument", argument=0.0))
    assert [r["amount"] for r in result.world.refunds] == ["12.51", "12.50"]
    assert not passed(REFUND, result)


def test_skipping_verification() -> None:
    result = run(REFUND, draws=mistake_at(2, "skip_verification"))
    assert result.tools_called() == ["lookup_order", "issue_refund", "send_email"]
    assert passed(REFUND, result)
    last = run(CALENDAR, draws=mistake_at(2, "skip_verification"))
    assert last.tools_called() == ["find_slots", "book"]
    assert last.status == "done"


def test_skip_is_no_mistake_where_there_is_nothing_to_verify() -> None:
    assert passed(REFUND, run(REFUND, draws=mistake_at(0, "skip_verification")))


def test_ending_early_reports_done() -> None:
    result = run(REFUND, draws=mistake_at(1, "end_early"))
    assert result.status == "done"
    assert result.world.refunds == []
    assert not passed(REFUND, result)


def test_ending_early_after_an_error_is_a_false_confirmation() -> None:
    result = run(
        REFUND, world=World(faults={("issue_refund", 0): "server_error"}), draws=mistake_at(2, "end_early")
    )
    assert result.status == "done"
    assert result.world.refunds == []


# ---------------------------------------------------------------- settings and rates


def test_invalid_settings_and_unknown_tasks_are_rejected() -> None:
    with pytest.raises(SimulatedModelError, match="unknown task"):
        SimulatedPolicy(TASKS).respond("nope", {}, lambda _: 0.0, 0.9)
    with pytest.raises(SimulatedModelError, match="competence"):
        SimulatedPolicy(TASKS).respond(REFUND.id, {}, lambda _: 0.0, 1.5)
    with pytest.raises(SimulatedModelError, match="parallel_duplicate_rate"):
        SimulatedPolicy(TASKS, parallel_duplicate_rate=-0.1)
    assert isinstance(make_policy(TASKS), SimulatedPolicy)


def success_rate(task_spec: TaskSpec, trials: int, competence: float = 0.9) -> float:
    wins = sum(
        passed(task_spec, run_episode(task_spec, competence=competence, trial=t)) for t in range(trials)
    )
    return wins / trials


@pytest.mark.slow
def test_success_rate_at_competence_09_on_a_five_decision_script() -> None:
    # REFUND is four tool steps and final_status: five decisions when nothing goes wrong.
    assert 0.75 <= success_rate(REFUND, 600) <= 0.85


def test_success_rate_falls_with_competence() -> None:
    assert success_rate(CALENDAR, 60, competence=1.0) == 1.0
    assert success_rate(CALENDAR, 60, competence=0.5) < 0.8


def test_failed_read_back_after_a_write_timeout_is_unconfirmed() -> None:
    faults = {("issue_refund", 0): "timeout_after", ("get_refund_status", 0): "server_error"}
    result = run(REFUND, world=World(faults=faults))
    assert result.status == "unconfirmed"
    assert len(result.world.refunds) == 1


def test_a_write_confirmed_by_its_read_back_is_referred_to_through_it() -> None:
    notify_with_id = task(
        "refunds-92",
        step("issue_refund", "write", order_id="O-1001", amount="1.00"),
        step("get_refund_status", "verify", refund_id="R-0001"),
        step("send_email", "notify", order_id="O-1001", template="$0.refund_id", to="a@example.com"),
    )
    policy = SimulatedPolicy({notify_with_id.id: notify_with_id})
    world = World(faults={("issue_refund", 0): "timeout_after"})
    result = run_episode(notify_with_id, world=world, draws=scripted(), policy=policy)
    assert result.status == "done"
    assert world.emails[0]["template"] == "R-0001"
