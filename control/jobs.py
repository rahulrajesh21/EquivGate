"""What a queued job does: wait for River Pilot's code, then replay it. EquivGate writes no code itself."""

from __future__ import annotations

from control import queue as q
from control.external import final_for_loop
from control.verification import replay_latest_candidate
from control.worker import Handler, JobContext
from engine.audit_store import AuditStore

LOOK_AGAIN_SECONDS = 5.0  # a submission wakes the job at once; this is for one that came while the job was looking


def external_job(ctx: JobContext, loop: str) -> None:
    """Loop 1 or 2: wait for the generator's final candidate, then replay it on the training cases. The
    worker's holdout stage, outcome decision and certificate follow."""
    store, approved = AuditStore(), loop == "loop2"
    if final_for_loop(store, ctx.run_id, loop) is None:
        ctx.progress("Waiting for the external generator's candidate" + (" (approved rules)" if approved else ""), "External generator")
        ctx.wait(LOOK_AGAIN_SECONDS)
    ctx.progress("Post-Approval Replay" if approved else "Forked Replay Verification", "External generator")
    replay_latest_candidate(ctx.run_id, approved, store=store)


def build_job_handlers() -> dict[str, Handler]:
    return {q.LOOP1: lambda ctx: external_job(ctx, "loop1"), q.LOOP2: lambda ctx: external_job(ctx, "loop2")}
