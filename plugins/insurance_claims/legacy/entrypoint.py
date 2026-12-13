"""Legacy deterministic claims adjudication engine."""

from __future__ import annotations

import json
import sqlite3
import sys
from decimal import Decimal, ROUND_DOWN
from typing import Any


CENT = Decimal("0.01")


def _d(val: Any) -> Decimal:
    return Decimal(str(val))


def _q(val: Decimal) -> Decimal:
    return val.quantize(CENT, rounding=ROUND_DOWN)


def adjudicate_legacy_claim(
    claim: dict[str, Any],
    db_path: str,
    filing_window_days: int = 15,
) -> dict[str, Any]:
    """Adjudicate a single claim against the SQLite policy accumulators and ledger."""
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
            "SELECT policy_id, annual_limit, annual_payout_used, deductible_remaining, claims_count "
            "FROM policy_accumulators WHERE policy_id = ?",
            (policy_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown policy_id: {policy_id}")

        annual_limit = _d(row["annual_limit"])
        annual_payout_used = _d(row["annual_payout_used"])
        deductible_remaining = _d(row["deductible_remaining"])
        claims_count = int(row["claims_count"])

        if filing_lag_days > filing_window_days:
            reason_code = "LATE_FILING_15D" if filing_window_days == 15 else "LATE_FILING_30D"
            result = {
                "claim_id": claim_id,
                "policy_id": policy_id,
                "status": "DENIED",
                "payout_amount": "0.00",
                "deductible_applied": "0.00",
                "reason_code": reason_code,
            }
            cur.execute(
                "INSERT INTO claim_ledger "
                "(claim_id, policy_id, status, payout_amount, deductible_applied, reason_code, filing_lag_days, state, storm_tier) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    claim_id,
                    policy_id,
                    result["status"],
                    result["payout_amount"],
                    result["deductible_applied"],
                    result["reason_code"],
                    filing_lag_days,
                    state,
                    storm_tier,
                ),
            )
            conn.commit()
            return result

        # Per-item depreciation with ROUND_DOWN to cents before summing
        total_acv = Decimal("0.00")
        for item in items:
            rcv = _d(item["rcv"])
            dep_rate = _d(item["depreciation_rate"])
            age_years = _d(item["age_years"])
            factor = max(Decimal("0.00"), Decimal("1.00") - (dep_rate * age_years))
            item_acv = _q(rcv * factor)
            total_acv += item_acv

        # FL H2 special rule: 50% hurricane deductible waiver (rounded down)
        effective_deductible_pool = deductible_remaining
        if state == "FL" and storm_tier == "H2":
            effective_deductible_pool = _q(deductible_remaining * Decimal("0.50"))

        deductible_applied = min(total_acv, effective_deductible_pool)
        after_deductible = total_acv - deductible_applied

        remaining_annual_cap = max(Decimal("0.00"), annual_limit - annual_payout_used)
        payout_amount = min(after_deductible, remaining_annual_cap)
        payout_amount = _q(payout_amount)
        deductible_applied = _q(deductible_applied)

        if payout_amount <= Decimal("0.00"):
            status = "DENIED"
            reason_code = "ANNUAL_CAP_EXHAUSTED" if remaining_annual_cap <= Decimal("0.00") else "BELOW_DEDUCTIBLE"
        else:
            status = "APPROVED"
            reason_code = "APPROVED_FL_H2" if (state == "FL" and storm_tier == "H2") else "APPROVED_STANDARD"

        new_payout_used = _q(annual_payout_used + payout_amount)
        new_deductible_remaining = _q(max(Decimal("0.00"), deductible_remaining - deductible_applied))
        new_claims_count = claims_count + 1

        cur.execute(
            "UPDATE policy_accumulators "
            "SET annual_payout_used = ?, deductible_remaining = ?, claims_count = ?, last_claim_id = ? "
            "WHERE policy_id = ?",
            (
                f"{new_payout_used:.2f}",
                f"{new_deductible_remaining:.2f}",
                new_claims_count,
                claim_id,
                policy_id,
            ),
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
            (
                claim_id,
                policy_id,
                result["status"],
                result["payout_amount"],
                result["deductible_applied"],
                result["reason_code"],
                filing_lag_days,
                state,
                storm_tier,
            ),
        )
        conn.commit()
        return result
    finally:
        conn.close()


def run_legacy_batch(
    claims: list[dict[str, Any]],
    db_path: str,
    filing_window_days: int = 15,
) -> list[dict[str, Any]]:
    """Run legacy adjudication sequentially for a batch of claims."""
    return [adjudicate_legacy_claim(c, db_path, filing_window_days=filing_window_days) for c in claims]


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python -m legacy.entrypoint <db_path> [filing_window_days]")
    target_db = sys.argv[1]
    window = int(sys.argv[2]) if len(sys.argv) > 2 else 15
    payload = json.load(sys.stdin)
    results = run_legacy_batch(payload, target_db, filing_window_days=window)
    print(json.dumps(results))
