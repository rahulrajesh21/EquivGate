"""Legacy federal withholding: Social Security, Medicare and Additional Medicare (FICA, half up)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from .money import CENT, ZERO
from .rates import ADDL_MEDICARE_RATE, ADDL_MEDICARE_THRESHOLD, MEDICARE_RATE, SS_RATE, SS_WAGE_BASE


def social_security(gross: Decimal, ytd_ss_wages: Decimal) -> tuple[Decimal, Decimal]:
    """(wages subject to Social Security this period, tax). Pre-tax deferrals are still FICA wages."""
    ss_wages = max(ZERO, min(gross, SS_WAGE_BASE - ytd_ss_wages))
    return ss_wages, (ss_wages * SS_RATE).quantize(CENT, rounding=ROUND_HALF_UP)


def medicare(gross: Decimal) -> Decimal:
    return (gross * MEDICARE_RATE).quantize(CENT, rounding=ROUND_HALF_UP)


def additional_medicare(gross: Decimal, ytd_gross: Decimal) -> Decimal:
    """0.9% of the part of year-to-date gross wages above the threshold."""
    over = max(ZERO, ytd_gross + gross - max(ADDL_MEDICARE_THRESHOLD, ytd_gross))
    return (over * ADDL_MEDICARE_RATE).quantize(CENT, rounding=ROUND_HALF_UP)
