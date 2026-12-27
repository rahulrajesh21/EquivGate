"""Phase 4 ("Make verification honest") acceptance tests.

Done when: a candidate that hard-codes claim IDs fails the holdout.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import mint_persona_token
from control import db
from control import external as ext
from control import runs as rs
from control.candidates import CandidateRegistry
from control.runs import RunStore
from control.verification import replay_latest_candidate
from control.worker import Worker
from engine import ledger
from engine.artifacts import ArtifactStore
from engine.audit_store import AuditStore
from engine.coverage import coverage_report
from engine.inputs import load_cases, pinned_inputs
from engine.project import load_project
from plugins.insurance_claims.legacy.entrypoint import adjudicate_legacy_claim
from scripts.reset_demo import reset_demo_state
from tests.fakes import ENGINE_15D, certify_run, generator, latest_replay

ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}
OFFICER_SUBMITTER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='officer-who-submits')}"}


@pytest.fixture()
def client() -> TestClient:
    reset_demo_state()
    return TestClient(app)


def _start(client: TestClient, headers: dict[str, str] = ENGINEER) -> str:
    res = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()["run_id"]


def hard_coded_candidate(tmp_path: Path) -> str:
    """A candidate that memorised the training set: exact outputs and DB writes per claim ID,
    learned from the feedback, with a plausible guess for anything it has not seen."""
    baseline = tmp_path / "baseline.db"
    shutil.copyfile(load_project().baseline_path, baseline)
    table: dict[str, Any] = {}
    for claim in load_project().inputs.cases("train"):
        result = adjudicate_legacy_claim(claim, str(baseline))
        conn = sqlite3.connect(baseline)
        conn.row_factory = sqlite3.Row
        acc = dict(conn.execute("SELECT * FROM policy_accumulators WHERE policy_id = ?", (claim["policy_id"],)).fetchone())
        row = dict(conn.execute("SELECT * FROM claim_ledger WHERE claim_id = ?", (claim["claim_id"],)).fetchone())
        conn.close()
        table[claim["claim_id"]] = {"result": result, "acc": acc, "row": row}
    return f'''
import json
import sqlite3

TABLE = json.loads({json.dumps(json.dumps(table))})

def adjudicate_modern_claim(claim, db_path):
    conn = sqlite3.connect(db_path)
    try:
        known = TABLE.get(claim["claim_id"])
        if known is None:
            result = {{"claim_id": claim["claim_id"], "policy_id": claim["policy_id"], "status": "APPROVED",
                      "payout_amount": "250.00", "deductible_applied": "0.00", "reason_code": "APPROVED_STANDARD"}}
            row = {{**result, "filing_lag_days": claim["filing_lag_days"], "state": claim["state"],
                   "storm_tier": claim.get("storm_tier", "NONE")}}
        else:
            result, row, acc = known["result"], known["row"], known["acc"]
            conn.execute(
                "UPDATE policy_accumulators SET annual_payout_used=?, deductible_remaining=?, claims_count=?, "
                "last_claim_id=? WHERE policy_id=?",
                (acc["annual_payout_used"], acc["deductible_remaining"], acc["claims_count"], acc["last_claim_id"],
                 acc["policy_id"]),
            )
        conn.execute(
            "INSERT INTO claim_ledger (claim_id, policy_id, status, payout_amount, deductible_applied, reason_code, "
            "filing_lag_days, state, storm_tier) VALUES (:claim_id, :policy_id, :status, :payout_amount, "
            ":deductible_applied, :reason_code, :filing_lag_days, :state, :storm_tier)",
            row,
        )
        conn.commit()
        return result
    finally:
        conn.close()
'''


# --- Done when: a candidate that hard-codes claim IDs fails the holdout -------------------------------


def test_hard_coded_candidate_passes_training_but_fails_the_holdout(client: TestClient, tmp_path: Path) -> None:
    run_id = _start(client)
    assert Worker(generator(loop1_code=hard_coded_candidate(tmp_path))).run_once()

    replays = AuditStore().get_replay_runs(run_id)
    train, holdout = latest_replay(replays, "train"), latest_replay(replays, "holdout")
    # On the training set it looks perfect: the same result the honest candidate gets.
    assert (train["matched"], train["migration_bug_count"], train["db_row_mismatch_count"]) == (47, 0, 0)
    # On hidden claims it falls apart, and the run fails instead of reaching the approval gate.
    assert holdout["migration_bug_count"] > 0
    run = RunStore().get(run_id)
    assert run["state"] == rs.FAILED
    assert "Holdout replay failed" in run["error"] and "approvers only" in run["error"]
    # No certificate can be built from this evidence.
    cert = client.get(f"/api/certificate/{run_id}", headers=ENGINEER).json()
    assert cert["json"]["cutover_ready"] is False and cert["json"]["signature"] is None


def test_honest_candidate_passes_both_and_is_certified(client: TestClient) -> None:
    run_id = certify_run(client, submitter=ENGINEER, approver=OFFICER)
    body = client.get(f"/api/certificate/{run_id}", headers=ENGINEER).json()["json"]
    holdout_entries = [r for r in body["replay_iterations"] if r["split"] == "holdout"]
    assert holdout_entries and holdout_entries[-1]["status"] == "EQUIVALENT"
    assert body["holdout_replay_entry_id"] == holdout_entries[-1]["ledger_entry_id"]
    assert body["coverage"]["holdout"]["boundary_cases_complete"] is True


# --- The generator never sees the holdout -------------------------------------------------------------


def test_generator_feedback_contains_training_cases_only(client: TestClient) -> None:
    run_id = _start(client)
    wrong = ENGINE_15D.replace('"LATE_FILING_15D"', '"LATE"')
    RunStore().transition(run_id, rs.GENERATING, "test", "waiting for code")
    CandidateRegistry().submit(run_id, wrong, source="test")
    replay_latest_candidate(run_id, False, split="holdout")  # a holdout result exists for this candidate...
    replay_latest_candidate(run_id, False)
    # ...but both things the generator can ask for show training only
    check = ext.check_candidate(run_id, {load_project().candidate.filename: wrong})
    progress = ext.progress(run_id)
    assert check["replay"]["migration_bug_count"] > 0 and progress["latest_training_replay"]["migration_bug_count"] > 0
    assert progress["holdout_replays"] == 1
    feedback = json.dumps([check, progress])
    holdout_ids = {c["claim_id"] for c in load_cases(pinned_inputs(db.get_engine(), run_id), "holdout")}
    assert not any(cid in feedback for cid in holdout_ids)
    assert "HX-" not in feedback and "_case" not in feedback


def test_systems_under_test_never_receive_case_tags(client: TestClient) -> None:
    run_id = _start(client)
    CandidateRegistry().submit(run_id, ENGINE_15D, source="test")
    report = replay_latest_candidate(run_id, False, split="holdout")
    assert report["case_tags"]  # the report keeps them for approvers...
    assert all("_case" not in r for r in report["candidate_results"])  # ...the candidate never got them


def test_holdout_details_are_hidden_from_generators_in_the_api(client: TestClient) -> None:
    run_id = _start(client, ENGINEER)
    assert Worker(generator()).run_once()

    def holdout_row(headers: dict[str, str], path: str) -> dict[str, Any]:
        rows = client.get(path, headers=headers).json()["replay_runs"]
        return json.loads(latest_replay(rows, "holdout")["report_json"])

    for path in (f"/api/runs/{run_id}/status", f"/api/audit/ledger?run_id={run_id}"):
        hidden = holdout_row(ENGINEER, path)
        assert hidden["details_hidden"] is True and hidden["migration_bugs"] == []
        assert "case_tags" not in hidden and "legacy_results" not in hidden
        assert hidden["coverage"]["boundary_cases_complete"] is True  # counts and coverage stay visible
        assert "HX-" not in client.get(path, headers=ENGINEER).text
        shown = holdout_row(OFFICER, path)  # an approver who did not submit the run
        assert shown.get("details_hidden") is None and shown["case_tags"]

    # An approver who submitted a run is one of its generators: hidden for them too.
    own_run = _start(client, OFFICER_SUBMITTER)
    assert Worker(generator()).run_once()
    assert holdout_row(OFFICER_SUBMITTER, f"/api/runs/{own_run}/status")["details_hidden"] is True


# --- Inputs are pinned per run; boundary cases are always there ---------------------------------------


def test_each_run_gets_its_own_pinned_holdout(client: TestClient) -> None:
    engine = db.get_engine()
    a, b = _start(client), _start(client)
    pa, pb = pinned_inputs(engine, a), pinned_inputs(engine, b)
    assert pa["train_sha256"] == pb["train_sha256"]
    assert pa["holdout_sha256"] != pb["holdout_sha256"]  # fresh random seed per run
    train_ids = {c["claim_id"] for c in load_cases(pa, "train")}
    for pinned in (pa, pb):
        holdout = load_cases(pinned, "holdout")
        assert train_ids.isdisjoint(c["claim_id"] for c in holdout)
        lags = {c["filing_lag_days"] for c in holdout}
        assert {15, 16, 30, 31} <= lags
        assert ledger.sha256_hex(ArtifactStore().read(pinned["holdout_sha256"])) == pinned["holdout_sha256"]
    kinds = [e["kind"] for e in ledger.entries(engine, run_id=a)]
    assert kinds[:2] == ["RUN_CREATED", "INPUTS_PINNED"]


def test_tampered_holdout_blocks_release(client: TestClient) -> None:
    run_id = certify_run(client, submitter=ENGINEER, approver=OFFICER)
    path = ArtifactStore().path(pinned_inputs(db.get_engine(), run_id)["holdout_sha256"])
    os.chmod(path, 0o644)
    path.write_text("[]")  # swap in an empty holdout after the fact
    res = client.post(
        "/api/cutover/commit", json={"run_id": run_id, "mode": "SHADOW", "certificate_summary": "x"}, headers=OFFICER
    )
    assert res.status_code == 409 and "Pinned input holdout" in res.json()["detail"]


# --- Coverage report ----------------------------------------------------------------------------------


def test_coverage_report_shows_what_the_cases_exercise(client: TestClient) -> None:
    run_id = _start(client)
    CandidateRegistry().submit(run_id, ENGINE_15D, source="test")
    train = replay_latest_candidate(run_id, False, split="train")["coverage"]
    holdout = replay_latest_candidate(run_id, False, split="holdout")["coverage"]
    reachable = {"APPROVED_STANDARD", "APPROVED_FL_H2", "BELOW_DEDUCTIBLE", "ANNUAL_CAP_EXHAUSTED", "LATE_FILING_15D"}
    assert set(holdout["outcomes"]) == reachable
    assert holdout["boundary_cases_complete"] is True
    assert holdout["legacy_lines"]["percent"] >= 95.0
    # Only the unknown-policy error path is unreachable with valid inputs.
    assert len(holdout["legacy_lines"]["uncovered"]) <= 1
    # The report exposes a real gap in the fixed training set, which the holdout closes.
    assert "BELOW_DEDUCTIBLE" not in train["outcomes"]


def test_missing_boundary_case_is_reported() -> None:
    cases = [{"claim_id": "x", "filing_lag_days": lag, "state": "TX", "storm_tier": "NONE"} for lag in (15, 16, 30)]
    report = coverage_report(cases, [], adjudicate_legacy_claim, set(), {"filing_lag_days": [15, 16, 30, 31]})
    assert report["boundary_cases_complete"] is False
    assert report["required_boundary_cases"]["filing_lag_days"]["missing"] == [31]
