"""Amounts are Decimals and are always rounded down to the cent."""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def round_down_cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_DOWN)


def as_text(value: Decimal) -> str:
    return f"{value:.2f}"
