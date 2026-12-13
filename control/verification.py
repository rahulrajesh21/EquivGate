"""Deterministic replays of a run's latest candidate on its pinned inputs.

Called by the generator's training loop (split="train") and by the worker after the generator
finishes (split="holdout"). Holdout results go to the ledger, never back to the generator.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from control.candidates import CandidateRegistry
from control.gates import approved_rule_ids
from engine.audit_store import AuditStore
from engine.coverage import coverage_summary
from engine.project import load_project
from engine.replay import run_replay
from engine.inputs import Split, baseline_path, load_cases, pinned_inputs


ROOT_DIR = Path(__file__).resolve().parent.parent
CLONES_ROOT = Path(os.getenv("EQUIVGATE_CLONES_DIR") or ROOT_DIR / "data" / "clones")


def replay_latest_candidate(
    run_id: str, apply_approved_rules: bool, store: AuditStore | None = None, split: Split = "train"
) -> dict[str, Any]:
    """Replay the run's latest candidate on one pinned input split and record the evidence.

    With apply_approved_rules, expected outputs follow every rule approved for the run (the oracle);
    otherwise they follow the legacy system. Returns the report, or a refusal (status GATE_REFUSED /
    NO_CANDIDATE, with `stop`) when there is nothing that may be replayed. Only the worker asks for
    split="holdout", and it never hands the result to the generator."""
    store = store or AuditStore()
    if not run_id:
        return {"status": "GATE_REFUSED", "error": "No run is bound to this workflow session", "stop": True}
    approved = approved_rule_ids(store, run_id) if apply_approved_rules else []
    if apply_approved_rules and not approved:
        # Defence in depth: the API gate already checks this before Loop 2 is queued.
        return {"status": "GATE_REFUSED", "error": "No rule has been approved for this run", "stop": True}

    registry = CandidateRegistry(store.engine)
    candidate = registry.latest(run_id)
    project = load_project()
    if candidate is None:
        return {
            "status": "NO_CANDIDATE",
            "error": f"No candidate submitted. Call write_candidate(python_code=...) with the complete module "
                     f"defining {project.candidate.signature}, or stage modules with write_candidate_file(...) "
                     f"and call submit_candidate().",
            "stop": False,
        }

    pinned = pinned_inputs(store.engine, run_id)
    iteration = len(store.get_replay_runs(run_id)) + 1
    report = run_replay(
        project,
        run_id=run_id,
        iteration=iteration,
        cases=load_cases(pinned, split),
        # Every file is read back from the store and hash-checked before it reaches the sandbox.
        candidate_code=registry.materialize(
            candidate["sha256"], CLONES_ROOT / run_id / f"candidate_{candidate['seq']}_iter_{iteration}_{split}"
        ),
        clones_dir=CLONES_ROOT / run_id,
        approved_rules=approved,
        baseline=baseline_path(pinned),
        split=split,
        inputs={
            "cases_sha256": pinned[f"{split}_sha256"],
            "baseline_db_sha256": pinned["baseline_db_sha256"],
            "legacy_code_sha256": pinned["legacy_code_sha256"],
            "project_sha256": pinned["project_sha256"],
        },
        required_boundary_cases=pinned["required_boundary_cases"] if split == "holdout" else None,
    )
    report["candidate_sha256"] = candidate["sha256"]
    report["candidate_seq"] = candidate["seq"]
    store.record_replay_run(run_id=run_id, iteration=iteration, report=report)
    return report


# -- who may see holdout details ----------------------------------------------------------------

HOLDOUT_DETAIL_SCOPE = "compliance:approve"


def holdout_details_visible(claims: dict[str, Any], submitter_sub: str | None) -> bool:
    """Only approvers who did not submit the run see holdout cases and outputs. Everyone else,
    including every generator (agent or developer), gets counts and coverage only."""
    scopes = claims.get("scopes") or []
    return HOLDOUT_DETAIL_SCOPE in scopes and str(claims.get("sub")) != str(submitter_sub)


def redact_replays(rows: list[dict[str, Any]], visible: bool) -> list[dict[str, Any]]:
    if visible:
        return rows
    out = []
    for row in rows:
        if row.get("split") != "holdout":
            out.append(row)
            continue
        report = json.loads(row["report_json"])
        hidden = {
            key: report.get(key)
            for key in ("status", "matched", "total", "migration_bug_count", "regulatory_conflict_count",
                        "db_row_mismatch_count", "total_dollar_drift", "split", "iteration", "approved_rules",
                        "awaiting_rules", "expected_change_count", "candidate_sha256")
        }
        hidden.update(
            details_hidden=True,
            coverage=coverage_summary(report.get("coverage")),
            migration_bugs=[], db_row_diffs=[], regulatory_conflicts=[], expected_changes=[],
        )
        out.append({**row, "report_json": json.dumps(hidden)})
    return out
