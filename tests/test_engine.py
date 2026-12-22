"""Deterministic tests for the EquivGate verification plane (engine/)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from control.candidates import CandidateRegistry
from control.runs import RunStore
from control.verification import replay_latest_candidate
from engine.audit_store import AuditStore
from engine.certificate import build_cutover_certificate
from engine.project import load_project
from engine.replay import run_replay


@pytest.fixture(autouse=True)
def starting_database() -> None:
    """git does not store the demo database, so a new clone has none."""
    project = load_project()
    if not project.baseline_path.is_file():
        project.seed()


BROKEN_SYNTAX_ENGINE = """
def adjudicate_modern_claim(claim, db_path):
    return {"claim_id": claim["claim_id"],  # unclosed brace -> SyntaxError
"""

NAIVE_ENGINE = """
import sqlite3
from decimal import Decimal, ROUND_HALF_UP

def adjudicate_modern_claim(claim, db_path):
    claim_id = str(claim["claim_id"])
    policy_id = str(claim["policy_id"])
    filing_lag_days = int(claim["filing_lag_days"])
    state = str(claim["state"])
    storm_tier = str(claim.get("storm_tier", "NONE"))
    items = claim.get("items", [])

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        row = cur.execute(
            "SELECT annual_limit, annual_payout_used, deductible_remaining, claims_count "
            "FROM policy_accumulators WHERE policy_id = ?",
            (policy_id,),
        ).fetchone()
        annual_limit = Decimal(str(row["annual_limit"]))
        annual_payout_used = Decimal(str(row["annual_payout_used"]))
        deductible_remaining = Decimal(str(row["deductible_remaining"]))
        claims_count = int(row["claims_count"])

        if filing_lag_days > 15:
            result = {
                "claim_id": claim_id,
                "policy_id": policy_id,
                "status": "DENIED",
                "payout_amount": "0.00",
                "deductible_applied": "0.00",
                "reason_code": "LATE_FILING_15D",
            }
            cur.execute(
                "INSERT INTO claim_ledger "
                "(claim_id, policy_id, status, payout_amount, deductible_applied, reason_code, filing_lag_days, state, storm_tier) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (claim_id, policy_id, result["status"], result["payout_amount"], result["deductible_applied"],
                 result["reason_code"], filing_lag_days, state, storm_tier),
            )
            conn.commit()
            return result

        # Naive bug 1: sum unrounded item ACVs and ROUND_HALF_UP at the end (missing per-item ROUND_DOWN)
        raw_total_acv = Decimal("0")
        for item in items:
            rcv = Decimal(str(item["rcv"]))
            factor = max(Decimal("0"), Decimal("1") - (Decimal(str(item["depreciation_rate"])) * Decimal(str(item["age_years"]))))
            raw_total_acv += rcv * factor
        total_acv = raw_total_acv.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        # Naive bug 2: missing FL H2 50% deductible waiver
        deductible_applied = min(total_acv, deductible_remaining)
        after_deductible = total_acv - deductible_applied
        remaining_cap = max(Decimal("0.00"), annual_limit - annual_payout_used)
        payout_amount = min(after_deductible, remaining_cap).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        if payout_amount <= Decimal("0.00"):
            status = "DENIED"
            reason_code = "ANNUAL_CAP_EXHAUSTED" if remaining_cap <= Decimal("0.00") else "BELOW_DEDUCTIBLE"
        else:
            status = "APPROVED"
            reason_code = "APPROVED_STANDARD"

        cur.execute(
            "UPDATE policy_accumulators "
            "SET annual_payout_used = ?, deductible_remaining = ?, claims_count = ?, last_claim_id = ? "
            "WHERE policy_id = ?",
            (f"{annual_payout_used + payout_amount:.2f}",
             f"{max(Decimal('0.00'), deductible_remaining - deductible_applied):.2f}",
             claims_count + 1, claim_id, policy_id),
        )
        result = {
            "claim_id": claim_id,
            "policy_id": policy_id,
            "status": status,
            "payout_amount": f"{payout_amount:.2f}",
            "deductible_applied": f"{deductible_applied:.2f}",
            "reason_code": reason_code,
        }
        cur.execute(
            "INSERT INTO claim_ledger "
            "(claim_id, policy_id, status, payout_amount, deductible_applied, reason_code, filing_lag_days, state, storm_tier) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (claim_id, policy_id, result["status"], result["payout_amount"], result["deductible_applied"],
             result["reason_code"], filing_lag_days, state, storm_tier),
        )
        conn.commit()
        return result
    finally:
        conn.close()
