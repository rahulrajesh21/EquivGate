"""Deterministic diff classifier for Legacy vs. Modern replay outputs and SQLite snapshots."""

from __future__ import annotations

from decimal import Decimal
from typing import Any


def _d(val: Any) -> Decimal:
    return Decimal(str(val))


def _compare_table_rows(
    table_name: str,
    pk_field: str,
    expected_rows: list[dict[str, Any]],
    actual_rows: list[dict[str, Any]],
    ignored_pks: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Compare ordered SQLite table snapshots row-by-row."""
    ignored = ignored_pks or set()
    exp_map = {str(r[pk_field]): r for r in expected_rows}
    act_map = {str(r[pk_field]): r for r in actual_rows}
    all_keys = sorted(set(exp_map.keys()) | set(act_map.keys()))

    diffs: list[dict[str, Any]] = []
    for key in all_keys:
        if key in ignored:
            continue
        exp = exp_map.get(key)
        act = act_map.get(key)
        if exp != act:
            diffs.append(
                {
                    "table": table_name,
                    "primary_key": key,
                    "expected": exp,
                    "actual": act,
                }
            )
    return diffs


def classify_replay_diff(
    claims: list[dict[str, Any]],
    legacy_results: list[dict[str, Any]],
    modern_results: list[dict[str, Any]],
    legacy_snapshot: dict[str, list[dict[str, Any]]],
    modern_snapshot: dict[str, list[dict[str, Any]]],
    enforce_30d_ruling: bool = False,
    reference_30d_results: list[dict[str, Any]] | None = None,
    reference_30d_snapshot: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Classify claim output and SQLite row differences into MIGRATION_BUG vs REGULATORY_CONFLICT."""
    if enforce_30d_ruling and (reference_30d_results is None or reference_30d_snapshot is None):
        raise ValueError("reference_30d_results and reference_30d_snapshot are required when enforce_30d_ruling=True")

    expected_results = reference_30d_results if enforce_30d_ruling else legacy_results
    expected_snapshot = reference_30d_snapshot if enforce_30d_ruling else legacy_snapshot

    exp_by_id = {str(r["claim_id"]): r for r in expected_results}
    mod_by_id = {str(r["claim_id"]): r for r in modern_results}

    migration_bugs: list[dict[str, Any]] = []
    regulatory_conflicts: list[dict[str, Any]] = []
    matched = 0
    total_dollar_drift = Decimal("0.00")
    conflict_claim_ids: set[str] = set()

    for claim in claims:
        claim_id = str(claim["claim_id"])
        filing_lag_days = int(claim["filing_lag_days"])
        exp = exp_by_id.get(claim_id)
        mod = mod_by_id.get(claim_id)

        is_30d_window = 15 < filing_lag_days <= 30

        if is_30d_window and not enforce_30d_ruling:
            conflict_claim_ids.add(claim_id)
            regulatory_conflicts.append(
                {
                    "claim_id": claim_id,
                    "policy_id": claim["policy_id"],
                    "filing_lag_days": filing_lag_days,
                    "classification": "REGULATORY_CONFLICT",
                    "clause": "Bulletin 2026-04 Sec 4.2",
                    "legacy_output": exp,
                    "modern_output": mod,
                    "detail": (
                        "Claim falls in 16-30 day window; Bulletin 2026-04 Sec 4.2 requires 30-day "
                        "filing window while legacy enforces 15-day cutoff."
                    ),
                }
            )
            continue

        if exp is None or mod is None:
            migration_bugs.append(
                {
                    "claim_id": claim_id,
                    "classification": "MIGRATION_BUG",
                    "reason": "Missing claim output",
                    "expected": exp,
                    "actual": mod,
                }
            )
            continue

        if is_30d_window and enforce_30d_ruling and mod.get("reason_code") == "LATE_FILING_15D":
            drift = abs(_d(exp["payout_amount"]) - _d(mod.get("payout_amount", "0.00")))
            total_dollar_drift += drift
            migration_bugs.append(
                {
                    "claim_id": claim_id,
                    "classification": "MIGRATION_BUG",
                    "reason": "Modern returned LATE_FILING_15D despite enforce_30d_ruling=True",
                    "expected": exp,
                    "actual": mod,
                    "payout_drift": f"{drift:.2f}",
                }
            )
            continue

        status_match = exp["status"] == mod.get("status")
        reason_match = exp["reason_code"] == mod.get("reason_code")
        payout_match = _d(exp["payout_amount"]) == _d(mod.get("payout_amount", "0.00"))
        deductible_match = _d(exp["deductible_applied"]) == _d(mod.get("deductible_applied", "0.00"))

        if status_match and reason_match and payout_match and deductible_match:
            matched += 1
        else:
            payout_drift = abs(_d(exp["payout_amount"]) - _d(mod.get("payout_amount", "0.00")))
            deductible_drift = abs(_d(exp["deductible_applied"]) - _d(mod.get("deductible_applied", "0.00")))
            total_dollar_drift += payout_drift
            migration_bugs.append(
                {
                    "claim_id": claim_id,
                    "classification": "MIGRATION_BUG",
                    "reason": "Claim output mismatch",
                    "expected": exp,
                    "actual": mod,
                    "payout_drift": f"{payout_drift:.2f}",
                    "deductible_drift": f"{deductible_drift:.2f}",
                }
            )

    ignored_ledger_pks = conflict_claim_ids if not enforce_30d_ruling else set()
    acc_diffs = _compare_table_rows(
        table_name="policy_accumulators",
        pk_field="policy_id",
        expected_rows=expected_snapshot.get("policy_accumulators", []),
        actual_rows=modern_snapshot.get("policy_accumulators", []),
    )
    ledger_diffs = _compare_table_rows(
        table_name="claim_ledger",
        pk_field="claim_id",
        expected_rows=expected_snapshot.get("claim_ledger", []),
        actual_rows=modern_snapshot.get("claim_ledger", []),
        ignored_pks=ignored_ledger_pks,
    )
    db_row_diffs = acc_diffs + ledger_diffs

    migration_bug_count = len(migration_bugs)
    regulatory_conflict_count = len(regulatory_conflicts)
    db_row_mismatch_count = len(db_row_diffs)

    if migration_bug_count == 0 and regulatory_conflict_count == 0 and db_row_mismatch_count == 0 and matched == len(claims):
        status = "EQUIVALENT"
    else:
        status = "DIVERGENT"

    return {
        "status": status,
        "matched": matched,
        "total": len(claims),
        "migration_bug_count": migration_bug_count,
        "regulatory_conflict_count": regulatory_conflict_count,
        "db_row_mismatch_count": db_row_mismatch_count,
        "total_dollar_drift": f"{total_dollar_drift:.2f}",
        "migration_bugs": migration_bugs,
        "db_row_diffs": db_row_diffs,
        "regulatory_conflicts": regulatory_conflicts,
    }
