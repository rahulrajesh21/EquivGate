"""Run lifecycle as a state machine stored in the control database.

Only the control plane moves a run forward. Every change goes through ``transition``,
which refuses moves that are not in TRANSITIONS and uses an optimistic version check,
so two workers or requests can never both move the same run. The UI only reads state.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Connection, Engine, insert, select, update

from control import db
from engine import ledger
from engine.inputs import pin_inputs


CREATED = "CREATED"
GENERATING = "GENERATING"  # Loop 1: generator proposes candidates, training replay checks them
AWAITING_APPROVAL = "AWAITING_APPROVAL"
APPROVED = "APPROVED"
VERIFYING = "VERIFYING"  # Loop 2: candidate patched for the approved rule and replayed
CERTIFIED = "CERTIFIED"
SHADOW_RELEASED = "SHADOW_RELEASED"
RELEASED = "RELEASED"
FAILED = "FAILED"
CANCELLED = "CANCELLED"

TRANSITIONS: dict[str, set[str]] = {
    CREATED: {GENERATING, FAILED, CANCELLED},
    GENERATING: {AWAITING_APPROVAL, CERTIFIED, FAILED, CANCELLED},
    AWAITING_APPROVAL: {APPROVED, FAILED, CANCELLED},
    APPROVED: {VERIFYING, FAILED, CANCELLED},
    VERIFYING: {CERTIFIED, FAILED, CANCELLED},
    CERTIFIED: {SHADOW_RELEASED, FAILED},
    SHADOW_RELEASED: {RELEASED, FAILED},
    RELEASED: set(),
    FAILED: set(),
    CANCELLED: set(),
}
TERMINAL = {RELEASED, FAILED, CANCELLED}
ACTIVE = {CREATED, GENERATING, APPROVED, VERIFYING}

# Projection for the existing UI, which polls a coarse `status`.
LEGACY_STATUS = {
    CREATED: "RUNNING",
    GENERATING: "RUNNING",
    APPROVED: "RUNNING",
    VERIFYING: "RUNNING",
    AWAITING_APPROVAL: "AWAITING_COMPLIANCE_APPROVAL",
    CERTIFIED: "COMPLETED",
    SHADOW_RELEASED: "COMPLETED",
    RELEASED: "COMPLETED",
    FAILED: "FAILED",
    CANCELLED: "FAILED",
}

RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_STAGE_HISTORY = 12


class IllegalTransition(Exception):
    def __init__(self, run_id: str, from_state: str | None, to_state: str) -> None:
        super().__init__(f"Run '{run_id}' cannot move from {from_state} to {to_state}")
        self.run_id = run_id
        self.from_state = from_state
        self.to_state = to_state


class ConcurrentUpdate(Exception):
    """Another writer changed the run between our read and our write."""


def valid_run_id(run_id: str) -> bool:
    return bool(RUN_ID_PATTERN.match(run_id or ""))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RunStore:
    def __init__(self, engine: Engine | None = None) -> None:
        self.engine = engine or db.get_engine()

    # -- creation ----------------------------------------------------------------------------

    def create(
        self,
        run_id: str,
        submitter_sub: str,
        submitter_role: str,
        mode: str,
        conn: Connection | None = None,
    ) -> bool:
        """Insert a new run in CREATED. Returns False if the run_id is taken."""
        if not valid_run_id(run_id):
            raise ValueError(f"Invalid run_id '{run_id}'")
        if conn is None:
            with ledger.transaction(self.engine) as own:
                return self.create(run_id, submitter_sub, submitter_role, mode, conn=own)
        if conn.execute(select(db.runs.c.run_id).where(db.runs.c.run_id == run_id)).first():
            return False
        now = _now()
        conn.execute(
            insert(db.runs).values(
                run_id=run_id,
                created_at=now,
                updated_at=now,
                submitter_sub=submitter_sub,
                submitter_role=submitter_role,
                mode=mode,
                state=CREATED,
                version=0,
                stage_history=json.dumps(["Queued"]),
                current_stage="Queued",
                current_agent="Orchestrator",
            )
        )
        conn.execute(
            insert(db.run_transitions).values(
                run_id=run_id, ts=now, from_state=None, to_state=CREATED, actor=submitter_sub, reason="run submitted"
            )
        )
        ledger.append(
            conn, run_id, "RUN_CREATED", submitter_sub,
            {"submitter_sub": submitter_sub, "submitter_role": submitter_role, "mode": mode, "state": CREATED},
        )
        # Pin the train set, a fresh hidden holdout set and the baseline by hash, in the same transaction.
        pin_inputs(conn, run_id, submitter_sub)
        return True

    # -- reads -------------------------------------------------------------------------------

    def get(self, run_id: str, conn: Connection | None = None) -> dict[str, Any] | None:
        stmt = select(db.runs).where(db.runs.c.run_id == run_id)
        if conn is not None:
            row = conn.execute(stmt).first()
        else:
            with self.engine.connect() as own:
                row = own.execute(stmt).first()
        return dict(row._mapping) if row else None

    def recent(self, limit: int = 30) -> list[dict[str, Any]]:
        """The newest runs first, each with the generator and worker count it was started with."""
        r, j = db.runs, db.jobs
        with self.engine.connect() as conn:
            rows = [dict(row._mapping) for row in conn.execute(
                select(r.c.run_id, r.c.created_at, r.c.updated_at, r.c.state, r.c.mode, r.c.error)
                .order_by(r.c.created_at.desc()).limit(limit)
            )]
            first_jobs: dict[str, str] = {}
            if rows:
                for job in conn.execute(
                    select(j.c.run_id, j.c.payload_json)
                    .where(j.c.run_id.in_([row["run_id"] for row in rows]))
                    .order_by(j.c.id)
                ):
                    first_jobs.setdefault(job.run_id, job.payload_json)
        for row in rows:
            try:
                payload = json.loads(first_jobs.get(row["run_id"]) or "{}")
            except ValueError:
                payload = {}
            row["status"] = LEGACY_STATUS.get(row["state"], row["state"])
            row["generator"] = payload.get("generator") or "agent"
            row["max_workers"] = payload.get("max_workers")
        return rows

    def transitions(self, run_id: str) -> list[dict[str, Any]]:
        t = db.run_transitions
        with self.engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(select(t).where(t.c.run_id == run_id).order_by(t.c.id))]

    def approved_rules(self, run_id: str) -> list[str]:
        t = db.compliance_rulings
        with self.engine.connect() as conn:
            return sorted({r.rule_id for r in conn.execute(select(t.c.rule_id).where(t.c.run_id == run_id))})

    def meta(self, run_id: str) -> dict[str, Any]:
        """Run summary in the shape the UI polls (`status` is the coarse legacy projection)."""
        run = self.get(run_id)
        if run is None:
            return {"run_id": run_id, "status": "UNKNOWN", "state": "UNKNOWN"}
        return {
            "run_id": run_id,
            "state": run["state"],
            "status": LEGACY_STATUS[run["state"]],
            "mode": run["mode"],
            "submitter_sub": run["submitter_sub"],
            "approved_rules": self.approved_rules(run_id),
            "current_stage": run["current_stage"],
            "current_agent": run["current_agent"],
            "stage_history": json.loads(run["stage_history"] or "[]"),
            "error": run["error"],
            "version": run["version"],
        }

    # -- state changes -----------------------------------------------------------------------

    def transition(
        self,
        run_id: str,
        to_state: str,
        actor: str,
        reason: str | None = None,
        expected_from: set[str] | None = None,
        conn: Connection | None = None,
        error: str | None = None,
        stage: str | None = None,
    ) -> dict[str, Any]:
        """Move a run to `to_state` if the transition is legal (and the run is in expected_from)."""
        if conn is None:
            with ledger.transaction(self.engine) as own:
                return self.transition(run_id, to_state, actor, reason, expected_from, own, error, stage)
        run = self.get(run_id, conn=conn)
        if run is None:
            raise IllegalTransition(run_id, None, to_state)
        current = run["state"]
        if to_state not in TRANSITIONS[current] or (expected_from is not None and current not in expected_from):
            raise IllegalTransition(run_id, current, to_state)
        values: dict[str, Any] = {"state": to_state, "version": run["version"] + 1, "updated_at": _now()}
        if error is not None:
            values["error"] = error
        if stage is not None:
            values["current_stage"] = stage
            history = json.loads(run["stage_history"] or "[]")
            history.append(stage)
            values["stage_history"] = json.dumps(history[-MAX_STAGE_HISTORY:])
        result = conn.execute(
            update(db.runs)
            .where(db.runs.c.run_id == run_id, db.runs.c.version == run["version"])
            .values(**values)
        )
        if result.rowcount != 1:
            raise ConcurrentUpdate(f"Run '{run_id}' changed concurrently")
        conn.execute(
            insert(db.run_transitions).values(
                run_id=run_id, ts=values["updated_at"], from_state=current, to_state=to_state, actor=actor, reason=reason
            )
        )
        ledger.append(
            conn, run_id, "RUN_TRANSITION", actor,
            {"from_state": current, "to_state": to_state, "reason": reason, "error": error},
        )
        return {**run, **values}

    def record_progress(self, run_id: str, stage: str, agent: str | None = None) -> None:
        """Update the display-only stage/agent fields (no state change, no version bump)."""
        with self.engine.begin() as conn:
            run = self.get(run_id, conn=conn)
            if run is None:
                return
            history = json.loads(run["stage_history"] or "[]")
            if not history or history[-1] != stage:
                history.append(stage)
            conn.execute(
                update(db.runs)
                .where(db.runs.c.run_id == run_id)
                .values(
                    current_stage=stage,
                    current_agent=agent or run["current_agent"],
                    stage_history=json.dumps(history[-MAX_STAGE_HISTORY:]),
                    updated_at=_now(),
                )
            )