"""

COMPLIANT_30D_ENGINE = """
import sqlite3
from decimal import Decimal, ROUND_DOWN

CENT = Decimal("0.01")

def _q(val: Decimal) -> Decimal:
    return val.quantize(CENT, rounding=ROUND_DOWN)

def adjudicate_modern_claim(claim, db_path):
    claim_id = str(claim["claim_id"])
    policy_id = str(claim["policy_id"])
    filing_lag_days = int(claim["filing_lag_days"])
    state = str(claim["state"])
    storm_tier = str(claim.get("storm_tier", "NONE"))
    items = claim.get("items", [])

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        row = cur.execute(
            "SELECT annual_limit, annual_payout_used, deductible_remaining, claims_count "
            "FROM policy_accumulators WHERE policy_id = ?",
            (policy_id,),
        ).fetchone()
        annual_limit = Decimal(str(row["annual_limit"]))
        annual_payout_used = Decimal(str(row["annual_payout_used"]))
        deductible_remaining = Decimal(str(row["deductible_remaining"]))
        claims_count = int(row["claims_count"])

        if filing_lag_days > 30:
            result = {
                "claim_id": claim_id,
                "policy_id": policy_id,
                "status": "DENIED",
                "payout_amount": "0.00",
                "deductible_applied": "0.00",
                "reason_code": "LATE_FILING_30D",
            }
            cur.execute(
                "INSERT INTO claim_ledger "
                "(claim_id, policy_id, status, payout_amount, deductible_applied, reason_code, filing_lag_days, state, storm_tier) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (claim_id, policy_id, result["status"], result["payout_amount"], result["deductible_applied"],
                 result["reason_code"], filing_lag_days, state, storm_tier),
            )
            conn.commit()
            return result

        total_acv = Decimal("0.00")
        for item in items:
            rcv = Decimal(str(item["rcv"]))
            dep_rate = Decimal(str(item["depreciation_rate"]))
            age_years = Decimal(str(item["age_years"]))
            factor = max(Decimal("0.00"), Decimal("1.00") - (dep_rate * age_years))
            total_acv += _q(rcv * factor)

        effective_deductible = deductible_remaining
        if state == "FL" and storm_tier == "H2":
            effective_deductible = _q(deductible_remaining * Decimal("0.50"))

        deductible_applied = _q(min(total_acv, effective_deductible))
        after_deductible = total_acv - deductible_applied
        remaining_cap = max(Decimal("0.00"), annual_limit - annual_payout_used)
        payout_amount = _q(min(after_deductible, remaining_cap))

        if payout_amount <= Decimal("0.00"):
            status = "DENIED"
            reason_code = "ANNUAL_CAP_EXHAUSTED" if remaining_cap <= Decimal("0.00") else "BELOW_DEDUCTIBLE"
        else:
            status = "APPROVED"
            reason_code = "APPROVED_FL_H2" if (state == "FL" and storm_tier == "H2") else "APPROVED_STANDARD"

        cur.execute(
            "UPDATE policy_accumulators "
            "SET annual_payout_used = ?, deductible_remaining = ?, claims_count = ?, last_claim_id = ? "
            "WHERE policy_id = ?",
            (f"{_q(annual_payout_used + payout_amount):.2f}",
             f"{_q(max(Decimal('0.00'), deductible_remaining - deductible_applied)):.2f}",
             claims_count + 1, claim_id, policy_id),
        )
        result = {
            "claim_id": claim_id,
            "policy_id": policy_id,
            "status": status,
            "payout_amount": f"{payout_amount:.2f}",
            "deductible_applied": f"{deductible_applied:.2f}",
            "reason_code": reason_code,
        }
        cur.execute(
            "INSERT INTO claim_ledger "
            "(claim_id, policy_id, status, payout_amount, deductible_applied, reason_code, filing_lag_days, state, storm_tier) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (claim_id, policy_id, result["status"], result["payout_amount"], result["deductible_applied"],
             result["reason_code"], filing_lag_days, state, storm_tier),
        )
        conn.commit()
        return result
    finally:
        conn.close()
