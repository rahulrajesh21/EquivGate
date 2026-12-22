"""Run one migration swarm for a run, then hand its candidate to the normal EquivGate gates.

The swarm only produces evidence, like any generator: when every task is DONE, the Coordinator
merges the task branches (each task owns its files, so the merge cannot conflict), submits the
bundle to the candidate registry and runs the usual training replay. The queue worker then runs
the hidden holdout and settles the run from that evidence. If any task was ESCALATED, nothing is
submitted and the job stops with the escalations for human review.
"""

from __future__ import annotations

import logging
import os
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import Engine

from control.candidates import CandidateRegistry
from control.gates import approved_rule_ids
from control.verification import CLONES_ROOT, replay_latest_candidate
from engine.audit_store import AuditStore
from engine.inputs import baseline_path, load_cases, pinned_inputs
from engine.project import load_project
from swarm import protocol as p, smoke, webapp
from swarm.agents import Coordinator, Verifier, Worker
from swarm.board import Board, read_board
from swarm.brains import LLMWorkerBrain, ReferencePortBrain, WorkerBrain
from swarm.planner import Plan, PlanError, plan_migration
from swarm.reviewer import REVIEW_MODES, ReviewerFactory, default_reviewer_factory, review_mode
from swarm.router import MentionRouter
from swarm.verifier import ModuleVerifier


log = logging.getLogger(__name__)

BrainFactory = Callable[[str, str], WorkerBrain]  # (worker name, run id) -> brain


class MergeConflict(RuntimeError):
    pass


class RuleRoundUnavailable(RuntimeError):
    """The approved rules cannot be applied by the swarm (the caller falls back to the single agent)."""


@dataclass
class SwarmOutcome:
    plan: Plan
    done: dict[str, dict[str, str]]
    escalated: dict[str, dict[str, Any]]
    candidate: dict[str, Any] | None = None
    replay: dict[str, Any] | None = None
    deliveries: list[tuple[int, str]] = field(default_factory=list)
    histories: dict[str, list[p.Envelope]] = field(default_factory=dict)
    affected: list[str] = field(default_factory=list)  # a rule round: the tasks the rules changed

    @property
    def ok(self) -> bool:
        return not self.escalated and self.candidate is not None


def default_max_workers() -> int:
    raw = os.getenv("EQUIVGATE_SWARM_MAX_WORKERS")
    return int(raw) if raw and raw.strip().isdigit() else p.DEFAULT_MAX_WORKERS


def default_brain_factory() -> BrainFactory:
    """EQUIVGATE_SWARM_BRAIN=llm (default: one model agent per worker), reference (deterministic port) or
    river (a River Pilot agent per task, through its CLI: swarm/river_pilot.py)."""
    kind = (os.getenv("EQUIVGATE_SWARM_BRAIN") or "llm").strip().lower()
    if kind == "reference":
        return lambda worker, run_id: ReferencePortBrain()
    if kind == "river":
        from swarm.river_pilot import RiverPilotBrain

        return lambda worker, run_id: RiverPilotBrain(worker, run_id)
    if kind != "llm":
        raise ValueError(f"Unknown EQUIVGATE_SWARM_BRAIN '{kind}' (expected llm, reference or river)")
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


def _review_setup(reviewer_factory: ReviewerFactory | None, review: str | None) -> tuple[ReviewerFactory | None, str]:
    mode = review or review_mode()
    if mode not in REVIEW_MODES:
        raise ValueError(f"Unknown review mode {mode!r}")
    if mode != "off" and reviewer_factory is None:
        reviewer_factory = default_reviewer_factory()
    if reviewer_factory is None:
        mode = "off"
    return reviewer_factory, mode


def _legacy_sources(project: Any) -> dict[str, str]:
    code_dir = getattr(project.legacy, "code_dir", None)
    sources = ({path.relative_to(code_dir).as_posix(): path.read_text(encoding="utf-8")
                for path in project.legacy.source_files()} if code_dir else {})
    app = webapp.AppSpec.from_project(project)
    if app is not None:
        sources[app.legacy_key] = app.server.read_text(encoding="utf-8")
    return sources


