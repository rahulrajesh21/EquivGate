"""Migration swarm: Coordinator, parallel Workers and Verifiers that talk only by @mention on a shared board.

Done when:
  * the board logs every post for humans, and the router delivers a tagged message (and its payload)
    to the tagged agents only; no agent can read the board;
  * the Coordinator splits the migration into non-overlapping tasks, caps the workers and pairs one
    Verifier per two Workers;
  * Verifiers compare each module with the legacy behaviour and answer DONE or a structured critique
    (function, legacy behaviour, observed divergence, required fix);
  * a task gets at most 3 reviews; the third failure is ESCALATED to the Coordinator for human review
    and nothing is submitted;
  * a swarm candidate goes through the normal replay, holdout, approval and certificate gates.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import mint_persona_token
from control import queue as q
from control import runs as rs
from control.candidates import CandidateRegistry
from control.runs import RunStore
from control.worker import JobContext, Worker
from engine.project import load_project
from scripts.reset_demo import reset_demo_state
from swarm import protocol as p
from swarm.board import Board, BoardRefused, read_board
from swarm.brains import BuggyBrain, ReferencePortBrain, WorkOrder
from swarm.planner import PlanError, assert_disjoint, plan_migration
from swarm.reviewer import Proposal, ProposedCall, ReviewRequest, ScriptedReviewer, parse_value
from swarm.router import MentionRouter
from swarm.runner import MergeConflict, merge_branches, rule_round_blocker, run_rule_round, run_swarm
from tests.fakes import RULE_ID, generator

ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}

MONEY = "modern_claims/money.py"
STORE = "modern_claims/store.py"
# Semantic bugs (the code still runs): rounding half up instead of down, and one claim counted twice.
ROUNDING_BUG = {MONEY: ("rounding=ROUND_DOWN)", 'rounding="ROUND_HALF_UP")')}
COUNT_BUG = {STORE: ("            claims_count,\n", "            claims_count + 1,\n")}
# A bug no training case reaches: depreciation is no longer floored at zero (no training item is that old).
DEPRECIATION = "modern_claims/depreciation.py"
FLOOR_BUG = {DEPRECIATION: ('max(Decimal("0.00"), Decimal("1.00") - (dep_rate * age_years))',
                            '(Decimal("1.00") - (dep_rate * age_years))')}
OLD_ITEM = ProposedCall(("{'rcv': '1000.00', 'depreciation_rate': '0.25', 'age_years': '5'}",))
FLOOR_PROPOSAL = Proposal("item_actual_cash_value", "Legacy floors the depreciation factor at zero; the port may not.",
                          (OLD_ITEM,))


@pytest.fixture()
def client() -> TestClient:
    reset_demo_state()
    return TestClient(app)


def start(client: TestClient, **body: Any) -> str:
    res = client.post("/api/runs/start", json={"mode": "SHADOW", "generator": "swarm", **body}, headers=ENGINEER)
    assert res.status_code == 200, res.text
    return res.json()["run_id"]


def reference(worker: str, run_id: str) -> ReferencePortBrain:
    return ReferencePortBrain()


def buggy(bugs: dict[str, tuple[str, str]], bad_attempts: int):
    return lambda worker, run_id: BuggyBrain(ReferencePortBrain(), bugs, bad_attempts)


ENTRY = "modern_claims_engine.py"


def swarm_handlers(brain_factory, max_workers: int | None = None) -> dict[str, Any]:
    """Loop 1 by the swarm (as agno_core.jobs.swarm_job does), Loop 2 by the fake patcher."""
    from control.worker import GeneratorStopped

    def loop1(ctx: JobContext) -> None:
        outcome = run_swarm(ctx.run_id, brain_factory=brain_factory, max_workers=max_workers,
                            check=ctx.check, progress=ctx.progress)
        if outcome.escalated:
            raise GeneratorStopped(f"Swarm escalated {len(outcome.escalated)} task(s) for human review: "
                                   + ", ".join(sorted(outcome.escalated)))

    return {q.LOOP1: loop1, q.LOOP2: generator()[q.LOOP2]}


# --- board and router ------------------------------------------------------------------------------


def test_router_delivers_a_tagged_message_and_its_payload_to_the_tagged_agents_only(client: TestClient) -> None:
    board, router = Board("run-router"), MentionRouter()
    board.subscribe(router.deliver)
    inboxes = {}
    for name in (p.COORDINATOR, "Worker-1", "Worker-2", "Verifier-1"):
        board.register(name)
        inboxes[name] = router.register(name)

    post = board.poster(p.COORDINATOR)
    assert not hasattr(post, "read") and not any(hasattr(post, a) for a in ("messages", "board"))
    post("@Worker-1 and @Verifier-1: here is T1", payload={"task": "T1 details"})
    post("Plan for everyone (nobody tagged)")
    post("@Worker-2 here is T2 @Nobody-9", payload={"task": "T2 details"})

    w1 = inboxes["Worker-1"].get_nowait()
    assert (w1.sender, w1.payload) == (p.COORDINATOR, {"task": "T1 details"})
    assert inboxes["Worker-1"].empty() and inboxes["Verifier-1"].qsize() == 1
    assert inboxes["Worker-2"].get_nowait().payload == {"task": "T2 details"}
    assert inboxes[p.COORDINATOR].empty()  # the author is never sent its own post
    assert [r for _, r in router.deliveries] == ["Worker-1", "Verifier-1", "Worker-2"]
    # The board itself keeps everything, for humans.
    logged = read_board("run-router")
    assert [m["mentions"] for m in logged] == [["Worker-1", "Verifier-1"], [], ["Worker-2"]]


def _task(tid: str, worker: str, verifier: str, files: list[str]) -> dict[str, Any]:
    return {"task": {"id": tid, "title": tid, "owned_files": files, "worker": worker, "verifier": verifier}}


def test_board_enforces_roles_ownership_and_the_three_attempt_cap(client: TestClient) -> None:
    board = Board("run-guard", max_attempts=3)
    for name in (p.COORDINATOR, "Worker-1", "Worker-2", "Verifier-1"):
        board.register(name)
    coord, w1, w2, v1 = (board.poster(n) for n in (p.COORDINATOR, "Worker-1", "Worker-2", "Verifier-1"))
    critique = {"function": "f", "legacy_behavior": "a", "observed_divergence": "b", "required_fix": "c"}

    coord("@Worker-1 T1", task_id="T1", status=p.ASSIGNED, payload=_task("T1", "Worker-1", "Verifier-1", ["m/a.py"]))
    with pytest.raises(BoardRefused, match="overlaps T1"):
        coord("@Worker-2 T2", task_id="T2", status=p.ASSIGNED, payload=_task("T2", "Worker-2", "Verifier-1", ["m/a.py"]))
    with pytest.raises(BoardRefused, match="Only Worker-1"):
        w2("@Verifier-1 T1", task_id="T1", status=p.IN_REVIEW, payload={"attempt": 1, "files": {"m/a.py": ""}})
    with pytest.raises(BoardRefused, match="may not write"):
        w1("@Verifier-1 T1", task_id="T1", status=p.IN_REVIEW, payload={"attempt": 1, "files": {"m/b.py": ""}})
    with pytest.raises(BoardRefused, match="Only Verifier-1"):
        w1("T1 DONE @Coordinator", task_id="T1", status=p.DONE)

    for attempt in (1, 2, 3):
        w1("@Verifier-1 T1", task_id="T1", status=p.IN_REVIEW, payload={"attempt": attempt, "files": {"m/a.py": ""}})
        if attempt < 3:
            with pytest.raises(BoardRefused, match="must give"):
                v1("@Worker-1 bad", task_id="T1", status=p.REVISION_REQUESTED, payload={"critique": {"function": "f"}})
            with pytest.raises(BoardRefused, match="attempts left"):
                v1("@Coordinator T1 escalated", task_id="T1", status=p.ESCALATED)
            v1("@Worker-1 bad", task_id="T1", status=p.REVISION_REQUESTED, payload={"critique": critique})
    with pytest.raises(BoardRefused, match="escalate it"):
        v1("@Worker-1 bad", task_id="T1", status=p.REVISION_REQUESTED, payload={"critique": critique})
    with pytest.raises(BoardRefused, match="must tag @Coordinator"):
        v1("T1 escalated", task_id="T1", status=p.ESCALATED)
    v1("@Coordinator T1 escalated", task_id="T1", status=p.ESCALATED)
    with pytest.raises(BoardRefused, match="already ESCALATED"):
        w1("@Verifier-1 T1", task_id="T1", status=p.IN_REVIEW, payload={"attempt": 4, "files": {"m/a.py": ""}})

    assert board.tracker.tasks["T1"]["attempts"] == 3
    refusals = [m for m in read_board("run-guard") if m["kind"] == "refused"]
    assert refusals and all(m["author"] == p.BOARD for m in refusals)
    assert refusals[0]["mentions"] == [p.COORDINATOR]  # the refusal goes back to whoever posted


# --- the coordinator's plan ---------------------------------------------------------------------------


def test_plan_splits_into_non_overlapping_module_tasks_with_capped_workers() -> None:
    project = load_project()
    plan = plan_migration(project, max_workers=4)
    assert plan.mode == "module" and len(plan.tasks) == 7
    assert_disjoint(plan.tasks)
    assert sorted(f for t in plan.tasks for f in t.owned_files) == sorted(
        [project.candidate.filename] + [e["modern"] for e in project.candidate.layout if e["modern"] != project.candidate.filename])
    assert plan.workers == ["Worker-1", "Worker-2", "Worker-3", "Worker-4"]
    assert plan.verifiers == ["Verifier-1", "Verifier-2"]
    for task in plan.tasks:
        n = int(task.worker.split("-")[1])
        assert task.verifier == f"Verifier-{(n + 1) // 2}"
    entry = [t for t in plan.tasks if t.is_entry]
    assert len(entry) == 1 and entry[0].owned_files == (project.candidate.filename,)
    money = next(t for t in plan.tasks if t.owned_files == (MONEY,))
    assert {"round_down_cents", "to_decimal", "CENT", "ZERO"} <= set(money.contract["required_names"])

    assert len(plan_migration(project, max_workers=2).workers) == 2
    assert len(plan_migration(project, max_workers=2).verifiers) == 1
    wide = plan_migration(project, max_workers=8)
    assert len(wide.workers) == 7 and len(wide.verifiers) == 4  # never more workers than tasks

    with pytest.raises(PlanError, match="owned by both"):
        assert_disjoint([plan.tasks[0], plan.tasks[0]])


def test_java_and_node_legacy_split_into_bridged_module_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/loan_origination/project.yaml")
    java_plan = plan_migration(load_project(), max_workers=4)
    assert java_plan.mode == "module" and java_plan.language == "java" and len(java_plan.tasks) == 7
    assert_disjoint(java_plan.tasks)
    assert java_plan.workers == ["Worker-1", "Worker-2", "Worker-3", "Worker-4"]
    assert java_plan.verifiers == ["Verifier-1", "Verifier-2"]
    assert java_plan.tasks[-1].is_entry and java_plan.tasks[-1].owned_files == ("modern_loan_engine.py",)
    loan_money = next(t for t in java_plan.tasks if t.owned_files == ("modern_loans/money.py",))
    assert "ZERO" in loan_money.contract["constants"] and "format" in loan_money.contract["required_names"]

    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/notion_workspace/project.yaml")
    node_plan = plan_migration(load_project(), max_workers=4)
    assert node_plan.mode == "module" and node_plan.language == "javascript" and len(node_plan.tasks) == 7
    assert_disjoint(node_plan.tasks)
    assert node_plan.tasks[-2].is_entry and node_plan.tasks[-2].owned_files == ("modern_notion_engine.py",)
    assert node_plan.tasks[-1].owned_files == ("modern_notion_app.py",)  # the web server, serving web/
    perms = next(t for t in node_plan.tasks if t.owned_files == ("modern_notion/permissions.py",))
    assert "ROLE_RANK" in perms.contract["constants"]
    assert {"normalize_role", "effective_role", "authorize_action", "ROLE_RANK"} <= set(perms.contract["required_names"])

    # A legacy system without a code_dir still falls back to a single whole-candidate task.
    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/insurance_claims/project.yaml")
    proj = load_project()
    unsplit = replace(proj, legacy=replace(proj.legacy, code_dir=None))
    whole_plan = plan_migration(unsplit, max_workers=4)
    assert whole_plan.mode == "whole" and len(whole_plan.tasks) == 1 and whole_plan.workers == ["Worker-1"]


def test_merge_refuses_files_from_two_branches() -> None:
    plan = plan_migration(load_project(), max_workers=4)
    first, second = plan.tasks[0], plan.tasks[1]
    with pytest.raises(MergeConflict, match="does not own"):
        merge_branches(plan, {first.id: {second.owned_files[0]: "x = 1\n"}})


# --- the swarm, end to end ------------------------------------------------------------------------------


def test_swarm_candidate_is_certified_through_the_normal_gates(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from agno_core.jobs import swarm_rule_job

    monkeypatch.setenv("EQUIVGATE_SWARM_BRAIN", "reference")  # the real Loop 2 handler, without a model
    run_id = start(client)
    worker = Worker({q.LOOP1: swarm_handlers(reference)[q.LOOP1], q.LOOP2: lambda ctx: assert_true(swarm_rule_job(ctx))})
    assert worker.run_once()
    assert RunStore().get(run_id)["state"] == rs.AWAITING_APPROVAL, RunStore().get(run_id)["error"]

    first = CandidateRegistry().latest(run_id)
    assert first["source"] == "swarm" and first["file_count"] == 7
    board = client.get(f"/api/swarm/{run_id}/board", headers=ENGINEER).json()
    assert [t["status"] for t in board["tasks"]] == [p.DONE] * 7
    assert all(t["attempts"] == 1 for t in board["tasks"])
    assert board["plan"]["workers"] == ["Worker-1", "Worker-2", "Worker-3", "Worker-4"]
    kinds = [m["kind"] for m in board["messages"]]
    assert kinds[0] == "plan" and kinds.count("assignment") == 7 and kinds.count("verdict") == 7
    assert "3 case(s) awaiting rule approval" in board["messages"][-1]["text"]
    later = client.get(f"/api/swarm/{run_id}/board?after={board['messages'][-2]['id']}", headers=ENGINEER).json()
    assert len(later["messages"]) == 1 and len(later["tasks"]) == 7
    assert rule_round_blocker(run_id) == "no rule is approved for this run"
    loop1_last = board["messages"][-1]["id"]

    approve(client, run_id)
    assert worker.run_once()  # Loop 2: the swarm's rule round
    assert RunStore().get(run_id)["state"] == rs.CERTIFIED, RunStore().get(run_id)["error"]

    rule_round = [m for m in read_board(run_id) if m["id"] > loop1_last]
    assert rule_round[0]["kind"] == "rule_round" and rule_round[0]["payload"]["params"] == {"filing_window_days": 30}
    triage = {m["task_id"]: m["payload"]["affected"] for m in rule_round if m["kind"] == "triage"}
    plan = plan_migration(load_project(), 4)
    entry = next(t for t in plan.tasks if t.owned_files == (ENTRY,))
    assert triage == {t.id: t.id == entry.id for t in plan.tasks}  # only the entry point changes for this rule
    reassigned = [m for m in rule_round if m["kind"] == "assignment"]
    assert [m["task_id"] for m in reassigned] == [entry.id]
    assert reassigned[0]["mentions"] == [entry.worker, entry.verifier]
    assert reassigned[0]["payload"]["round"] == "rule" and reassigned[0]["payload"]["rules"][0]["id"] == RULE_ID
    assert reassigned[0]["payload"]["files"][ENTRY]  # the worker starts from its DONE version
    submission = next(m for m in rule_round if m["kind"] == "submission")
    assert "{'filing_window_days': 30}" in submission["payload"]["diff"]
    done = next(m for m in rule_round if m["status"] == p.DONE)
    assert done["task_id"] == entry.id and "approved rule parameters" in done["text"]
    assert "approved rules applied): EQUIVALENT, 50/50" in rule_round[-1]["text"]

    second = CandidateRegistry().latest(run_id)
    assert (second["seq"], second["source"]) == (first["seq"] + 1, "swarm")
    before, after = (CandidateRegistry().files(c["sha256"]) for c in (first, second))
    assert sorted(path for path in after if after[path] != before.get(path)) == [ENTRY]


def assert_true(value: Any) -> None:
    assert value is True


def approve(client: TestClient, run_id: str) -> None:
    res = client.post("/api/compliance/ruling", json={"run_id": run_id, "rule_id": RULE_ID, "rationale": "x"},
                      headers=OFFICER)
    assert res.status_code == 200, res.text


def test_a_divergent_module_gets_a_structured_critique_and_is_fixed(client: TestClient) -> None:
    run_id = start(client)
    outcome = run_swarm(run_id, brain_factory=buggy(ROUNDING_BUG, bad_attempts=1))
    assert outcome.ok and not outcome.escalated and outcome.replay["migration_bug_count"] == 0

    messages = read_board(run_id)
    critiques = [m for m in messages if m["status"] == p.REVISION_REQUESTED]
    assert len(critiques) == 1
    c = critiques[0]["payload"]["critique"]
    task = next(t for t in outcome.plan.tasks if t.owned_files == (MONEY,))
    assert critiques[0]["mentions"] == [task.worker] and critiques[0]["author"] == task.verifier
    assert c["function"] == "round_down_cents" and c["check"] == "probe"
    assert "legacy round_down_cents(Decimal(" in c["legacy_behavior"] and "returns Decimal(" in c["legacy_behavior"]
    assert "returns Decimal(" in c["observed_divergence"] and c["required_fix"]
    assert "ROUND_DOWN" in c["evidence"]["legacy_source"]
    done = [m for m in messages if m["task_id"] == task.id and m["status"] == p.DONE]
    assert len(done) == 1 and done[0]["payload"]["attempt"] == 2 and done[0]["mentions"] == [p.COORDINATOR]
    resubmission = [m for m in messages if m["task_id"] == task.id and m["status"] == p.IN_REVIEW][1]
    assert "-    return val.quantize(CENT, rounding=\"ROUND_HALF_UP\")" in resubmission["payload"]["diff"]

    # The worker's own history holds its assignment and the critique, never other workers' traffic.
    history = outcome.histories[task.worker]
    assert any(e.status == p.REVISION_REQUESTED and e.payload["critique"]["function"] == "round_down_cents" for e in history)
    mine = {t.id for t in outcome.plan.tasks if t.worker == task.worker}
    assert {e.task_id for e in history} <= mine


def test_divergence_in_functions_that_cannot_be_probed_is_found_by_the_swap_in_replay(client: TestClient) -> None:
    run_id = start(client)
    outcome = run_swarm(run_id, brain_factory=buggy(COUNT_BUG, bad_attempts=1))
    assert outcome.ok
    c = next(m for m in read_board(run_id) if m["status"] == p.REVISION_REQUESTED)["payload"]["critique"]
    assert c["check"] == "replay" and "update_accumulators" in c["function"]
    assert "policy_accumulators" in c["legacy_behavior"] and c["evidence"]["row_diffs"]


def test_third_failure_escalates_to_the_coordinator_and_fails_the_run(client: TestClient) -> None:
    run_id = start(client)
    worker = Worker(swarm_handlers(buggy(ROUNDING_BUG, bad_attempts=3)))
    assert worker.run_once()
    run = RunStore().get(run_id)
    assert run["state"] == rs.FAILED and "escalated 1 task(s) for human review" in run["error"]
    assert CandidateRegistry().latest(run_id) is None  # nothing is submitted with an escalated task
    assert q.JobQueue().for_run(run_id)[0]["attempts"] == 1  # not retried

    messages = read_board(run_id)
    money = [m for m in messages if m["task_id"] and MONEY in str(m["payload"].get("task", {}).get("owned_files", ""))]
    tid = money[0]["task_id"]
    statuses = [m["status"] for m in messages if m["task_id"] == tid and m["status"]]
    assert statuses == [p.ASSIGNED, p.IN_REVIEW, p.REVISION_REQUESTED, p.IN_REVIEW, p.REVISION_REQUESTED,
                        p.IN_REVIEW, p.ESCALATED]
    escalation = next(m for m in messages if m["status"] == p.ESCALATED)
    assert escalation["mentions"] == [p.COORDINATOR] and "human review" in escalation["text"]
    assert escalation["payload"]["critique"]["function"] == "round_down_cents"
    assert messages[-1]["kind"] == "summary" and "nothing was submitted" in messages[-1]["text"]


def test_agents_only_ever_receive_messages_that_tag_them(client: TestClient) -> None:
    run_id = start(client)
    outcome = run_swarm(run_id, brain_factory=buggy(ROUNDING_BUG, bad_attempts=1))
    by_id = {m["id"]: m for m in read_board(run_id)}
    total = 0
    for agent, history in outcome.histories.items():
        for envelope in history:
            total += 1
            assert agent in by_id[envelope.message_id]["mentions"]
            assert envelope.payload == by_id[envelope.message_id]["payload"]
    tagged = sum(len(m["mentions"]) for m in by_id.values())
    assert total == tagged == len(outcome.deliveries)
    # Workers never see each other's submissions or critiques.
    for agent, history in outcome.histories.items():
        if agent.startswith(p.WORKER_PREFIX):
            assert {e.sender for e in history} <= {p.COORDINATOR, *outcome.plan.verifiers}


def test_workers_run_in_parallel_on_disjoint_files(client: TestClient) -> None:
    run_id = start(client)
    active, peak, lock = [0], [0], threading.Lock()

    class SlowBrain(ReferencePortBrain):
        def implement(self, order: WorkOrder) -> dict[str, str]:
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.2)
            with lock:
                active[0] -= 1
            return super().implement(order)

    outcome = run_swarm(run_id, brain_factory=lambda w, r: SlowBrain(), max_workers=4)
    assert outcome.ok and peak[0] > 1
    owned = [f for files in outcome.done.values() for f in files]
    assert len(owned) == len(set(owned)) == 7


def test_payroll_swarm_runs_on_the_same_core(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/payroll_tax/project.yaml")
    reset_demo_state()
    client = TestClient(app)
    run_id = start(client, max_workers=3)
    outcome = run_swarm(run_id, brain_factory=reference, max_workers=3)
    assert outcome.ok and len(outcome.plan.workers) == 3 and len(outcome.plan.verifiers) == 2
    assert outcome.replay["migration_bug_count"] == 0 and outcome.replay["db_row_mismatch_count"] == 0


def test_start_run_validates_swarm_options(client: TestClient) -> None:
    bad = client.post("/api/runs/start", json={"generator": "crowd"}, headers=ENGINEER)
    assert bad.status_code == 422
    too_many = client.post("/api/runs/start", json={"generator": "swarm", "max_workers": 99}, headers=ENGINEER)
    assert too_many.status_code == 422
    run_id = start(client, max_workers=2)
    job = q.JobQueue().for_run(run_id)[0]
    payload = json.loads(job["payload_json"])
    assert (payload["generator"], payload["max_workers"]) == ("swarm", 2)
    assert client.get(f"/api/swarm/{run_id}/board").status_code == 401
    assert client.get("/api/swarm/run-missing/board", headers=ENGINEER).status_code == 404


# --- the reviewer -------------------------------------------------------------------------------------


def test_proposed_arguments_are_literals_only() -> None:
    from decimal import Decimal

    assert parse_value("Decimal('1.005')") == Decimal("1.005") and str(parse_value("Decimal('1.50')")) == "1.50"
    assert parse_value("{'rcv': '10', 'items': [1, -2.5, (True, None)]}") == {"rcv": "10", "items": [1, -2.5, (True, None)]}
    for bad in ("__import__('os').system('id')", "open('x')", "Decimal('1').sqrt()", "[x for x in ()]",
                "Decimal(1.5)", "{**{}}", "lambda: 1", "a + 1"):
        with pytest.raises(ValueError):
            parse_value(bad)


def test_the_floor_bug_passes_every_deterministic_check(client: TestClient) -> None:
    """Why the reviewer exists: training never reaches the branch, so probes and replay cannot see it."""
    run_id = start(client)
    outcome = run_swarm(run_id, brain_factory=buggy(FLOOR_BUG, bad_attempts=3), submit=False)
    assert outcome.ok is False and not outcome.escalated  # not submitted (submit=False), but every task DONE
    assert not [m for m in read_board(run_id) if m["status"] == p.REVISION_REQUESTED]
    assert "max(" not in outcome.done[next(t.id for t in outcome.plan.tasks if t.owned_files == (DEPRECIATION,))][DEPRECIATION]


def test_a_reviewer_proposed_call_that_diverges_becomes_a_critique_and_is_fixed(client: TestClient) -> None:
    run_id = start(client)
    reviewers: dict[str, ScriptedReviewer] = {}

    def factory(verifier: str, run: str) -> ScriptedReviewer:
        reviewers[verifier] = ScriptedReviewer({DEPRECIATION: [FLOOR_PROPOSAL]})
        return reviewers[verifier]

    outcome = run_swarm(run_id, brain_factory=buggy(FLOOR_BUG, bad_attempts=1), reviewer_factory=factory,
                        review="probe")
    assert outcome.ok and outcome.replay["migration_bug_count"] == 0

    messages = read_board(run_id)
    task = next(t for t in outcome.plan.tasks if t.owned_files == (DEPRECIATION,))
    critique = next(m for m in messages if m["status"] == p.REVISION_REQUESTED)
    assert critique["task_id"] == task.id and critique["author"] == task.verifier and critique["mentions"] == [task.worker]
    c = critique["payload"]["critique"]
    assert (c["check"], c["function"]) == ("review", "item_actual_cash_value")
    assert "returns Decimal('0.00')" in c["legacy_behavior"] and "returns Decimal('-250.00')" in c["observed_divergence"]
    assert c["evidence"]["proposed_by"] == "reviewer" and c["evidence"]["call"].startswith("item_actual_cash_value(")
    assert "max(" in c["evidence"]["legacy_source"] and "floors" in c["required_fix"]

    notes = [m for m in messages if m["kind"] == "review_note" and m["task_id"] == task.id]
    assert [n["payload"]["outcome"] for n in notes] == ["diverges", "equal"]  # attempt 1, then the fixed attempt 2
    assert all(n["mentions"] == [] for n in notes)  # notes are for humans: they reach no agent
    done = next(m for m in messages if m["task_id"] == task.id and m["status"] == p.DONE)
    assert done["payload"]["attempt"] == 2 and "1 proposed call(s) behave identically" in done["text"]

    # The reviewer saw both versions and training material only.
    seen: list[ReviewRequest] = [r for rv in reviewers.values() for r in rv.seen if r.modern_path == DEPRECIATION]
    assert len(seen) == 2 and seen[0].legacy_path == "depreciation.py"
    assert "max(" in seen[0].legacy_source and "max(" not in seen[0].modern_source and "max(" in seen[1].modern_source
    assert set(seen[0].functions) == {"item_actual_cash_value", "total_actual_cash_value"}
    assert seen[0].sample_calls and all("->" in s for s in seen[0].sample_calls)


def test_advisory_notes_never_block_and_a_failing_reviewer_is_harmless(client: TestClient) -> None:
    run_id = start(client)

    class Reviewer(ScriptedReviewer):
        def review(self, request: ReviewRequest) -> list[Proposal]:
            if request.modern_path == MONEY:
                raise RuntimeError("model unavailable")
            return super().review(request)

    proposals = {DEPRECIATION: [
        FLOOR_PROPOSAL,
        Proposal("total_actual_cash_value", "An empty item list may not total Decimal('0.00').", (ProposedCall(("[]",)),)),
        Proposal("depreciate_everything", "Not a function of this module.", (ProposedCall(("1",)),)),
        Proposal("item_actual_cash_value", "Rounding of huge values may differ (no call given)."),
        Proposal("item_actual_cash_value", "Unsafe argument.", (ProposedCall(("__import__('os')",)),)),
    ]}
    outcome = run_swarm(run_id, brain_factory=buggy(FLOOR_BUG, bad_attempts=3),
                        reviewer_factory=lambda v, r: Reviewer(proposals), review="advisory")
    assert outcome.ok and not outcome.escalated  # advisory: the divergence is reported, not enforced
    messages = read_board(run_id)
    assert not [m for m in messages if m["status"] == p.REVISION_REQUESTED]
    notes = {(n["payload"].get("function"), n["payload"]["outcome"]) for n in messages if n["kind"] == "review_note"}
    assert ("item_actual_cash_value", "diverges") in notes
    assert ("total_actual_cash_value", "equal") in notes
    assert ("depreciate_everything", "not_callable") in notes
    assert ("item_actual_cash_value", "concern") in notes
    assert ("item_actual_cash_value", "inconclusive") in notes  # the unsafe argument is refused, never run
    assert (None, "reviewer_error") in notes
    reference = next(m for m in messages if m["kind"] == "reference")
    assert reference["payload"]["review_mode"] == "advisory"


# --- Loop 2: the rule round ---------------------------------------------------------------------------


def test_a_rule_change_that_ignores_the_rule_gets_a_critique_against_the_rule(client: TestClient) -> None:
    run_id = start(client)
    assert Worker(swarm_handlers(reference)).run_once()
    approve(client, run_id)
    orders: list[WorkOrder] = []

    class Stubborn(ReferencePortBrain):
        """Resubmits the DONE version once (ignoring the rule), then applies it."""

        def implement(self, order: WorkOrder) -> dict[str, str]:
            orders.append(order)
            return dict(order.previous) if order.attempt == 1 else super().implement(order)

    outcome = run_rule_round(run_id, brain_factory=lambda w, r: Stubborn(), review="off")
    entry = next(t for t in outcome.plan.tasks if t.owned_files == (ENTRY,))
    assert outcome.ok and outcome.affected == [entry.id] and outcome.replay["status"] == "EQUIVALENT"
    assert [o.attempt for o in orders] == [1, 2]
    assert all(o.rules[0]["params"] == {"filing_window_days": 30} for o in orders)
    assert orders[0].critique and orders[0].critique["check"] == "replay"  # the triage finding is the first brief
    assert orders[0].previous == orders[1].previous  # attempt 1 resubmitted the DONE version unchanged

    critique = next(m for m in read_board(run_id) if m["status"] == p.REVISION_REQUESTED)
    c = critique["payload"]["critique"]
    assert critique["task_id"] == entry.id and c["check"] == "replay" and critique["mentions"] == [entry.worker]
    assert "approved rule parameters (filing_window_days=30)" in c["legacy_behavior"]
    assert "approved rule parameters" in critique["text"]


def test_the_rule_brief_reaches_the_model_worker() -> None:
    from swarm.brains import render_order

    plan = plan_migration(load_project(), 4)
    entry = next(t for t in plan.tasks if t.owned_files == (ENTRY,))
    rule = {"id": RULE_ID, "title": "Thirty days", "hint": "Default the window to 30.", "params": {"filing_window_days": 30}}
    text = render_order(WorkOrder("Worker-1", entry, {}, 1, 3, {ENTRY: "old = 1\n"}, None, [rule]))
    assert "## Approved rule change" in text and '{"filing_window_days": 30}' in text and "old = 1" in text
    assert "## Approved rule change" not in render_order(WorkOrder("Worker-1", entry, {}, 1, 3))


def test_runs_the_swarm_cannot_handle_go_to_the_single_agent(client: TestClient) -> None:
    from agno_core.jobs import swarm_rule_job

    escalated = start(client)
    assert Worker(swarm_handlers(buggy(ROUNDING_BUG, bad_attempts=3))).run_once()
    assert "never reached DONE" in (rule_round_blocker(escalated) or "")

    single = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER).json()["run_id"]
    assert rule_round_blocker(single) == "this run was not generated by the swarm"
    assert swarm_rule_job(type("Ctx", (), {"run_id": single})()) is False and read_board(single) == []
