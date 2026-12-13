"""Agno workflows for EquivGate: Loop 1 (generate + training replay) and Loop 2 (approved-rule patch).

Workflows only produce evidence: candidates (via the registry) and replay records. They never
decide a run's state or release anything; the worker and the API gates do that.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agno.run import RunContext
from agno.workflow import Loop, Parallel, Step, StepInput, StepOutput, Workflow

from agno_core.agents import build_agents, get_runtime_db
from control.candidates import CandidateRegistry
from control.gates import has_enforce_ruling
from engine.audit_store import AuditStore
from engine.forked_replay import run_forked_replay


ROOT_DIR = Path(__file__).resolve().parent.parent
CLONES_ROOT = ROOT_DIR / "data" / "clones"


def _parse_report(content: Any) -> dict[str, Any]:
    if isinstance(content, dict):
        return content
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {}


def replay_latest_candidate(run_id: str, enforce_30d: bool, store: AuditStore | None = None) -> dict[str, Any]:
    """Replay the run's latest candidate and record the evidence. Returns the report, or a refusal
    (status GATE_REFUSED / NO_CANDIDATE, with `stop`) when there is nothing that may be replayed."""
    store = store or AuditStore()
    if not run_id:
        return {"status": "GATE_REFUSED", "error": "No run is bound to this workflow session", "stop": True}
    if enforce_30d and not has_enforce_ruling(store, run_id):
        # Defence in depth: the API gate already checks this before Loop 2 is queued.
        return {"status": "GATE_REFUSED", "error": "No approved ENFORCE_2026_30D ruling for this run", "stop": True}

    registry = CandidateRegistry(store.engine)
    candidate = registry.latest(run_id)
    if candidate is None:
        return {
            "status": "NO_CANDIDATE",
            "error": "No candidate submitted. Call write_modern_module(python_code=...) with the complete module.",
            "stop": False,
        }

    iteration = len(store.get_replay_runs(run_id)) + 1
    report = run_forked_replay(
        run_id=run_id,
        iteration=iteration,
        enforce_30d_ruling=enforce_30d,
        clones_dir=CLONES_ROOT / run_id,
        modern_engine_path=registry.artifact_path(candidate["sha256"]),
    )
    report["candidate_sha256"] = candidate["sha256"]
    report["candidate_seq"] = candidate["seq"]
    store.record_replay_run(run_id=run_id, iteration=iteration, report=report)
    return report


def run_forked_replay_step(step_input: StepInput, run_context: RunContext | None = None) -> StepOutput:
    """Deterministic replay of this run's latest candidate, executed inside Loop 1 and Loop 2."""
    session_state = getattr(run_context, "session_state", None) or {}
    run_id = str(session_state.get("run_id") or "")
    enforce_30d = bool(session_state.get("enforce_30d_ruling", False))
    report = replay_latest_candidate(run_id, enforce_30d)
    if report["status"] in {"GATE_REFUSED", "NO_CANDIDATE"}:
        return StepOutput(
            step_name="Forked Replay Verification",
            content=json.dumps({"status": report["status"], "error": report["error"], "migration_bug_count": 1}),
            success=False,
            stop=bool(report["stop"]),
        )

    compact_summary = {
        "status": report.get("status"),
        "matched": report.get("matched"),
        "total": report.get("total"),
        "enforce_30d_ruling": enforce_30d,
        "migration_bug_count": report.get("migration_bug_count"),
        "regulatory_conflict_count": report.get("regulatory_conflict_count"),
        "db_row_mismatch_count": report.get("db_row_mismatch_count"),
        "total_dollar_drift": report.get("total_dollar_drift"),
        "error": report.get("error"),
        "migration_bugs": (report.get("migration_bugs") or [])[:8],
        "db_row_diffs": (report.get("db_row_diffs") or [])[:6],
        "regulatory_conflicts": report.get("regulatory_conflicts") or [],
    }
    if enforce_30d and report.get("status") != "EQUIVALENT":
        compact_summary["instruction"] = (
            "ENFORCE_2026_30D is APPROVED. Patch the candidate (read_modern_module) so the default "
            "filing window is 30 days (filing_lag_days > 30 -> LATE_FILING_30D) without requiring env vars, "
            "and save via write_modern_module(python_code=...)."
        )
    elif not enforce_30d and int(report.get("migration_bug_count", 0)) > 0:
        compact_summary["instruction"] = (
            "Patch ONLY the migration_bugs and db_row_diffs via write_modern_module(python_code=...). "
            "Keep the 15-day cutoff (LATE_FILING_15D) unchanged."
        )

    session_state["last_replay_report"] = {
        "status": compact_summary["status"],
        "matched": compact_summary["matched"],
        "total": compact_summary["total"],
        "migration_bug_count": compact_summary["migration_bug_count"],
        "regulatory_conflict_count": compact_summary["regulatory_conflict_count"],
        "db_row_mismatch_count": compact_summary["db_row_mismatch_count"],
        "total_dollar_drift": compact_summary["total_dollar_drift"],
    }

    return StepOutput(
        step_name="Forked Replay Verification",
        content=json.dumps(compact_summary),
        success=report.get("status") != "SANDBOX_ERROR",
    )


