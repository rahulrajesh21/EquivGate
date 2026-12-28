"""The items and orders tables."""

from __future__ import annotations

import sqlite3


def load_item(db: sqlite3.Connection, sku: str) -> sqlite3.Row:
    return db.execute("SELECT price, stock, orders FROM items WHERE sku = ?", (sku,)).fetchone()


def take_stock(db: sqlite3.Connection, sku: str, stock: int, orders: int) -> None:
    db.execute("UPDATE items SET stock = ?, orders = ? WHERE sku = ?", (stock, orders, sku))


def record_order(db: sqlite3.Connection, order_id: str, sku: str, quantity: int, status: str, reason: str, total: str) -> None:
    db.execute("INSERT INTO orders (order_id, sku, quantity, status, reason, total) VALUES (?, ?, ?, ?, ?, ?)",
               (order_id, sku, quantity, status, reason, total))
