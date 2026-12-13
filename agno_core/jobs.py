"""Job handlers that run the Agno workflows as one candidate generator behind the queue."""

from __future__ import annotations

from typing import Any

from control import queue as q
from control.worker import Handler, JobContext


STEP_TO_AGENT: dict[str, str] = {
    "Legacy Archaeology": "Legacy Archaeologist",
    "Regulatory Audit": "Regulatory Auditor",
    "Phase 1: Discovery & Regulatory Audit": "Legacy Archaeologist + Regulatory Auditor",
    "Modernize Code": "Modernizer Agent",
    "Patch 30d Ruling": "Modernizer Agent",
    "Forked Replay Verification": "Deterministic Replay Engine",
    "Post-Approval Replay": "Deterministic Replay Engine",
}

LOOP1_INPUT = "Run EquivGate Phase 1 discovery and Loop 1 modernization (keep 15-day statutory cutoff)."
LOOP2_INPUT = (
    "COMPLIANCE RULING ENFORCE_2026_30D APPROVED by Compliance Officer. Call read_modern_module(), "
    "patch the candidate so the default filing window is 30 days (filing_lag_days > 30 returns "
    "LATE_FILING_30D instead of LATE_FILING_15D) without requiring any environment variable, and "
    "submit it via write_modern_module(python_code=...)."
)


def _stream_workflow(ctx: JobContext, workflow: Any, enforce_30d: bool, message: str) -> None:
    payload = ctx.payload
    events = workflow.run(
        input=message,
        session_id=f"{ctx.run_id}-post" if enforce_30d else ctx.run_id,
        session_state={
            "run_id": ctx.run_id,
            "mode": payload.get("mode", "SHADOW"),
            "enforce_30d_ruling": enforce_30d,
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


def build_job_handlers(pre_approval: Any | None = None, post_approval: Any | None = None) -> dict[str, Handler]:
    if pre_approval is None or post_approval is None:
        from agno_core.agents import get_runtime_db
        from agno_core.workflow import build_post_approval_workflow, build_pre_approval_workflow

        db = get_runtime_db()
        pre_approval = pre_approval or build_pre_approval_workflow(db=db)
        post_approval = post_approval or build_post_approval_workflow(db=db)

    return {
        q.LOOP1: lambda ctx: _stream_workflow(ctx, pre_approval, False, LOOP1_INPUT),
        q.LOOP2: lambda ctx: _stream_workflow(ctx, post_approval, True, LOOP2_INPUT),
    }
