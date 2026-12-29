"""Deterministic tests for the EquivGate verification plane (engine/)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from control.candidates import CandidateRegistry
from control.runs import RunStore
from control.verification import replay_latest_candidate
from engine.audit_store import AuditStore
from engine.certificate import build_cutover_certificate
from engine.project import load_project
from engine.replay import run_replay
from tests.fakes import ENGINE_15D, ENGINE_30D, ROUNDING_BUG, RULE_ID, one_file
from tests.reference_port import planted


BROKEN_SYNTAX_ENGINE = """
def execute_modern_notion_action(event, db_path):
    return {"event_id": event["event_id"],  # unclosed brace -> SyntaxError
"""
# Two mistakes: sizes are cut off instead of rounded, and an owner is refused on a locked page.
NAIVE_ENGINE = one_file(planted(ENGINE_15D, {**ROUNDING_BUG, "modern_notion/permissions.py": (" and rank < ROLE_RANK[\"OWNER\"]:", ":")}))
COMPLIANT_30D_ENGINE = one_file(ENGINE_30D)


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
    assert report["total"] == 40
    assert report["regulatory_conflict_count"] == 6
    assert report["awaiting_rules"] == {RULE_ID: 6}
    assert report["migration_bug_count"] > 0
    assert report["db_row_mismatch_count"] > 0
    assert Decimal(report["total_dollar_drift"]) > Decimal("0.00")
    for conflict in report["regulatory_conflicts"]:
        assert conflict["classification"] == "AWAITING_APPROVAL"
        assert conflict["rule_id"] == RULE_ID and "data_retention_policy_2026_11.md" in conflict["source"]


def test_compliant_30d_engine_hits_full_parity_and_builds_certificate(tmp_path: Path) -> None:
    report = _replay(tmp_path, COMPLIANT_30D_ENGINE, approved=(RULE_ID,))
    assert report["status"] == "EQUIVALENT"
    assert report["matched"] == 40
    assert report["total"] == 40
    assert report["migration_bug_count"] == 0
    assert report["regulatory_conflict_count"] == 0
    assert report["db_row_mismatch_count"] == 0
    assert report["total_dollar_drift"] == "0.00"
    # The approved rule moved the expected output of the six restores in its window and of the three later ones, plus a
    # knock-on: a page that is now restored takes a new block. Only a whole-batch oracle (state carried across cases)
    # catches that.
    changes = {c["case_id"]: c["rules"] for c in report["expected_changes"]}
    assert len(changes) == 10
    assert [case for case, rules in changes.items() if rules == []] == ["EV-119"]  # moved by state, not by the rule's condition

    # Evidence goes through the ledger: register the run and candidate, then the replay of that candidate.
    store = AuditStore(db_path=tmp_path / "audit.db")
    assert RunStore(store.engine).create("test_compliant", "demo-engineer", "engineer", "SHADOW")
    candidate = CandidateRegistry(store.engine, workspace_root=tmp_path / "ws").submit(
        "test_compliant", ENGINE_30D, source="test"
    )
    ruling_id = store.record_compliance_ruling(
        run_id="test_compliant",
        rule_id=RULE_ID,
        officer_sub="compliance_officer_1",
        rationale="Policy 2026-11 Sec 3 verified.",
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
    assert "40/40" in cert["markdown"]
