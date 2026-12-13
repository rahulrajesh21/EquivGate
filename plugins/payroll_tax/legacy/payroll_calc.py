"""Legacy payroll withholding engine (per-paystub calculation with year-to-date state).

One paystub at a time, in pay order. Reads and updates employee_ytd and appends to paystub_ledger in
the SQLite database it is given. Money is Decimal throughout; every component is rounded to cents.

Withholding, per paystub:
  Social Security  6.2% of gross wages up to the annual wage base (YTD); pre-tax deductions do not reduce it
  Medicare         1.45% of gross wages, rounded half up
  Additional       0.9% of the part of YTD gross wages above 200,000.00
  State            per-period allowance by filing status, then the senior exemption (annual cap,
                   tracked in YTD), then 3.00% up to the per-period bracket limit and 5.25% above,
                   rounded half to even (the state's rounding rule)
"""

from __future__ import annotations

import sqlite3
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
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


def _money(value: Decimal) -> str:
    return f"{value.quantize(CENT)}"


def calculate_legacy_paystub(stub: dict, db_path: str, senior_exemption_age: int = 67) -> dict:
    stub_id = str(stub["stub_id"])
    employee_id = str(stub["employee_id"])
    gross = Decimal(str(stub["gross_pay"]))
    pretax = Decimal(str(stub.get("pretax_deductions", "0.00")))
    periods = PERIODS[stub["pay_frequency"]]
    age = int(stub["age"])

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT ytd_gross, ytd_ss_wages, ytd_senior_exempt, ytd_state_tax, stub_count "
            "FROM employee_ytd WHERE employee_id = ?",
            (employee_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown employee {employee_id}")
        ytd_gross = Decimal(row["ytd_gross"])
        ytd_ss_wages = Decimal(row["ytd_ss_wages"])
        ytd_senior_exempt = Decimal(row["ytd_senior_exempt"])
        ytd_state_tax = Decimal(row["ytd_state_tax"])

        zero = Decimal("0.00")
        if gross <= zero or pretax < zero or pretax > gross:
            result = {
                "stub_id": stub_id, "employee_id": employee_id, "status": "REJECTED",
                "exemption_code": "INVALID_AMOUNT", "social_security_tax": "0.00", "medicare_tax": "0.00",
                "additional_medicare_tax": "0.00", "state_tax": "0.00", "net_pay": "0.00",
            }
            _record(conn, stub, result)
            conn.commit()
            return result

        # Federal: FICA on gross wages (pre-tax retirement deferrals are still FICA wages).
        ss_wages = max(zero, min(gross, SS_WAGE_BASE - ytd_ss_wages))
        ss_tax = (ss_wages * SS_RATE).quantize(CENT, rounding=ROUND_HALF_UP)
        medicare = (gross * MEDICARE_RATE).quantize(CENT, rounding=ROUND_HALF_UP)
        over = max(zero, ytd_gross + gross - max(ADDL_MEDICARE_THRESHOLD, ytd_gross))
        addl_medicare = (over * ADDL_MEDICARE_RATE).quantize(CENT, rounding=ROUND_HALF_UP)

        # State: allowance, then the senior exemption, then two brackets.
        allowance = (ANNUAL_ALLOWANCE[stub["filing_status"]] / periods).quantize(CENT, rounding=ROUND_DOWN)
        taxable = max(zero, gross - pretax - allowance)
        senior_exempt = zero
        if age >= senior_exemption_age:
            code = f"SENIOR_{senior_exemption_age}"
            senior_exempt = min(taxable, max(zero, SENIOR_ANNUAL_EXEMPTION - ytd_senior_exempt))
            taxable -= senior_exempt
        elif taxable == zero:
            code = "BELOW_ALLOWANCE"
        else:
            code = "STANDARD"
        bracket = (ANNUAL_LOW_BRACKET / periods).quantize(CENT, rounding=ROUND_DOWN)
        low = min(taxable, bracket)
        high = taxable - low
        state_tax = (low * LOW_RATE + high * HIGH_RATE).quantize(CENT, rounding=ROUND_HALF_EVEN)

        net = gross - pretax - ss_tax - medicare - addl_medicare - state_tax
        result = {
            "stub_id": stub_id, "employee_id": employee_id, "status": "PAID", "exemption_code": code,
            "social_security_tax": _money(ss_tax), "medicare_tax": _money(medicare),
            "additional_medicare_tax": _money(addl_medicare), "state_tax": _money(state_tax), "net_pay": _money(net),
        }
        conn.execute(
            "UPDATE employee_ytd SET ytd_gross = ?, ytd_ss_wages = ?, ytd_senior_exempt = ?, ytd_state_tax = ?, "
            "stub_count = ?, last_stub_id = ? WHERE employee_id = ?",
            (_money(ytd_gross + gross), _money(ytd_ss_wages + ss_wages), _money(ytd_senior_exempt + senior_exempt),
             _money(ytd_state_tax + state_tax), int(row["stub_count"]) + 1, stub_id, employee_id),
        )
        _record(conn, stub, result)
        conn.commit()
        return result
    finally:
        conn.close()


def _record(conn: sqlite3.Connection, stub: dict, result: dict) -> None:
    conn.execute(
        "INSERT INTO paystub_ledger (stub_id, employee_id, pay_date, status, gross_pay, social_security_tax, "
        "medicare_tax, additional_medicare_tax, state_tax, net_pay, exemption_code) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (result["stub_id"], result["employee_id"], str(stub["pay_date"]), result["status"],
         _money(Decimal(str(stub["gross_pay"]))), result["social_security_tax"], result["medicare_tax"],
         result["additional_medicare_tax"], result["state_tax"], result["net_pay"], result["exemption_code"]),
    )
