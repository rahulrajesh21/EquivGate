"""EquivGate AgentOS + FastAPI server entrypoint."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any, Literal

from dotenv import load_dotenv

load_dotenv(override=True)

from agno.os import AgentOS
from agno.run import RunContext
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from agno_core.agents import build_agents, get_runtime_db
from agno_core.hooks import write_interception_hook
from agno_core.tools import commit_cutover_release
from agno_core.workflow import build_post_approval_workflow, build_pre_approval_workflow
from auth.jwt_tokens import get_jwt_verification_key, mint_demo_tokens, mint_generator_token
from auth.rbac_config import install_auth_middleware, require_scopes
from auth.route_guard import LocalNamesMiddleware, RouteGuardMiddleware
from control import queue as q
from control import runs as rs
from control import external as ext
from control import settings
from control.candidates import CandidateRegistry
from control.checks import CheckStore, projects as check_projects
from control.folder_check import FolderError
from control.gates import (
    GateError,
    apply_approval,
    approve_release,
    check_can_release,
    record_release,
)
from control.release import verify_run_certificate
from control.verification import holdout_details_visible, redact_replays
from engine import ledger, signing
from engine.project import ProjectConfigError, load_project
from engine.audit_store import AuditStore
from engine.certificate import build_cutover_certificate
from swarm.board import read_board, summarize_tasks
from swarm.launcher import LAUNCHER, LaunchError
from swarm.protocol import HARD_MAX_WORKERS, MAX_ATTEMPTS

# Fail at startup (not on first request) when the JWT secret or the signing key is missing or too weak.
get_jwt_verification_key()
signing.get_signer()


class StartRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # an unknown flag must not silently start a new run

    mode: str = "SHADOW"
    run_id: str | None = None
    # swarm: Coordinator + parallel Workers + Verifiers; external: an outside generator (River Pilot) writes the
    # code through the generator endpoints below, and the run waits for it
    generator: Literal["agent", "swarm", "external"] = "agent"
    max_workers: int | None = Field(default=None, ge=1, le=HARD_MAX_WORKERS)


class ComplianceRulingRequest(BaseModel):
    """Approval of one rule from the project's rule registry for one run."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    rule_id: str
    rationale: str


class GeneratorTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expires_hours: int = Field(default=8, ge=1, le=24)


class ModuleCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: str
    files: dict[str, str]


class SplitPackage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    modules: list[str]
    title: str = Field(default="", max_length=200)
    reason: str = Field(default="", max_length=2000)
    extra_files: dict[str, list[str]] = {}


class SplitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    packages: list[SplitPackage]


class CandidateFilesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    files: dict[str, str]


class FolderCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    folder: str = Field(min_length=1, max_length=4096)
    project: str = Field(min_length=1, max_length=255)
    entry: str | None = Field(default=None, max_length=1024)  # file.py:function; found by name when left out
    legacy: str | None = Field(default=None, max_length=1024)  # the old code's folder inside `folder`, left out whole


class RepositoryCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    folder: str = Field(min_length=1, max_length=4096)


class RuleDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a name sent along must not look accepted

    rule_id: str = Field(min_length=1, max_length=255)
    decision: Literal["APPROVED", "REJECTED"]
    reason: str = Field(default="", max_length=1000)  # filled in for the person, who can change it


class CutoverCommitRequest(BaseModel):
    run_id: str
    mode: str = "SHADOW"
    certificate_summary: str = "EquivGate Cutover Release"


custom_api = FastAPI(title="EquivGate API", version="0.1.0")
custom_api.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
install_auth_middleware(custom_api)
# Added last so it runs first: AgentOS run/write routes are internal-only.
custom_api.add_middleware(RouteGuardMiddleware)
custom_api.add_middleware(LocalNamesMiddleware)
# Prevent AgentOS.get_app() from installing a duplicate RS256 AuthMiddleware
# when JWT_VERIFICATION_KEY is set in .env; our HS256 AuthMiddleware is already installed.
import os as _os
_os.environ.pop("JWT_VERIFICATION_KEY", None)



def _gate(fn, *args: Any, **kwargs: Any) -> Any:
    """Run a server-side gate check and translate a refusal into an HTTP error."""
    try:
        return fn(*args, **kwargs)
    except GateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


def _require_dev(feature: str) -> None:
    if not settings.is_dev():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{feature} is only available in dev")


