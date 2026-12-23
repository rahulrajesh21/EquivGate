"""The made-up people of the starting database. They exist only there, so their password is no secret."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

PASSWORD = "timeoff-demo"
TODAY = "2026-12-15T10:00:00Z"  # as in project.yaml


def mail(name: str) -> str:
    return f"{name.lower()}@example.com"


def sign_in(name: str) -> dict:
    return {"as": name, "method": "POST", "path": "/login", "form": {"username": mail(name), "password": PASSWORD}}


def set_passwords(database: Path, password: str) -> None:
    """Give everybody in ``database`` this password, stored as the old app does it (hashify_password in lib/model/db/user.js)."""
    config = json.loads((Path(__file__).resolve().parents[1] / "legacy/config/app.json").read_text(encoding="utf-8"))
    stored = hashlib.md5((password + config["crypto_secret"]).encode("latin-1")).hexdigest()
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE Users SET password = ?", (stored,))
