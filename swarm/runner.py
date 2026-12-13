"""Run one migration swarm for a run, then hand its candidate to the normal EquivGate gates.

The swarm only produces evidence, like any generator: when every task is DONE, the Coordinator
merges the task branches (each task owns its files, so the merge cannot conflict), submits the
bundle to the candidate registry and runs the usual training replay. The queue worker then runs
the hidden holdout and settles the run from that evidence. If any task was ESCALATED, nothing is
submitted and the job stops with the escalations for human review.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import Engine

from control.candidates import CandidateRegistry
from control.verification import CLONES_ROOT, replay_latest_candidate
from engine.audit_store import AuditStore
from engine.inputs import baseline_path, load_cases, pinned_inputs
from engine.project import load_project
from swarm import protocol as p
from swarm.agents import Coordinator, Verifier, Worker
from swarm.board import Board
from swarm.brains import LLMWorkerBrain, ReferencePortBrain, WorkerBrain
from swarm.planner import Plan, PlanError, plan_migration
from swarm.reviewer import REVIEW_MODES, ReviewerFactory, default_reviewer_factory, review_mode
from swarm.router import MentionRouter
from swarm.verifier import ModuleVerifier


BrainFactory = Callable[[str, str], WorkerBrain]  # (worker name, run id) -> brain


class MergeConflict(RuntimeError):
    pass


@dataclass
class SwarmOutcome:
    plan: Plan
    done: dict[str, dict[str, str]]
    escalated: dict[str, dict[str, Any]]
    candidate: dict[str, Any] | None = None
    replay: dict[str, Any] | None = None
    deliveries: list[tuple[int, str]] = field(default_factory=list)
    histories: dict[str, list[p.Envelope]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.escalated and self.candidate is not None


def default_max_workers() -> int:
    raw = os.getenv("EQUIVGATE_SWARM_MAX_WORKERS")
    return int(raw) if raw and raw.strip().isdigit() else p.DEFAULT_MAX_WORKERS


def default_brain_factory() -> BrainFactory:
    """EQUIVGATE_SWARM_BRAIN=llm (default: one model agent per worker) or reference (deterministic port)."""
    kind = (os.getenv("EQUIVGATE_SWARM_BRAIN") or "llm").strip().lower()
    if kind == "reference":
        return lambda worker, run_id: ReferencePortBrain()
    if kind != "llm":
        raise ValueError(f"Unknown EQUIVGATE_SWARM_BRAIN '{kind}' (expected llm or reference)")
    return lambda worker, run_id: LLMWorkerBrain(worker, run_id)


def merge_branches(plan: Plan, done: dict[str, dict[str, str]]) -> dict[str, str]:
    """Each DONE task is a branch holding only its own files; merging them must touch every file once."""
    bundle: dict[str, str] = {}
    owner: dict[str, str] = {}
    for task in plan.tasks:
        for path, code in done.get(task.id, {}).items():
            if path not in task.owned_files:
                raise MergeConflict(f"{task.id} delivered {path}, which it does not own")
            if path in bundle:
                raise MergeConflict(f"{path} is delivered by both {owner[path]} and {task.id}")
            bundle[path], owner[path] = code, task.id
    return bundle


def run_swarm(
    run_id: str,
    *,
    brain_factory: BrainFactory | None = None,
    max_workers: int | None = None,
    max_attempts: int = p.MAX_ATTEMPTS,
    store: AuditStore | None = None,
    check: Callable[[], None] = lambda: None,
    progress: Callable[[str, str | None], None] = lambda stage, agent=None: None,
    timeout_seconds: float | None = None,
    submit: bool = True,
    reviewer_factory: ReviewerFactory | None = None,
    review: str | None = None,
) -> SwarmOutcome:
    """``review``: off | advisory | probe (default EQUIVGATE_SWARM_REVIEWER, else probe). With no
    ``reviewer_factory``, each Verifier gets a model reviewer unless the swarm runs without a model."""
    store = store or AuditStore()
    engine: Engine = store.engine
    project = load_project()
    pinned = pinned_inputs(engine, run_id)
    cases = load_cases(pinned, "train")  # training cases only: critiques reach workers
    baseline = baseline_path(pinned)
    plan = plan_migration(project, max_workers or default_max_workers())
    brain_factory = brain_factory or default_brain_factory()
    mode = review or review_mode()
    if mode not in REVIEW_MODES:
        raise ValueError(f"Unknown review mode {mode!r}")
    if mode != "off" and reviewer_factory is None:
        reviewer_factory = default_reviewer_factory()
    if reviewer_factory is None:
        mode = "off"

    board = Board(run_id, engine, max_attempts)
    router = MentionRouter()
    board.subscribe(router.deliver)
    for name in [p.COORDINATOR, *plan.workers, *plan.verifiers]:
        board.register(name)

    code_dir = getattr(project.legacy, "code_dir", None)
    legacy_sources = ({path.relative_to(code_dir).as_posix(): path.read_text(encoding="utf-8")
                       for path in project.legacy.source_files()} if code_dir else {})
    work_root = CLONES_ROOT / run_id / f"swarm_{uuid.uuid4().hex[:8]}"
    checker = ModuleVerifier(project, plan, cases, baseline, work_root)
    stop = threading.Event()
    coordinator = Coordinator(board, router, stop, plan, legacy_sources, max_attempts)
    workers = [Worker(name, board, router, stop, brain_factory(name, run_id), max_attempts) for name in plan.workers]
    verifiers = [Verifier(name, board, router, stop, checker, max_attempts,
                          reviewer_factory(name, run_id) if reviewer_factory else None, mode)
                 for name in plan.verifiers]
    agents = [coordinator, *workers, *verifiers]

    progress("Swarm: planning", p.COORDINATOR)
    coordinator.announce()
    reference = checker.prepare()
    board.post(
        plan.verifiers[0],
        f"Legacy reference ready for all verifiers: {reference['cases']} training cases"
        + (f", {reference['probes']} recorded legacy calls across {len(reference['functions_probed'])} functions, "
           f"{reference['uncovered_lines']} legacy lines the training cases never run."
           if plan.mode == "module" else ".")
        + (f" Reviewers ({mode}): each passing module is also checked with calls a model proposes."
           if mode != "off" else ""),
        kind="reference", payload={**reference, "review_mode": mode},
    )
    deadline = time.monotonic() + timeout_seconds if timeout_seconds else None
    try:
        for agent in agents:
            agent.start()
        coordinator.assign()
        while not coordinator.finished.wait(0.25):
            check()  # cancellation, job timeout and lease loss stop the swarm
            counts = coordinator.counts()
            progress(f"Swarm: {counts[p.DONE]}/{len(plan.tasks)} done, {counts[p.IN_REVIEW]} in review, "
                     f"{counts[p.REVISION_REQUESTED]} revising, {counts[p.ESCALATED]} escalated", p.COORDINATOR)
            if deadline and time.monotonic() > deadline:
                coordinator.escalate_open(f"the swarm ran out of time ({timeout_seconds:.0f}s)")
    finally:
        stop.set()
        for agent in agents:
            if agent.thread.is_alive():
                agent.thread.join(timeout=10)
        shutil.rmtree(work_root, ignore_errors=True)

    outcome = SwarmOutcome(plan, dict(coordinator.done), dict(coordinator.escalated),
                           deliveries=list(router.deliveries),
                           histories={a.name: list(a.history) for a in agents})
    if outcome.escalated:
        board.post(p.COORDINATOR,
                   f"Stopping: {len(outcome.escalated)} task(s) escalated for human review "
                   f"({', '.join(sorted(outcome.escalated))}); nothing was submitted.",
                   kind="summary", payload={"escalated": sorted(outcome.escalated), "done": sorted(outcome.done)})
        return outcome

    bundle = merge_branches(plan, outcome.done)
    if not submit:
        return outcome
    progress("Swarm: integrating", p.COORDINATOR)
    info = CandidateRegistry(engine).submit(run_id, bundle, source="swarm")
    outcome.candidate = info
    board.post(p.COORDINATOR,
               f"All {len(plan.tasks)} tasks DONE. Merged {len(bundle)} module(s) from {len(plan.tasks)} task branches "
               f"without conflicts and submitted candidate #{info['seq']} ({info['sha256'][:12]}). Running the "
               f"training replay of the integrated candidate.",
               kind="integration", payload={"candidate": info})
    progress("Forked Replay Verification", "Deterministic Replay Engine")
    report = replay_latest_candidate(run_id, False, store=store)
    outcome.replay = {k: report.get(k) for k in ("status", "matched", "total", "migration_bug_count",
                                                 "db_row_mismatch_count", "regulatory_conflict_count", "awaiting_rules")}
    awaiting = report.get("awaiting_rules") or {}
    board.post(p.COORDINATOR,
               f"Integrated training replay: {report.get('status')}, {report.get('matched')}/{report.get('total')} "
               f"matched, {report.get('migration_bug_count')} unexplained differences, "
               f"{report.get('db_row_mismatch_count')} state row differences"
               + (f", {sum(awaiting.values())} case(s) awaiting rule approval ({', '.join(awaiting)})" if awaiting else "")
               + ". The hidden holdout replay runs next, outside the swarm.",
               kind="integration", payload={"replay": outcome.replay})
    return outcome


__all__ = ["run_swarm", "SwarmOutcome", "MergeConflict", "merge_branches", "default_brain_factory", "PlanError"]