def migration_bugs_cleared(outputs: list[StepOutput]) -> bool:
    """Loop 1 exit condition: exit cleanly once SANDBOX_ERROR is gone and migration_bug_count == 0."""
    if not outputs:
        return False
    report = _parse_report(outputs[-1].content)
    if not report:
        return False
    return report.get("status") != "SANDBOX_ERROR" and int(report.get("migration_bug_count", 1)) == 0


def all_claims_verified(outputs: list[StepOutput]) -> bool:
    """Loop 2 exit condition: 50/50 behavioral and DB-row parity with 0 conflicts."""
    if not outputs:
        return False
    report = _parse_report(outputs[-1].content)
    if not report:
        return False
    return (
        report.get("status") == "EQUIVALENT"
        and int(report.get("migration_bug_count", 1)) == 0
        and int(report.get("regulatory_conflict_count", 1)) == 0
        and int(report.get("db_row_mismatch_count", 1)) == 0
    )


def build_pre_approval_workflow(db: Any | None = None) -> Workflow:
    """Build Phase 1 + Loop 1 workflow that stops cleanly at the Compliance Gate."""
    shared_db = db or get_runtime_db()
    agents = build_agents(db=shared_db)

    phase_1_discovery = Parallel(
        Step(name="Legacy Archaeology", agent=agents["legacy_archaeologist"]),
        Step(name="Regulatory Audit", agent=agents["regulatory_auditor"]),
        name="Phase 1: Discovery & Regulatory Audit",
    )

    phase_2_loop_1 = Loop(
        steps=[
            Step(name="Modernize Code", agent=agents["modernizer_agent"]),
            Step(name="Forked Replay Verification", executor=run_forked_replay_step),
        ],
        max_iterations=4,
        forward_iteration_output=True,
        end_condition=migration_bugs_cleared,
        name="Phase 2: Self-Healing Migration Loop",
    )

    return Workflow(
        id="equivgate-pre-approval-workflow",
        name="EquivGate Pre-Approval Workflow",
        description="Phase 1 discovery and Loop 1 self-healing migration up to Compliance Gate.",
        db=shared_db,
        steps=[phase_1_discovery, phase_2_loop_1],
        session_state={"mode": "SHADOW", "enforce_30d_ruling": False, "replay_iteration": 0},
        add_session_state_to_context=True,
    )


def build_post_approval_workflow(db: Any | None = None) -> Workflow:
    """Build the Loop 2 workflow, queued by the server once a ruling is approved."""
    shared_db = db or get_runtime_db()
    agents = build_agents(db=shared_db)

    phase_3_loop_2 = Loop(
        steps=[
            Step(name="Patch 30d Ruling", agent=agents["modernizer_agent"]),
            Step(name="Post-Approval Replay", executor=run_forked_replay_step),
        ],
        max_iterations=2,
        forward_iteration_output=True,
        end_condition=all_claims_verified,
        name="Post-Approval Verification Loop",
    )

    return Workflow(
        id="equivgate-post-approval-workflow",
        name="EquivGate Post-Approval Workflow",
        description="Loop 2: patch the candidate for the approved 30-day rule and replay it.",
        db=shared_db,
        steps=[phase_3_loop_2],
        session_state={"mode": "SHADOW", "enforce_30d_ruling": True, "replay_iteration": 0},
        add_session_state_to_context=True,
    )
