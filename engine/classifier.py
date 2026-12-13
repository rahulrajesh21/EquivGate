"""Rule classifier: one general rule for every difference.

For each case, against the expected outputs (legacy, or the oracle where approved rules apply):
  * an unapproved rule applies to the case  -> awaiting approval (its right answer is undecided)
  * outputs match                           -> match (an "expected change" if an approved rule moved it)
  * an unapproved rule explains the diff    -> awaiting approval
  * nothing explains the diff               -> bug
State tables are compared row by row with the comparison spec; rows that belong to a case awaiting
approval are left out.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Sequence

from engine.comparison import ComparisonSpec
from engine.rules import Rule


def _by_id(rows: Sequence[dict[str, Any]], id_field: str) -> dict[str, dict[str, Any]]:
    return {str(r.get(id_field)): r for r in rows if isinstance(r, dict)}


def compare_tables(
    spec: ComparisonSpec,
    tables: dict[str, dict[str, Any]],
    expected: dict[str, list[dict[str, Any]]],
    actual: dict[str, list[dict[str, Any]]],
    ignored_cases: set[str],
) -> list[dict[str, Any]]:
    diffs: list[dict[str, Any]] = []
    for name, table in tables.items():
        key, case_key = table["key"], table.get("case_key")
        exp_rows, act_rows = _by_id(expected.get(name, []), key), _by_id(actual.get(name, []), key)
        for pk in sorted(set(exp_rows) | set(act_rows)):
            exp, act = exp_rows.get(pk), act_rows.get(pk)
            row = exp or act or {}
            if case_key and str(row.get(case_key)) in ignored_cases:
                continue
            if not spec.rows_equal(name, exp, act):
                diffs.append({"table": name, "primary_key": pk, "expected": exp, "actual": act})
    return diffs


def classify(
    *,
    cases: Sequence[dict[str, Any]],
    id_field: str,
    spec: ComparisonSpec,
    tables: dict[str, dict[str, Any]],
    rules: dict[str, Rule],
    approved: set[str],
    legacy_results: Sequence[dict[str, Any]],
    expected_results: Sequence[dict[str, Any]],
    actual_results: Sequence[dict[str, Any]],
    expected_snapshot: dict[str, list[dict[str, Any]]],
    actual_snapshot: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    legacy, expected, actual = (_by_id(r, id_field) for r in (legacy_results, expected_results, actual_results))
    pending = [r for rid, r in rules.items() if rid not in approved]
    active = [r for rid, r in rules.items() if rid in approved]

    bugs: list[dict[str, Any]] = []
    awaiting: list[dict[str, Any]] = []
    expected_changes: list[dict[str, Any]] = []
    awaiting_ids: set[str] = set()
    awaiting_rules: dict[str, int] = {}
    matched = 0
    drift = Decimal("0.00")

    def hold(case_id: str, rule: Rule, exp: Any, act: Any, why: str) -> None:
        awaiting_ids.add(case_id)
        awaiting_rules[rule.id] = awaiting_rules.get(rule.id, 0) + 1
        awaiting.append({
            "case_id": case_id, "classification": "AWAITING_APPROVAL", "rule_id": rule.id, "rule_title": rule.title,
            "source": rule.source, "expected": exp, "actual": act, "detail": why,
        })

    for case in cases:
        case_id = str(case[id_field])
        exp, act = expected.get(case_id), actual.get(case_id)

        rule = next((r for r in pending if r.applies(case)), None)
        if rule is not None:
            hold(case_id, rule, exp, act, "The rule applies to this case and is not approved yet")
            continue

        if exp is None or act is None:
            bugs.append({"case_id": case_id, "classification": "MIGRATION_BUG", "reason": "Missing output",
                         "expected": exp, "actual": act, "fields": [], "drift": "0.00"})
            continue

        differing = spec.differing_fields(exp, act)
        if not differing:
            matched += 1
            base = legacy.get(case_id)
            if base is not None and spec.differing_fields(base, exp):
                moved_by = [r.id for r in active if r.explains(case, base, exp, spec.differing_fields(base, exp))]
                expected_changes.append({"case_id": case_id, "rules": moved_by})
            continue

        rule = next((r for r in pending if r.explains(case, exp, act, differing)), None)
        if rule is not None:
            hold(case_id, rule, exp, act, f"The rule's change explains the difference in {', '.join(sorted(differing))}")
            continue

        case_drift = spec.drift(exp, act)
        drift += case_drift
        bugs.append({
            "case_id": case_id, "classification": "MIGRATION_BUG", "reason": "Output mismatch",
            "fields": sorted(differing), "expected": exp, "actual": act, "drift": f"{case_drift:.2f}",
        })

    db_row_diffs = compare_tables(spec, tables, expected_snapshot, actual_snapshot, awaiting_ids)
    equivalent = not bugs and not awaiting and not db_row_diffs and matched == len(cases)
    return {
        "status": "EQUIVALENT" if equivalent else "DIVERGENT",
        "matched": matched,
        "total": len(cases),
        "migration_bug_count": len(bugs),
        "regulatory_conflict_count": len(awaiting),
        "db_row_mismatch_count": len(db_row_diffs),
        "expected_change_count": len(expected_changes),
        "total_dollar_drift": f"{drift:.2f}",
        "migration_bugs": bugs,
        "db_row_diffs": db_row_diffs,
        "regulatory_conflicts": awaiting,
        "expected_changes": expected_changes,
        "awaiting_rules": awaiting_rules,
    }
