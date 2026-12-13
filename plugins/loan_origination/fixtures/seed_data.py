"""Deterministic baseline database and training applications for the loan origination plug-in.

    python -m plugins.loan_origination.fixtures.seed_data            # rebuild data/loan_master.db
    python -m plugins.loan_origination.fixtures.seed_data --fixture  # also rewrite fixtures/loans_40.json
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
MASTER_DB_PATH = DATA_DIR / "loan_master.db"
TRAIN_PATH = FIXTURES_DIR / "loans_40.json"

# account_id -> (credit_score, collateral_tier, annual_revenue, credit_limit, principal_outstanding)
ACCOUNTS: dict[str, tuple[int, str, str, str, str]] = {
    "ACC-2001": (780, "SECURED", "650000.00", "300000.00", "50000.00"),
    "ACC-2002": (735, "UNSECURED", "320000.00", "200000.00", "40000.00"),
    "ACC-2003": (695, "SECURED", "480000.00", "150000.00", "130000.00"),  # reaches credit limit across periods
    "ACC-2004": (710, "UNSECURED", "45000.00", "200000.00", "0.00"),      # revenue cap (40% = 18000) binds
    "ACC-2005": (618, "UNSECURED", "200000.00", "100000.00", "10000.00"), # below 640 floor (also_changes)
    "ACC-2006": (655, "SECURED", "300000.00", "150000.00", "20000.00"),   # 640-679 window (FCAD-2026-09-S2.1)
    "ACC-2007": (668, "UNSECURED", "280000.00", "160000.00", "30000.00"), # 640-679 window (FCAD-2026-09-S2.1)
    "ACC-2008": (655, "SECURED", "250000.00", "100000.00", "60000.00"),   # period 0=655 consumes line before period 1=705
    "ACC-2009": (685, "SECURED", "500000.00", "250000.00", "75000.00"),
    "ACC-2010": (765, "UNSECURED", "400000.00", "200000.00", "25000.00"),
    # Reserved primarily for holdout edge cases so baseline balances stay exact.
    "ACC-2011": (725, "SECURED", "400000.00", "100000.00", "88500.00"),
    "ACC-2012": (705, "UNSECURED", "400000.00", "120000.00", "112000.00"),
    "ACC-2013": (720, "SECURED", "300000.00", "150000.00", "0.00"),
    "ACC-2014": (740, "SECURED", "300000.00", "150000.00", "0.00"),
    "ACC-2015": (700, "UNSECURED", "250000.00", "200000.00", "0.00"),
    "ACC-2016": (790, "SECURED", "600000.00", "250000.00", "10000.00"),
}

ORIGINATION_DATES = ["2026-09-03", "2026-09-17", "2026-10-01", "2026-10-15"]
BASE_PRINCIPALS = {
    "ACC-2001": "24000.00",
    "ACC-2002": "16000.00",
    "ACC-2003": "12000.00",
    "ACC-2004": "24000.00",
    "ACC-2005": "10000.00",
    "ACC-2006": "14000.00",
    "ACC-2007": "18000.00",
    "ACC-2008": "25000.00",
    "ACC-2009": "20000.00",
    "ACC-2010": "12000.00",
}
TERMS = [24, 36, 48, 60]


def build_training_loans() -> list[dict]:
    """Build 40 training applications dated on or after 2026-09-01.

    Note: training principals are multiples of $200 so no training case lands on an exact
    half-cent origination fee (leaving banker's rounding traps for the hidden holdout).
    """
    loans: list[dict] = []
    train_accounts = sorted(BASE_PRINCIPALS)
    for period, orig_date in enumerate(ORIGINATION_DATES):
        for idx, account_id in enumerate(train_accounts):
            score, tier, revenue, _, _ = ACCOUNTS[account_id]
            principal = Decimal(BASE_PRINCIPALS[account_id]) + (
                Decimal("400.00") * period if account_id not in ("ACC-2003", "ACC-2008") else Decimal("0.00")
            )
            term = TERMS[(period + idx) % len(TERMS)]
            if account_id == "ACC-2008" and period == 1:
                score = 705  # eligible even before rule approval; tests credit-line carry-over in Loop 2
            if account_id == "ACC-2010" and period == 2:
                principal = Decimal("0.00")  # invalid zero-principal application
            if account_id == "ACC-2010" and period == 3:
                term = 121  # invalid term exceeding 120 months
            loans.append(
                {
                    "loan_id": f"LN-{period + 1}{int(account_id[4:]) % 100:02d}",
                    "account_id": account_id,
                    "origination_date": orig_date,
                    "requested_principal": f"{principal:.2f}",
                    "term_months": term,
                    "credit_score": score,
                    "annual_revenue": revenue,
                    "collateral_tier": tier,
                }
            )
    return loans


def seed_baseline() -> Path:
    """Create data/loan_master.db: borrower_accounts baseline and empty loan_ledger."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if MASTER_DB_PATH.exists():
        MASTER_DB_PATH.unlink()
    conn = sqlite3.connect(str(MASTER_DB_PATH))
    try:
        conn.executescript(
            """
            CREATE TABLE borrower_accounts (
                account_id TEXT PRIMARY KEY,
                credit_limit TEXT NOT NULL,
                principal_outstanding TEXT NOT NULL,
                ytd_fees_paid TEXT NOT NULL,
                loans_count INTEGER NOT NULL,
                last_loan_id TEXT NOT NULL
            );
            CREATE TABLE loan_ledger (
                loan_id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                origination_date TEXT NOT NULL,
                status TEXT NOT NULL,
                reason_code TEXT NOT NULL,
                approved_principal TEXT NOT NULL,
                apr_bps INTEGER NOT NULL,
                origination_fee TEXT NOT NULL,
                monthly_payment TEXT NOT NULL,
                total_interest TEXT NOT NULL,
                credit_score INTEGER NOT NULL,
                collateral_tier TEXT NOT NULL
            );
            """
        )
        conn.executemany(
            "INSERT INTO borrower_accounts VALUES (?, ?, ?, ?, ?, ?)",
            [(aid, limit, out, "0.00", 2, "") for aid, (_, _, _, limit, out) in ACCOUNTS.items()],
        )
        conn.commit()
    finally:
        conn.close()
    return MASTER_DB_PATH


def write_training_fixture() -> Path:
    TRAIN_PATH.write_text(json.dumps(build_training_loans(), indent=2) + "\n", encoding="utf-8")
    return TRAIN_PATH


if __name__ == "__main__":
    print(seed_baseline())
    if "--fixture" in sys.argv:
        print(write_training_fixture())
