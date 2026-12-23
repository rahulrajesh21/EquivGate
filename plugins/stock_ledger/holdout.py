"""Hidden movements of the stock ledger, new for every check: known traps on the TEST items, then random movements."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

NOTES = ["", "Broken", "Counted again", "Größe äöü " * 5, "🌱" * 11, "x" * 40, "x" * 41, "a\tb \"c\""]


def generate_holdout(seed: int, baseline_db: Path, required_boundary_cases: dict[str, list[Any]],
                     random_cases: int = 60) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    cases: list[dict[str, Any]] = []

    def add(action: str, sku: str, move_id: str | None = None, **fields: Any) -> str:
        move_id = move_id or f"MV-{rng.getrandbits(40):010x}"
        cases.append({"case_id": f"H-{len(cases) + 1}", "move_id": move_id, "action": action, "sku": sku, **fields})
        return move_id

    twice = add("SHIP", "TEST-1", quantity=1)
    add("SHIP", "TEST-1", twice, quantity=1)
    add("SHIP", "NONE-1", twice, quantity=1)
    add("ADJUST", "TEST-1", delta=1)                                   # 80 again
    add("ADJUST", "TEST-1", delta=-rng.choice([5, 15, 25]))            # an exact half of a tenth of a percent
    add("REPRICE", "TEST-2", percent=-rng.choice([1, 3, 7, 11, 13]))  # a negative part of a cent
    add("RECEIVE", "TEST-3", quantity=rng.randint(2, 9), unit_cost_cents=rng.randint(100, 999))
    add("RECEIVE", "TEST-3", quantity=rng.randint(2, 9), unit_cost_cents=rng.randint(100, 999))
    add("ADJUST", "TEST-2", delta=-3, note=rng.choice(NOTES[3:]))
    add("ADJUST", "TEST-2", delta=10, note="From none")  # exactly its reorder level
    for _ in range(random_cases):
        sku = rng.choice(["TEST-1", "TEST-2", "TEST-3", "test-1", " Test-2"])
        action = rng.choice(["RECEIVE", "RECEIVE", "SHIP", "SHIP", "ADJUST", "ADJUST", "REPRICE"])
        fields: dict[str, Any] = {
            "RECEIVE": lambda: {"quantity": rng.randint(0, 60), "unit_cost_cents": rng.randint(0, 5000)},
            "SHIP": lambda: {"quantity": rng.randint(0, 40)},
            "ADJUST": lambda: {"delta": rng.randint(-15, 15), "note": rng.choice(NOTES)},
            "REPRICE": lambda: {"percent": rng.randint(-30, 40)},
        }[action]()
        add(action, sku, **fields)
    return cases