def _job_payload(claims: dict[str, Any]) -> dict[str, Any]:
    """Identity the worker passes to the generator (as workflow dependencies)."""
    return {"sub": claims.get("sub"), "role": claims.get("role"), "scopes": claims.get("scopes", [])}


def _visible_replays(store: AuditStore, run_id: str, claims: dict[str, Any]) -> list[dict[str, Any]]:
    """Replay rows with holdout details removed unless the caller may see them."""
    run = rs.RunStore(store.engine).get(run_id)
    visible = holdout_details_visible(claims, run["submitter_sub"] if run else None)
    return redact_replays(store.get_replay_runs(run_id), visible)


def _run_snapshot(run_id: str, claims: dict[str, Any], include_writes: bool = True) -> dict[str, Any]:
    store = AuditStore()
    snapshot: dict[str, Any] = {
        "run_id": run_id,
        "meta": rs.RunStore(store.engine).meta(run_id),
        "replay_runs": _visible_replays(store, run_id, claims),
        "compliance_rulings": store.get_compliance_rulings(run_id),
        "jobs": [
            {k: j[k] for k in ("id", "kind", "status", "attempts", "max_attempts", "error", "created_at")}
            for j in q.JobQueue(store.engine).for_run(run_id)
        ],
    }
    if include_writes:
        snapshot["virtual_writes"] = store.get_virtual_writes(run_id)
    return snapshot


@custom_api.get("/api/auth/demo-tokens")
def get_demo_tokens() -> dict[str, Any]:
    """Dev-only helper endpoint returning Engineer and Compliance Officer demo JWTs (404 elsewhere)."""
    _require_dev("Demo token minting")
    return mint_demo_tokens()


