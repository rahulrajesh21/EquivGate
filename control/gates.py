"""Server-side gates. Every approval, Loop 2 start and release is checked here against the run's
state and the evidence in the database; nothing the client sends (flags, mode, UI state) can
skip a gate. Each ``apply_*`` performs the check, the evidence write, the state transition and
any follow-up job in one transaction, so a crash can never leave half a step behind.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import insert, select

from control import db
from control import queue as q
from control import runs as rs
from control.release import verify_run_certificate
from engine import ledger
from engine.audit_store import AuditStore


ENFORCE_30D = "ENFORCE_2026_30D"
ALLOWED_DECISIONS = {ENFORCE_30D}
RELEASE_MODES = {"SHADOW", "PRODUCTION"}


class GateError(Exception):
    """A gate refused the step. status_code maps directly to the HTTP response."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _require_run(store: AuditStore, run_id: str, conn: Any = None) -> dict[str, Any]:
    run = rs.RunStore(store.engine).get(run_id, conn=conn)
    if run is None:
        raise GateError(404, f"Unknown run '{run_id}'. Runs must be started through POST /api/runs/start.")
    return run


def _latest_replay(store: AuditStore, run_id: str) -> dict[str, Any] | None:
    runs = store.get_replay_runs(run_id)
    return runs[-1] if runs else None


def has_enforce_ruling(store: AuditStore, run_id: str) -> bool:
    return any(r["decision"] == ENFORCE_30D for r in store.get_compliance_rulings(run_id))


def is_awaiting_approval(replay: dict[str, Any] | None) -> bool:
    """Loop 1 finished cleanly except for differences that need a compliance ruling."""
    return bool(
        replay
        and replay["status"] != "SANDBOX_ERROR"
        and int(replay["migration_bug_count"]) == 0
        and int(replay["db_row_mismatch_count"]) == 0
        and int(replay["regulatory_conflict_count"]) > 0
    )


def _require_state(run: dict[str, Any], allowed: set[str], action: str) -> None:
    if run["state"] not in allowed:
        raise GateError(
            409, f"Run '{run['run_id']}' is {run['state']}; {action} needs it to be {' or '.join(sorted(allowed))}."
        )


# -- approval --------------------------------------------------------------------------------


def check_can_approve(store: AuditStore, run_id: str, decision: str, approver_sub: str, rationale: str) -> dict[str, Any]:
    """A ruling needs a run awaiting approval (by state and by evidence), and an approver who did not submit it."""
    if decision not in ALLOWED_DECISIONS:
        raise GateError(422, f"Unsupported decision '{decision}'. Allowed: {sorted(ALLOWED_DECISIONS)}")
    if not rationale.strip():
        raise GateError(422, "A rationale is required for every compliance ruling.")
    run = _require_run(store, run_id)
    if run["submitter_sub"] == approver_sub:
        raise GateError(403, "Separation of duties: the submitter of a run cannot approve it.")
    if has_enforce_ruling(store, run_id):
        raise GateError(409, f"Run '{run_id}' already has an {ENFORCE_30D} ruling.")
    _require_state(run, {rs.AWAITING_APPROVAL}, "approval")
    if not is_awaiting_approval(_latest_replay(store, run_id)):
        raise GateError(
            409,
            f"Run '{run_id}' evidence does not support approval: the latest replay must have zero migration bugs, "
            "zero DB row differences and at least one regulatory conflict.",
        )
    return run


def apply_approval(
    store: AuditStore, run_id: str, decision: str, approver_sub: str, rationale: str, job_payload: dict[str, Any]
) -> dict[str, Any]:
    """Record the ruling, move the run to APPROVED and queue Loop 2, atomically."""
    run = check_can_approve(store, run_id, decision, approver_sub, rationale)
    runs, queue = rs.RunStore(store.engine), q.JobQueue(store.engine)
    try:
        with ledger.transaction(store.engine) as conn:
            ruling_id = store.record_compliance_ruling(run_id, decision, approver_sub, rationale, conn=conn)
            runs.transition(
                run_id, rs.APPROVED, approver_sub, f"{decision} approved", expected_from={rs.AWAITING_APPROVAL},
                conn=conn, stage="Approved: queued Loop 2",
            )
            job_id = queue.enqueue(run_id, q.LOOP2, {**job_payload, "mode": run["mode"]}, conn=conn)
    except (rs.IllegalTransition, rs.ConcurrentUpdate, q.DuplicateActiveJob) as exc:
        raise GateError(409, f"Run '{run_id}' changed while approving: {exc}") from exc
    return {"ruling_id": ruling_id, "job_id": job_id}


# -- Loop 2 ----------------------------------------------------------------------------------