def _board(run_id: str, engine: Engine, plan: Plan, max_attempts: int) -> tuple[Board, MentionRouter]:
    board = Board(run_id, engine, max_attempts)
    router = MentionRouter()
    board.subscribe(router.deliver)
    for name in [p.COORDINATOR, *plan.workers, *plan.verifiers]:
        board.register(name)
    return board, router


def _team(plan: Plan, board: Board, router: MentionRouter, stop: threading.Event, checker: ModuleVerifier,
          max_attempts: int, run_id: str, brain_factory: BrainFactory, reviewer_factory: ReviewerFactory | None,
          mode: str) -> list[Any]:
    workers = [Worker(name, board, router, stop, brain_factory(name, run_id), max_attempts) for name in plan.workers]
    verifiers = [Verifier(name, board, router, stop, checker, max_attempts,
                          reviewer_factory(name, run_id) if reviewer_factory else None, mode)
                 for name in plan.verifiers]
    return [*workers, *verifiers]


def _drive(coordinator: Coordinator, agents: list[Any], stop: threading.Event, kickoff: Callable[[], None],
           check: Callable[[], None], progress: Callable[[str, str | None], None],
           timeout_seconds: float | None, label: str = "Swarm") -> None:
    """Start every agent, hand out the work, and wait until each task is DONE or ESCALATED."""
    deadline = time.monotonic() + timeout_seconds if timeout_seconds else None
    total = len(coordinator.plan.tasks)
    try:
        for agent in agents:
            agent.start()
        kickoff()
        while not coordinator.finished.wait(0.25):
            check()  # cancellation, job timeout and lease loss stop the swarm
            counts = coordinator.counts()
            progress(f"{label}: {counts[p.DONE]}/{total} done, {counts[p.IN_REVIEW]} in review, "
                     f"{counts[p.REVISION_REQUESTED]} revising, {counts[p.ESCALATED]} escalated", p.COORDINATOR)
            if deadline and time.monotonic() > deadline:
                coordinator.escalate_open(f"the swarm ran out of time ({timeout_seconds:.0f}s)")
    finally:
        stop.set()
        for agent in agents:
            if agent.thread.is_alive():
                agent.thread.join(timeout=10)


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
    reviewer_factory, mode = _review_setup(reviewer_factory, review)

    board, router = _board(run_id, engine, plan, max_attempts)
    work_root = CLONES_ROOT / run_id / f"swarm_{uuid.uuid4().hex[:8]}"
    checker = ModuleVerifier(project, plan, cases, baseline, work_root)
    stop = threading.Event()
    coordinator = Coordinator(board, router, stop, plan, _legacy_sources(project), max_attempts)
    agents = [coordinator, *_team(plan, board, router, stop, checker, max_attempts, run_id, brain_factory,
                                  reviewer_factory, mode)]

    progress("Swarm: planning", p.COORDINATOR)
    coordinator.announce()
    reference = checker.prepare()
    board.post(
        plan.verifiers[0],
        f"Legacy reference ready for all verifiers: {reference['cases']} training cases"
        + (f", {reference['probes']} recorded legacy calls across {len(reference['functions_probed'])} functions"
           + (f", {reference['uncovered_lines']} legacy lines the training cases never run"
              if reference.get("uncovered_lines") is not None else "")
           + (f" ({reference.get('stateful_probes', 0)} with database state), recorded from the "
              f"{plan.language} system; the entry replays {reference.get('entry_cases', 0)} cases with every "
              f"other module stubbed from the recording"
              if plan.language != "python" else "")
           + "."
           if plan.mode == "module" else ".")
        + (f" Reviewers ({mode}): each passing module is also checked with calls a model proposes."
           if mode != "off" and plan.mode == "module" and plan.language == "python" else ""),
        kind="reference", payload={**reference, "review_mode": mode},
    )
    try:
        _drive(coordinator, agents, stop, lambda: coordinator.assign(), check, progress, timeout_seconds)
    finally:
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

    if not submit:
        merge_branches(plan, outcome.done)
        return outcome
    _integrate(outcome, run_id, store, progress, apply_rules=False,
               intro=f"All {len(plan.tasks)} tasks DONE.",
               after="The hidden holdout replay runs next, outside the swarm.")
    return outcome