"""


RULE_ID = "BULLETIN-2026-04-S4.2"


def _replay(tmp_path: Path, code: str, approved: tuple[str, ...] = ()) -> dict:
    """Replay a candidate on the project's training set (no run, no ledger)."""
    project = load_project()
    engine_file = tmp_path / "candidate.py"
    engine_file.write_text(code, encoding="utf-8")
    return run_replay(
        project, run_id="test", iteration=1, cases=project.inputs.cases("train"), candidate_code=engine_file,
        clones_dir=tmp_path / "clones", approved_rules=approved,
    )


def test_broken_syntax_returns_sandbox_error(tmp_path: Path) -> None:
    report = _replay(tmp_path, BROKEN_SYNTAX_ENGINE)
    assert report["status"] == "SANDBOX_ERROR"
    assert "SyntaxError" in report["error"]


def test_naive_engine_separates_migration_bugs_and_rules_awaiting_approval(tmp_path: Path) -> None:
    report = _replay(tmp_path, NAIVE_ENGINE)
    assert report["status"] == "DIVERGENT"
    assert report["total"] == 50
    assert report["regulatory_conflict_count"] == 3
    assert report["awaiting_rules"] == {RULE_ID: 3}
    assert report["migration_bug_count"] > 0
    assert report["db_row_mismatch_count"] > 0
    assert Decimal(report["total_dollar_drift"]) > Decimal("0.00")
    for conflict in report["regulatory_conflicts"]:
        assert conflict["classification"] == "AWAITING_APPROVAL"
        assert conflict["rule_id"] == RULE_ID and "bulletin_2026_04.md" in conflict["source"]


def test_compliant_30d_engine_hits_full_parity_and_builds_certificate(tmp_path: Path) -> None:
    report = _replay(tmp_path, COMPLIANT_30D_ENGINE, approved=(RULE_ID,))
    assert report["status"] == "EQUIVALENT"
    assert report["matched"] == 50
    assert report["total"] == 50
    assert report["migration_bug_count"] == 0
    assert report["regulatory_conflict_count"] == 0
    assert report["db_row_mismatch_count"] == 0
    assert report["total_dollar_drift"] == "0.00"
    # The approved rule moved the expected output of the three in-window cases and the two late ones,
    # plus a knock-on: two newly approved claims used up POL-013's deductible, so a later 1-day claim
    # on that policy pays more. Only a whole-batch oracle (state carried across cases) catches that.
    changes = {c["case_id"]: c["rules"] for c in report["expected_changes"]}
    assert len(changes) == 6
    assert changes["CLM-0043"] == []  # moved by state, not by the rule's condition

    # Evidence goes through the ledger: register the run and candidate, then the replay of that candidate.
    store = AuditStore(db_path=tmp_path / "audit.db")
    assert RunStore(store.engine).create("test_compliant", "demo-engineer", "engineer", "SHADOW")
    candidate = CandidateRegistry(store.engine, workspace_root=tmp_path / "ws").submit(
        "test_compliant", COMPLIANT_30D_ENGINE, source="test"
    )
    ruling_id = store.record_compliance_ruling(
        run_id="test_compliant",
        rule_id=RULE_ID,
        officer_sub="compliance_officer_1",
        rationale="Bulletin 2026-04 Sec 4.2 verified.",
        rule_sha256=load_project().rule(RULE_ID).sha256,
    )
    assert ruling_id == 1
    # Training only is not enough: the hidden holdout replay of the same candidate must pass too.
    train = replay_latest_candidate("test_compliant", True, store, split="train")
    assert train["status"] == "EQUIVALENT"
    assert build_cutover_certificate(run_id="test_compliant", audit_store=store)["json"]["cutover_ready"] is False
    holdout = replay_latest_candidate("test_compliant", True, store, split="holdout")
    assert holdout["status"] == "EQUIVALENT", holdout["migration_bugs"][:2]

    cert = build_cutover_certificate(run_id="test_compliant", audit_store=store)
    assert cert["json"]["cutover_ready"] is True
    assert cert["json"]["signature"] is None  # preview: only the worker issues signed certificates
    assert cert["json"]["rules"][0]["approval"]["ruling_id"] == 1
    assert cert["json"]["modern_artifact"]["sha256"] == candidate["sha256"]
    assert cert["json"]["inputs"]["holdout_count"] == holdout["total"]
    assert cert["json"]["coverage"]["holdout"]["boundary_cases_complete"] is True
    assert "50/50" in cert["markdown"]