def check_can_start_post_approval(store: AuditStore, run_id: str | None) -> dict[str, Any]:
    """Loop 2 runs only for an existing run that has an approved ruling and is past approval."""
    if not run_id:
        raise GateError(422, "run_id is required to continue a run after approval.")
    run = _require_run(store, run_id)
    if not has_enforce_ruling(store, run_id):
        raise GateError(403, f"Run '{run_id}' has no approved {ENFORCE_30D} ruling; Loop 2 cannot start.")
    _require_state(run, {rs.APPROVED, rs.VERIFYING}, "Loop 2")
    return run


# -- release ---------------------------------------------------------------------------------


def _verified_certificate(store: AuditStore, run_id: str) -> dict[str, Any]:
    result = verify_run_certificate(store.engine, run_id)
    if not result["ok"]:
        raise GateError(409, "Release controller refused: " + "; ".join(result["problems"]))
    return result


def release_approvals(store: AuditStore, run_id: str, certificate_sha256: str) -> list[dict[str, Any]]:
    t = db.release_approvals
    with store.engine.connect() as conn:
        rows = conn.execute(
            select(t).where(t.c.run_id == run_id, t.c.certificate_sha256 == certificate_sha256).order_by(t.c.id)
        )
        return [dict(r._mapping) for r in rows]


def check_can_release(store: AuditStore, run_id: str, mode: str, actor_sub: str) -> dict[str, Any]:
    """SHADOW needs a certified run. PRODUCTION needs a shadow release first, a committer other than the
    submitter, and a release approval for this exact certificate from a third person. Both modes need
    the release controller to verify the signed certificate against the ledger and the stored code."""
    if mode not in RELEASE_MODES:
        raise GateError(422, f"Unsupported mode '{mode}'. Allowed: {sorted(RELEASE_MODES)}")
    run = _require_run(store, run_id)
    if mode == "SHADOW":
        _require_state(run, {rs.CERTIFIED, rs.SHADOW_RELEASED}, "a shadow release")
    else:
        _require_state(run, {rs.SHADOW_RELEASED}, "a production release")
        if run["submitter_sub"] == actor_sub:
            raise GateError(403, "Separation of duties: the submitter of a run cannot release it to production.")
    verified = _verified_certificate(store, run_id)
    if mode == "PRODUCTION":
        approvers = {
            a["approver_sub"] for a in release_approvals(store, run_id, verified["certificate_sha256"])
        } - {actor_sub, run["submitter_sub"]}
        if not approvers:
            raise GateError(
                403,
                "Production release needs a second approval of this certificate "
                "(POST /api/releases/{run_id}/approve) by someone other than the submitter and the committer.",
            )
    return verified


def approve_release(store: AuditStore, run_id: str, approver_sub: str) -> dict[str, Any]:
    """Record a production-release approval bound to the current certificate hash."""
    run = _require_run(store, run_id)
    _require_state(run, {rs.SHADOW_RELEASED}, "a release approval")
    if run["submitter_sub"] == approver_sub:
        raise GateError(403, "Separation of duties: the submitter of a run cannot approve its release.")
    verified = _verified_certificate(store, run_id)
    cert_sha = verified["certificate_sha256"]
    if any(a["approver_sub"] == approver_sub for a in release_approvals(store, run_id, cert_sha)):
        raise GateError(409, "You have already approved this certificate.")
    with ledger.transaction(store.engine) as conn:
        approval_id = int(
            conn.execute(
                insert(db.release_approvals).values(
                    run_id=run_id, certificate_sha256=cert_sha, approver_sub=approver_sub,
                    ts=datetime.now(timezone.utc).isoformat(),
                )
            ).inserted_primary_key[0]
        )
        ledger.append(
            conn, run_id, "RELEASE_APPROVED", approver_sub,
            {"approval_id": approval_id, "certificate_sha256": cert_sha, "candidate_sha256": verified["candidate_sha256"]},
        )
    return {"approval_id": approval_id, "certificate_sha256": cert_sha}


def record_release(store: AuditStore, run_id: str, mode: str, actor_sub: str) -> None:
    """Advance the run before the release write; the version check lets only one release through."""
    runs = rs.RunStore(store.engine)
    target = rs.SHADOW_RELEASED if mode == "SHADOW" else rs.RELEASED
    run = runs.get(run_id)
    if run is None or run["state"] == target:
        return  # repeated shadow releases are allowed and change nothing
    try:
        runs.transition(run_id, target, actor_sub, f"{mode} release", stage=f"{mode.title()} release")
    except (rs.IllegalTransition, rs.ConcurrentUpdate) as exc:
        raise GateError(409, str(exc)) from exc
