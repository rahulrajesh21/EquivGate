"""Legacy settlement: apply the deductible and the annual cap, then decide status and reason."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from .deductibles import is_fl_h2
from .money import ZERO, round_down_cents


def settle(
    total_acv: Decimal,
    deductible_pool: Decimal,
    annual_limit: Decimal,
    annual_payout_used: Decimal,
    state: str,
    storm_tier: str,
) -> dict[str, Any]:
    deductible_applied = min(total_acv, deductible_pool)
    after_deductible = total_acv - deductible_applied

    remaining_annual_cap = max(Decimal("0.00"), annual_limit - annual_payout_used)
    payout_amount = round_down_cents(min(after_deductible, remaining_annual_cap))
    deductible_applied = round_down_cents(deductible_applied)

    if payout_amount <= ZERO:
        status = "DENIED"
        reason_code = "ANNUAL_CAP_EXHAUSTED" if remaining_annual_cap <= ZERO else "BELOW_DEDUCTIBLE"
    else:
        status = "APPROVED"
        reason_code = "APPROVED_FL_H2" if is_fl_h2(state, storm_tier) else "APPROVED_STANDARD"
    return {
        "status": status,
        "reason_code": reason_code,
        "payout_amount": payout_amount,
        "deductible_applied": deductible_applied,
    }
