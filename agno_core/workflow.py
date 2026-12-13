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
from control.verification import replay_latest_candidate  # noqa: F401  (re-exported for callers)
from engine.audit_store import AuditStore
from engine.project import load_project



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


def run_replay_step(step_input: StepInput, run_context: RunContext | None = None) -> StepOutput:
    """Deterministic training replay of this run's latest candidate, executed inside Loop 1 and Loop 2."""
    session_state = getattr(run_context, "session_state", None) or {}
    run_id = str(session_state.get("run_id") or "")
    apply_approved = bool(session_state.get("apply_approved_rules", False))
    report = replay_latest_candidate(run_id, apply_approved)
    if report["status"] in {"GATE_REFUSED", "NO_CANDIDATE"}:
        return StepOutput(
            step_name="Forked Replay Verification",
            content=json.dumps({"status": report["status"], "error": report["error"], "migration_bug_count": 1}),
            success=False,
            stop=bool(report["stop"]),
        )

    # Training feedback only: the generator never sees holdout cases, outputs or results.
    compact_summary = {
        "split": "train",
        "note": "Training cases only. A hidden holdout set with different cases decides certification, "
                "so implement the rules in general; never special-case IDs or amounts.",
        "status": report.get("status"),
        "matched": report.get("matched"),
        "total": report.get("total"),
        "approved_rules": report.get("approved_rules") or [],
        "migration_bug_count": report.get("migration_bug_count"),
        "regulatory_conflict_count": report.get("regulatory_conflict_count"),
        "db_row_mismatch_count": report.get("db_row_mismatch_count"),
        "total_dollar_drift": report.get("total_dollar_drift"),
        "error": report.get("error"),
        "migration_bugs": (report.get("migration_bugs") or [])[:8],
        "db_row_diffs": (report.get("db_row_diffs") or [])[:6],
        "regulatory_conflicts": report.get("regulatory_conflicts") or [],
    }
    if apply_approved and report.get("status") != "EQUIVALENT":
        project = load_project()
        hints = [f"{rid}: {project.rules[rid].generator_hint}" for rid in compact_summary["approved_rules"]
                 if rid in project.rules]
        compact_summary["instruction"] = (
            "Apply the approved rules (read_candidate first) and submit via write_candidate(python_code=...), or "
            "write_candidate_file(...) for each changed module then submit_candidate(). "
            + " ".join(hints)
        )
    elif not apply_approved and int(report.get("migration_bug_count", 0)) > 0:
        compact_summary["instruction"] = (
            "Patch ONLY the migration_bugs and db_row_diffs, then submit (write_candidate, or write_candidate_file "
            "for each changed module followed by submit_candidate()). "
            "Do not apply any registered rule; none is approved yet."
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
            Step(name="Forked Replay Verification", executor=run_replay_step),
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
        session_state={"mode": "SHADOW", "apply_approved_rules": False, "replay_iteration": 0},
        add_session_state_to_context=True,
    )


def build_post_approval_workflow(db: Any | None = None) -> Workflow:
    """Build the Loop 2 workflow, queued by the server once a ruling is approved."""
    shared_db = db or get_runtime_db()
    agents = build_agents(db=shared_db)

    phase_3_loop_2 = Loop(
        steps=[
            Step(name="Apply Approved Rules", agent=agents["modernizer_agent"]),
            Step(name="Post-Approval Replay", executor=run_replay_step),
        ],
        max_iterations=2,
        forward_iteration_output=True,
        end_condition=all_claims_verified,
        name="Post-Approval Verification Loop",
    )

    return Workflow(
        id="equivgate-post-approval-workflow",
        name="EquivGate Post-Approval Workflow",
        description="Loop 2: patch the candidate for the approved rules and replay it.",
        db=shared_db,
        steps=[phase_3_loop_2],
        session_state={"mode": "SHADOW", "apply_approved_rules": True, "replay_iteration": 0},
        add_session_state_to_context=True,
    )
