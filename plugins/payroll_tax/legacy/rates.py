"""Legacy 2026 withholding tables (Social Security, Medicare, state allowances and brackets)."""

from __future__ import annotations

from decimal import Decimal

SS_RATE = Decimal("0.062")
SS_WAGE_BASE = Decimal("176100.00")  # never updated for 2026
MEDICARE_RATE = Decimal("0.0145")
ADDL_MEDICARE_RATE = Decimal("0.009")
ADDL_MEDICARE_THRESHOLD = Decimal("200000.00")
PERIODS = {"weekly": 52, "biweekly": 26, "semimonthly": 24, "monthly": 12}
ANNUAL_ALLOWANCE = {"single": Decimal("4800.00"), "married": Decimal("9600.00")}
ANNUAL_LOW_BRACKET = Decimal("20000.00")
LOW_RATE = Decimal("0.03")
HIGH_RATE = Decimal("0.0525")
SENIOR_ANNUAL_EXEMPTION = Decimal("12000.00")
