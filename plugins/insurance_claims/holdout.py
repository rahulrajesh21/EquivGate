"""Holdout generator for the insurance claims plug-in.

Mixes the rules' required boundary cases, edge cases built from the baseline policies (deductible,
annual cap, rounding and depreciation edges) and random claims with unpredictable claim IDs.
"""

from __future__ import annotations

import random
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any

HOLDOUT_RANDOM_CASES = 30


def _baseline_policies(db_path: Path) -> list[dict[str, Any]]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM policy_accumulators ORDER BY policy_id")]
    finally:
        conn.close()


def _money(rng: random.Random, low: int, high: int) -> str:
    return f"{Decimal(rng.randint(low * 100, high * 100)) / 100:.2f}"


def _random_items(rng: random.Random, count: int) -> list[dict[str, Any]]:
    names = ["roof_shingles", "interior_drywall", "hvac_condenser", "flooring", "fence", "water_heater"]
    return [
        {
            "name": rng.choice(names),
            "rcv": _money(rng, 25, 3000),
            "age_years": rng.randint(0, 12),
            "depreciation_rate": rng.choice(["0.03", "0.05", "0.07", "0.11", "0.15", "0.20"]),
        }
        for _ in range(count)
    ]


def generate_holdout(
    seed: int,
    baseline_db: Path,
    required_boundary_cases: dict[str, list[int]],
    random_cases: int = HOLDOUT_RANDOM_CASES,
) -> list[dict[str, Any]]:
    """Deterministic for a given seed and baseline; unpredictable without the seed.

    Called by the core's input pinning (InputSource holdout split). Tags in `_case` say why a case
    exists; the core strips them before any system sees the case."""
    rng = random.Random(seed)
    policies = _baseline_policies(Path(baseline_db))
    used_ids: set[str] = set()

    def claim_id() -> str:
        while True:
            cid = f"HX-{rng.getrandbits(40):010x}"
            if cid not in used_ids:
                used_ids.add(cid)
                return cid

    def claim(policy: dict[str, Any], lag: int, items: list[dict[str, Any]], state: str = "TX", tier: str = "NONE",
              tag: str = "random") -> dict[str, Any]:
        return {"claim_id": claim_id(), "policy_id": policy["policy_id"], "state": state, "storm_tier": tier,
                "filing_lag_days": lag, "items": items, "_case": tag}

    def item(rcv: str, rate: str = "0.00", age: int = 0) -> dict[str, Any]:
        return {"name": "boundary_item", "rcv": rcv, "age_years": age, "depreciation_rate": rate}

    # Edge cases built from baseline values. Each uses its own untouched policy and runs first,
    # so the accumulator state they were designed against is the state they meet.
    fresh = [p for p in policies if Decimal(p["annual_payout_used"]) == 0]
    rng.shuffle(fresh)
    capped = sorted(policies, key=lambda p: Decimal(p["annual_limit"]) - Decimal(p["annual_payout_used"]))[0]
    fresh = [p for p in fresh if p["policy_id"] != capped["policy_id"]]
    lag = lambda: rng.randint(0, 14)  # noqa: E731
    edge: list[dict[str, Any]] = []
    a, b, e, f, g, h = fresh[:6]
    ded = lambda p: Decimal(p["deductible_remaining"])  # noqa: E731
    remaining_cap = Decimal(capped["annual_limit"]) - Decimal(capped["annual_payout_used"])
    edge += [
        claim(a, lag(), [item(f"{ded(a):.2f}")], tag="acv_equals_deductible"),
        claim(b, lag(), [item(f"{ded(b) + Decimal('0.01'):.2f}")], tag="one_cent_over_deductible"),
        claim(capped, lag(), [item(f"{ded(capped) + remaining_cap:.2f}")], tag="payout_exactly_exhausts_cap"),
        claim(capped, lag(), [item("100.00")], tag="annual_cap_exhausted"),
        claim(e, lag(), [item("1000.05", "0.10", 1)], state="FL", tier="H2", tag="fl_h2_round_down_half_cent"),
        claim(f, lag(), [item("2500.00", "0.25", 5)], tag="depreciation_clamps_to_zero"),
        claim(g, lag(), [], tag="no_items"),
        claim(h, lag(), _random_items(rng, 2), state="FL", tier="H1", tag="fl_without_h2"),
    ]

    # The rule's required boundary cases, plus same-day filing.
    boundary = [
        claim(rng.choice(policies), value, _random_items(rng, rng.randint(1, 3)), state=rng.choice(["FL", "TX", "GA"]),
              tag=f"boundary_{field}_{value}")
        for field, values in required_boundary_cases.items()
        for value in [0, *values]
    ]

    # Random claims across the whole input space.
    def random_lag() -> int:
        roll = rng.random()
        return rng.randint(0, 15) if roll < 0.7 else rng.randint(16, 30) if roll < 0.85 else rng.randint(31, 60)

    random_part = [
        claim(rng.choice(policies), random_lag(), _random_items(rng, rng.randint(0, 4)),
              state=rng.choice(["FL", "TX", "LA", "NC", "GA", "SC", "AL"]), tier=rng.choice(["NONE", "H1", "H2"]))
        for _ in range(random_cases)
    ]
    rest = boundary + random_part
    rng.shuffle(rest)
    return edge + rest
