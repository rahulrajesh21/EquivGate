"""Deterministic baseline database and training paystubs for the payroll plug-in.

    python -m plugins.payroll_tax.fixtures.seed_data            # rebuild data/payroll_master.db
    python -m plugins.payroll_tax.fixtures.seed_data --fixture  # also rewrite fixtures/paystubs_40.json
"""

from __future__ import annotations

import json
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[3]
DATA_DIR = ROOT_DIR / "data"
FIXTURES_DIR = Path(__file__).resolve().parent
MASTER_DB_PATH = DATA_DIR / "payroll_master.db"
TRAIN_PATH = FIXTURES_DIR / "paystubs_40.json"

# employee_id -> (age, pay_frequency, filing_status, ytd_gross, ytd_ss_wages, ytd_senior_exempt)
EMPLOYEES: dict[str, tuple[int, str, str, str, str, str]] = {
    "E-1001": (34, "biweekly", "single", "41600.00", "41600.00", "0.00"),
    "E-1002": (29, "biweekly", "married", "37381.50", "37381.50", "0.00"),
    "E-1003": (51, "biweekly", "married", "170000.00", "170000.00", "0.00"),    # crosses the SS wage base
    "E-1004": (47, "biweekly", "single", "172500.00", "172500.00", "0.00"),
    "E-1005": (58, "biweekly", "married", "195000.00", "176100.00", "0.00"),    # crosses 200k (Additional Medicare)
    "E-1006": (44, "biweekly", "single", "198000.00", "176100.00", "0.00"),
    "E-1007": (68, "biweekly", "single", "33800.00", "33800.00", "11000.00"),   # senior, exemption nearly used
    "E-1008": (65, "biweekly", "single", "31200.00", "31200.00", "0.00"),       # 65-66: the rule's window
    "E-1009": (66, "biweekly", "married", "40303.25", "40303.25", "0.00"),
    "E-1010": (19, "biweekly", "single", "2340.00", "2340.00", "0.00"),         # part-time, below the allowance
    "E-1011": (38, "biweekly", "married", "4819.49", "4819.49", "0.00"),
    "E-1012": (26, "weekly", "single", "22100.00", "22100.00", "0.00"),
    "E-1013": (61, "monthly", "married", "54000.00", "54000.00", "0.00"),
    "E-1014": (42, "semimonthly", "single", "36000.00", "36000.00", "0.00"),
    "E-1015": (72, "semimonthly", "married", "30000.00", "30000.00", "4000.00"),
    "E-1016": (55, "monthly", "single", "48000.00", "48000.00", "0.00"),
}

# Training covers E-1001..E-1010 on four biweekly pay dates (all after the rule's effective date).
PAY_DATES = ["2026-07-03", "2026-07-17", "2026-07-31", "2026-08-14"]
BASE_GROSS = {
    "E-1001": "3200.00", "E-1002": "2875.50", "E-1003": "9000.00", "E-1004": "4100.00", "E-1005": "6500.00",
    "E-1006": "1500.00", "E-1007": "2600.00", "E-1008": "2400.00", "E-1009": "3100.25", "E-1010": "180.00",
}
PRETAX_RATE = {"E-1001": "0.05", "E-1003": "0.10", "E-1005": "0.06", "E-1008": "0.04", "E-1009": "0.05"}


def build_training_stubs() -> list[dict]:
    stubs: list[dict] = []
    for period, pay_date in enumerate(PAY_DATES):
        for employee_id, base in BASE_GROSS.items():
            age, frequency, filing, *_ = EMPLOYEES[employee_id]
            # Overtime varies by period so rounding differs from stub to stub.
            gross = Decimal(base) + (Decimal("37.17") * period if employee_id not in ("E-1003", "E-1010") else 0)
            pretax = (gross * Decimal(PRETAX_RATE.get(employee_id, "0"))).quantize(Decimal("0.01"))
            if employee_id == "E-1002" and period == 2:
                gross, pretax = Decimal("0.00"), Decimal("0.00")  # voided stub sent with zero gross
            if employee_id == "E-1010" and period == 3:
                pretax = Decimal("200.00")  # deduction larger than the paycheck
            stubs.append({
                "stub_id": f"PS-{period + 1}{int(employee_id[2:]) % 100:02d}",
                "employee_id": employee_id,
                "pay_date": pay_date,
                "gross_pay": f"{gross:.2f}",
                "pretax_deductions": f"{pretax:.2f}",
                "pay_frequency": frequency,
                "filing_status": filing,
                "age": age,
            })
    return stubs


def seed_baseline() -> Path:
    """Create data/payroll_master.db: employee_ytd at mid-year, empty paystub_ledger."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if MASTER_DB_PATH.exists():
        MASTER_DB_PATH.unlink()
    conn = sqlite3.connect(str(MASTER_DB_PATH))
    try:
        conn.executescript(
            """
            CREATE TABLE employee_ytd (
                employee_id TEXT PRIMARY KEY,
                ytd_gross TEXT NOT NULL,
                ytd_ss_wages TEXT NOT NULL,
                ytd_senior_exempt TEXT NOT NULL,
                ytd_state_tax TEXT NOT NULL,
                stub_count INTEGER NOT NULL,
                last_stub_id TEXT NOT NULL
            );
            CREATE TABLE paystub_ledger (
                stub_id TEXT PRIMARY KEY,
                employee_id TEXT NOT NULL,
                pay_date TEXT NOT NULL,
                status TEXT NOT NULL,
                gross_pay TEXT NOT NULL,
                social_security_tax TEXT NOT NULL,
                medicare_tax TEXT NOT NULL,
                additional_medicare_tax TEXT NOT NULL,
                state_tax TEXT NOT NULL,
                net_pay TEXT NOT NULL,
                exemption_code TEXT NOT NULL
            );
            """
        )
        conn.executemany(
            "INSERT INTO employee_ytd VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(eid, ytd, ss, senior, "0.00", 13, "") for eid, (_, _, _, ytd, ss, senior) in EMPLOYEES.items()],
        )
        conn.commit()
    finally:
        conn.close()
    return MASTER_DB_PATH


def write_training_fixture() -> Path:
    TRAIN_PATH.write_text(json.dumps(build_training_stubs(), indent=2) + "\n", encoding="utf-8")
    return TRAIN_PATH


if __name__ == "__main__":
    print(seed_baseline())
    if "--fixture" in sys.argv:
        print(write_training_fixture())
