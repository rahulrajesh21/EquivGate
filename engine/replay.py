"""Replay engine: run legacy and candidate on the same cases from the same forked state, then classify.

1. Fork the baseline state three ways: legacy, oracle (only when rules are approved), candidate.
2. Legacy runs in-process, traced for the coverage report; the oracle applies approved rules.
3. The candidate runs in the sandbox and gets only the untagged cases.
4. The classifier compares outputs and state with the project's comparison spec and rule registry.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Sequence

from engine.classifier import classify
from engine.coverage import coverage_report
from engine.ledger import canonical_json
from engine.plugins import SystemRunError
from engine.project import Project


def strip_tags(cases: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the systems under test receive: no hint of why a case exists."""
    return [{k: v for k, v in c.items() if not k.startswith("_")} for c in cases]


def run_replay(
    project: Project,
    *,
    run_id: str,
    iteration: int,
    cases: Sequence[dict[str, Any]],
    candidate_code: Path,
    clones_dir: Path,
    approved_rules: Sequence[str] = (),
    baseline: Path | None = None,
    split: str = "train",
    inputs: dict[str, Any] | None = None,
    required_boundary_cases: dict[str, list[Any]] | None = None,
) -> dict[str, Any]:
    baseline = Path(baseline or project.baseline_path)
    clean = strip_tags(cases)
    approved = sorted(set(approved_rules))
    unknown = [r for r in approved if r not in project.rules]
    if unknown:
        raise KeyError(f"Approved rules not in the registry: {unknown}")
    inputs = {
        "split": split,
        **(inputs or {
            "cases_sha256": hashlib.sha256(canonical_json(list(cases))).hexdigest(),
            "baseline_db_sha256": hashlib.sha256(baseline.read_bytes()).hexdigest(),
        }),
    }

    prefix = Path(clones_dir) / f"run_{run_id}_iter_{iteration}_{split}"
    legacy_state = project.state.fork(baseline, Path(f"{prefix}_legacy.db"))
    legacy_results, total_lines, hits = project.legacy.run_batch_with_coverage(clean, legacy_state)
    legacy_snapshot = project.state.snapshot(legacy_state)

    expected_results, expected_snapshot = legacy_results, legacy_snapshot
    if approved:
        oracle_state = project.state.fork(baseline, Path(f"{prefix}_oracle.db"))
        expected_results, total_lines, hits = project.oracle.expected_with_coverage(
            clean, [project.rule(r) for r in approved], oracle_state
        )
        expected_snapshot = project.state.snapshot(oracle_state)

    coverage = coverage_report(list(cases), expected_results, total_lines, hits, required_boundary_cases or {},
                               project.coverage)
    base = {
        "run_id": run_id,
        "iteration": iteration,
        "split": split,
        "inputs": inputs,
        "coverage": coverage,
        "approved_rules": approved,
        "case_id_field": project.case_id_field,
        "case_tags": {str(c[project.case_id_field]): c["_case"] for c in cases if "_case" in c},
    }

    candidate_state = project.state.fork(baseline, Path(f"{prefix}_candidate.db"))
    try:
        actual_results = project.candidate_system(candidate_code).run_batch(clean, candidate_state)
        try:
            actual_snapshot = project.state.snapshot(candidate_state)
        except Exception as exc:  # the candidate changed its tables, or left something that is no database
            raise SystemRunError(f"The database the code left behind cannot be read: {exc}") from exc
    except SystemRunError as exc:
        return {
            **base,
            "status": "SANDBOX_ERROR",
            "matched": 0, "total": len(clean), "migration_bug_count": 0, "regulatory_conflict_count": 0,
            "db_row_mismatch_count": 0, "expected_change_count": 0, "total_dollar_drift": "0.00",
            "migration_bugs": [], "db_row_diffs": [], "regulatory_conflicts": [], "expected_changes": [],
            "awaiting_rules": {}, "error": str(exc),
        }

    report = classify(
        cases=clean,
        id_field=project.case_id_field,
        spec=project.comparison,
        tables=project.state.tables,
        rules=project.rules,
        approved=set(approved),
        legacy_results=legacy_results,
        expected_results=expected_results,
        actual_results=actual_results,
        expected_snapshot=expected_snapshot,
        actual_snapshot=actual_snapshot,
    )
    return {
        **base,
        **report,
        "legacy_results": legacy_results,
        "expected_results": expected_results,
        "candidate_results": actual_results,
        "expected_snapshot": expected_snapshot,
        "candidate_snapshot": actual_snapshot,
    }
