"""Legacy state withholding: allowance, senior exemption, then two brackets (half to even)."""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal

from .money import CENT, ZERO
from .rates import ANNUAL_ALLOWANCE, ANNUAL_LOW_BRACKET, HIGH_RATE, LOW_RATE, SENIOR_ANNUAL_EXEMPTION


def per_period_allowance(filing_status: str, periods: int) -> Decimal:
    return (ANNUAL_ALLOWANCE[filing_status] / periods).quantize(CENT, rounding=ROUND_DOWN)


def senior_exemption(
    taxable: Decimal, age: int, ytd_senior_exempt: Decimal, senior_exemption_age: int
) -> tuple[str, Decimal]:
    """(exemption code, amount exempted this period). The exemption has an annual cap tracked in YTD."""
    if age >= senior_exemption_age:
        return f"SENIOR_{senior_exemption_age}", min(taxable, max(ZERO, SENIOR_ANNUAL_EXEMPTION - ytd_senior_exempt))
    if taxable == ZERO:
        return "BELOW_ALLOWANCE", ZERO
    return "STANDARD", ZERO


def bracket_tax(taxable: Decimal, periods: int) -> Decimal:
    bracket = (ANNUAL_LOW_BRACKET / periods).quantize(CENT, rounding=ROUND_DOWN)
    low = min(taxable, bracket)
    high = taxable - low
    return (low * LOW_RATE + high * HIGH_RATE).quantize(CENT, rounding=ROUND_HALF_EVEN)


def state_withholding(
    gross: Decimal, pretax: Decimal, filing_status: str, periods: int, age: int,
    ytd_senior_exempt: Decimal, senior_exemption_age: int,
) -> dict:
    allowance = per_period_allowance(filing_status, periods)
    taxable = max(ZERO, gross - pretax - allowance)
    code, exempt = senior_exemption(taxable, age, ytd_senior_exempt, senior_exemption_age)
    return {"exemption_code": code, "senior_exempt": exempt, "state_tax": bracket_tax(taxable - exempt, periods)}
