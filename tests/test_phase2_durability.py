"""Phase 2 ("Make runs durable") acceptance tests.

Done when: two runs at once don't interfere; a restart loses nothing.
"""

from __future__ import annotations

import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import mint_persona_token
from control import db
from control import queue as q
from control import runs as rs
from control.candidates import CandidateRegistry, CandidateRejected, run_workspace
from control.queue import DuplicateActiveJob, JobQueue
from control.runs import IllegalTransition, RunStore
from control.worker import JobContext, Worker, start_worker_threads
from engine.artifacts import ArtifactIntegrityError, ArtifactStore
from engine import ledger
from engine.audit_store import AuditStore
from scripts.reset_demo import reset_demo_state
from tests.fakes import ENGINE_15D, ENGINE_BUGGY, generator, latest_replay

ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}


@pytest.fixture()
def client() -> TestClient:
    reset_demo_state()
    return TestClient(app)


def _start(client: TestClient, run_id: str | None = None) -> str:
    body = {"mode": "SHADOW", **({"run_id": run_id} if run_id else {})}
    res = client.post("/api/runs/start", json=body, headers=ENGINEER)
    assert res.status_code == 200, res.text
    return res.json()["run_id"]


def _state(run_id: str) -> str:
    return RunStore().get(run_id)["state"]


def _wait_for(predicate, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("condition not reached in time")


# --- Two runs at once don't interfere --------------------------------------------------------------


def test_two_concurrent_runs_keep_their_own_candidates_state_and_outcome(client: TestClient) -> None:
    good, buggy = _start(client, "p2-good"), _start(client, "p2-buggy")
    codes = {good: ENGINE_15D, buggy: ENGINE_BUGGY}
    both_running = threading.Barrier(2, timeout=20)

    def loop1(ctx: JobContext) -> None:
        CandidateRegistry().submit(ctx.run_id, codes[ctx.run_id], source="fake_generator")
        both_running.wait()  # prove the two jobs really overlap
        generator(codes[ctx.run_id])[q.LOOP1](ctx)

    stop = threading.Event()
    threads = start_worker_threads({q.LOOP1: loop1}, 2, stop)
    try:
        _wait_for(lambda: _state(good) in rs.TERMINAL | {rs.AWAITING_APPROVAL}
                  and _state(buggy) in rs.TERMINAL | {rs.AWAITING_APPROVAL})
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=10)

    assert _state(good) == rs.AWAITING_APPROVAL
    assert _state(buggy) == rs.FAILED
    assert "migration bugs" in RunStore().get(buggy)["error"]

    store, registry = AuditStore(), CandidateRegistry()
    for run_id in (good, buggy):
        cands = registry.history(run_id)
        replays = store.get_replay_runs(run_id)
        assert all(r["candidate_sha256"] in {c["sha256"] for c in cands} for r in replays)
        assert (run_workspace(run_id) / "modern_claims_engine.py").read_text() == registry.code(cands[-1]["sha256"])
    assert registry.latest(good)["sha256"] != registry.latest(buggy)["sha256"]
    assert latest_replay(store.get_replay_runs(good))["migration_bug_count"] == 0
    assert latest_replay(store.get_replay_runs(buggy))["migration_bug_count"] > 0


