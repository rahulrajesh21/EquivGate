"""Modern deterministic claims adjudication engine.

Shadow-mode equivalent reimplementation of ``legacy.entrypoint`` and
``legacy.intake_router``.  It preserves, byte-for-byte at the Decimal level:

  * Per-item ROUND_DOWN (0.01) depreciation *before* summation (ACV).
  * FL + H2 hurricane deductible waiver: effective pool =
    ROUND_DOWN(deductible_remaining * 0.50).
  * Deductible application  = min(total_acv, effective_deductible_pool).
  * Annual payout cap evaluated post-deductible:
    payout = ROUND_DOWN(min(after_deductible, annual_limit - annual_payout_used)).
  * Reason-code precedence: LATE_FILING -> ANNUAL_CAP_EXHAUSTED ->
    BELOW_DEDUCTIBLE -> APPROVED_FL_H2 / APPROVED_STANDARD.
  * LATE-FILING denials mutate the claim_ledger ONLY -- policy_accumulators
    are untouched (no deductible/cap consumption, no claims_count bump).
  * Money values stored in SQLite as ``"%.2f"`` text (never floats).

STATUTORY FILING WINDOW:
  ENFORCE_2026_30D ruling is ACTIVE -- the default cutoff is 30 calendar days
  (``filing_lag_days > 30`` -> ``LATE_FILING_30D``).  No environment variable
  is required; the 30-day window is baked in as the default.
  The legacy 15-day path (``LATE_FILING_15D``) remains reachable only by
  explicitly passing ``filing_window_days=15``.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from decimal import Decimal, ROUND_DOWN
from typing import Any


CENT = Decimal("0.01")

# Legacy 15-day cutoff (shadow-mode reference; NOT the default under the
# ENFORCE_2026_30D ruling).
LEGACY_FILING_WINDOW_DAYS = 15
# 30-day statutory window mandated by ENFORCE_2026_30D.
RULING_2026_30D_WINDOW_DAYS = 30
# Active default: the 2026-04 30-day ruling is in force.
DEFAULT_FILING_WINDOW_DAYS = RULING_2026_30D_WINDOW_DAYS


def _d(val: Any) -> Decimal:
    """Convert arbitrary scalar to Decimal via str() to avoid float drift."""
    return Decimal(str(val))


def _q(val: Decimal) -> Decimal:
    """Quantize to cents with ROUND_DOWN (truncation toward zero)."""
    return val.quantize(CENT, rounding=ROUND_DOWN)


def _reason_code_for_window(window_days: int) -> str:
    """Return the statutory late-filing code for the active window."""
    return (
        "LATE_FILING_15D"
        if window_days == LEGACY_FILING_WINDOW_DAYS
        else "LATE_FILING_30D"
    )


def _insert_ledger(
    conn: sqlite3.Connection,
    *,
    claim_id: str,
    policy_id: str,
    status: str,
    payout_amount: str,
    deductible_applied: str,
    reason_code: str,
    filing_lag_days: int,
    state: str,
    storm_tier: str,
) -> None:
    """Append a row to claim_ledger (9-column append-only write)."""
    conn.execute(
        "INSERT INTO claim_ledger "
        "(claim_id, policy_id, status, payout_amount, deductible_applied, "
        " reason_code, filing_lag_days, state, storm_tier) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            claim_id,
            policy_id,
            status,
            payout_amount,
            deductible_applied,
            reason_code,
            filing_lag_days,
            state,
            storm_tier,
        ),
    )


def adjudicate_modern_claim(
    claim: dict[str, Any],
    db_path: str,
    filing_window_days: int = DEFAULT_FILING_WINDOW_DAYS,
) -> dict[str, Any]:
    """Adjudicate a single claim against the SQLite accumulators and ledger.

    Mirrors ``legacy.entrypoint.adjudicate_legacy_claim`` exactly.
    ``filing_window_days`` defaults to 30 (ENFORCE_2026_30D ruling active):
    ``filing_lag_days > 30`` -> ``LATE_FILING_30D``.  Pass 15 to opt back into
    the legacy LATE_FILING_15D path.
    """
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
            "SELECT policy_id, annual_limit, annual_payout_used, "
            "       deductible_remaining, claims_count "
            "FROM policy_accumulators WHERE policy_id = ?",
            (policy_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown policy_id: {policy_id}")

        annual_limit = _d(row["annual_limit"])
        annual_payout_used = _d(row["annual_payout_used"])
        deductible_remaining = _d(row["deductible_remaining"])
        claims_count = int(row["claims_count"])

        # ---- LATE-FILING branch: ledger only, accumulators untouched ----
        if filing_lag_days > filing_window_days:
            reason_code = _reason_code_for_window(filing_window_days)
            result = {
                "claim_id": claim_id,
                "policy_id": policy_id,
                "status": "DENIED",
                "payout_amount": "0.00",
                "deductible_applied": "0.00",
                "reason_code": reason_code,
            }
            _insert_ledger(
                conn,
                claim_id=claim_id,
                policy_id=policy_id,
                status=result["status"],
                payout_amount=result["payout_amount"],
                deductible_applied=result["deductible_applied"],
                reason_code=result["reason_code"],
                filing_lag_days=filing_lag_days,
                state=state,
                storm_tier=storm_tier,
            )
            conn.commit()
            return result

        # ---- Per-item depreciation: ROUND_DOWN to cents BEFORE summing ----
        total_acv = Decimal("0.00")
        for item in items:
            rcv = _d(item["rcv"])
            dep_rate = _d(item["depreciation_rate"])
            age_years = _d(item["age_years"])
            factor = max(
                Decimal("0.00"),
                Decimal("1.00") - (dep_rate * age_years),
            )
            item_acv = _q(rcv * factor)
            total_acv += item_acv

        # ---- FL H2 special rule: 50% hurricane deductible waiver ----
        effective_deductible_pool = deductible_remaining
        if state == "FL" and storm_tier == "H2":
            effective_deductible_pool = _q(deductible_remaining * Decimal("0.50"))

        deductible_applied = min(total_acv, effective_deductible_pool)
        after_deductible = total_acv - deductible_applied

        # ---- Annual payout cap (post-deductible) ----
        remaining_annual_cap = max(
            Decimal("0.00"), annual_limit - annual_payout_used
        )
        payout_amount = min(after_deductible, remaining_annual_cap)
        payout_amount = _q(payout_amount)
        deductible_applied = _q(deductible_applied)

        # ---- Status / reason-code matrix (precedence matters) ----
        if payout_amount <= Decimal("0.00"):
            status = "DENIED"
            reason_code = (
                "ANNUAL_CAP_EXHAUSTED"
                if remaining_annual_cap <= Decimal("0.00")
                else "BELOW_DEDUCTIBLE"
            )
        else:
            status = "APPROVED"
            reason_code = (
                "APPROVED_FL_H2"
                if (state == "FL" and storm_tier == "H2")
                else "APPROVED_STANDARD"
            )

        # ---- Exact accumulator mutation (timely path only) ----
        new_payout_used = _q(annual_payout_used + payout_amount)
        new_deductible_remaining = _q(
            max(Decimal("0.00"), deductible_remaining - deductible_applied)
        )
        new_claims_count = claims_count + 1

        cur.execute(
            "UPDATE policy_accumulators "
            "SET annual_payout_used = ?, deductible_remaining = ?, "
            "    claims_count = ?, last_claim_id = ? "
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
        _insert_ledger(
            conn,
            claim_id=claim_id,
            policy_id=policy_id,
            status=result["status"],
            payout_amount=result["payout_amount"],
            deductible_applied=result["deductible_applied"],
            reason_code=result["reason_code"],
            filing_lag_days=filing_lag_days,
            state=state,
            storm_tier=storm_tier,
        )
        conn.commit()
        return result
    finally:
        conn.close()


def run_modern_batch(
    claims: list[dict[str, Any]],
    db_path: str,
    filing_window_days: int = DEFAULT_FILING_WINDOW_DAYS,
) -> list[dict[str, Any]]:
    """Run modern adjudication sequentially for a batch of claims."""
    return [
        adjudicate_modern_claim(
            c, db_path, filing_window_days=filing_window_days
        )
        for c in claims
    ]


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python -m modern_claims_engine <db_path> [filing_window_days]")
    target_db = sys.argv[1]
    window = int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_FILING_WINDOW_DAYS
    payload = json.load(sys.stdin)
    results = run_modern_batch(payload, target_db, filing_window_days=window)
    print(json.dumps(results))
