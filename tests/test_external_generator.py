"""Stage 2: an outside generator (a River Pilot lead agent) writes the code through the API; EquivGate judges.

Done when:
  * a run started with generator "external" waits in Loop 1 for the generator's final candidate, then goes
    through the normal training replay, hidden holdout, rule approval, Loop 2 and certificate;
  * the generator holds a token bound to one run that reaches only the generator endpoints: tasks, module
    and candidate checks, one final submission per loop, and progress without holdout details;
  * the module check is the module verifier (a wrong module gets a structured critique), and the candidate
    check is a training replay that is not recorded as evidence.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import mint_persona_token
from control import external as ext
from control import queue as q
from control import runs as rs
from control.candidates import CandidateRegistry
from control.jobs import build_job_handlers
from control.runs import RunStore
from control.worker import Worker
from engine import ledger
from engine.audit_store import AuditStore
from scripts.reset_demo import reset_demo_state
from tests.fakes import RULE_ID
from tests.reference_port import merged, reference_port
from tests.river import ENGINEER, OFFICER, approve, generator_headers, start, submit, wait_for, work_in_background

OTHER_ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='someone-else')}"}
ROUNDING_BUG = {"modern_claims/money.py": ("rounding=ROUND_DOWN)", 'rounding="ROUND_HALF_UP")')}


@pytest.fixture()
def client() -> TestClient:
    reset_demo_state()
    ext.reset_caches()
    return TestClient(app)


# --- the token -----------------------------------------------------------------------------------------------


def test_the_generator_token_is_for_one_external_run_and_reaches_nothing_else(client) -> None:
    run_id = start(client)
    gen = generator_headers(client, run_id)

    assert client.post(f"/api/runs/{run_id}/generator-token", json={}, headers=OTHER_ENGINEER).status_code == 403
    other_run = start(client)
    # Bound to its run, and without any scope beyond the generator endpoints.
    assert client.get(f"/api/runs/{other_run}/tasks", headers=gen).status_code == 403
    assert client.get(f"/api/runs/{run_id}/status", headers=gen).status_code == 403
    assert client.get(f"/api/certificate/{run_id}", headers=gen).status_code == 403
    assert client.post("/api/compliance/ruling", json={"run_id": run_id, "rule_id": RULE_ID, "rationale": "x"},
                       headers=gen).status_code == 403
    assert client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=gen).status_code == 403
    # Engineers do not hold the generator scope either.
    assert client.get(f"/api/runs/{run_id}/tasks", headers=ENGINEER).status_code == 403
    # Nothing to work on until the run's job is waiting for code.
    res = client.get(f"/api/runs/{run_id}/tasks", headers=gen)
    assert res.status_code == 409 and "not waiting for code" in res.json()["detail"]
    job = q.JobQueue().for_run(run_id)[0]
    assert job["timeout_seconds"] == ext.loop1_timeout() and json.loads(job["payload_json"])["generator"] == "external"


# --- a whole run ---------------------------------------------------------------------------------------------


def test_an_outside_generator_goes_through_every_gate_to_a_certificate(client) -> None:
    run_id = start(client)
    gen = generator_headers(client, run_id)
    loop1 = work_in_background()
    wait_for(run_id, rs.GENERATING)

    tasks = client.get(f"/api/runs/{run_id}/tasks", headers=gen).json()
    assert tasks["loop"] == "loop1" and tasks["approved_rules"] == [] and len(tasks["tasks"]) == 7
    money = next(t for t in tasks["tasks"] if t["owned_files"] == ["modern_claims/money.py"])
    assert "relative to your working folder" in money["brief"] and money["legacy_sources"]
    assert client.get(f"/api/runs/{run_id}/progress", headers=gen).json()["waiting_for_code"] is True

    # A wrong module gets the verifier's structured critique; the fixed one passes.
    files = reference_port()
    wrong = reference_port(bugs=ROUNDING_BUG)[money["id"]]
    res = client.post(f"/api/runs/{run_id}/check-module", json={"task": money["id"], "files": wrong}, headers=gen)
    verdict = res.json()
    assert res.status_code == 200 and verdict["ok"] is False and verdict["check"] == 1
    assert verdict["critique"]["function"] and verdict["critique"]["required_fix"]
    res = client.post(f"/api/runs/{run_id}/check-module", json={"task": money["id"], "files": files[money["id"]]},
                      headers=gen)
    assert res.json()["ok"] is True and res.json()["check"] == 2
    stray = {"modern_claims/settlement.py": "x = 1\n"}
    assert client.post(f"/api/runs/{run_id}/check-module", json={"task": money["id"], "files": stray},
                       headers=gen).status_code == 422

    # The candidate check is a training replay that leaves no evidence behind.
    res = client.post(f"/api/runs/{run_id}/check-candidate", json={"files": merged(files)}, headers=gen)
    check = res.json()
    assert res.status_code == 200 and check["recorded"] is False
    assert check["replay"]["migration_bug_count"] == 0 and check["replay"]["awaiting_rules"]
    assert AuditStore().get_replay_runs(run_id) == []

    res = client.post(f"/api/runs/{run_id}/candidates", json={"files": merged(files)}, headers=gen)
    assert res.status_code == 200 and res.json()["candidate"]["seq"] == 1
    again = client.post(f"/api/runs/{run_id}/candidates", json={"files": merged(files)}, headers=gen)
    assert again.status_code == 409  # one final candidate per loop (or the run has already moved on)
    loop1.join(timeout=120)
    assert RunStore().get(run_id)["state"] == rs.AWAITING_APPROVAL, RunStore().get(run_id)["error"]

    progress = client.get(f"/api/runs/{run_id}/progress", headers=gen).json()
    assert progress["holdout_replays"] == 1 and "holdout" not in json.dumps(progress["latest_training_replay"])
    assert client.get(f"/api/runs/{run_id}/tasks", headers=gen).status_code == 409  # waits for the approval

    # Loop 2: after the approval, the generator applies the rule and submits again.
    res = client.post("/api/compliance/ruling", json={"run_id": run_id, "rule_id": RULE_ID, "rationale": "x"},
                      headers=OFFICER)
    assert res.status_code == 200, res.text
    loop2 = work_in_background()
    wait_for(run_id, rs.VERIFYING)
    tasks2 = client.get(f"/api/runs/{run_id}/tasks", headers=gen).json()
    assert tasks2["loop"] == "loop2" and [r["id"] for r in tasks2["approved_rules"]] == [RULE_ID]
    params = tasks2["approved_rules"][0]["params"]
    assert client.get(f"/api/runs/{run_id}/progress", headers=gen).json()["waiting_for_code"] is True
    res = client.post(f"/api/runs/{run_id}/candidates", json={"files": merged(reference_port(params=params))}, headers=gen)
    assert res.status_code == 200 and res.json()["loop"] == "loop2"
    loop2.join(timeout=120)
    run = RunStore().get(run_id)
    assert run["state"] == rs.CERTIFIED, run["error"]
    assert client.get(f"/api/certificate/{run_id}", headers=ENGINEER).status_code == 200


def test_a_wrong_final_candidate_fails_the_run_without_showing_holdout_cases(client) -> None:
    run_id = start(client)
    gen = generator_headers(client, run_id)
    loop1 = work_in_background()
    wait_for(run_id, rs.GENERATING)
    wrong = reference_port(bugs=ROUNDING_BUG)
    assert client.post(f"/api/runs/{run_id}/candidates", json={"files": merged(wrong)}, headers=gen).status_code == 200
    loop1.join(timeout=120)
    progress = client.get(f"/api/runs/{run_id}/progress", headers=gen).json()
    assert progress["state"] == rs.FAILED and "Training replay" in progress["error"]
    assert progress["latest_training_replay"]["migration_bug_count"] > 0  # training evidence: the generator's to see
    assert progress["holdout_replays"] == 0


def test_runs_that_wait_for_code_keep_no_worker(client) -> None:
    waiting = [start(client) for _ in range(3)]
    worker = Worker(build_job_handlers())  # one worker for all three
    for run_id in waiting:
        assert worker.run_once() and RunStore().get(run_id)["state"] == rs.GENERATING
    assert worker.run_once() is False  # each looks again later, and none counts as a failed attempt
    assert {(j["status"], j["attempts"]) for run_id in waiting for j in q.JobQueue().for_run(run_id)} == {("queued", 0)}

    # The code of one of them starts its job at once.
    code = {"files": merged(reference_port())}
    gen = generator_headers(client, waiting[2])
    assert client.post(f"/api/runs/{waiting[2]}/candidates", json=code, headers=gen).status_code == 200
    assert worker.run_once() and RunStore().get(waiting[2])["state"] == rs.AWAITING_APPROVAL
    assert "Retrying" not in RunStore().get(waiting[2])["stage_history"]

    # A waiting run can be cancelled, and one that waits too long fails.
    assert client.post(f"/api/runs/{waiting[0]}/cancel", headers=ENGINEER).status_code == 200
    assert RunStore().get(waiting[0])["state"] == rs.CANCELLED
    later = Worker(build_job_handlers())
    later.queue.clock = lambda: time.time() + ext.loop1_timeout() + 60
    assert later.run_once() and RunStore().get(waiting[1])["state"] == rs.FAILED
    assert "exceeded" in RunStore().get(waiting[1])["error"]


def test_a_cancel_that_comes_while_the_job_looks_for_code_is_kept(client) -> None:
    run_id = start(client)
    worker = Worker(build_job_handlers())
    put_back = worker.queue.put_back

    def cancelled_first(*args: Any) -> bool:
        worker.queue.request_cancel(run_id)
        return put_back(*args)

    worker.queue.put_back = cancelled_first
    assert worker.run_once() and RunStore().get(run_id)["state"] == rs.CANCELLED


def test_the_approved_code_sent_again_unchanged_is_judged(client) -> None:
    run_id = start(client)
    gen, code = generator_headers(client, run_id), merged(reference_port())
    assert submit(client, run_id, gen, code, rs.GENERATING) == rs.AWAITING_APPROVAL
    approve(client, run_id, RULE_ID)
    assert submit(client, run_id, gen, code, rs.VERIFYING) == rs.FAILED  # it does not follow the approved rule
    assert "Training replay DIVERGENT" in RunStore().get(run_id)["error"]


def test_of_two_final_candidates_at_the_same_moment_one_is_taken(client) -> None:
    run_id = start(client)
    assert Worker(build_job_handlers()).run_once()
    gen, code, both = generator_headers(client, run_id), merged(reference_port()), threading.Barrier(2)
    answers = []

    def send(comment: str) -> None:
        files = {**code, "modern_claims/money.py": code["modern_claims/money.py"] + comment}
        both.wait()
        answers.append(client.post(f"/api/runs/{run_id}/candidates", json={"files": files}, headers=gen).status_code)

    threads = [threading.Thread(target=send, args=(f"\n# {n}\n",)) for n in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(answers) == [200, 409] and CandidateRegistry().latest(run_id)["seq"] == 1


# --- the generator's split of the work --------------------------------------------------------------------------


def waiting_run(client: TestClient) -> tuple[str, dict[str, str]]:
    run_id = start(client)
    gen = generator_headers(client, run_id)
    work_in_background()
    wait_for(run_id, rs.GENERATING)
    return run_id, gen


def test_the_generator_splits_the_work_and_equivgate_records_it(client) -> None:
    run_id, gen = waiting_run(client)
    plan = client.get(f"/api/runs/{run_id}/tasks", headers=gen).json()
    assert plan["split"] is None
    by_file = {t["legacy_files"][0]: t for t in plan["tasks"]}
    money, settle = by_file["money.py"], by_file["settlement.py"]
    assert money["legacy_lines"] > 0 and "round_down_cents" in money["functions"]
    assert money["id"] in settle["imports"] and money["imports"] == []

    helper = "modern_claims/money_rounding.py"
    rest = [t["id"] for t in plan["tasks"] if t["id"] != money["id"]]
    split = [{"id": "money", "modules": [money["id"]], "reason": "everything imports it",
              "extra_files": {money["id"]: [helper]}}, {"id": "claims", "modules": rest}]
    res = client.post(f"/api/runs/{run_id}/split", json={"packages": split}, headers=gen)
    assert res.status_code == 200, res.text
    entry = ledger.get_entry(AuditStore().engine, res.json()["ledger_entry"])
    assert entry["kind"] == ext.SPLIT_KIND and entry["run_id"] == run_id

    plan = client.get(f"/api/runs/{run_id}/tasks", headers=gen).json()
    assert [p["id"] for p in plan["split"]["packages"]] == ["money", "claims"]
    money = next(t for t in plan["tasks"] if t["id"] == money["id"])
    assert money["owned_files"] == ["modern_claims/money.py", helper] and helper in money["brief"]

    # A module broken into two files is still checked through the file that keeps the legacy interface.
    code = reference_port()[money["id"]]["modern_claims/money.py"]
    files = {helper: code, "modern_claims/money.py":
             "from modern_claims.money_rounding import CENT, ZERO, round_down_cents, to_decimal\n"}

    def check(sent: dict[str, str]) -> dict[str, Any]:
        res = client.post(f"/api/runs/{run_id}/check-module", json={"task": money["id"], "files": sent}, headers=gen)
        assert res.status_code == 200, res.text
        return res.json()

    assert check({"modern_claims/money.py": code})["ok"] is False  # it promised two files
    passed = check(files)
    assert passed["ok"] is True, passed
    assert all(line.startswith("money.py:") for line in passed["untested_legacy_lines"])
    old, new = ROUNDING_BUG["modern_claims/money.py"]
    assert check({**files, helper: code.replace(old, new, 1)})["ok"] is False  # a bug in the extra file is caught

    # Revising it replaces the earlier split; submitting fixes it.
    ids = [t["id"] for t in plan["tasks"]]
    assert client.post(f"/api/runs/{run_id}/split", json={"packages": [{"id": "all", "modules": ids}]},
                       headers=gen).status_code == 200
    plan = client.get(f"/api/runs/{run_id}/tasks", headers=gen).json()
    assert len(plan["split"]["packages"]) == 1 and all(len(t["owned_files"]) == 1 for t in plan["tasks"])
    client.post(f"/api/runs/{run_id}/candidates", json={"files": merged(reference_port())}, headers=gen)
    assert client.post(f"/api/runs/{run_id}/split", json={"packages": split}, headers=gen).status_code == 409


def test_a_split_must_cover_every_module_once_and_share_no_file(client) -> None:
    run_id, gen = waiting_run(client)
    ids = [t["id"] for t in client.get(f"/api/runs/{run_id}/tasks", headers=gen).json()["tasks"]]

    def refused(packages: list[dict[str, Any]], why: str) -> None:
        res = client.post(f"/api/runs/{run_id}/split", json={"packages": packages}, headers=gen)
        assert res.status_code == 422 and why in res.json()["detail"], res.text

    refused([], "at least one")
    refused([{"id": "a", "modules": ids[1:]}], ids[0])
    refused([{"id": "a", "modules": ids}, {"id": "b", "modules": ids[:1]}], "both")
    refused([{"id": "a", "modules": [*ids, "T99"]}], "unknown module")
    refused([{"id": "../a", "modules": ids}], "Package id")
    refused([{"id": "a", "modules": ids[:1]}, {"id": "A", "modules": ids[1:]}], "Two packages")
    refused([{"id": "a", "modules": ids}, {"id": "b", "modules": []}], "no modules")
    for path, why in [("modern_claims/store.py", "already belongs"), ("other/x.py", "must be a .py module"),
                      ("../x.py", "relative"), ("modern_claims/money/x.py", "clashes")]:
        refused([{"id": "a", "modules": ids, "extra_files": {ids[0]: [path]}}], why)
    refused([{"id": "a", "modules": ids[:1]}, {"id": "b", "modules": ids[1:], "extra_files": {ids[0]: ["modern_claims/x.py"]}}],
            "does not own")
    assert client.get(f"/api/runs/{run_id}/tasks", headers=gen).json()["split"] is None
    assert client.post(f"/api/runs/{run_id}/split", json={"packages": [{"id": "a", "modules": ids}]},
                       headers=ENGINEER).status_code == 403


def test_only_an_outside_generator_can_write_a_runs_code(client) -> None:
    for body in ({"generator": "agent"}, {"generator": "swarm"}, {"generator": "external", "max_workers": 2}):
        assert client.post("/api/runs/start", json=body, headers=ENGINEER).status_code == 422
    assert client.post("/api/runs/start", json={}, headers=ENGINEER).json()["generator"] == "external"