def _integrate(outcome: SwarmOutcome, run_id: str, store: AuditStore, progress: Callable[[str, str | None], None],
               *, apply_rules: bool, intro: str, after: str) -> None:
    """Merge the task branches, submit the bundle as the next candidate and replay it on the training cases."""
    plan, engine = outcome.plan, store.engine
    bundle = merge_branches(plan, outcome.done)
    app = webapp.AppSpec.from_project(load_project())
    assets = app.assets() if app is not None and any(app.modern in t.owned_files for t in plan.tasks) else {}
    bundle.update(assets)  # the frontend, unchanged, next to the ported server
    progress("Swarm: integrating", p.COORDINATOR)
    info = CandidateRegistry(engine).submit(run_id, bundle, source="swarm")
    outcome.candidate = info
    board = Board(run_id, engine)
    board.register(p.COORDINATOR)
    board.post(p.COORDINATOR,
               f"{intro} Merged {len(bundle) - len(assets)} module(s) from {len(plan.tasks)} task branches "
               f"without conflicts"
               + (f", added the frontend ({len(assets)} files under {app.static}/, served by {app.modern})"
                  if assets and app is not None else "")
               + f" and submitted candidate #{info['seq']} ({info['sha256'][:12]}). Running the "
               f"training replay of the integrated candidate{' with the approved rules' if apply_rules else ''}.",
               kind="integration", payload={"candidate": info})
    progress("Post-Approval Replay" if apply_rules else "Forked Replay Verification", "Deterministic Replay Engine")
    report = replay_latest_candidate(run_id, apply_rules, store=store)
    outcome.replay = {k: report.get(k) for k in ("status", "matched", "total", "migration_bug_count",
                                                 "db_row_mismatch_count", "regulatory_conflict_count", "awaiting_rules",
                                                 "approved_rules", "error")}
    awaiting = report.get("awaiting_rules") or {}
    board.post(p.COORDINATOR,
               f"Integrated training replay{' (approved rules applied)' if apply_rules else ''}: {report.get('status')}, "
               f"{report.get('matched')}/{report.get('total')} "
               f"matched, {report.get('migration_bug_count')} unexplained differences, "
               f"{report.get('db_row_mismatch_count')} state row differences"
               + (f", {sum(awaiting.values())} case(s) awaiting rule approval ({', '.join(awaiting)})" if awaiting else "")
               + f". {after}",
               kind="integration", payload={"replay": outcome.replay})
    if assets:
        _smoke_check(board, run_id, CandidateRegistry(engine).workspace_root / run_id, progress)


def _smoke_check(board: Board, run_id: str, workspace: Path, progress: Callable[[str, str | None], None]) -> None:
    """The integrated web app in a headless browser, next to the legacy one (advisory: it never blocks the run)."""
    progress("Swarm: browser smoke check", p.COORDINATOR)
    try:
        report = smoke.run_smoke(load_project(), workspace)
    except Exception as exc:  # the smoke check is evidence for humans; a crash in it must not fail the run
        log.exception("browser smoke check crashed for %s", run_id)
        report = {"status": "skipped", "reason": f"the smoke check crashed ({type(exc).__name__}: {exc})"}
    board.post(p.COORDINATOR, smoke.describe(report), kind="smoke", payload={"smoke": report})

# --- Loop 2: the rule round ---------------------------------------------------------------------------