@custom_api.post("/api/runs/start")
def start_run(
    payload: StartRunRequest,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    """Create a run (pinning the project config and inputs) and queue Loop 1. Workers pick it up;
    this request returns immediately. Loop 2 is queued by the server when the rules the evidence
    waits on are approved, never by the client."""
    store = AuditStore()
    runs = rs.RunStore(store.engine)
    mode = payload.mode.upper()
    if mode not in {"SHADOW", "PRODUCTION"}:
        raise HTTPException(status_code=422, detail=f"Unsupported mode '{payload.mode}'")

    if load_project().folder_only:
        raise HTTPException(status_code=422, detail="This project's code is a program in another language, which a run cannot "
                                                    "build. Check the finished folder instead (scripts/check_folder.py).")

    run_id = payload.run_id or f"run-{uuid.uuid4().hex[:8]}"
    if not rs.valid_run_id(run_id):
        raise HTTPException(status_code=422, detail="run_id must be 1-64 characters of letters, digits, '.', '_' or '-'")
    with ledger.transaction(store.engine) as conn:
        created = runs.create(
            run_id, submitter_sub=str(claims.get("sub")), submitter_role=str(claims.get("role", "unknown")),
            mode=mode, conn=conn,
        )
        if not created:
            raise HTTPException(status_code=409, detail=f"Run '{run_id}' already exists; start a new run.")
        job_payload = {**_job_payload(claims), "mode": mode, "generator": payload.generator}
        if payload.max_workers:
            job_payload["max_workers"] = payload.max_workers
        timeout = {"timeout_seconds": ext.loop1_timeout()} if payload.generator == ext.GENERATOR else {}
        job_id = q.JobQueue(store.engine).enqueue(run_id, q.LOOP1, job_payload, conn=conn, **timeout)
    return {"ok": True, "run_id": run_id, "status": "RUNNING", "state": rs.CREATED, "mode": mode, "job_id": job_id,
            "generator": payload.generator}


@custom_api.post("/api/runs/{run_id}/cancel")
def cancel_run(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    """Cancel a run that is still in progress (its submitter or a compliance officer)."""
    store = AuditStore()
    runs = rs.RunStore(store.engine)
    run = runs.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Unknown run '{run_id}'")
    actor = str(claims.get("sub"))
    if actor != run["submitter_sub"] and "compliance:approve" not in set(claims.get("scopes", [])):
        raise HTTPException(status_code=403, detail="Only the run's submitter or a compliance officer can cancel it")
    if run["state"] not in rs.ACTIVE | {rs.AWAITING_APPROVAL}:
        raise HTTPException(status_code=409, detail=f"Run '{run_id}' is {run['state']} and cannot be cancelled")
    cancelled_jobs = q.JobQueue(store.engine).request_cancel(run_id)
    if q.JobQueue(store.engine).active_for_run(run_id) is None:
        # Nothing running: cancel the run now. A running job is stopped by its worker.
        try:
            runs.transition(run_id, rs.CANCELLED, actor, "cancelled on request", stage="Cancelled")
        except (rs.IllegalTransition, rs.ConcurrentUpdate) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "run_id": run_id, "jobs": cancelled_jobs, "meta": runs.meta(run_id)}


# --- an outside generator (River Pilot): see control/external.py ------------------------------------------


def _generator_for(run_id: str, claims: dict[str, Any]) -> None:
    """Generator tokens are bound to one run."""
    if claims.get("run_id") != run_id:
        raise HTTPException(status_code=403, detail="This generator token is for another run")


def _external(fn, *args: Any) -> Any:
    try:
        return fn(*args)
    except ext.ExternalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@custom_api.post("/api/runs/{run_id}/generator-token")
def create_generator_token(
    run_id: str,
    payload: GeneratorTokenRequest | None = None,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    """A token an outside generator uses for this run only (its submitter asks for it)."""
    run = rs.RunStore().get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Unknown run '{run_id}'")
    if str(claims.get("sub")) != run["submitter_sub"]:
        raise HTTPException(status_code=403, detail="Only the run's submitter can hand it to a generator")
    if not ext.is_external_run(run_id):
        raise HTTPException(status_code=409, detail=f"Run '{run_id}' was not started with generator 'external'")
    hours = (payload or GeneratorTokenRequest()).expires_hours
    return {"run_id": run_id, "role": "generator", "expires_hours": hours,
            "token": mint_generator_token(run_id, str(claims.get("sub")), hours)}


@custom_api.get("/api/runs/{run_id}/tasks")
def get_generator_tasks(run_id: str, claims: dict[str, Any] = Depends(require_scopes("generator:run"))) -> dict[str, Any]:
    """The module inventory with legacy sources and briefs, and the generator's accepted split, if any."""
    _generator_for(run_id, claims)
    return _external(ext.tasks, run_id)


@custom_api.post("/api/runs/{run_id}/split")
def propose_generator_split(
    run_id: str, payload: SplitRequest, claims: dict[str, Any] = Depends(require_scopes("generator:run")),
) -> dict[str, Any]:
    """How the generator divides the modules among its agents; EquivGate checks coverage and ownership."""
    _generator_for(run_id, claims)
    return _external(ext.propose_split, run_id, [p.model_dump() for p in payload.packages])


@custom_api.post("/api/runs/{run_id}/check-module")
def check_generator_module(
    run_id: str, payload: ModuleCheckRequest, claims: dict[str, Any] = Depends(require_scopes("generator:run")),
) -> dict[str, Any]:
    """EquivGate's verifier on one task's files (static, probe, replay), on training cases only."""
    _generator_for(run_id, claims)
    return _external(ext.check_module, run_id, payload.task, payload.files)


@custom_api.post("/api/runs/{run_id}/check-candidate")
def check_generator_candidate(
    run_id: str, payload: CandidateFilesRequest, claims: dict[str, Any] = Depends(require_scopes("generator:run")),
) -> dict[str, Any]:
    """A training replay of the whole candidate, not recorded as evidence."""
    _generator_for(run_id, claims)
    return _external(ext.check_candidate, run_id, payload.files)


@custom_api.post("/api/runs/{run_id}/candidates")
def submit_generator_candidate(
    run_id: str, payload: CandidateFilesRequest, claims: dict[str, Any] = Depends(require_scopes("generator:run")),
) -> dict[str, Any]:
    """The generator's final candidate for the current loop; the run's job takes it through the gates."""
    _generator_for(run_id, claims)
    return _external(ext.submit_final, run_id, payload.files)


@custom_api.get("/api/runs/{run_id}/progress")
def get_generator_progress(
    run_id: str, claims: dict[str, Any] = Depends(require_scopes("generator:run")),
) -> dict[str, Any]:
    """Run state and training replays for the generator; holdout cases and outputs stay hidden."""
    _generator_for(run_id, claims)
    return _external(ext.progress, run_id)


@custom_api.get("/api/runs")
def list_runs(
    limit: int = Query(30, ge=1, le=200),
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """Earlier runs, newest first, so the console can reopen one."""
    return {"runs": rs.RunStore().recent(limit)}


@custom_api.get("/api/runs/{run_id}/status")
def get_run_status(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """Return run state, jobs, replay iterations, compliance rulings, and virtual writes."""
    return _run_snapshot(run_id, claims)


@custom_api.get("/api/runs/{run_id}/stream")
async def stream_run_events(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> StreamingResponse:
    """Stream run status updates via Server-Sent Events (SSE), read from the database."""

    async def _event_gen():
        for _ in range(600):
            payload = await asyncio.to_thread(_run_snapshot, run_id, claims, False)
            yield f"data: {json.dumps(payload)}\n\n"
            if payload["meta"].get("status") in {"COMPLETED", "FAILED", "AWAITING_COMPLIANCE_APPROVAL", "UNKNOWN"}:
                break
            await asyncio.sleep(1.0)

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


@custom_api.post("/api/compliance/ruling")
def submit_compliance_ruling(
    payload: ComplianceRulingRequest,
    claims: dict[str, Any] = Depends(require_scopes("compliance:approve")),
) -> dict[str, Any]:
    """Approve a registry rule for a run awaiting approval. Loop 2 is queued once every rule the
    evidence waits on is approved (requires compliance:approve and the rule's approver role)."""
    officer_sub = str(claims.get("sub"))
    result = _gate(
        apply_approval, AuditStore(), payload.run_id, payload.rule_id, officer_sub, payload.rationale,
        _job_payload(claims), approver_role=claims.get("role"),
    )
    return {
        "ok": True,
        "ruling_id": result["ruling_id"],
        "job_id": result["job_id"],
        "pending_rules": result["pending_rules"],
        "run_id": payload.run_id,
        "rule_id": payload.rule_id,
        "officer_sub": officer_sub,
    }


@custom_api.get("/api/swarm/{run_id}/board")
def get_swarm_board(
    run_id: str,
    after: int = 0,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """The migration swarm's activity board for humans: every post and handoff, oldest first, after `after`.
    Agents never read this; each gets only the messages that tag it."""
    if rs.RunStore().get(run_id) is None:
        raise HTTPException(status_code=404, detail=f"Unknown run '{run_id}'")
    messages = read_board(run_id, after_id=max(0, after))
    everything = messages if after <= 0 else read_board(run_id, after_id=0, limit=100_000)
    plan = next((m["payload"] for m in reversed(everything) if m["kind"] == "plan"), None)
    max_attempts = int((plan or {}).get("max_attempts") or MAX_ATTEMPTS)
    return {
        "run_id": run_id,
        "messages": messages,
        "plan": (plan or {}).get("plan"),
        "max_attempts": max_attempts,
        "tasks": summarize_tasks(everything, max_attempts),
        "last_id": messages[-1]["id"] if messages else max(0, after),
    }


@custom_api.get("/api/project")
def get_project(claims: dict[str, Any] = Depends(require_scopes("replay:read"))) -> dict[str, Any]:
    """The active project: case naming, candidate contract, compared fields and the rule registry."""
    return load_project().public_summary()


@custom_api.get("/api/check-projects")
def get_check_projects(claims: dict[str, Any] = Depends(require_scopes("replay:read"))) -> dict[str, Any]:
    """The installed projects a finished folder can be checked against."""
    return {"projects": check_projects()}


@custom_api.post("/api/checks")
def start_folder_check(
    payload: FolderCheckRequest,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    """Judge a finished folder on this computer, whoever wrote it (dev only: it reads a path the caller names)."""
    _require_dev("Checking a folder")
    try:
        return CheckStore().start(payload.folder.strip(), payload.project, (payload.entry or "").strip() or None,
                                  (payload.legacy or "").strip() or None, str(claims.get("sub")))
    except FolderError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@custom_api.post("/api/checks/repository")
def start_repository_check(
    payload: RepositoryCheckRequest,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    """Judge the repository a folder is in, by the settings on its default branch. ``check`` is null when it has none."""
    _require_dev("Checking a folder")
    try:
        return {"check": CheckStore().start_repository(payload.folder.strip(), str(claims.get("sub")))}
    except (FolderError, ProjectConfigError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@custom_api.get("/api/checks")
def list_folder_checks(
    limit: int = Query(30, ge=1, le=200),
    folder: str | None = Query(None, max_length=4096),
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    return {"checks": CheckStore().recent(limit, folder)}


@custom_api.get("/api/checks/{check_id}")
def get_folder_check(
    check_id: str,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """One check. The result has training differences, and only counts for the hidden cases."""
    check = CheckStore().get(check_id)
    if check is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown check {check_id}")
    return check


@custom_api.get("/api/checks/{check_id}/apps")
def get_check_apps(
    check_id: str,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """Whether the checked folder has a web app, and where the legacy and the modernized one run now."""
    return _gate(CheckStore().apps, check_id)


@custom_api.post("/api/checks/{check_id}/apps")
def start_check_apps(
    check_id: str,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    """Run the legacy and the modernized web app on this computer, each on its own copy of the starting database."""
    _require_dev("Running a folder's web app")
    return _gate(CheckStore().start_apps, check_id)


@custom_api.post("/api/checks/{check_id}/apps/stop")
def stop_check_apps(
    check_id: str,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    _require_dev("Running a folder's web app")
    return _gate(CheckStore().stop_apps, check_id)


@custom_api.post("/api/checks/{check_id}/rule")
def decide_check_rule(
    check_id: str,
    payload: RuleDecisionRequest,
    claims: dict[str, Any] = Depends(require_scopes("compliance:approve")),
) -> dict[str, Any]:
    """Open a window on this Mac that asks a person to approve or reject a rule, and wait for the answer. The request
    cannot answer for them."""
    _require_dev("Deciding a rule on this computer")
    return _gate(CheckStore().decide_rule, check_id, payload.rule_id, payload.decision, claims.get("role"),
                 payload.reason)


@custom_api.post("/api/cutover/commit")
def commit_cutover(
    payload: CutoverCommitRequest,
    claims: dict[str, Any] = Depends(require_scopes("cutover:commit")),
) -> dict[str, Any]:
    """Release through write_interception_hook: SHADOW needs a certified run, PRODUCTION a shadow release first."""
    mode = payload.mode.upper()
    store = AuditStore()
    actor = str(claims.get("sub"))
    # Release controller: verifies the signed certificate, the ledger and the stored code first.
    verified = _gate(check_can_release, store, payload.run_id, mode, actor)
    # Claim the state change first: the version check lets only one release through.
    _gate(record_release, store, payload.run_id, mode, actor)
    ctx = RunContext(
        run_id=payload.run_id,
        session_id=payload.run_id,
        user_id=actor,
        session_state={"run_id": payload.run_id, "mode": mode},
        dependencies={"scopes": claims.get("scopes", []), "role": claims.get("role"), "sub": claims.get("sub")},
    )
    try:
        raw = write_interception_hook(
            run_context=ctx,
            function_name="commit_cutover_release",
            function_call=lambda **kw: commit_cutover_release.entrypoint(run_context=ctx, **kw),
            arguments={
                "certificate_summary": payload.certificate_summary,
                "certificate_sha256": verified["certificate_sha256"],
                "candidate_sha256": verified["candidate_sha256"],
            },
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return json.loads(raw) if isinstance(raw, str) else {"ok": True, "result": raw}


@custom_api.get("/api/audit/ledger")
def get_audit_ledger(
    run_id: str | None = None,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """Return virtual_write_ledger, compliance_rulings, replay_runs and state transitions."""
    store = AuditStore()
    if run_id:
        return {
            "run_id": run_id,
            "replay_runs": _visible_replays(store, run_id, claims),
            "virtual_write_ledger": store.get_virtual_writes(run_id),
            "compliance_rulings": store.get_compliance_rulings(run_id),
            "transitions": rs.RunStore(store.engine).transitions(run_id),
        }
    return {"ok": True, "message": "Provide ?run_id=<id> to filter audit records."}


@custom_api.get("/api/certificate/{run_id}")
def get_certificate(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """The signed certificate (with a fresh release-controller verification), or an unsigned preview."""
    store = AuditStore()
    document = build_cutover_certificate(run_id=run_id, audit_store=store)
    document["verification"] = (
        verify_run_certificate(store.engine, run_id) if document["json"].get("signature") else None
    )
    document["release_log"] = store.get_virtual_writes(run_id)
    return document


@custom_api.get("/api/certificates/public-key")
def get_signing_public_key() -> dict[str, Any]:
    """Public half of the certificate signing key, so anyone can verify a certificate offline."""
    signer = signing.get_signer()
    return {"algorithm": "Ed25519", "key_id": signer.key_id, "public_key_b64": signer.public_key_b64}


@custom_api.post("/api/releases/{run_id}/approve")
def approve_production_release(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("cutover:commit")),
) -> dict[str, Any]:
    """Second approval for a production release, bound to the run's current certificate hash."""
    result = _gate(approve_release, AuditStore(), run_id, str(claims.get("sub")))
    return {"ok": True, "run_id": run_id, **result}


@custom_api.get("/api/ledger")
def get_ledger_entries(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """The run's hash-chained evidence entries."""
    entries = ledger.entries(AuditStore().engine, run_id=run_id)
    return {"run_id": run_id, "entries": [{k: v for k, v in e.items() if k != "payload_json"} for e in entries]}


@custom_api.get("/api/ledger/verify")
def verify_ledger(
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """Recompute the whole evidence chain from genesis."""
    engine = AuditStore().engine
    return {**ledger.verify_chain(engine), "head": ledger.head(engine)}


@custom_api.get("/api/workspace/modern-code")
def get_modern_code(
    run_id: str | None = None,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """Return the run's latest candidate (by hash) for the DiffInspector code tab: every module,
    with `code` holding the entry module."""
    empty = {"exists": False, "run_id": run_id, "code": "", "line_count": 0, "sha256": None, "seq": 0,
             "entry": None, "files": []}
    if not run_id:
        return empty
    registry = CandidateRegistry()
    latest = registry.latest(run_id)
    if latest is None:
        return empty
    files = registry.files(latest["sha256"])
    entry = registry.manifest(latest["sha256"])["entry"]["path"]
    return {
        "exists": True,
        "run_id": run_id,
        "path": f"candidates/{run_id}/{latest['seq']}",
        "sha256": latest["sha256"],
        "seq": latest["seq"],
        "entry": entry,
        "code": files.get(entry, ""),
        "line_count": sum(len(code.splitlines()) for code in files.values()),
        "files": [{"path": path, "code": code, "line_count": len(code.splitlines())} for path, code in files.items()],
    }


def _known_run(run_id: str) -> None:
    if rs.RunStore().get(run_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown run {run_id}")


@custom_api.get("/api/workspace/{run_id}/app")
def get_workspace_app(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """Whether the run's workspace holds a web app that can run side by side with the legacy one, and if it runs."""
    _known_run(run_id)
    return {**LAUNCHER.available(load_project(), run_id), "dev": settings.is_dev(), "launch": LAUNCHER.status(run_id)}


@custom_api.post("/api/workspace/{run_id}/app/start")
def start_workspace_app(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    """Start the migrated app from the run workspace and the legacy app, each on a copy of the baseline DB (dev only)."""
    _require_dev("Running the workspace app")
    _known_run(run_id)
    try:
        return {"launch": LAUNCHER.start(load_project(), run_id)}
    except LaunchError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@custom_api.post("/api/workspace/{run_id}/app/stop")
def stop_workspace_app(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    _require_dev("Running the workspace app")
    return {"stopped": LAUNCHER.stop(run_id)}


@custom_api.post("/api/runs/reset")
def reset_demo(
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    """Wipe all runs, jobs, candidates and evidence for a fresh demo (dev only)."""
    _require_dev("Demo reset")
    from scripts.reset_demo import reset_demo_state

    return {"ok": True, "message": "Demo state reset.", "summary": reset_demo_state()}


runtime_db = get_runtime_db()
agents_map = build_agents(db=runtime_db)
pre_approval_workflow = build_pre_approval_workflow(db=runtime_db)
post_approval_workflow = build_post_approval_workflow(db=runtime_db)

agent_os = AgentOS(
    id="equivgate-os",
    name="EquivGate OS",
    description="Legacy-to-Modern Behavioral Equivalence Engine",
    db=runtime_db,
    base_app=custom_api,
    agents=list(agents_map.values()),
    workflows=[pre_approval_workflow, post_approval_workflow],
    tracing=True,
    mcp_server=settings.mcp_enabled(),
    telemetry=False,
)

app = agent_os.get_app()

if __name__ == "__main__":
    import threading

    import uvicorn

    from agno_core.jobs import build_job_handlers
    from control.worker import start_worker_threads

    worker_count = settings.embedded_workers()
    stop_workers = threading.Event()
    if worker_count:
        # Dev convenience: one command runs API + workers. Deployed setups run `python -m control.worker`.
        start_worker_threads(build_job_handlers(pre_approval_workflow, post_approval_workflow), worker_count, stop_workers)
    try:
        uvicorn.run("app:app", host=settings.bind_host(), port=settings.bind_port(), reload=False)
    finally:
        stop_workers.set()
