"""What a queued job does: wait for River Pilot's code, then replay it. EquivGate writes no code itself."""

from __future__ import annotations

from control import queue as q
from control.external import wait_and_replay
from control.worker import Handler, JobContext


def external_job(ctx: JobContext, loop: str) -> None:
    """Loop 1 or 2: wait for the generator's final candidate, then replay it on the training cases. The
    worker's holdout stage, outcome decision and certificate follow."""
    wait_and_replay(ctx.run_id, loop, ctx.check, lambda stage: ctx.progress(stage, "External generator"))


def build_job_handlers() -> dict[str, Handler]:
    return {q.LOOP1: lambda ctx: external_job(ctx, "loop1"), q.LOOP2: lambda ctx: external_job(ctx, "loop2")}
