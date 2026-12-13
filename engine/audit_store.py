"""Evidence records: replay runs, virtual write ledger and compliance rulings.

Each record is written together with a hash-chained ledger entry in one transaction, and
the tables themselves reject UPDATE and DELETE. Full replay reports are stored in the
artifact store by hash; the ledger entry carries that hash. Every write takes an optional
``conn`` so callers can record evidence in the same transaction as a run state change.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import Connection, Engine, insert, select

from control import db
from engine import ledger
from engine.artifacts import ArtifactStore

REPLAY_ACTOR = "system:replay-engine"
REPLAY_SUMMARY_FIELDS = (
    "status", "matched", "total", "migration_bug_count", "regulatory_conflict_count",
    "db_row_mismatch_count", "total_dollar_drift",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AuditStore:
    """Append-only evidence records for runs."""

    def __init__(self, db_path: str | Path | None = None, url: str | None = None, engine: Engine | None = None) -> None:
        if engine is not None:
            self.engine = engine
        else:
            self.engine = db.get_engine(url or (db.sqlite_url(db_path) if db_path else None))
        self.artifacts = ArtifactStore()

    @contextmanager
    def _tx(self, conn: Connection | None) -> Iterator[Connection]:
        if conn is not None:
            yield conn
        else:
            with ledger.transaction(self.engine) as own:
                yield own

    def _rows(self, stmt: Any) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    # -- writes ------------------------------------------------------------------------------

    def record_replay_run(
        self, run_id: str, iteration: int, report: dict[str, Any], conn: Connection | None = None
    ) -> int:
        report_bytes = ledger.canonical_json(report)
        report_sha = self.artifacts.put(report_bytes)
        summary = {k: report[k] for k in REPLAY_SUMMARY_FIELDS}
        with self._tx(conn) as c:
            replay_id = int(
                c.execute(
                    insert(db.replay_runs).values(
                        run_id=run_id,
                        iteration=iteration,
                        ts=_utc_now(),
                        status=str(report["status"]),
                        matched=int(report["matched"]),
                        total=int(report["total"]),
                        migration_bug_count=int(report["migration_bug_count"]),
                        regulatory_conflict_count=int(report["regulatory_conflict_count"]),
                        db_row_mismatch_count=int(report["db_row_mismatch_count"]),
                        total_dollar_drift=str(report["total_dollar_drift"]),
                        candidate_sha256=report.get("candidate_sha256"),
                        report_sha256=report_sha,
                        report_json=report_bytes.decode("utf-8"),
                    )
                ).inserted_primary_key[0]
            )
            ledger.append(
                c,
                run_id,
                "REPLAY_RECORDED",
                REPLAY_ACTOR,
                {
                    "replay_id": replay_id,
                    "iteration": iteration,
                    **summary,
                    "enforce_30d_ruling": bool(report.get("enforce_30d_ruling")),
                    "candidate_sha256": report.get("candidate_sha256"),
                    "report_sha256": report_sha,
                    "inputs": report.get("inputs") or {},
                },
            )
        return replay_id

    def record_virtual_write(
        self,
        run_id: str,
        mode: str,
        tool_name: str,
        actor_role: str,
        args: dict[str, Any],
        status: str,
        conn: Connection | None = None,
        actor_sub: str | None = None,
    ) -> int:
        with self._tx(conn) as c:
            write_id = int(
                c.execute(
                    insert(db.virtual_write_ledger).values(
                        ts=_utc_now(), run_id=run_id, mode=mode, tool_name=tool_name, actor_role=actor_role,
                        args_json=json.dumps(args), status=status,
                    )
                ).inserted_primary_key[0]
            )
            ledger.append(
                c, run_id, "WRITE_RECORDED", actor_sub or actor_role,
                {"write_id": write_id, "mode": mode, "tool_name": tool_name, "actor_role": actor_role,
                 "args": args, "status": status},
            )
        return write_id

    def record_compliance_ruling(
        self,
        run_id: str,
        decision: str,
        officer_sub: str,
        rationale: str,
        conn: Connection | None = None,
    ) -> int:
        with self._tx(conn) as c:
            ruling_id = int(
                c.execute(
                    insert(db.compliance_rulings).values(
                        ts=_utc_now(), run_id=run_id, decision=decision, officer_sub=officer_sub, rationale=rationale
                    )
                ).inserted_primary_key[0]
            )
            ledger.append(
                c, run_id, "RULING_RECORDED", officer_sub,
                {"ruling_id": ruling_id, "decision": decision, "officer_sub": officer_sub, "rationale": rationale},
            )
        return ruling_id

    # -- reads -------------------------------------------------------------------------------

    def get_replay_runs(self, run_id: str) -> list[dict[str, Any]]:
        t = db.replay_runs
        return self._rows(select(t).where(t.c.run_id == run_id).order_by(t.c.iteration, t.c.id))

    def get_virtual_writes(self, run_id: str) -> list[dict[str, Any]]:
        t = db.virtual_write_ledger
        return self._rows(select(t).where(t.c.run_id == run_id).order_by(t.c.id))

    def get_compliance_rulings(self, run_id: str) -> list[dict[str, Any]]:
        t = db.compliance_rulings
        return self._rows(select(t).where(t.c.run_id == run_id).order_by(t.c.id))
