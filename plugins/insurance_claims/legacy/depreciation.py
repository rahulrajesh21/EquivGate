"""Legacy depreciation schedule: actual cash value of the claimed items."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from .money import round_down_cents, to_decimal


def item_actual_cash_value(item: dict[str, Any]) -> Decimal:
    """Replacement cost less straight-line depreciation, floored at zero, rounded down per item."""
    rcv = to_decimal(item["rcv"])
    dep_rate = to_decimal(item["depreciation_rate"])
    age_years = to_decimal(item["age_years"])
    factor = max(Decimal("0.00"), Decimal("1.00") - (dep_rate * age_years))
    return round_down_cents(rcv * factor)


def total_actual_cash_value(items: list[dict[str, Any]]) -> Decimal:
    # Per-item depreciation with ROUND_DOWN to cents before summing
    total_acv = Decimal("0.00")
    for item in items:
        total_acv += item_actual_cash_value(item)
    return total_acv
