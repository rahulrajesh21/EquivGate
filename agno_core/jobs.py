"""Job handlers that run the Agno workflows as one candidate generator behind the queue."""

from __future__ import annotations

from typing import Any

from control import queue as q
from control.gates import approved_rule_ids
from control.worker import Handler, JobContext
from engine.audit_store import AuditStore
from engine.project import load_project


STEP_TO_AGENT: dict[str, str] = {
    "Legacy Archaeology": "Legacy Archaeologist",
    "Regulatory Audit": "Regulatory Auditor",
    "Phase 1: Discovery & Regulatory Audit": "Legacy Archaeologist + Regulatory Auditor",
    "Modernize Code": "Modernizer Agent",
    "Apply Approved Rules": "Modernizer Agent",
    "Forked Replay Verification": "Deterministic Replay Engine",
    "Post-Approval Replay": "Deterministic Replay Engine",
}

LOOP1_INPUT = (
    "Run EquivGate discovery and Loop 1 modernization. Reproduce the legacy behaviour exactly; "
    "do not apply any registered rule (none is approved yet)."
)


def loop2_input(run_id: str) -> str:
    """Instructions for the approved rules only, taken from the rule registry."""
    project = load_project()
    approved = approved_rule_ids(AuditStore(), run_id)
    lines = [f"- {rid}: {project.rules[rid].title}. {project.rules[rid].generator_hint}".strip()
             for rid in approved if rid in project.rules]
    return (
        "These rules are now APPROVED for this run:\n" + "\n".join(lines) + "\n"
        "Call read_candidate(), patch the candidate to apply exactly these rules, and submit it via "
        "write_candidate(python_code=...) or, for several modules, write_candidate_file(...) then submit_candidate()."
    )


def _stream_workflow(ctx: JobContext, workflow: Any, apply_approved: bool, message: str) -> None:
    payload = ctx.payload
    events = workflow.run(
        input=message,
        session_id=f"{ctx.run_id}-post" if apply_approved else ctx.run_id,
        session_state={
            "run_id": ctx.run_id,
            "mode": payload.get("mode", "SHADOW"),
            "apply_approved_rules": apply_approved,
            "actor_role": payload.get("role", "engineer"),
        },
        dependencies={"scopes": payload.get("scopes", []), "role": payload.get("role"), "sub": payload.get("sub")},
        stream=True,
        stream_events=True,
    )
    for ev in events:
        step_name = str(getattr(ev, "step_name", "") or getattr(ev, "name", "") or "")
        ev_name = str(getattr(ev, "event", "") or "")
        if step_name:
            ctx.progress(f"{step_name} ({ev_name})" if ev_name else step_name, STEP_TO_AGENT.get(step_name, step_name))
        else:
            ctx.check()  # cancellation / timeout / lease checks between events


def swarm_job(ctx: JobContext) -> None:
    """Loop 1 by the migration swarm (Coordinator, Workers, Verifiers) instead of the single modernizer."""
    from control.worker import GeneratorStopped
    from swarm.runner import run_swarm

    outcome = run_swarm(
        ctx.run_id,
        max_workers=ctx.payload.get("max_workers"),
        check=ctx.check,
        progress=ctx.progress,
        timeout_seconds=max(60, int(ctx.job["timeout_seconds"]) - 120),
    )
    if outcome.escalated:
        tasks = ", ".join(f"{tid} ({next(t.title for t in outcome.plan.tasks if t.id == tid)})"
                          for tid in sorted(outcome.escalated))
        raise GeneratorStopped(f"Swarm escalated {len(outcome.escalated)} task(s) for human review: {tasks}")


def swarm_rule_job(ctx: JobContext) -> bool:
    """Loop 2 for a swarm run: the swarm applies the approved rules on its own board.

    Returns False (and says why on the board) when the swarm cannot, so the single agent applies them."""
    from control.worker import GeneratorStopped
    from swarm import protocol as p
    from swarm.board import Board
    from swarm.runner import rule_round_blocker, run_rule_round, swarm_state

    store = AuditStore()
    if swarm_state(ctx.run_id, store.engine) is None:
        return False  # not a swarm run
    blocker = rule_round_blocker(ctx.run_id, store)
    if blocker:
        board = Board(ctx.run_id, store.engine)
        board.register(p.COORDINATOR)
        board.post(p.COORDINATOR, f"The swarm cannot apply the approved rules here ({blocker}); the Modernizer "
                                  f"Agent applies them instead, outside the swarm.",
                   kind="summary", payload={"fallback": "modernizer", "reason": blocker})
        return False
    outcome = run_rule_round(
        ctx.run_id,
        check=ctx.check,
        progress=ctx.progress,
        timeout_seconds=max(60, int(ctx.job["timeout_seconds"]) - 120),
    )
    if outcome.escalated:
        tasks = ", ".join(sorted(outcome.escalated))
        raise GeneratorStopped(f"Swarm rule round escalated {len(outcome.escalated)} task(s) for human review: {tasks}")
    return True


def external_job(ctx: JobContext, loop: str) -> None:
    """Loop 1 or 2 for an outside generator (River Pilot): wait for its final candidate, then replay it on the
    training cases. The worker's holdout stage, outcome decision and certificate follow as for any generator."""
    from control.external import wait_and_replay

    wait_and_replay(ctx.run_id, loop, ctx.check, lambda stage: ctx.progress(stage, "External generator"))


def build_job_handlers(pre_approval: Any | None = None, post_approval: Any | None = None) -> dict[str, Handler]:
    if pre_approval is None or post_approval is None:
        from agno_core.agents import get_runtime_db
        from agno_core.workflow import build_post_approval_workflow, build_pre_approval_workflow

        db = get_runtime_db()
        pre_approval = pre_approval or build_pre_approval_workflow(db=db)
        post_approval = post_approval or build_post_approval_workflow(db=db)

    def loop2(ctx: JobContext) -> None:
        from control.external import is_external_run

        if is_external_run(ctx.run_id):
            external_job(ctx, "loop2")
            return
        if not swarm_rule_job(ctx):
            _stream_workflow(ctx, post_approval, True, loop2_input(ctx.run_id))

    def loop1(ctx: JobContext) -> None:
        if ctx.payload.get("generator") == "swarm":
            swarm_job(ctx)
        elif ctx.payload.get("generator") == "external":
            external_job(ctx, "loop1")
        else:
            _stream_workflow(ctx, pre_approval, False, LOOP1_INPUT)

    return {
        q.LOOP1: loop1,
        q.LOOP2: loop2,
    }
