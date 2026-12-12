"""SQLite audit store for replay runs, virtual write ledger, and compliance rulings."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_AUDIT_DB = ROOT_DIR / "data" / "equivgate_audit.db"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AuditStore:
    """Manages data/equivgate_audit.db tables deterministically."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_AUDIT_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS replay_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    iteration INTEGER NOT NULL,
                    ts TEXT NOT NULL,
                    status TEXT NOT NULL,
                    matched INTEGER NOT NULL,
                    total INTEGER NOT NULL,
                    migration_bug_count INTEGER NOT NULL,
                    regulatory_conflict_count INTEGER NOT NULL,
                    db_row_mismatch_count INTEGER NOT NULL,
                    total_dollar_drift TEXT NOT NULL,
                    report_json TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS virtual_write_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    actor_role TEXT NOT NULL,
                    args_json TEXT NOT NULL,
                    status TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS compliance_rulings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    officer_sub TEXT NOT NULL,
                    rationale TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def record_replay_run(self, run_id: str, iteration: int, report: dict[str, Any]) -> int:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO replay_runs (
                    run_id, iteration, ts, status, matched, total,
                    migration_bug_count, regulatory_conflict_count,
                    db_row_mismatch_count, total_dollar_drift, report_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    iteration,
                    _utc_now(),
                    str(report["status"]),
                    int(report["matched"]),
                    int(report["total"]),
                    int(report["migration_bug_count"]),
                    int(report["regulatory_conflict_count"]),
                    int(report["db_row_mismatch_count"]),
                    str(report["total_dollar_drift"]),
                    json.dumps(report),
                ),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def record_virtual_write(
        self,
        run_id: str,
        mode: str,
        tool_name: str,
        actor_role: str,
        args: dict[str, Any],
        status: str,
    ) -> int:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO virtual_write_ledger (
                    ts, run_id, mode, tool_name, actor_role, args_json, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _utc_now(),
                    run_id,
                    mode,
                    tool_name,
                    actor_role,
                    json.dumps(args),
                    status,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def record_compliance_ruling(
        self,
        run_id: str,
        decision: str,
        officer_sub: str,
        rationale: str,
    ) -> int:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO compliance_rulings (
                    ts, run_id, decision, officer_sub, rationale
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (_utc_now(), run_id, decision, officer_sub, rationale),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def get_replay_runs(self, run_id: str) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM replay_runs WHERE run_id = ? ORDER BY iteration ASC, id ASC",
                (run_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_virtual_writes(self, run_id: str) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM virtual_write_ledger WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_compliance_rulings(self, run_id: str) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM compliance_rulings WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
