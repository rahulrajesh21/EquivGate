"""The three roles. Each agent is a thread with its own inbox and its own history.

An agent sees only Envelopes the router put in its inbox (messages that tagged it) and keeps them in
``history``; it has no way to read the board or another agent's history. It acts by posting to the
board through its write-only ``post`` handle, tagging whoever must act next.

  Coordinator   posts the plan, assigns each task by tagging its Worker (and that Worker's paired
                Verifier), collects DONE / ESCALATED results, and escalates tasks it cannot finish.
  Worker-N      implements each assigned task with its brain and tags its Verifier with the diff.
  Verifier-M    checks submissions against the legacy behaviour; DONE (tags the Coordinator), a
                structured critique (tags the Worker), or, after the last attempt, ESCALATED. Once the
                deterministic checks pass, its reviewer (a model, swarm/reviewer.py) proposes calls it
                suspects behave differently; the Verifier makes each call on both versions, and only a
                confirmed difference becomes a critique. Everything else is a note for humans.
"""

from __future__ import annotations

import difflib
import logging
import queue
import threading
import time
from typing import Any, Callable

from swarm import protocol as p
from swarm.board import Board, BoardRefused
from swarm.brains import WorkerBrain, WorkOrder
from swarm.planner import Plan
from swarm.router import MentionRouter
from swarm.reviewer import ReviewerBrain
from swarm.verifier import ModuleVerifier, Verdict


log = logging.getLogger("equivgate.swarm")


