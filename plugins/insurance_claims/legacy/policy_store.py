"""Legacy persistence: the policy accumulators and the claim ledger in SQLite."""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from typing import Any

from .money import to_decimal


def load_accumulators(cur: sqlite3.Cursor, policy_id: str) -> dict[str, Any]:
    row = cur.execute(
        "SELECT policy_id, annual_limit, annual_payout_used, deductible_remaining, claims_count "
        "FROM policy_accumulators WHERE policy_id = ?",
        (policy_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown policy_id: {policy_id}")
    return {
        "annual_limit": to_decimal(row["annual_limit"]),
        "annual_payout_used": to_decimal(row["annual_payout_used"]),
        "deductible_remaining": to_decimal(row["deductible_remaining"]),
        "claims_count": int(row["claims_count"]),
    }


def update_accumulators(
    cur: sqlite3.Cursor,
    policy_id: str,
    claim_id: str,
    payout_used: Decimal,
    deductible_remaining: Decimal,
    claims_count: int,
) -> None:
    cur.execute(
        "UPDATE policy_accumulators "
        "SET annual_payout_used = ?, deductible_remaining = ?, claims_count = ?, last_claim_id = ? "
        "WHERE policy_id = ?",
        (
            f"{payout_used:.2f}",
            f"{deductible_remaining:.2f}",
            claims_count,
            claim_id,
            policy_id,
        ),
    )


def record_claim(
    cur: sqlite3.Cursor, result: dict[str, Any], filing_lag_days: int, state: str, storm_tier: str
) -> None:
    cur.execute(
        "INSERT INTO claim_ledger "
        "(claim_id, policy_id, status, payout_amount, deductible_applied, reason_code, filing_lag_days, state, storm_tier) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            result["claim_id"],
            result["policy_id"],
            result["status"],
            result["payout_amount"],
            result["deductible_applied"],
            result["reason_code"],
            filing_lag_days,
            state,
            storm_tier,
        ),
    )
