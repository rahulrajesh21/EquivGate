"""The starting database and the training movements of the stock ledger.

    python -m plugins.stock_ledger.fixtures.seed_data            # rebuild data/stock_ledger.db
    python -m plugins.stock_ledger.fixtures.seed_data --fixture  # also rewrite fixtures/movements_32.json
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[3]
DB_PATH = ROOT_DIR / "data" / "stock_ledger.db"
TRAIN_PATH = Path(__file__).resolve().parent / "movements_32.json"

# sku, name, on_hand, average_cost_cents, list_price_cents, reorder_level
ITEMS = [
    ("BOLT-8", "Bolt, 8 mm", 400, 12, 25, 100),
    ("NUT-8", "Nut, 8 mm", 7, 5, 11, 50),
    ("LAMP-2", "Desk lamp", 16, 1899, 3495, 5),
    ("ROPE-10", "Rope, 10 m", 0, 0, 1250, 3),
    ("TAPE-1", "Packing tape", 160, 210, 399, 40),
    # For the hidden cases only.
    ("TEST-1", "Bench one", 80, 333, 777, 20),
    ("TEST-2", "Bench two", 3, 1001, 1999, 10),
    ("TEST-3", "Bench three", 0, 0, 50, 0),
]


def seed_baseline() -> Path:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    DB_PATH.unlink(missing_ok=True)
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.executescript("""
            CREATE TABLE items (
                sku TEXT PRIMARY KEY, name TEXT NOT NULL, on_hand INTEGER NOT NULL, average_cost_cents INTEGER NOT NULL,
                list_price_cents INTEGER NOT NULL, reorder_level INTEGER NOT NULL, moves INTEGER NOT NULL
            );
            CREATE TABLE moves (
                move_id TEXT PRIMARY KEY, sku TEXT NOT NULL, action TEXT NOT NULL, status TEXT NOT NULL,
                reason_code TEXT NOT NULL, quantity INTEGER NOT NULL, value_cents INTEGER NOT NULL, label TEXT NOT NULL,
                note TEXT NOT NULL
            );
        """)
        conn.executemany("INSERT INTO items VALUES (?,?,?,?,?,?,0)", ITEMS)
        conn.commit()
    finally:
        conn.close()
    return DB_PATH


def training_movements() -> list[dict[str, Any]]:
    rows: list[tuple[str, str, dict[str, Any]]] = [
        ("RECEIVE", "BOLT-8", {"quantity": 100, "unit_cost_cents": 13}),
        ("RECEIVE", "bolt-8 ", {"quantity": 3, "unit_cost_cents": 99}),
        ("RECEIVE", "ROPE-10", {"quantity": 12, "unit_cost_cents": 700}),
        ("RECEIVE", "ROPE-10", {"quantity": 5, "unit_cost_cents": 0}),
        ("RECEIVE", "NUT-8", {"quantity": 0, "unit_cost_cents": 5}),
        ("RECEIVE", "NUT-8", {"quantity": 10, "unit_cost_cents": -1}),
        ("RECEIVE", "NUT-8", {"quantity": 10}),
        ("RECEIVE", "NUT-8", {"quantity": 999994, "unit_cost_cents": 5}),
        ("RECEIVE", "NUT-8", {"quantity": 999993, "unit_cost_cents": 4}),
        ("SHIP", "LAMP-2", {"quantity": 1}),
        ("SHIP", "LAMP-2", {"quantity": 2}),
        ("SHIP", "LAMP-2", {"quantity": 9}),
        ("SHIP", "LAMP-2", {"quantity": 5}),
        ("SHIP", "LAMP-2", {"quantity": 4}),
        ("SHIP", "LAMP-2", {"quantity": -4}),
        ("ADJUST", "TAPE-1", {"delta": -10, "note": "Water damage"}),
        ("ADJUST", "TAPE-1", {"delta": 7, "note": "Found behind the shelf"}),
        ("ADJUST", "TAPE-1", {"delta": -158, "note": "Too many"}),
        ("ADJUST", "TAPE-1", {"delta": 0, "note": "Nothing"}),
        ("ADJUST", "TAPE-1", {"delta": -2, "note": "Müller größte Kiste: äöü äöü äöü äöü äöü äöü"}),
        ("ADJUST", "TAPE-1", {"delta": 1, "note": "A \"quoted\" note \\ with\na line and 🌱"}),
        ("ADJUST", "LAMP-2", {"delta": 5}),  # exactly its reorder level
        ("REPRICE", "LAMP-2", {"percent": -7}),
        ("REPRICE", "LAMP-2", {"percent": 33}),
        ("REPRICE", "TAPE-1", {"percent": -90}),
        ("REPRICE", "TAPE-1", {"percent": -91}),
        ("REPRICE", "TAPE-1", {"percent": 201}),
        ("REPRICE", "BOLT-8", {}),
        ("COUNT", "BOLT-8", {"quantity": 5}),
        ("SHIP", "CABLE-3", {"quantity": 5}),
        ("SHIP", "rope-10", {"quantity": 17}),
        ("SHIP", "ROPE-10", {"quantity": 1}),
    ]
    made = [{"move_id": f"MV-{i}", "action": action, "sku": sku, **fields} for i, (action, sku, fields) in enumerate(rows, 101)]
    made[31]["move_id"] = "MV-131"  # sent twice
    return [{**m, "case_id": f"C-{i}"} for i, m in enumerate(made, 1)]


if __name__ == "__main__":
    print(seed_baseline())
    if "--fixture" in sys.argv:
        TRAIN_PATH.write_text(json.dumps(training_movements(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(TRAIN_PATH)
