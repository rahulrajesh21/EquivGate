"""Takes one order: refused when it is too large or out of stock."""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from typing import Any

from .money import ZERO, as_text
from .pricing import total_price
from .store import load_item, record_order, take_stock


def place_order(order: dict[str, Any], db_path: str, max_quantity: int = 10) -> dict[str, Any]:
    sku, quantity = str(order["sku"]), int(order["quantity"])
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    try:
        item = load_item(db, sku)
        status, reason, total = "REFUSED", "TOO_MANY", ZERO
        if quantity <= max_quantity:
            reason = "OUT_OF_STOCK"
            if quantity <= item["stock"]:
                status, reason, total = "ACCEPTED", "OK", total_price(Decimal(item["price"]), quantity)
                take_stock(db, sku, item["stock"] - quantity, item["orders"] + 1)
        record_order(db, str(order["order_id"]), sku, quantity, status, reason, as_text(total))
        db.commit()
        return {"order_id": str(order["order_id"]), "status": status, "reason": reason, "total": as_text(total)}
    finally:
        db.close()