def swarm_state(run_id: str, engine: Engine) -> tuple[dict[str, Any], dict[str, dict[str, str]]] | None:
    """The swarm's plan payload and each task's latest DONE files, from the board; None if no swarm ran."""
    plan_payload: dict[str, Any] | None = None
    done: dict[str, dict[str, str]] = {}
    after = 0
    while True:
        batch = read_board(run_id, after_id=after, limit=500, engine=engine)
        if not batch:
            break
        for m in batch:
            if m["kind"] == "plan" and plan_payload is None:
                plan_payload = dict(m["payload"].get("plan") or {})
            if m["task_id"] and m["status"] == p.DONE:
                done[m["task_id"]] = dict(m["payload"].get("files") or {})
            if m["task_id"] and m["status"] in (p.ASSIGNED, p.ESCALATED):
                done.pop(m["task_id"], None)  # reopened or given up: its last DONE files are stale
        after = batch[-1]["id"]
    return (plan_payload, done) if plan_payload is not None else None


def rule_round_blocker(run_id: str, store: AuditStore | None = None) -> str | None:
    """Why the swarm cannot apply this run's approved rules (None when it can)."""
    store = store or AuditStore()
    state = swarm_state(run_id, store.engine)
    if state is None:
        return "this run was not generated by the swarm"
    plan_payload, done = state
    missing = [t["id"] for t in plan_payload.get("tasks", []) if t["id"] not in done]
    if missing:
        return f"task(s) {', '.join(missing)} never reached DONE"
    project = load_project()
    approved = approved_rule_ids(store, run_id)
    if not approved:
        return "no rule is approved for this run"
    other = [r for r in approved if r in project.rules and project.rules[r].oracle != "legacy_with_params"]
    if other:
        return f"{', '.join(other)} cannot be checked module by module (its oracle is not legacy_with_params)"
    return None


