"""Legacy deterministic claims adjudication engine: the entry point that ties the modules together.

  intake_router   15-day filing window
  depreciation    per-item actual cash value (rounded down per item)
  deductibles     deductible pool, with the FL H2 hurricane waiver
  settlement      deductible, annual cap, status and reason code
  policy_store    policy_accumulators and claim_ledger in SQLite
  money           Decimal helpers (round down to the cent)
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from typing import Any

from .deductibles import deductible_pool
from .depreciation import total_actual_cash_value
from .intake_router import check_filing_timeliness
from .money import round_down_cents
from .policy_store import load_accumulators, record_claim, update_accumulators
from .settlement import settle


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
        acc = load_accumulators(cur, policy_id)

        timeliness = check_filing_timeliness(filing_lag_days, window_days=filing_window_days)
        if not timeliness["timely"]:
            result = {
                "claim_id": claim_id,
                "policy_id": policy_id,
                "status": "DENIED",
                "payout_amount": "0.00",
                "deductible_applied": "0.00",
                "reason_code": timeliness["reason_code"],
            }
            record_claim(cur, result, filing_lag_days, state, storm_tier)
            conn.commit()
            return result

        total_acv = total_actual_cash_value(items)
        pool = deductible_pool(acc["deductible_remaining"], state, storm_tier)
        settled = settle(total_acv, pool, acc["annual_limit"], acc["annual_payout_used"], state, storm_tier)
        payout_amount = settled["payout_amount"]
        deductible_applied = settled["deductible_applied"]

        update_accumulators(
            cur,
            policy_id,
            claim_id,
            payout_used=round_down_cents(acc["annual_payout_used"] + payout_amount),
            deductible_remaining=round_down_cents(
                max(Decimal("0.00"), acc["deductible_remaining"] - deductible_applied)
            ),
            claims_count=acc["claims_count"] + 1,
        )
        result = {
            "claim_id": claim_id,
            "policy_id": policy_id,
            "status": settled["status"],
            "payout_amount": f"{payout_amount:.2f}",
            "deductible_applied": f"{deductible_applied:.2f}",
            "reason_code": settled["reason_code"],
        }
        record_claim(cur, result, filing_lag_days, state, storm_tier)
        conn.commit()
        return result
    finally:
        conn.close()

