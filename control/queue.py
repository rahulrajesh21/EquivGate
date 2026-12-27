"""Durable job queue in the control database.

Jobs survive restarts: a worker claims a job with a lease and renews it while working.
If the worker dies, the lease expires and another worker reclaims the job (retry), up
to ``max_attempts``. Claims use a conditional UPDATE, so two workers can never hold the
same job, on Postgres or SQLite. Cancellation is a flag the running worker checks.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Connection, Engine, and_, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from control import db


QUEUED = "queued"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCELLED = "cancelled"
ACTIVE_STATUSES = (QUEUED, RUNNING)

LOOP1 = "LOOP1"  # generate + training replay until only approvable differences remain
LOOP2 = "LOOP2"  # patch for the approved rule and replay

DEFAULT_LEASE_SECONDS = 60.0


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class DuplicateActiveJob(Exception):
    pass


class JobQueue:
    def __init__(self, engine: Engine | None = None, clock: Any = time.time) -> None:
        self.engine = engine or db.get_engine()
        self.clock = clock

    # -- producer side -----------------------------------------------------------------------

    def enqueue(
        self,
        run_id: str,
        kind: str,
        payload: dict[str, Any] | None = None,
        max_attempts: int = 2,
        timeout_seconds: int = 1800,
        conn: Connection | None = None,
    ) -> int:
        """Add a job. Refuses a second active job for the same run (one step at a time per run)."""
        if conn is None:
            with self.engine.begin() as own:
                return self.enqueue(run_id, kind, payload, max_attempts, timeout_seconds, own)
        t = db.jobs
        active = conn.execute(
            select(t.c.id).where(t.c.run_id == run_id, t.c.status.in_(ACTIVE_STATUSES))
        ).first()
        if active is not None:
            raise DuplicateActiveJob(f"Run '{run_id}' already has active job {active.id}")
        now = _iso()
        try:
            result = conn.execute(
                insert(t).values(
                    run_id=run_id,
                    kind=kind,
                    status=QUEUED,
                    attempts=0,
                    max_attempts=max_attempts,
                    timeout_seconds=timeout_seconds,
                    payload_json=json.dumps(payload or {}),
                    cancel_requested=False,
                    created_at=now,
                    updated_at=now,
                )
            )
        except IntegrityError as exc:  # partial unique index: lost a race with another enqueue
            raise DuplicateActiveJob(f"Run '{run_id}' already has an active job") from exc
        return int(result.inserted_primary_key[0])

    def request_cancel(self, run_id: str) -> list[int]:
        """Cancel queued jobs immediately; flag running ones so their worker stops."""
        t = db.jobs
        with self.engine.begin() as conn:
            ids = [r.id for r in conn.execute(select(t.c.id).where(t.c.run_id == run_id, t.c.status.in_(ACTIVE_STATUSES)))]
            conn.execute(
                update(t)
                .where(t.c.run_id == run_id, t.c.status == QUEUED)
                .values(status=CANCELLED, cancel_requested=True, finished_at=_iso(), updated_at=_iso())
            )
            conn.execute(
                update(t).where(t.c.run_id == run_id, t.c.status == RUNNING).values(cancel_requested=True, updated_at=_iso())
            )
        return ids

    # -- consumer side -----------------------------------------------------------------------

    def claim(self, worker_id: str, lease_seconds: float = DEFAULT_LEASE_SECONDS) -> dict[str, Any] | None:
        """Take the oldest queued job, or a running job whose worker stopped renewing its lease."""
        t = db.jobs
        now = self.clock()
        due = or_(t.c.lease_until.is_(None), t.c.lease_until <= now)  # a queued job that was put back has a time to wait for
        claimable = or_(and_(t.c.status == QUEUED, due), and_(t.c.status == RUNNING, t.c.lease_until < now))
        with self.engine.connect() as conn:
            ids = [r.id for r in conn.execute(select(t.c.id).where(claimable).order_by(t.c.id).limit(10))]
        for job_id in ids:
            with self.engine.begin() as conn:
                job = conn.execute(select(t).where(t.c.id == job_id)).first()
                if job is None:
                    continue
                job = dict(job._mapping)
                until = job["lease_until"] or 0
                still_claimable = (job["status"] == QUEUED and until <= now) or (job["status"] == RUNNING and until < now)
                if not still_claimable:
                    continue
                guard = and_(t.c.id == job_id, t.c.status == job["status"], t.c.attempts == job["attempts"],
                             t.c.lease_until.is_(None) if job["lease_until"] is None else t.c.lease_until == job["lease_until"])
                # A job that was put back goes on: its time limit counts from its first start.
                resumed = job["status"] == QUEUED and job["started_at"] is not None
                started = job["started_at"] if resumed else now
                if job["status"] == RUNNING and job["attempts"] >= job["max_attempts"]:
                    # Abandoned on its last attempt: give up rather than loop forever.
                    conn.execute(
                        update(t)
                        .where(guard)
                        .values(
                            status=FAILED,
                            error=f"Worker lease expired on attempt {job['attempts']}/{job['max_attempts']}",
                            finished_at=_iso(),
                            updated_at=_iso(),
                        )
                    )
                    job["status"] = FAILED
                    job["exhausted"] = True
                    return job
                result = conn.execute(
                    update(t)
                    .where(guard)
                    .values(
                        status=RUNNING,
                        worker_id=worker_id,
                        attempts=job["attempts"] + 1,
                        lease_until=now + lease_seconds,
                        started_at=started,
                        updated_at=_iso(),
                    )
                )
                if result.rowcount == 1:
                    job.update(
                        status=RUNNING,
                        worker_id=worker_id,
                        attempts=job["attempts"] + 1,
                        lease_until=now + lease_seconds,
                        started_at=started,
                        resumed=resumed,
                        payload=json.loads(job["payload_json"] or "{}"),
                    )
                    return job
        return None

    def heartbeat(self, job_id: int, worker_id: str, lease_seconds: float = DEFAULT_LEASE_SECONDS) -> dict[str, bool]:
        """Renew the lease. Reports whether we still own the job and whether cancel was requested."""
        t = db.jobs
        with self.engine.begin() as conn:
            result = conn.execute(
                update(t)
                .where(t.c.id == job_id, t.c.worker_id == worker_id, t.c.status == RUNNING)
                .values(lease_until=self.clock() + lease_seconds, updated_at=_iso())
            )
            row = conn.execute(select(t.c.cancel_requested).where(t.c.id == job_id)).first()
        return {"owned": result.rowcount == 1, "cancel_requested": bool(row and row.cancel_requested)}

    def _finish(self, job_id: int, worker_id: str, values: dict[str, Any], conn: Connection | None) -> bool:
        t = db.jobs
        stmt = (
            update(t)
            .where(t.c.id == job_id, t.c.worker_id == worker_id, t.c.status == RUNNING)
            .values(**values, updated_at=_iso())
        )
        if conn is not None:
            return conn.execute(stmt).rowcount == 1
        with self.engine.begin() as own:
            return own.execute(stmt).rowcount == 1

    def put_back(self, job_id: int, worker_id: str, seconds: float) -> bool:
        """Queue our job again for later; this turn is not an attempt. False if it is no longer ours or is being cancelled."""
        t = db.jobs
        with self.engine.begin() as conn:
            return conn.execute(
                update(t)
                .where(t.c.id == job_id, t.c.worker_id == worker_id, t.c.status == RUNNING, t.c.cancel_requested.is_(False))
                .values(status=QUEUED, lease_until=self.clock() + seconds, attempts=t.c.attempts - 1, updated_at=_iso())
            ).rowcount == 1

    def wake(self, run_id: str) -> None:
        """What the run's queued job waits for is here: it may start now."""
        t = db.jobs
        with self.engine.begin() as conn:
            conn.execute(update(t).where(t.c.run_id == run_id, t.c.status == QUEUED).values(lease_until=None, updated_at=_iso()))

    def complete(self, job_id: int, worker_id: str, conn: Connection | None = None) -> bool:
        return self._finish(job_id, worker_id, {"status": SUCCEEDED, "finished_at": _iso(), "lease_until": None}, conn)

    def cancel(self, job_id: int, worker_id: str, conn: Connection | None = None) -> bool:
        return self._finish(job_id, worker_id, {"status": CANCELLED, "finished_at": _iso(), "lease_until": None}, conn)

    def fail(
        self, job_id: int, worker_id: str, error: str, retry: bool, conn: Connection | None = None
    ) -> str:
        """Fail an attempt. Requeues if retry is allowed and attempts remain; returns the new status."""
        job = self.get(job_id)
        if job is None:
            return FAILED
        if retry and job["attempts"] < job["max_attempts"] and not job["cancel_requested"]:
            ok = self._finish(job_id, worker_id, {"status": QUEUED, "error": error, "lease_until": None, "started_at": None}, conn)
            return QUEUED if ok else job["status"]
        self._finish(job_id, worker_id, {"status": FAILED, "error": error, "finished_at": _iso(), "lease_until": None}, conn)
        return FAILED

    # -- reads -------------------------------------------------------------------------------

    def get(self, job_id: int) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(db.jobs).where(db.jobs.c.id == job_id)).first()
        return dict(row._mapping) if row else None

    def for_run(self, run_id: str) -> list[dict[str, Any]]:
        t = db.jobs
        with self.engine.connect() as conn:
            rows = conn.execute(select(t).where(t.c.run_id == run_id).order_by(t.c.id))
            return [dict(r._mapping) for r in rows]

    def active_for_run(self, run_id: str) -> dict[str, Any] | None:
        t = db.jobs
        with self.engine.connect() as conn:
            row = conn.execute(
                select(t).where(t.c.run_id == run_id, t.c.status.in_(ACTIVE_STATUSES)).order_by(t.c.id.desc())
            ).first()
        return dict(row._mapping) if row else None