def run_rule_round(
    run_id: str,
    *,
    brain_factory: BrainFactory | None = None,
    max_attempts: int = p.MAX_ATTEMPTS,
    store: AuditStore | None = None,
    check: Callable[[], None] = lambda: None,
    progress: Callable[[str, str | None], None] = lambda stage, agent=None: None,
    timeout_seconds: float | None = None,
    reviewer_factory: ReviewerFactory | None = None,
    review: str | None = None,
) -> SwarmOutcome:
    """Loop 2 for a swarm run: apply the approved rules on the same board, with the same team.

    The approved rules' oracle is the legacy system run with the rules' parameters. Every Verifier
    re-records its reference that way and re-checks each task's DONE files against it: a task that
    still passes is not affected and keeps its files. Each affected task is reopened for its own
    worker, starting from its DONE files, with the rule and the failing check as its brief. The usual
    critique loop, reviewer, attempt cap and escalation apply. When every reopened task is DONE again,
    all branches are merged and the candidate is replayed with the approved rules."""
    store = store or AuditStore()
    engine: Engine = store.engine
    blocker = rule_round_blocker(run_id, store)
    if blocker:
        raise RuleRoundUnavailable(blocker)
    project = load_project()
    plan_payload, done = swarm_state(run_id, engine)  # type: ignore[misc]
    plan = plan_migration(project, int(plan_payload.get("max_workers") or default_max_workers()))
    if [(t.id, list(t.owned_files), t.worker) for t in plan.tasks] != [
            (t["id"], list(t["owned_files"]), t["worker"]) for t in plan_payload.get("tasks", [])]:
        raise RuleRoundUnavailable("the project's legacy layout changed since the swarm planned this run")

    rules = [project.rule(rid) for rid in approved_rule_ids(store, run_id)]
    params: dict[str, Any] = {}
    for rule in rules:
        params.update(rule.params)
    brief = [{"id": r.id, "title": r.title, "hint": r.generator_hint, "params": dict(r.params)} for r in rules]
    pinned = pinned_inputs(engine, run_id)
    cases = load_cases(pinned, "train")  # training cases only, as in Loop 1
    baseline = baseline_path(pinned)
    brain_factory = brain_factory or default_brain_factory()
    reviewer_factory, mode = _review_setup(reviewer_factory, review)

    board, router = _board(run_id, engine, plan, max_attempts)
    work_root = CLONES_ROOT / run_id / f"swarm_rules_{uuid.uuid4().hex[:8]}"
    checker = ModuleVerifier(project, plan, cases, baseline, work_root, params=params)
    stop = threading.Event()
    # Registered before triage so the Verifiers' triage reports reach its inbox; its plan is set to the
    # reopened tasks once triage is over.
    coordinator = Coordinator(board, router, stop, replace(plan, tasks=[]), _legacy_sources(project), max_attempts)
    try:
        progress("Swarm rule round: re-checking every module", p.COORDINATOR)
        board.post(
            p.COORDINATOR,
            f"Rule round: compliance approved {', '.join(r.id for r in rules)} "
            f"({'; '.join(r.title for r in rules)}). The expected behaviour is now the legacy system run with "
            f"{params}. Each Verifier re-checks the DONE modules of its pod against it; only the modules the rules "
            f"change are reopened, for the worker that owns them.",
            kind="rule_round", payload={"rules": brief, "params": params},
        )
        reference = checker.prepare()
        board.post(
            plan.verifiers[0],
            f"Rule reference ready for all verifiers: {reference['cases']} training cases run by the legacy system "
            f"with {params}"
            + (f", {reference['probes']} recorded calls across {len(reference['functions_probed'])} functions."
               if plan.mode == "module" else "."),
            kind="reference", payload={**reference, "review_mode": mode, "round": "rule"},
        )

        def triage(task: p.Task) -> tuple[p.Task, Any]:
            return task, checker.verify(task, done[task.id], 0)

        with ThreadPoolExecutor(max_workers=max(1, len(plan.verifiers) * 2)) as pool:
            verdicts = list(pool.map(triage, plan.tasks))
        reopen: dict[str, dict[str, Any]] = {}
        for task, verdict in verdicts:
            check()
            if verdict.ok:
                board.post(task.verifier,
                           f"{task.id} not affected: {', '.join(task.owned_files)} already behaves like the legacy "
                           f"system run with the approved rules; it keeps its DONE version.",
                           kind="triage", task_id=task.id, payload={"affected": False, "evidence": verdict.summary})
                continue
            critique = verdict.critique
            assert critique is not None
            board.post(task.verifier,
                       f"{task.id} affected by the rules: {critique.function} ({critique.check} check). "
                       f"{critique.observed_divergence} @{p.COORDINATOR}",
                       kind="triage", task_id=task.id,
                       payload={"affected": True, "critique": critique.to_payload(), "evidence": verdict.summary})
            reopen[task.id] = {"files": done[task.id], "critique": critique.to_payload(), "rules": brief}

        affected = [t for t in plan.tasks if t.id in reopen]
        outcome = SwarmOutcome(plan, dict(done), {}, affected=[t.id for t in affected])
        if affected:
            coordinator.plan = replace(plan, tasks=affected)
            agents = [coordinator, *_team(plan, board, router, stop, checker, max_attempts, run_id, brain_factory,
                                          reviewer_factory, mode)]
            _drive(coordinator, agents, stop, lambda: coordinator.assign(reopen), check, progress, timeout_seconds,
                   label="Swarm rule round")
            outcome.done.update(coordinator.done)
            outcome.escalated = dict(coordinator.escalated)
            outcome.deliveries = list(router.deliveries)
            outcome.histories = {a.name: list(a.history) for a in agents}
    finally:
        shutil.rmtree(work_root, ignore_errors=True)

    if outcome.escalated:
        board.post(p.COORDINATOR,
                   f"Stopping the rule round: {len(outcome.escalated)} task(s) escalated for human review "
                   f"({', '.join(sorted(outcome.escalated))}); nothing was submitted.",
                   kind="summary", payload={"escalated": sorted(outcome.escalated), "round": "rule"})
        return outcome
    changed = ", ".join(outcome.affected) or "none"
    _integrate(outcome, run_id, store, progress, apply_rules=True,
               intro=f"Rule round complete: tasks changed for the rules: {changed}; the other "
                     f"{len(plan.tasks) - len(outcome.affected)} kept their DONE version.",
               after="The hidden holdout replay with the approved rules runs next, outside the swarm.")
    return outcome


__all__ = ["run_swarm", "run_rule_round", "rule_round_blocker", "RuleRoundUnavailable", "SwarmOutcome", "MergeConflict", "merge_branches", "default_brain_factory", "PlanError"]
