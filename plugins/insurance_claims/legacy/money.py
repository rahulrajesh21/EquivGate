"""Legacy money helpers: every amount is a Decimal, and every rounding is down to the cent."""

from __future__ import annotations

from decimal import Decimal, ROUND_DOWN
from typing import Any


CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def to_decimal(val: Any) -> Decimal:
    return Decimal(str(val))


def round_down_cents(val: Decimal) -> Decimal:
    return val.quantize(CENT, rounding=ROUND_DOWN)
