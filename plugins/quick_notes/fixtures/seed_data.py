"""The starting database and the training events of the notes app.

    python -m plugins.quick_notes.fixtures.seed_data            # rebuild data/quick_notes.db
    python -m plugins.quick_notes.fixtures.seed_data --fixture  # also rewrite fixtures/events_36.json
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[3]
DB_PATH = ROOT_DIR / "data" / "quick_notes.db"
TRAIN_PATH = Path(__file__).resolve().parent / "events_36.json"

NOTEBOOKS = [("NB-1", "Personal"), ("NB-2", "Work"), ("NB-3", "Ideas"), ("NB-4", "Test bench")]

# note_id, notebook, title, body, pinned, archived. The derived columns below are what the legacy app stored for them.
NOTES: list[tuple[str, str, str, str, int, int]] = [
    ("NT-101", "NB-1", "Groceries", "Milk, eggs and bread #shopping", 1, 0),
    ("NT-102", "NB-1", "Packing list", "Passport\nCharger\nRain jacket #travel #lists", 0, 0),
    ("NT-103", "NB-1", "Old phone plan", "Cancel before March", 0, 1),
    ("NT-201", "NB-2", "Monday meeting", "Agenda: budget, hiring, office move #work #meeting", 1, 0),
    ("NT-202", "NB-2", "Release checklist", "Run the tests, write the notes, tell support #work", 1, 0),
    ("NT-203", "NB-2", "Interview questions", "Ask about the last project they enjoyed #hiring", 1, 0),
    ("NT-204", "NB-2", "Desk plants", "Water on Fridays", 0, 0),
    ("NT-205", "NB-2", "Expense report", "Send the train tickets #finance", 0, 1),
    ("NT-301", "NB-3", "App idea", "A map of quiet cafes #ideas", 0, 0),
    ("NT-302", "NB-3", "Book title", "", 0, 0),
    # For the hidden cases only.
    ("NT-401", "NB-4", "Bench one", "one two three", 1, 0),
    ("NT-402", "NB-4", "Bench two", "four five", 1, 0),
    ("NT-403", "NB-4", "Bench three", "six", 0, 0),
    ("NT-404", "NB-4", "Bench four", "seven eight #bench", 0, 0),
    ("NT-405", "NB-4", "Bench five", "nine", 0, 1),
    ("NT-406", "NB-4", "Bench six", "ten #bench", 0, 1),
]


def seed_baseline() -> Path:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    DB_PATH.unlink(missing_ok=True)
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.executescript("""
            CREATE TABLE notebooks (
                notebook_id TEXT PRIMARY KEY, name TEXT NOT NULL, note_count INTEGER NOT NULL,
                pinned_count INTEGER NOT NULL, word_total INTEGER NOT NULL, change_seq INTEGER NOT NULL
            );
            CREATE TABLE notes (
                note_id TEXT PRIMARY KEY, notebook_id TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
                preview TEXT NOT NULL, tags TEXT NOT NULL, word_count INTEGER NOT NULL, reading_minutes TEXT NOT NULL,
                is_pinned INTEGER NOT NULL, is_archived INTEGER NOT NULL, revision INTEGER NOT NULL, changed_seq INTEGER NOT NULL
            );
            CREATE TABLE note_activity (
                event_id TEXT PRIMARY KEY, note_id TEXT NOT NULL, action TEXT NOT NULL, status TEXT NOT NULL,
                reason_code TEXT NOT NULL, revision INTEGER NOT NULL
            );
        """)
        for notebook_id, name in NOTEBOOKS:
            live, seq = [], 0
            for note_id, book, title, body, pinned, archived in NOTES:
                if book != notebook_id:
                    continue
                seq += 1
                words = body.split()
                tags = sorted({w[1:] for w in words if w.startswith("#")})
                conn.execute("INSERT INTO notes VALUES (?,?,?,?,?,?,?,?,?,?,1,?)",
                             (note_id, book, title, body, " ".join(words), ",".join(tags), len(words),
                              "0.1" if len(words) >= 10 else "0.0", pinned, archived, seq))
                if not archived:
                    live.append((pinned, len(words)))
            conn.execute("INSERT INTO notebooks VALUES (?,?,?,?,?,?)",
                         (notebook_id, name, len(live), sum(p for p, _ in live), sum(w for _, w in live), seq))
        conn.commit()
    finally:
        conn.close()
    return DB_PATH


def training_events() -> list[dict[str, Any]]:
    rows: list[tuple[str, str, dict[str, Any]]] = [
        ("CREATE_NOTE", "NT-501", {"notebook_id": "NB-1", "title": "Birthday", "body": "Call the bakery about the cake #family"}),
        ("CREATE_NOTE", "NT-502", {"notebook_id": "NB-3", "title": "  ", "body": "A title is optional"}),
        ("CREATE_NOTE", "NT-503", {"notebook_id": "NB-3", "title": " Spaces around ", "body": ""}),
        ("CREATE_NOTE", "NT-504", {"notebook_id": "NB-3", "title": "", "body": " \n "}),
        ("CREATE_NOTE", "NT-501", {"notebook_id": "NB-1", "title": "Again"}),
        ("CREATE_NOTE", "NT-505", {"notebook_id": "NB-9", "title": "No such notebook"}),
        ("CREATE_NOTE", "NT-506", {"notebook_id": "NB-1", "title": "x" * 80, "body": "Exactly eighty characters"}),
        ("CREATE_NOTE", "NT-507", {"notebook_id": "NB-1", "title": "x" * 81}),
        ("CREATE_NOTE", "NT-508", {"notebook_id": "NB-2", "title": "Tags", "body": "#b #a #B #c-1 mid#no #_no (#no) #d_2 #e"}),
        ("CREATE_NOTE", "NT-509", {"notebook_id": "NB-2", "title": "Too many", "body": "#a #b #c #d #e #f"}),
        ("CREATE_NOTE", "NT-510", {"notebook_id": "NB-3", "title": "Long text", "body": "word " * 33}),
        ("CREATE_NOTE", "NT-511", {"notebook_id": "NB-3", "title": "Too long", "body": "y" * 5001}),
        ("EDIT_NOTE", "NT-101", {"title": "Groceries", "body": "Milk, eggs, bread and tea #shopping #home", "base_revision": 1}),
        ("EDIT_NOTE", "NT-101", {"body": "Someone else saved first", "base_revision": 1}),
        ("EDIT_NOTE", "NT-102", {"title": "Packing list for Rome"}),
        ("EDIT_NOTE", "NT-102", {"body": "Passport\n\n\tCharger   and adapter\nRain jacket, sunglasses, book, headphones #travel"}),
        ("EDIT_NOTE", "NT-302", {"title": "", "body": ""}),
        ("EDIT_NOTE", "NT-302", {"title": " ", "body": "The river at night"}),
        ("EDIT_NOTE", "NT-103", {"body": "Archived notes cannot change"}),
        ("EDIT_NOTE", "NT-999", {"body": "No such note"}),
        ("PIN_NOTE", "NT-102", {}),
        ("PIN_NOTE", "NT-102", {}),
        ("PIN_NOTE", "NT-204", {}),
        ("UNPIN_NOTE", "NT-203", {}),
        ("UNPIN_NOTE", "NT-203", {}),
        ("PIN_NOTE", "NT-204", {}),
        ("ARCHIVE_NOTE", "NT-201", {}),
        ("ARCHIVE_NOTE", "NT-201", {}),
        ("PIN_NOTE", "NT-201", {}),
        ("RESTORE_NOTE", "NT-201", {}),
        ("RESTORE_NOTE", "NT-201", {}),
        ("DELETE_NOTE", "NT-301", {}),
        ("DELETE_NOTE", "NT-205", {}),
        ("RESTORE_NOTE", "NT-205", {}),
        ("SHARE_NOTE", "NT-101", {}),
        ("ARCHIVE_NOTE", "NT-501", {}),
    ]
    return [{"event_id": f"EV-{i}", "action": action, "note_id": note_id, **fields}
            for i, (action, note_id, fields) in enumerate(rows, 101)]


if __name__ == "__main__":
    print(seed_baseline())
    if "--fixture" in sys.argv:
        TRAIN_PATH.write_text(json.dumps(training_events(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(TRAIN_PATH)
