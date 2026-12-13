"""Hidden holdout applications for the loan origination plug-in, generated per run from a random seed.

Edge cases run first against dedicated baseline accounts so facility balances are exact, followed
by the rule's required boundary credit scores, pricing-band boundaries, and random applications.
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from plugins.loan_origination.fixtures.seed_data import ACCOUNTS


def _baseline(db_path: Path) -> dict[str, dict[str, Any]]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return {r["account_id"]: dict(r) for r in conn.execute("SELECT * FROM borrower_accounts")}
    finally:
        conn.close()


def generate_holdout(
    seed: int,
    baseline_db: Path,
    required_boundary_cases: dict[str, list[Any]],
    random_cases: int = 30,
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    accounts = _baseline(Path(baseline_db))
    used: set[str] = set()

    def loan_id() -> str:
        while True:
            lid = f"LX-{rng.getrandbits(40):010x}"
            if lid not in used:
                used.add(lid)
                return lid

    def orig_date() -> str:
        return (date(2026, 9, 1) + timedelta(days=rng.randint(0, 120))).isoformat()

    def loan(
        account_id: str,
        principal: Decimal,
        term_months: int = 36,
        credit_score: int | None = None,
        annual_revenue: Decimal | None = None,
        collateral_tier: str | None = None,
        tag: str | None = None,
    ) -> dict[str, Any]:
        prof_score, prof_tier, prof_rev, *_ = ACCOUNTS[account_id]
        out: dict[str, Any] = {
            "loan_id": loan_id(),
            "account_id": account_id,
            "origination_date": orig_date(),
            "requested_principal": f"{principal:.2f}",
            "term_months": term_months,
            "credit_score": prof_score if credit_score is None else credit_score,
            "annual_revenue": prof_rev if annual_revenue is None else f"{annual_revenue:.2f}",
            "collateral_tier": prof_tier if collateral_tier is None else collateral_tier,
        }
        if tag:
            out["_case"] = tag
        return out

    def remaining(account_id: str) -> Decimal:
        row = accounts[account_id]
        return Decimal(row["credit_limit"]) - Decimal(row["principal_outstanding"])

    cent = Decimal("0.01")
    edge = [
        loan("ACC-2011", remaining("ACC-2011"), term_months=36, tag="credit_line_exactly_reached"),
        loan("ACC-2012", remaining("ACC-2012") + cent, term_months=48, tag="credit_line_one_cent_over"),
        loan("ACC-2012", Decimal("1000.00"), term_months=24, tag="credit_line_exhausted"),
        # 1003.00 * 0.015 = 15.045 -> HALF_EVEN 15.04 (HALF_UP gives 15.05); 1005.00 * 0.015 = 15.075 -> 15.08 (DOWN gives 15.07)
        loan("ACC-2013", Decimal("1003.00"), term_months=24, collateral_tier="SECURED", tag="fee_half_cent_rounds_even_down"),
        loan("ACC-2014", Decimal("1005.00"), term_months=36, collateral_tier="SECURED", tag="fee_half_cent_rounds_even_up"),
        loan("ACC-2015", Decimal("5000.00"), term_months=36, annual_revenue=Decimal("10000.00"), tag="revenue_cap_clamps"),
        loan("ACC-2015", Decimal("100.00"), term_months=12, annual_revenue=Decimal("0.02"), tag="revenue_cap_exceeded"),
        loan("ACC-2016", Decimal("0.00"), term_months=24, tag="rejected_zero_principal"),
        loan("ACC-2016", Decimal("2500.00"), term_months=121, tag="rejected_term_over_max"),
    ]

    def money(low: int, high: int) -> Decimal:
        return Decimal(rng.randint(low * 100, high * 100)) / 100

    fresh_accounts = ["ACC-2001", "ACC-2002", "ACC-2009", "ACC-2016"]
    boundary = [
        loan(
            rng.choice(fresh_accounts),
            money(1500, 6000),
            term_months=rng.choice([24, 36, 48]),
            credit_score=int(value),
            tag=f"boundary_{field}_{value}",
        )
        for field, values in required_boundary_cases.items()
        for value in sorted({*values, 720, 760})
    ]

    all_accounts = sorted(ACCOUNTS)
    rest = []
    for _ in range(random_cases):
        account_id = rng.choice(all_accounts)
        principal = money(500, 25000)
        term = rng.choice([12, 24, 36, 48, 60])
        score = None if rng.random() < 0.6 else rng.randint(590, 810)
        tier = None if rng.random() < 0.6 else rng.choice(["SECURED", "UNSECURED"])
        rest.append(loan(account_id, principal, term_months=term, credit_score=score, collateral_tier=tier))
    return edge + boundary + rest
