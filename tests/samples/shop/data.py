"""The starting database, the known orders and the hidden ones."""

from __future__ import annotations

import json
import random
import sqlite3
from pathlib import Path
from typing import Any

from engine.project import ROOT_DIR

ORDERS = Path(__file__).with_name("orders.json")
ITEMS = [("CUP", "3.35", 60, 0), ("LAMP", "19.99", 90, 2), ("DESK", "149.95", 8, 1)]


def seed() -> None:
    """data/test_shop.db, which every test program makes for itself."""
    path = ROOT_DIR / "data" / "test_shop.db"
    path.parent.mkdir(exist_ok=True)
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE items (sku TEXT PRIMARY KEY, price TEXT NOT NULL, stock INTEGER NOT NULL, orders INTEGER NOT NULL);
        CREATE TABLE orders (order_id TEXT PRIMARY KEY, sku TEXT NOT NULL, quantity INTEGER NOT NULL, status TEXT NOT NULL,
                             reason TEXT NOT NULL, total TEXT NOT NULL);
    """)
    db.executemany("INSERT INTO items VALUES (?, ?, ?, ?)", ITEMS)
    db.commit()
    db.close()


def hidden_orders(seed: int, baseline_db: Path, required_boundary_cases: dict[str, list[Any]]) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    quantities = [*required_boundary_cases["quantity"], *(rng.randint(1, 25) for _ in range(20))]
    return [{"order_id": f"HX-{rng.getrandbits(40):010x}", "sku": rng.choice(ITEMS)[0], "quantity": q} for q in quantities]


def known_orders() -> list[dict[str, Any]]:
    return json.loads(ORDERS.read_text(encoding="utf-8"))
