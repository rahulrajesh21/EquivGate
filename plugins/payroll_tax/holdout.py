"""Hidden holdout paystubs for the payroll plug-in, generated fresh for every run from a random seed.

Edge cases come first, each on its own employee, so they are computed from that employee's baseline
YTD (state carries across stubs in a batch). Then the rule's required boundary ages, then random stubs.
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal
from pathlib import Path
from typing import Any

from plugins.payroll_tax.fixtures.seed_data import EMPLOYEES

SS_WAGE_BASE = Decimal("176100.00")
ADDL_THRESHOLD = Decimal("200000.00")
SENIOR_CAP = Decimal("12000.00")
PERIODS = {"weekly": 52, "biweekly": 26, "semimonthly": 24, "monthly": 12}
ALLOWANCE = {"single": Decimal("4800.00"), "married": Decimal("9600.00")}


def _baseline(db_path: Path) -> dict[str, dict[str, Any]]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return {r["employee_id"]: dict(r) for r in conn.execute("SELECT * FROM employee_ytd")}
    finally:
        conn.close()


def _allowance(employee_id: str) -> Decimal:
    _, frequency, filing, *_ = EMPLOYEES[employee_id]
    return (ALLOWANCE[filing] / PERIODS[frequency]).quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def generate_holdout(seed: int, baseline_db: Path, required_boundary_cases: dict[str, list[Any]],
                     random_cases: int = 30) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    ytd = _baseline(Path(baseline_db))
    used: set[str] = set()

    def stub_id() -> str:
        while True:
            sid = f"PX-{rng.getrandbits(40):010x}"
            if sid not in used:
                used.add(sid)
                return sid

    def pay_date() -> str:
        return (date(2026, 7, 1) + timedelta(days=rng.randint(0, 183))).isoformat()

    def stub(employee_id: str, gross: Decimal, pretax: Decimal = Decimal("0.00"), age: int | None = None,
             tag: str | None = None) -> dict[str, Any]:
        profile_age, frequency, filing, *_ = EMPLOYEES[employee_id]
        out = {"stub_id": stub_id(), "employee_id": employee_id, "pay_date": pay_date(), "gross_pay": f"{gross:.2f}",
               "pretax_deductions": f"{pretax:.2f}", "pay_frequency": frequency, "filing_status": filing,
               "age": profile_age if age is None else age}
        if tag:
            out["_case"] = tag
        return out

    def d(employee_id: str, column: str) -> Decimal:
        return Decimal(ytd[employee_id][column])

    cent = Decimal("0.01")
    edge = [
        stub("E-1003", SS_WAGE_BASE - d("E-1003", "ytd_ss_wages"), tag="ss_wage_base_exactly_reached"),
        stub("E-1004", SS_WAGE_BASE - d("E-1004", "ytd_ss_wages") + cent, tag="ss_wage_base_one_cent_over"),
        stub("E-1005", ADDL_THRESHOLD - d("E-1005", "ytd_gross"), tag="addl_medicare_threshold_exactly_reached"),
        stub("E-1006", ADDL_THRESHOLD - d("E-1006", "ytd_gross") + cent, tag="addl_medicare_one_cent_over"),
        stub("E-1010", _allowance("E-1010"), tag="taxable_exactly_zero"),
        stub("E-1011", _allowance("E-1011") + Decimal("1.50"), tag="state_tax_half_cent_rounds_to_even"),
        stub("E-1007", _allowance("E-1007") + SENIOR_CAP - d("E-1007", "ytd_senior_exempt"),
             tag="senior_exemption_exactly_exhausted"),
        stub("E-1015", _allowance("E-1015") + SENIOR_CAP - d("E-1015", "ytd_senior_exempt") + cent,
             tag="senior_exemption_one_cent_over"),
        stub("E-1012", Decimal("0.00"), tag="rejected_zero_gross"),
        stub("E-1013", Decimal("1200.00"), Decimal("1200.01"), tag="rejected_pretax_over_gross"),
    ]

    def money(low: int, high: int) -> Decimal:
        return Decimal(rng.randint(low * 100, high * 100)) / 100

    employees = sorted(EMPLOYEES)
    regular = ["E-1001", "E-1002", "E-1014", "E-1016"]
    boundary = [
        stub(rng.choice(regular), money(800, 5000), age=int(value), tag=f"boundary_{field}_{value}")
        for field, values in required_boundary_cases.items() for value in values
    ]
    rest = []
    for _ in range(random_cases):
        employee_id = rng.choice(employees)
        gross = money(150, 9000)
        pretax = (gross * Decimal(rng.choice(["0", "0", "0.03", "0.05", "0.08"]))).quantize(cent)
        age = None if rng.random() < 0.7 else rng.randint(18, 80)
        rest.append(stub(employee_id, gross, pretax, age=age))
    return edge + boundary + rest
