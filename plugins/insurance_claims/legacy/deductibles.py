"""Legacy deductible rules, including the Florida H2 hurricane waiver."""

from __future__ import annotations

from decimal import Decimal

from .money import round_down_cents


def is_fl_h2(state: str, storm_tier: str) -> bool:
    return state == "FL" and storm_tier == "H2"


def deductible_pool(deductible_remaining: Decimal, state: str, storm_tier: str) -> Decimal:
    """The deductible available to this claim: FL H2 claims get a 50% waiver (rounded down)."""
    if is_fl_h2(state, storm_tier):
        return round_down_cents(deductible_remaining * Decimal("0.50"))
    return deductible_remaining
