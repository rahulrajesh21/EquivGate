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

Modules: rates (tables), federal (FICA), state_tax (state withholding), ytd_store (SQLite),
money (formatting); this file ties them together.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal

from .federal import additional_medicare, medicare, social_security
from .money import ZERO, money
from .rates import PERIODS
from .state_tax import state_withholding
from .ytd_store import load_ytd, record_stub, update_ytd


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
        ytd = load_ytd(conn, employee_id)

        if gross <= ZERO or pretax < ZERO or pretax > gross:
            result = {
                "stub_id": stub_id, "employee_id": employee_id, "status": "REJECTED",
                "exemption_code": "INVALID_AMOUNT", "social_security_tax": "0.00", "medicare_tax": "0.00",
                "additional_medicare_tax": "0.00", "state_tax": "0.00", "net_pay": "0.00",
            }
            record_stub(conn, stub, result)
            conn.commit()
            return result

        ss_wages, ss_tax = social_security(gross, ytd["ytd_ss_wages"])
        medicare_tax = medicare(gross)
        addl_medicare = additional_medicare(gross, ytd["ytd_gross"])
        state = state_withholding(gross, pretax, stub["filing_status"], periods, age,
                                  ytd["ytd_senior_exempt"], senior_exemption_age)

        net = gross - pretax - ss_tax - medicare_tax - addl_medicare - state["state_tax"]
        result = {
            "stub_id": stub_id, "employee_id": employee_id, "status": "PAID",
            "exemption_code": state["exemption_code"],
            "social_security_tax": money(ss_tax), "medicare_tax": money(medicare_tax),
            "additional_medicare_tax": money(addl_medicare), "state_tax": money(state["state_tax"]),
            "net_pay": money(net),
        }
        update_ytd(conn, employee_id, stub_id, ytd, gross, ss_wages, state["senior_exempt"], state["state_tax"])
        record_stub(conn, stub, result)
        conn.commit()
        return result
    finally:
        conn.close()
