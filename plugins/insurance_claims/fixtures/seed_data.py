"""Deterministic fixture and master database generator for EquivGate."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[3]
DATA_DIR = ROOT_DIR / "data"
FIXTURES_DIR = Path(__file__).resolve().parent
MASTER_DB_PATH = DATA_DIR / "legacy_master.db"
CLAIMS_50_PATH = FIXTURES_DIR / "claims_50.json"


def build_policies() -> list[tuple[str, str, str, str, int, str]]:
    """Return 15 deterministic starter policies."""
    policies: list[tuple[str, str, str, str, int, str]] = []
    for i in range(1, 16):
        policy_id = f"POL-{i:03d}"
        annual_limit = "15000.00" if i % 3 != 0 else "4500.00"
        annual_payout_used = "0.00" if i % 4 != 0 else "3200.00"
        deductible_remaining = "1000.00" if i % 2 == 1 else "500.00"
        policies.append((policy_id, annual_limit, annual_payout_used, deductible_remaining, 0, ""))
    return policies


def build_claims_50() -> list[dict]:
    """Return 50 deterministic test claims covering all EquivGate edge cases."""
    claims: list[dict] = []
    # Indices (0-based) for the 3 regulatory conflict claims (15 < filing_lag_days <= 30)
    conflict_lags = {12: 18, 27: 22, 41: 30}
    # Indices for >30d late claims (still denied under 30d ruling)
    hard_late_lags = {19: 35, 44: 45}

    states = ["FL", "TX", "LA", "NC", "GA"]
    for idx in range(50):
        claim_num = idx + 1
        policy_id = f"POL-{(idx % 15) + 1:03d}"
        state = states[idx % len(states)]
        storm_tier = "H2" if (state == "FL" and idx % 2 == 0) else ("H1" if idx % 5 == 1 else "NONE")

        if idx in conflict_lags:
            filing_lag_days = conflict_lags[idx]
        elif idx in hard_late_lags:
            filing_lag_days = hard_late_lags[idx]
        else:
            filing_lag_days = (idx % 14) + 1  # 1..14 days

        # Multi-item list with fractional depreciation so ROUND_DOWN per-item matters
        items = [
            {
                "name": "roof_shingles",
                "rcv": f"{1234.57 + (idx * 37.13):.2f}",
                "age_years": (idx % 5) + 1,
                "depreciation_rate": "0.07",
            },
            {
                "name": "interior_drywall",
                "rcv": f"{811.33 + (idx * 19.07):.2f}",
                "age_years": (idx % 3) + 1,
                "depreciation_rate": "0.05",
            },
        ]
        if idx % 4 == 0:
            items.append(
                {
                    "name": "hvac_condenser",
                    "rcv": "1455.99",
                    "age_years": 2,
                    "depreciation_rate": "0.11",
                }
            )

        claims.append(
            {
                "claim_id": f"CLM-{claim_num:04d}",
                "policy_id": policy_id,
                "state": state,
                "storm_tier": storm_tier,
                "filing_lag_days": filing_lag_days,
                "items": items,
            }
        )
    return claims


def seed_all() -> None:
    """Create data/legacy_master.db and fixtures/claims_50.json."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)

    if MASTER_DB_PATH.exists():
        MASTER_DB_PATH.unlink()

    conn = sqlite3.connect(str(MASTER_DB_PATH))
    try:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE policy_accumulators (
                policy_id TEXT PRIMARY KEY,
                annual_limit TEXT NOT NULL,
                annual_payout_used TEXT NOT NULL,
                deductible_remaining TEXT NOT NULL,
                claims_count INTEGER NOT NULL,
                last_claim_id TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE claim_ledger (
                claim_id TEXT PRIMARY KEY,
                policy_id TEXT NOT NULL,
                status TEXT NOT NULL,
                payout_amount TEXT NOT NULL,
                deductible_applied TEXT NOT NULL,
                reason_code TEXT NOT NULL,
                filing_lag_days INTEGER NOT NULL,
                state TEXT NOT NULL,
                storm_tier TEXT NOT NULL
            )
            """
        )
        cur.executemany(
            "INSERT INTO policy_accumulators "
            "(policy_id, annual_limit, annual_payout_used, deductible_remaining, claims_count, last_claim_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            build_policies(),
        )
        conn.commit()
    finally:
        conn.close()

    claims = build_claims_50()
    CLAIMS_50_PATH.write_text(json.dumps(claims, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    seed_all()
    print(f"Seeded {MASTER_DB_PATH} and {CLAIMS_50_PATH}")