class AgentRuntime:
    def __init__(self, name: str, board: Board, router: MentionRouter, stop: threading.Event) -> None:
        self.name = name
        self.inbox = router.register(name)
        self.post: Callable[..., dict[str, Any]] = board.poster(name)
        self.history: list[p.Envelope] = []  # this agent's whole context: what was delivered to it
        self.stop = stop
        self.busy = threading.Event()
        self.thread = threading.Thread(target=self._loop, name=f"swarm-{name}", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def _loop(self) -> None:
        while not self.stop.is_set():
            try:
                envelope = self.inbox.get(timeout=0.1)
            except queue.Empty:
                continue
            self.busy.set()
            try:
                self.history.append(envelope)
                self.handle(envelope)
            except BoardRefused as exc:
                log.warning("%s: post refused: %s", self.name, exc)
                self.on_error(envelope, exc)
            except Exception as exc:  # one bad message must not kill the agent
                log.exception("%s failed on message %s", self.name, envelope.message_id)
                self.on_error(envelope, exc)
            finally:
                self.busy.clear()

    def handle(self, envelope: p.Envelope) -> None:
        raise NotImplementedError

    def on_error(self, envelope: p.Envelope, exc: Exception) -> None:
        if envelope.task_id and self.name != p.COORDINATOR:
            try:
                self.post(f"@{p.COORDINATOR} {envelope.task_id}: {self.name} hit an internal error: {exc}",
                          kind="agent_error", task_id=envelope.task_id, payload={"error": str(exc)[:2000]})
            except BoardRefused:
                pass


class Coordinator(AgentRuntime):
    def __init__(self, board: Board, router: MentionRouter, stop: threading.Event, plan: Plan,
                 legacy_sources: dict[str, str], max_attempts: int) -> None:
        super().__init__(p.COORDINATOR, board, router, stop)
        self.board = board
        self.plan = plan
        self.legacy_sources = legacy_sources
        self.max_attempts = max_attempts
        self.done: dict[str, dict[str, str]] = {}
        self.evidence: dict[str, dict[str, Any]] = {}
        self.escalated: dict[str, dict[str, Any]] = {}
        self.finished = threading.Event()
        self._lock = threading.Lock()

    def announce(self) -> None:
        plan = self.plan
        roster = ", ".join(f"{t.worker}->{t.verifier}" for t in plan.tasks)
        self.post(
            f"Migration plan: {len(plan.tasks)} task(s), {len(plan.workers)} worker(s), {len(plan.verifiers)} "
            f"verifier(s). {plan.rationale} Pairing: {roster}.",
            kind="plan", payload={"plan": plan.to_payload(), "max_attempts": self.max_attempts},
        )

    def assign(self, reopen: dict[str, dict[str, Any]] | None = None) -> None:
        """Assign every task of the plan. ``reopen`` (a rule round) maps a task id to what its worker
        starts from: ``files`` (its DONE version), ``critique`` (why the rule changes it) and ``rules``."""
        for task in self.plan.tasks:
            sources = {rel: self.legacy_sources.get(rel, "") for rel in task.legacy_files}
            extra = (reopen or {}).get(task.id)
            if extra is None:
                self.post(
                    f"@{task.worker} {task.id}: {task.title}. You own {', '.join(task.owned_files)}; "
                    f"@{task.verifier} reviews it (at most {self.max_attempts} attempts).",
                    kind="assignment", task_id=task.id, status=p.ASSIGNED,
                    payload={"task": task.to_payload(), "legacy_sources": sources},
                )
                continue
            rule_ids = ", ".join(r["id"] for r in extra.get("rules") or [])
            self.post(
                f"@{task.worker} {task.id} reopened for {rule_ids}: change {', '.join(task.owned_files)} from its "
                f"DONE version so it follows the approved rule; @{task.verifier} checks it against the legacy system "
                f"run with the rule (at most {self.max_attempts} attempts).",
                kind="assignment", task_id=task.id, status=p.ASSIGNED,
                payload={"task": task.to_payload(), "legacy_sources": sources, "round": "rule", **extra},
            )

    def handle(self, envelope: p.Envelope) -> None:
        tid = envelope.task_id
        if not tid or envelope.sender == p.BOARD:
            return  # the board's refusals of its own posts need no answer
        with self._lock:
            if envelope.status == p.DONE:
                self.done[tid] = dict(envelope.payload.get("files") or {})
                self.evidence[tid] = dict(envelope.payload.get("evidence") or {})
            elif envelope.status == p.ESCALATED:
                self.escalated[tid] = dict(envelope.payload)
            elif envelope.payload and ("error" in envelope.payload or "reason" in envelope.payload):
                self.escalate(tid, str(envelope.payload.get("error") or envelope.payload.get("reason")))
            self._check_finished()

    def escalate(self, task_id: str, reason: str) -> None:
        if task_id in self.done or task_id in self.escalated:
            return
        try:
            self.post(f"{task_id} ESCALATED for human review: {reason}", kind="escalation", task_id=task_id,
                      status=p.ESCALATED, payload={"reason": reason})
        except BoardRefused:
            return  # the task ended meanwhile
        self.escalated[task_id] = {"reason": reason}

    def escalate_open(self, reason: str) -> None:
        with self._lock:
            for task in self.plan.tasks:
                self.escalate(task.id, reason)
            self._check_finished()

    def _check_finished(self) -> None:
        if len(self.done) + len(self.escalated) >= len(self.plan.tasks):
            self.finished.set()

    def counts(self) -> dict[str, int]:
        states = self.board.tracker.snapshot()
        out = {s: 0 for s in p.TASK_STATES}
        for t in states.values():
            out[t["status"]] += 1
        return out


class Worker(AgentRuntime):
    def __init__(self, name: str, board: Board, router: MentionRouter, stop: threading.Event, brain: WorkerBrain,
                 max_attempts: int) -> None:
        super().__init__(name, board, router, stop)
        self.brain = brain
        self.max_attempts = max_attempts
        self.tasks: dict[str, dict[str, Any]] = {}

    def handle(self, envelope: p.Envelope) -> None:
        tid = envelope.task_id
        if envelope.status == p.ASSIGNED and tid:
            payload = envelope.payload
            self.tasks[tid] = {"task": p.Task.from_payload(payload["task"]),
                               "sources": dict(payload.get("legacy_sources") or {}),
                               "files": dict(payload.get("files") or {}),  # a reopened task starts from its DONE files
                               "rules": list(payload.get("rules") or []), "attempt": 0}
            self._attempt(tid, payload.get("critique"))
        elif envelope.status == p.REVISION_REQUESTED and tid in self.tasks:
            self._attempt(tid, dict(envelope.payload.get("critique") or {}))

    def _attempt(self, tid: str, critique: dict[str, Any] | None) -> None:
        state = self.tasks[tid]
        task: p.Task = state["task"]
        state["attempt"] += 1
        attempt = state["attempt"]
        order = WorkOrder(self.name, task, state["sources"], attempt, self.max_attempts, dict(state["files"]), critique,
                          list(state["rules"]))
        note = ""
        started = time.monotonic()
        try:
            files = self.brain.implement(order)
        except Exception as exc:  # the submission is then empty and fails review, which counts as an attempt
            log.exception("%s: brain failed on %s", self.name, tid)
            files, note = {}, f"{type(exc).__name__}: {exc}"
        usage = {"seconds": round(time.monotonic() - started, 1), **(getattr(self.brain, "last_usage", None) or {})}
        stray = sorted(set(files) - set(task.owned_files))
        files = {k: v for k, v in files.items() if k in task.owned_files}  # this task's branch only
        if stray:
            note = (note + " " if note else "") + f"Dropped files this task does not own: {stray}."
        diff = make_diff(task, state["sources"], state["files"], files)
        added = sum(1 for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff.splitlines() if ln.startswith("-") and not ln.startswith("---"))
        state["files"] = files
        what = ", ".join(files) or "nothing"
        self.post(
            f"@{task.verifier} {tid} attempt {attempt}/{self.max_attempts} ready for review: {what} "
            f"(+{added} -{removed}).{' ' + note if note else ''}",
            kind="submission", task_id=tid, status=p.IN_REVIEW,
            payload={"attempt": attempt, "files": files, "diff": diff, "note": note, "usage": usage},
        )


class Verifier(AgentRuntime):
    def __init__(self, name: str, board: Board, router: MentionRouter, stop: threading.Event,
                 checker: ModuleVerifier, max_attempts: int, reviewer: ReviewerBrain | None = None,
                 review_mode: str = "off") -> None:
        super().__init__(name, board, router, stop)
        self.checker = checker
        self.max_attempts = max_attempts
        self.reviewer = reviewer
        self.review_mode = review_mode if reviewer is not None else "off"
        self.tasks: dict[str, p.Task] = {}

    def handle(self, envelope: p.Envelope) -> None:
        tid = envelope.task_id
        if envelope.status == p.ASSIGNED and tid:
            self.tasks[tid] = p.Task.from_payload(envelope.payload["task"])
            return
        if envelope.status != p.IN_REVIEW or tid not in self.tasks:
            return
        task = self.tasks[tid]
        attempt = int(envelope.payload.get("attempt") or 0)
        files = dict(envelope.payload.get("files") or {})
        started = time.monotonic()
        self._review_usage: dict[str, Any] = {}
        verdict = self.checker.verify(task, files, attempt)
        if verdict.ok and self.review_mode != "off":
            verdict = self._review(task, files, attempt, verdict)
        usage = {"seconds": round(time.monotonic() - started, 1), **self._review_usage}
        if verdict.ok:
            probe, replay = verdict.summary.get("probe", {}), verdict.summary.get("replay", {})
            review = verdict.summary.get("review") or {}
            reviewed = (f" Reviewer: {review['calls']} proposed call(s) behave identically."
                        if review.get("calls") else "")
            replay_note = (f"{replay.get('matched')}/{replay.get('requests')} browser requests answered like the legacy "
                           f"server (same status, headers, JSON and rows; {replay.get('engine_calls', 0)} engine calls "
                           f"stubbed), frontend served from {len(task.contract.get('app', {}).get('assets', []))} files"
                           if replay.get("requests") is not None
                           else "full replay deferred to integration" if replay.get("deferred")
                           else f"{replay.get('matched')}/{replay.get('cases')} training cases equal"
                                + (f" (stubbed modules{', incl. ' + str(replay['web_calls']) + ' web server calls' if replay.get('web_calls') else ''})"
                                   if replay.get("stubbed")
                                   else f", {replay.get('db_row_diffs', 0)} state row differences"))
            self.post(
                f"{tid} DONE: {', '.join(task.owned_files)} behaves like legacy {', '.join(task.legacy_files[:3])}"
                f"{'...' if len(task.legacy_files) > 3 else ''}{self._with_rules()} on attempt {attempt}: {probe.get('probes', 0)} recorded "
                f"call(s) identical, {replay_note}.{reviewed} @{p.COORDINATOR}",
                kind="verdict", task_id=tid, status=p.DONE,
                payload={"attempt": attempt, "files": files, "evidence": verdict.summary, "usage": usage},
            )
            return
        critique = verdict.critique
        assert critique is not None
        if attempt < self.max_attempts:
            self.post(
                f"@{task.worker} {tid} attempt {attempt}/{self.max_attempts} diverges from legacy{self._with_rules()} in "
                f"{critique.function} ({critique.check} check): {critique.observed_divergence}",
                kind="critique", task_id=tid, status=p.REVISION_REQUESTED,
                payload={"attempt": attempt, "critique": critique.to_payload(), "evidence": verdict.summary,
                         "usage": usage},
            )
        else:
            self.post(
                f"@{p.COORDINATOR} {tid} ESCALATED for human review: attempt {attempt}/{self.max_attempts} still "
                f"diverges in {critique.function} ({critique.check} check): {critique.observed_divergence}",
                kind="escalation", task_id=tid, status=p.ESCALATED,
                payload={"attempt": attempt, "critique": critique.to_payload(), "files": files, "usage": usage},
            )


    def _with_rules(self) -> str:
        params = self.checker.params
        return f" (run with the approved rule parameters {params})" if params else ""

    def _review(self, task: p.Task, files: dict[str, str], attempt: int, verdict: Verdict) -> Verdict:
        """The reviewer's proposals, run on both versions. Notes go to the board (for humans, no one tagged)."""
        assert self.reviewer is not None
        self.reviewer.last_usage = {}
        outcome = self.checker.review_check(task, files, attempt, self.reviewer, self.review_mode)
        self._review_usage = dict(getattr(self.reviewer, "last_usage", None) or {})
        for note in outcome.notes:
            self.post(review_note_text(task.id, attempt, note), kind="review_note", task_id=task.id,
                      payload={"attempt": attempt, "mode": self.review_mode, **note})
        summary = {**verdict.summary, "review": outcome.stats}
        if outcome.critique is not None:
            return Verdict(False, outcome.critique, {**summary, "failed": "review"})
        return Verdict(True, None, summary)


def review_note_text(task_id: str, attempt: int, note: dict[str, Any]) -> str:
    outcome = note.get("outcome")
    fn = note.get("function") or "?"
    concern = note.get("concern") or ""
    calls = note.get("calls") or []
    if outcome == "reviewer_error":
        return f"{task_id} attempt {attempt}: the reviewer failed ({concern}); the deterministic verdict stands."
    if outcome == "diverges":
        bad = next(c for c in calls if c.get("same") is False)
        return (f"{task_id} attempt {attempt} reviewer: `{bad['call']}` differs. Legacy {bad['legacy']}, "
                f"port {bad['modern']}. Concern: {concern}")
    if outcome == "equal":
        return (f"{task_id} attempt {attempt} reviewer: {len(calls)} proposed call(s) of {fn} behave identically. "
                f"Concern checked: {concern}")
    if outcome == "not_callable":
        return f"{task_id} attempt {attempt} reviewer named {fn}, which this module does not define. Concern: {concern}"
    if outcome == "inconclusive":
        return f"{task_id} attempt {attempt} reviewer: proposed call(s) of {fn} could not be compared. Concern: {concern}"
    return f"{task_id} attempt {attempt} reviewer concern about {fn} (no call to test it): {concern}"


def make_diff(task: p.Task, legacy_sources: dict[str, str], before: dict[str, str], after: dict[str, str]) -> str:
    """First attempt: legacy -> modern (what the port changed). Later attempts: last submission -> this one."""
    chunks: list[str] = []
    for path in sorted(set(before) | set(after)):
        if before:
            old, old_name = before.get(path, ""), f"a/{path}"
        else:
            legacy = task.legacy_files[0] if len(task.legacy_files) == 1 else ""
            old, old_name = legacy_sources.get(legacy, ""), f"a/legacy/{legacy or path}"
        lines = list(difflib.unified_diff(old.splitlines(keepends=True), after.get(path, "").splitlines(keepends=True),
                                          old_name, f"b/{path}", n=2))
        chunks.append("".join(ln if ln.endswith("\n") else ln + "\n" for ln in lines))
    diff = "".join(chunks)
    rows = diff.splitlines(keepends=True)
    return diff if len(rows) <= 600 else "".join(rows[:600]) + f"... ({len(rows) - 600} more lines)\n"