def test_jobs_are_claimed_exactly_once_under_contention(client: TestClient) -> None:
    run_ids = [_start(client, f"p2-claim-{i}") for i in range(12)]
    claimed: list[int] = []
    lock = threading.Lock()

    def grab(worker: str) -> None:
        queue = JobQueue()
        while (job := queue.claim(worker, 30)) is not None:
            with lock:
                claimed.append(job["id"])

    threads = [threading.Thread(target=grab, args=(f"w{i}",)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(claimed) == sorted(j["id"] for r in run_ids for j in JobQueue().for_run(r))
    assert len(claimed) == len(set(claimed)) == 12


def test_state_machine_refuses_illegal_and_racing_transitions(client: TestClient) -> None:
    run_id = _start(client, "p2-sm")
    runs = RunStore()
    with pytest.raises(IllegalTransition):
        runs.transition(run_id, rs.CERTIFIED, "test")  # CREATED cannot jump to CERTIFIED

    winners, losers = [], []
    barrier = threading.Barrier(8)

    def race() -> None:
        barrier.wait()
        try:
            RunStore().transition(run_id, rs.GENERATING, "racer", expected_from={rs.CREATED})
            winners.append(1)
        except (IllegalTransition, rs.ConcurrentUpdate):
            losers.append(1)

    threads = [threading.Thread(target=race) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(winners) == 1 and len(losers) == 7
    assert [t["to_state"] for t in runs.transitions(run_id)] == [rs.CREATED, rs.GENERATING]


def test_one_active_job_per_run(client: TestClient) -> None:
    run_id = _start(client, "p2-dup")
    with pytest.raises(DuplicateActiveJob):
        JobQueue().enqueue(run_id, q.LOOP1)


# --- A restart loses nothing ----------------------------------------------------------------------


def test_job_abandoned_by_a_dead_worker_is_reclaimed_after_restart(client: TestClient) -> None:
    run_id = _start(client, "p2-restart")
    # Worker A claims the job with a short lease, then the process "dies" mid-job.
    dead = JobQueue().claim("dead-worker", lease_seconds=0.2)
    assert dead is not None and dead["run_id"] == run_id
    db.dispose_engines()  # drop every pooled connection, as a process restart would
    time.sleep(0.3)

    # A fresh process sees the queued state and finishes the run.
    survivor = Worker(generator(), worker_id="survivor")
    assert survivor.run_once() is True
    job = JobQueue().for_run(run_id)[0]
    assert (job["status"], job["attempts"], job["worker_id"]) == ("succeeded", 2, "survivor")
    assert _state(run_id) == rs.AWAITING_APPROVAL

    status = client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()
    assert status["meta"]["state"] == "AWAITING_APPROVAL"
    assert latest_replay(status["replay_runs"])["regulatory_conflict_count"] == 3


def test_job_that_keeps_dying_fails_the_run_instead_of_looping(client: TestClient) -> None:
    run_id = _start(client, "p2-exhausted")
    queue = JobQueue()
    for attempt in range(2):  # max_attempts = 2
        assert queue.claim(f"dead-{attempt}", lease_seconds=0.05) is not None
        time.sleep(0.1)
    assert Worker(generator()).run_once() is True
    assert queue.for_run(run_id)[0]["status"] == "failed"
    assert _state(run_id) == rs.FAILED


def test_crashing_handler_is_retried_then_fails(client: TestClient) -> None:
    run_id = _start(client, "p2-crash")
    calls = []

    def boom(ctx: JobContext) -> None:
        calls.append(1)
        raise RuntimeError("model endpoint unavailable")

    worker = Worker({q.LOOP1: boom})
    worker.run_once()
    assert JobQueue().for_run(run_id)[0]["status"] == "queued"  # retry pending
    assert _state(run_id) == rs.GENERATING
    worker.run_once()
    assert len(calls) == 2
    assert JobQueue().for_run(run_id)[0]["status"] == "failed"
    assert _state(run_id) == rs.FAILED and "model endpoint unavailable" in RunStore().get(run_id)["error"]


def test_cancel_stops_a_running_job(client: TestClient) -> None:
    run_id = _start(client, "p2-cancel")
    started = threading.Event()

    def slow(ctx: JobContext) -> None:
        started.set()
        while True:
            ctx.progress("Working", "Slow Generator")
            time.sleep(0.02)

    worker = Worker({q.LOOP1: slow}, lease_seconds=0.15)
    t = threading.Thread(target=worker.run_once)
    t.start()
    assert started.wait(10)
    res = client.post(f"/api/runs/{run_id}/cancel", headers=ENGINEER)
    assert res.status_code == 200, res.text
    t.join(timeout=10)
    assert not t.is_alive()
    assert _state(run_id) == rs.CANCELLED
    assert JobQueue().for_run(run_id)[0]["status"] == "cancelled"
    # A cancelled run cannot be approved or resumed.
    assert client.post(f"/api/runs/{run_id}/cancel", headers=ENGINEER).status_code == 409


def test_cancel_of_a_queued_run_is_immediate(client: TestClient) -> None:
    run_id = _start(client, "p2-cancel-queued")
    assert client.post(f"/api/runs/{run_id}/cancel", headers=OFFICER).status_code == 200
    assert _state(run_id) == rs.CANCELLED
    assert Worker(generator()).run_once() is False  # nothing left to claim


def test_job_timeout_fails_the_run(client: TestClient) -> None:
    run_id = "p2-timeout"
    store = AuditStore()
    with ledger.transaction(store.engine) as conn:
        RunStore().create(run_id, "demo-engineer", "engineer", "SHADOW", conn=conn)
        JobQueue().enqueue(run_id, q.LOOP1, timeout_seconds=0, conn=conn)
    Worker({q.LOOP1: lambda ctx: (time.sleep(0.01), ctx.progress("Working"))}).run_once()
    assert _state(run_id) == rs.FAILED
    assert "exceeded" in RunStore().get(run_id)["error"]


# --- Candidates and artifacts -----------------------------------------------------------------------


def test_candidates_must_parse_and_define_the_entrypoint(client: TestClient) -> None:
    run_id = _start(client, "p2-cand")
    registry = CandidateRegistry()
    with pytest.raises(CandidateRejected):
        registry.submit(run_id, "def adjudicate_modern_claim(:\n", source="test")
    with pytest.raises(CandidateRejected):
        registry.submit(run_id, "def something_else(c, d):\n    return {}\n", source="test")
    with pytest.raises(CandidateRejected):
        registry.submit("no-such-run", ENGINE_15D, source="test")
    assert registry.history(run_id) == []

    first = registry.submit(run_id, ENGINE_15D, source="test")
    again = registry.submit(run_id, ENGINE_15D, source="test")
    assert first["sha256"] == again["sha256"] and (first["seq"], again["seq"]) == (1, 2)


def test_artifacts_are_immutable_and_verified_on_read(tmp_path) -> None:
    store = ArtifactStore(tmp_path)
    digest = store.put(b"print('v1')\n")
    assert store.put(b"print('v1')\n") == digest
    path = store.path(digest)
    os.chmod(path, 0o644)
    path.write_bytes(b"print('tampered')\n")
    with pytest.raises(ArtifactIntegrityError):
        store.read(digest)


def test_run_ids_cannot_escape_the_workspace(client: TestClient) -> None:
    for bad in ("../evil", "a/b", ".hidden", "x" * 65):
        res = client.post("/api/runs/start", json={"mode": "SHADOW", "run_id": bad}, headers=ENGINEER)
        assert res.status_code == 422, bad


def test_status_endpoints_read_from_the_database(client: TestClient) -> None:
    run_id = _start(client, "p2-status")
    status = client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()
    assert status["meta"]["state"] == "CREATED" and status["meta"]["status"] == "RUNNING"
    assert status["jobs"][0]["kind"] == "LOOP1" and status["jobs"][0]["status"] == "queued"
    assert client.get("/api/runs/nope/status", headers=ENGINEER).json()["meta"]["status"] == "UNKNOWN"


def test_one_failed_heartbeat_does_not_give_the_job_away(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _start(client, "p2-busy")
    worker = Worker({}, lease_seconds=0.15)
    ctx = JobContext(worker, worker.queue.claim(worker.worker_id, lease_seconds=0.15))
    real, calls = worker.queue.heartbeat, []

    def heartbeat(*args: object) -> dict[str, bool]:
        calls.append(args)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return real(*args)

    monkeypatch.setattr(worker.queue, "heartbeat", heartbeat)
    stop = threading.Event()
    beat = threading.Thread(target=worker._heartbeat, args=(ctx, stop), daemon=True)
    beat.start()
    _wait_for(lambda: len(calls) >= 3)
    stop.set()
    beat.join(5)
    assert not ctx.lease_lost and worker.queue.get(ctx.job["id"])["status"] == q.RUNNING
