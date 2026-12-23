"""The starting database: a made-up company with staff, public holidays and leave requests (see make_baseline.py)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[3]


def seed_baseline(path: Path = ROOT_DIR / "data" / "timeoff.db") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as db:
        db.executescript(Path(__file__).with_name("baseline.sql").read_text(encoding="utf-8"))
