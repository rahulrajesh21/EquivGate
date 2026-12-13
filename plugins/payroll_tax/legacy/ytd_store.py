"""Legacy persistence: employee year-to-date totals and the paystub ledger in SQLite."""

from __future__ import annotations

import sqlite3
from decimal import Decimal

from .money import money


def load_ytd(conn: sqlite3.Connection, employee_id: str) -> dict:
    row = conn.execute(
        "SELECT ytd_gross, ytd_ss_wages, ytd_senior_exempt, ytd_state_tax, stub_count "
        "FROM employee_ytd WHERE employee_id = ?",
        (employee_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown employee {employee_id}")
    return {
        "ytd_gross": Decimal(row["ytd_gross"]),
        "ytd_ss_wages": Decimal(row["ytd_ss_wages"]),
        "ytd_senior_exempt": Decimal(row["ytd_senior_exempt"]),
        "ytd_state_tax": Decimal(row["ytd_state_tax"]),
        "stub_count": int(row["stub_count"]),
    }


def update_ytd(conn: sqlite3.Connection, employee_id: str, stub_id: str, ytd: dict, gross: Decimal,
               ss_wages: Decimal, senior_exempt: Decimal, state_tax: Decimal) -> None:
    conn.execute(
        "UPDATE employee_ytd SET ytd_gross = ?, ytd_ss_wages = ?, ytd_senior_exempt = ?, ytd_state_tax = ?, "
        "stub_count = ?, last_stub_id = ? WHERE employee_id = ?",
        (money(ytd["ytd_gross"] + gross), money(ytd["ytd_ss_wages"] + ss_wages),
         money(ytd["ytd_senior_exempt"] + senior_exempt), money(ytd["ytd_state_tax"] + state_tax),
         ytd["stub_count"] + 1, stub_id, employee_id),
    )


def record_stub(conn: sqlite3.Connection, stub: dict, result: dict) -> None:
    conn.execute(
        "INSERT INTO paystub_ledger (stub_id, employee_id, pay_date, status, gross_pay, social_security_tax, "
        "medicare_tax, additional_medicare_tax, state_tax, net_pay, exemption_code) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (result["stub_id"], result["employee_id"], str(stub["pay_date"]), result["status"],
         money(Decimal(str(stub["gross_pay"]))), result["social_security_tax"], result["medicare_tax"],
         result["additional_medicare_tax"], result["state_tax"], result["net_pay"], result["exemption_code"]),
    )
