"""Workers: claim jobs from the durable queue, run them, and settle the run's state from evidence.

Run as its own process (``python -m control.worker``), or embedded in the dev server.
A job handler only produces evidence (candidates, replays). The worker, not the handler
and not the UI, decides the next run state by checking that evidence.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
import uuid
from typing import Any, Callable

from control import queue as q
from control import runs as rs
from control.candidates import CandidateRegistry
from control.gates import is_awaiting_approval
from control.queue import JobQueue
from control.runs import IllegalTransition, RunStore
from control.verification import replay_latest_candidate
from engine import ledger
from engine.audit_store import AuditStore
from engine.certificate import build_certificate_body, issue_certificate


log = logging.getLogger("equivgate.worker")

SYSTEM_ACTOR = "system:worker"


class JobCancelled(Exception):
    pass


class JobTimedOut(Exception):
    pass


class NotYet(Exception):
    """The job has nothing to do for now. It goes back in the queue, so a run that waits for hours keeps no worker."""

    def __init__(self, seconds: float) -> None:
        super().__init__(f"Nothing to do for {seconds}s")
        self.seconds = seconds


class LeaseLost(Exception):
    """Another worker reclaimed this job; stop without touching state."""


class JobContext:
    """What a handler can see and do: its run, its payload, progress reports and stop checks."""

    def __init__(self, worker: "Worker", job: dict[str, Any]) -> None:
        self.worker = worker
        self.job = job
        self.run_id: str = job["run_id"]
        self.payload: dict[str, Any] = job.get("payload") or {}
        self.cancel_requested = False
        self.lease_lost = False

    def check(self) -> None:
        if self.lease_lost:
            raise LeaseLost()
        if self.cancel_requested:
            raise JobCancelled()
        if self.worker.queue.clock() - self.job["started_at"] > int(self.job["timeout_seconds"]):
            raise JobTimedOut(f"Job exceeded {self.job['timeout_seconds']}s")

    def progress(self, stage: str, agent: str | None = None) -> None:
        self.check()
        self.worker.runs.record_progress(self.run_id, stage, agent)

    def wait(self, seconds: float) -> None:
        """End this turn; the job starts again after that time, or as soon as it is woken (``JobQueue.wake``)."""
        self.check()
        raise NotYet(seconds)


Handler = Callable[[JobContext], None]

# Which run state a job kind starts from and moves through while it works.
START_STATES = {q.LOOP1: (rs.CREATED, rs.GENERATING), q.LOOP2: (rs.APPROVED, rs.VERIFYING)}


class Worker:
    def __init__(
        self,
        handlers: dict[str, Handler],
        store: AuditStore | None = None,
        worker_id: str | None = None,
        lease_seconds: float = q.DEFAULT_LEASE_SECONDS,
    ) -> None:
        self.store = store or AuditStore()
        self.runs = RunStore(self.store.engine)
        self.queue = JobQueue(self.store.engine)
        self.handlers = handlers
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.lease_seconds = lease_seconds

    # -- main loop ---------------------------------------------------------------------------

    def run_once(self) -> bool:
        """Claim and process one job. Returns False when the queue had nothing to do."""
        job = self.queue.claim(self.worker_id, self.lease_seconds)
        if job is None:
            return False
        if job.get("exhausted"):
            self._fail_run(job["run_id"], job.get("error") or "Job abandoned")
            return True
        self._process(job)
        return True

    def run_forever(self, stop: threading.Event, poll_interval: float = 1.0) -> None:
        while not stop.is_set():
            try:
                busy = self.run_once()
            except Exception:  # never let one bad job kill the worker
                log.exception("worker %s: unexpected error", self.worker_id)
                busy = False
            if not busy:
                stop.wait(poll_interval)

    # -- one job -----------------------------------------------------------------------------

    def _process(self, job: dict[str, Any]) -> None:
        run_id, kind = job["run_id"], job["kind"]
        handler = self.handlers.get(kind)
        run = self.runs.get(run_id)
        if handler is None or run is None or run["state"] in rs.TERMINAL:
            reason = "no handler" if handler is None else "run missing or finished"
            self.queue.fail(job["id"], self.worker_id, reason, retry=False)
            return

        start_from, working = START_STATES[kind]
        if run["state"] == start_from:
            try:
                self.runs.transition(run_id, working, SYSTEM_ACTOR, f"{kind} job {job['id']} started", stage="Starting")
            except IllegalTransition as exc:
                self.queue.fail(job["id"], self.worker_id, str(exc), retry=False)
                return
        elif run["state"] != working:
            self.queue.fail(job["id"], self.worker_id, f"Run is {run['state']}, expected {start_from}", retry=False)
            return
        elif not job["resumed"]:
            self.runs.record_progress(run_id, f"Retrying ({kind}, attempt {job['attempts']})")

        ctx = JobContext(self, job)
        stop_beat = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(ctx, stop_beat), daemon=True)
        beat.start()
        try:
            handler(ctx)
            ctx.check()
            self._holdout_stage(job, ctx)
        except LeaseLost:
            log.warning("job %s: lease lost, leaving it to the new owner", job["id"])
            return
        except NotYet as exc:
            if not self.queue.put_back(job["id"], self.worker_id, exc.seconds):  # cancelled just now, or another worker's
                status = self.queue.heartbeat(job["id"], self.worker_id, self.lease_seconds)
                if status["owned"] and status["cancel_requested"]:
                    self._cancel(job)
            return
        except JobCancelled:
            self._cancel(job)
            return
        except JobTimedOut as exc:
            self.queue.fail(job["id"], self.worker_id, str(exc), retry=False)
            self._fail_run(run_id, str(exc))
            return
        except Exception as exc:  # handler crashed: retry if attempts remain
            log.exception("job %s failed", job["id"])
            if self.queue.fail(job["id"], self.worker_id, f"{type(exc).__name__}: {exc}", retry=True) == q.FAILED:
                self._fail_run(run_id, f"{kind} failed: {exc}")
            return
        finally:
            stop_beat.set()
            beat.join(timeout=5)

        self._settle(job)

    def _cancel(self, job: dict[str, Any]) -> None:
        with ledger.transaction(self.store.engine) as conn:
            self.queue.cancel(job["id"], self.worker_id, conn=conn)
            self._transition_quiet(job["run_id"], rs.CANCELLED, "cancelled on request", conn=conn)

    def _heartbeat(self, ctx: JobContext, stop: threading.Event) -> None:
        interval = max(self.lease_seconds / 3.0, 0.05)
        while not stop.wait(interval):
            try:
                status = self.queue.heartbeat(ctx.job["id"], self.worker_id, self.lease_seconds)
            except Exception:  # a busy database: ending here would hand the job to a second worker
                log.exception("job %s: the lease was not renewed, trying again", ctx.job["id"])
                continue
            ctx.lease_lost = not status["owned"]
            ctx.cancel_requested = status["cancel_requested"]
            if ctx.lease_lost:
                return

    # -- outcome -----------------------------------------------------------------------------

    @staticmethod
    def _split_replays(replays: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Latest training replay, and the latest holdout replay recorded after it."""
        train = next((r for r in reversed(replays) if r.get("split", "train") == "train"), None)
        holdout = next(
            (r for r in reversed(replays) if r.get("split") == "holdout" and train is not None and r["id"] > train["id"]),
            None,
        )
        return train, holdout

    @staticmethod
    def _train_passed(kind: str, train: dict[str, Any] | None) -> bool:
        if train is None:
            return False
        if kind == q.LOOP2:
            return train["status"] == "EQUIVALENT"
        return train["status"] == "EQUIVALENT" or is_awaiting_approval(train)

    def _holdout_stage(self, job: dict[str, Any], ctx: JobContext) -> None:
        """After the generator is done: replay its final candidate on the hidden holdout set.

        Runs here, not in the generator's workflow, so no generator can skip it or see its result."""
        run_id, kind = job["run_id"], job["kind"]
        train, _ = self._split_replays(self.store.get_replay_runs(run_id))
        latest = CandidateRegistry(self.store.engine).latest(run_id)
        if not self._train_passed(kind, train) or latest is None or latest["sha256"] != train.get("candidate_sha256"):
            return  # nothing worth holding out; decide_outcome explains why
        self.runs.record_progress(run_id, "Holdout replay (hidden from the generator)")
        replay_latest_candidate(run_id, kind == q.LOOP2, store=self.store, split="holdout")
        ctx.check()

    def decide_outcome(self, run_id: str, kind: str) -> tuple[str, str | None]:
        """Next state from the evidence the job left behind (never from what the handler says).

        Training must pass for the generator's final candidate, and the hidden holdout replay of that
        same candidate must show no unexplained difference and cover the rule's boundary cases."""
        train, holdout = self._split_replays(self.store.get_replay_runs(run_id))
        if train is None:
            return rs.FAILED, "No training replay was recorded"
        if not self._train_passed(kind, train):
            web = json.loads(train["report_json"]).get("web_server") or {"ok": True}
            return rs.FAILED, ("" if web["ok"] else f"The web server is wrong: {web['problem']['observed_divergence'][:500]} ") + (
                f"Training replay {train['status']}: {train['migration_bug_count']} migration bugs, "
                f"{train['db_row_mismatch_count']} DB row diffs, {train['regulatory_conflict_count']} regulatory conflicts"
            )
        if holdout is None or holdout.get("candidate_sha256") != train.get("candidate_sha256"):
            return rs.FAILED, "The final candidate has no holdout replay"
        unexplained = int(holdout["migration_bug_count"]) + int(holdout["db_row_mismatch_count"])
        if holdout["status"] == "SANDBOX_ERROR" or unexplained:
            return rs.FAILED, (
                f"Holdout replay failed: {holdout['migration_bug_count']} unexplained output differences and "
                f"{holdout['db_row_mismatch_count']} DB row differences on hidden cases "
                f"({holdout['matched']}/{holdout['total']} matched). Details are visible to approvers only."
            )
        coverage = (json.loads(holdout["report_json"]).get("coverage") or {})
        if not coverage.get("boundary_cases_complete"):
            return rs.FAILED, "Holdout replay did not cover the rule's required boundary cases"
        if kind == q.LOOP1 and (int(train["regulatory_conflict_count"]) or int(holdout["regulatory_conflict_count"])):
            return rs.AWAITING_APPROVAL, None
        if train["status"] == "EQUIVALENT" and holdout["status"] == "EQUIVALENT":
            if build_certificate_body(self.store.engine, run_id)["cutover_ready"]:
                return rs.CERTIFIED, None
            return rs.FAILED, "Replays equivalent but the ledger evidence does not support a certificate"
        return rs.FAILED, f"Holdout replay {holdout['status']} with {holdout['regulatory_conflict_count']} unresolved conflicts"

    def _settle(self, job: dict[str, Any]) -> None:
        run_id = job["run_id"]
        to_state, error = self.decide_outcome(run_id, job["kind"])
        stage = {rs.AWAITING_APPROVAL: "Rule approval gate (HITL)", rs.CERTIFIED: "Certified"}.get(to_state, "Failed")
        if to_state == rs.CERTIFIED:
            try:
                with ledger.transaction(self.store.engine) as conn:
                    if not self.queue.complete(job["id"], self.worker_id, conn=conn):
                        return  # lost the lease at the last moment; the new owner settles
                    # Certificate, job completion and state change commit together or not at all.
                    issue_certificate(self.store.engine, run_id, conn=conn)
                    self.runs.transition(run_id, rs.CERTIFIED, SYSTEM_ACTOR, f"{job['kind']} finished", conn=conn,
                                         stage=stage)
                return
            except Exception as exc:  # e.g. signing key unavailable: never certify without a signature
                log.exception("job %s: certificate could not be issued", job["id"])
                to_state, error, stage = rs.FAILED, f"Certificate could not be issued: {exc}", "Failed"
        with ledger.transaction(self.store.engine) as conn:
            if not self.queue.complete(job["id"], self.worker_id, conn=conn):
                return  # lost the lease at the last moment; the new owner settles
            self._transition_quiet(run_id, to_state, f"{job['kind']} finished", conn=conn, error=error, stage=stage)

    def _transition_quiet(self, run_id: str, to_state: str, reason: str, conn: Any = None, **kw: Any) -> None:
        try:
            self.runs.transition(run_id, to_state, SYSTEM_ACTOR, reason, conn=conn, **kw)
        except IllegalTransition as exc:
            log.warning("%s", exc)

    def _fail_run(self, run_id: str, error: str) -> None:
        self._transition_quiet(run_id, rs.FAILED, "job failed", error=error, stage="Failed")


def start_worker_threads(handlers: dict[str, Handler], count: int, stop: threading.Event) -> list[threading.Thread]:
    threads = []
    for i in range(count):
        worker = Worker(handlers)
        t = threading.Thread(target=worker.run_forever, args=(stop,), name=f"equivgate-worker-{i}", daemon=True)
        t.start()
        threads.append(t)
    return threads


def main() -> None:
    import signal

    from dotenv import load_dotenv

    load_dotenv(override=True)
    logging.basicConfig(level=logging.INFO)
    from control.jobs import build_job_handlers

    count = int(os.getenv("EQUIVGATE_WORKER_CONCURRENCY") or "2")
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    threads = start_worker_threads(build_job_handlers(), count, stop)
    log.info("started %d workers", count)
    while not stop.is_set():
        stop.wait(1.0)
    for t in threads:
        t.join(timeout=30)


if __name__ == "__main__":
    main()
