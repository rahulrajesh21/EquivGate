"""One percent off for every piece, never more than half."""

from __future__ import annotations

from decimal import Decimal

from .money import round_down_cents


def discount_rate(quantity: int) -> Decimal:
    if quantity > 50:
        return Decimal("0.50")
    return Decimal(quantity) / 100


def total_price(price: Decimal, quantity: int) -> Decimal:
    return round_down_cents(price * quantity * (1 - discount_rate(quantity)))
