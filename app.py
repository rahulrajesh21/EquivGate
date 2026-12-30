"""EquivGate's server: the API River Pilot, the console and the command line talk to."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from dotenv import load_dotenv

load_dotenv(override=True)

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from auth.jwt_tokens import get_jwt_verification_key, mint_demo_tokens, mint_generator_token, mint_mapper_token
from auth.rbac_config import install_auth_middleware, require_scopes
from auth.route_guard import LocalNamesMiddleware, RouteGuardMiddleware
from control import queue as q
from control import runs as rs
from control import external as ext
from control import mappings
from control import run_app
from control import settings
from control.candidates import CandidateRegistry
from control.checks import CheckStore, projects as check_projects
from control.cutover import commit_release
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
from module_check.mapping import MappingError

# Fail at startup (not on first request) when the JWT secret or the signing key is missing or too weak.
get_jwt_verification_key()
signing.get_signer()


class StartRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # an unknown flag must not silently start a new run

    mode: str = "SHADOW"
    run_id: str | None = None
    # Who writes the code: always an outside generator (River Pilot), through the generator endpoints below
    generator: Literal["external"] = "external"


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


class MappingJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    folder: str = Field(min_length=1, max_length=4096)
    project: str | None = Field(default=None, max_length=255)  # else the repository's settings name it


class MappingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mappings: list[Any] = Field(max_length=2000)


class RuleDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a name sent along must not look accepted

    rule_id: str = Field(min_length=1, max_length=255)
    decision: Literal["APPROVED", "REJECTED"]
    reason: str = Field(default="", max_length=1000)  # filled in for the person, who can change it


class CutoverCommitRequest(BaseModel):
    run_id: str
    mode: str = "SHADOW"
    certificate_summary: str = "EquivGate Cutover Release"


app = FastAPI(title="EquivGate API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
install_auth_middleware(app)
# Added last so they run first: only /api/ may change state, and only under this machine's own names.
app.add_middleware(RouteGuardMiddleware)
app.add_middleware(LocalNamesMiddleware)
# Read above, once: the programs a check starts must not inherit the signing secret.
os.environ.pop("JWT_VERIFICATION_KEY", None)



def _gate(fn, *args: Any, **kwargs: Any) -> Any:
    """Run a server-side gate check and translate a refusal into an HTTP error."""
    try:
        return fn(*args, **kwargs)
    except GateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


def _require_dev(feature: str) -> None:
    if not settings.is_dev():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{feature} is only available in dev")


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


STARTED_AT = datetime.now(timezone.utc)


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "instantiated_at": STARTED_AT}


@app.get("/api/auth/demo-tokens")
def get_demo_tokens() -> dict[str, Any]:
    """Dev-only helper endpoint returning Engineer and Compliance Officer demo JWTs (404 elsewhere)."""
    _require_dev("Demo token minting")
    return mint_demo_tokens()


@app.post("/api/runs/start")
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
        job_id = q.JobQueue(store.engine).enqueue(run_id, q.LOOP1, {"generator": payload.generator}, conn=conn,
                                                 timeout_seconds=ext.loop1_timeout())
    return {"ok": True, "run_id": run_id, "status": "RUNNING", "state": rs.CREATED, "mode": mode, "job_id": job_id,
            "generator": payload.generator}


@app.post("/api/runs/{run_id}/cancel")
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


@app.post("/api/runs/{run_id}/generator-token")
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
    hours = (payload or GeneratorTokenRequest()).expires_hours
    return {"run_id": run_id, "role": "generator", "expires_hours": hours,
            "token": mint_generator_token(run_id, str(claims.get("sub")), hours)}


@app.get("/api/runs/{run_id}/tasks")
def get_generator_tasks(run_id: str, claims: dict[str, Any] = Depends(require_scopes("generator:run"))) -> dict[str, Any]:
    """The module inventory with legacy sources and briefs, and the generator's accepted split, if any."""
    _generator_for(run_id, claims)
    return _external(ext.tasks, run_id)


@app.post("/api/runs/{run_id}/split")
def propose_generator_split(
    run_id: str, payload: SplitRequest, claims: dict[str, Any] = Depends(require_scopes("generator:run")),
) -> dict[str, Any]:
    """How the generator divides the modules among its agents; EquivGate checks coverage and ownership."""
    _generator_for(run_id, claims)
    return _external(ext.propose_split, run_id, [p.model_dump() for p in payload.packages])


@app.post("/api/runs/{run_id}/check-module")
def check_generator_module(
    run_id: str, payload: ModuleCheckRequest, claims: dict[str, Any] = Depends(require_scopes("generator:run")),
) -> dict[str, Any]:
    """EquivGate's verifier on one task's files (static, probe, replay), on training cases only."""
    _generator_for(run_id, claims)
    return _external(ext.check_module, run_id, payload.task, payload.files)


@app.post("/api/runs/{run_id}/check-candidate")
def check_generator_candidate(
    run_id: str, payload: CandidateFilesRequest, claims: dict[str, Any] = Depends(require_scopes("generator:run")),
) -> dict[str, Any]:
    """A training replay of the whole candidate, not recorded as evidence."""
    _generator_for(run_id, claims)
    return _external(ext.check_candidate, run_id, payload.files)


@app.post("/api/runs/{run_id}/candidates")
def submit_generator_candidate(
    run_id: str, payload: CandidateFilesRequest, claims: dict[str, Any] = Depends(require_scopes("generator:run")),
) -> dict[str, Any]:
    """The generator's final candidate for the current loop; the run's job takes it through the gates."""
    _generator_for(run_id, claims)
    return _external(ext.submit_final, run_id, payload.files)


@app.get("/api/runs/{run_id}/progress")
def get_generator_progress(
    run_id: str, claims: dict[str, Any] = Depends(require_scopes("generator:run")),
) -> dict[str, Any]:
    """Run state and training replays for the generator; holdout cases and outputs stay hidden."""
    _generator_for(run_id, claims)
    return _external(ext.progress, run_id)


@app.get("/api/runs")
def list_runs(
    limit: int = Query(30, ge=1, le=200),
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """Earlier runs, newest first, so the console can reopen one."""
    return {"runs": rs.RunStore().recent(limit)}


@app.get("/api/runs/{run_id}/status")
def get_run_status(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """Return run state, jobs, replay iterations, compliance rulings, and virtual writes."""
    return _run_snapshot(run_id, claims)


@app.get("/api/runs/{run_id}/stream")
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


@app.post("/api/compliance/ruling")
def submit_compliance_ruling(
    payload: ComplianceRulingRequest,
    claims: dict[str, Any] = Depends(require_scopes("compliance:approve")),
) -> dict[str, Any]:
    """Approve a registry rule for a run awaiting approval. Loop 2 is queued once every rule the
    evidence waits on is approved (requires compliance:approve and the rule's approver role)."""
    officer_sub = str(claims.get("sub"))
    result = _gate(
        apply_approval, AuditStore(), payload.run_id, payload.rule_id, officer_sub, payload.rationale,
        approver_role=claims.get("role"),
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


@app.get("/api/project")
def get_project(claims: dict[str, Any] = Depends(require_scopes("replay:read"))) -> dict[str, Any]:
    """The active project: case naming, candidate contract, compared fields and the rule registry."""
    return load_project().public_summary()


@app.get("/api/check-projects")
def get_check_projects(claims: dict[str, Any] = Depends(require_scopes("replay:read"))) -> dict[str, Any]:
    """The installed projects a finished folder can be checked against."""
    return {"projects": check_projects()}


@app.post("/api/checks")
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


@app.post("/api/checks/repository")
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


@app.get("/api/checks")
def list_folder_checks(
    limit: int = Query(30, ge=1, le=200),
    folder: str | None = Query(None, max_length=4096),
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    return {"checks": CheckStore().recent(limit, folder)}


@app.get("/api/checks/{check_id}")
def get_folder_check(
    check_id: str,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """One check. The result has training differences, and only counts for the hidden cases."""
    check = CheckStore().get(check_id)
    if check is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown check {check_id}")
    return check


@app.get("/api/checks/{check_id}/apps")
def get_check_apps(
    check_id: str,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """Whether the checked folder has a web app, and where the legacy and the modernized one run now."""
    return _gate(CheckStore().apps, check_id)


@app.post("/api/checks/{check_id}/apps")
def start_check_apps(
    check_id: str,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    """Run the legacy and the modernized web app on this computer, each on its own copy of the starting database."""
    _require_dev("Running a folder's web app")
    return _gate(CheckStore().start_apps, check_id)


@app.post("/api/checks/{check_id}/apps/stop")
def stop_check_apps(
    check_id: str,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    _require_dev("Running a folder's web app")
    return _gate(CheckStore().stop_apps, check_id)


@app.post("/api/checks/{check_id}/rule")
def decide_check_rule(
    check_id: str,
    payload: RuleDecisionRequest,
    claims: dict[str, Any] = Depends(require_scopes("compliance:approve")),
) -> dict[str, Any]:
    """Open a window on this computer that asks a person to approve or reject a rule, and wait for the answer. The request
    cannot answer for them."""
    _require_dev("Deciding a rule on this computer")
    return _gate(CheckStore().decide_rule, check_id, payload.rule_id, payload.decision, claims.get("role"),
                 payload.reason)


# --- single functions through a mapping that an agent writes: see control/mappings.py ----------------------


def _mapper_for(mapping_id: str, claims: dict[str, Any]) -> None:
    """Mapper tokens are bound to one job."""
    if claims.get("mapping_id") != mapping_id:
        raise HTTPException(status_code=403, detail="This mapper token is for another job")


@app.post("/api/mappings")
def start_mapping(payload: MappingJobRequest, claims: dict[str, Any] = Depends(require_scopes("workflows:run"))) -> dict[str, Any]:
    """Prepare a mapping job for a folder of new code: the agent's task, and a token for this job only (dev only)."""
    _require_dev("Mapping a folder")
    try:
        job = _gate(mappings.start, payload.folder.strip(), (payload.project or "").strip() or None, str(claims.get("sub")))
    except (FolderError, ProjectConfigError, MappingError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {**job, "token": mint_mapper_token(job["mapping_id"], str(claims.get("sub")))}


@app.get("/api/mappings/{mapping_id}")
def get_mapping(mapping_id: str, claims: dict[str, Any] = Depends(require_scopes("replay:read"))) -> dict[str, Any]:
    """The job, its locked mapping and what the check found. Not for the agent that wrote the mapping."""
    return _gate(mappings.get, mapping_id)


@app.get("/api/mappings/{mapping_id}/file")
def open_mapping_file(
    mapping_id: str,
    code: Literal["old", "new"],
    path: str = Query(max_length=1024),
    start: int = Query(0, ge=0),
    claims: dict[str, Any] = Depends(require_scopes("mapping:write")),
) -> dict[str, Any]:
    """The agent's open_file: a file that EquivGate chose for this job."""
    _mapper_for(mapping_id, claims)
    return _gate(mappings.open_file, mapping_id, code, path, start)


@app.post("/api/mappings/{mapping_id}/mapping")
def write_mapping(
    mapping_id: str, payload: MappingRequest, claims: dict[str, Any] = Depends(require_scopes("mapping:write")),
) -> dict[str, Any]:
    """The agent's write_mapping: refused with the reason, or locked and then tested."""
    _mapper_for(mapping_id, claims)
    return _gate(mappings.submit, mapping_id, payload.mappings)


@app.post("/api/mappings/{mapping_id}/again")
def test_mapping_again(mapping_id: str, claims: dict[str, Any] = Depends(require_scopes("workflows:run"))) -> dict[str, bool]:
    """Test the folder's code as it is now with the locked mapping. ``testing`` is false when nothing changed (dev only)."""
    _require_dev("Mapping a folder")
    try:
        return _gate(mappings.again, mapping_id)
    except (FolderError, ProjectConfigError, MappingError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/cutover/commit")
def commit_cutover(
    payload: CutoverCommitRequest,
    claims: dict[str, Any] = Depends(require_scopes("cutover:commit")),
) -> dict[str, Any]:
    """SHADOW needs a certified run, PRODUCTION a shadow release first."""
    mode = payload.mode.upper()
    store = AuditStore()
    actor = str(claims.get("sub"))
    # Release controller: verifies the signed certificate, the ledger and the stored code first.
    verified = _gate(check_can_release, store, payload.run_id, mode, actor)
    # Claim the state change first: the version check lets only one release through.
    _gate(record_release, store, payload.run_id, mode, actor)
    try:
        return commit_release(store, payload.run_id, mode, claims, certificate_summary=payload.certificate_summary,
                              certificate_sha256=verified["certificate_sha256"],
                              candidate_sha256=verified["candidate_sha256"])
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@app.get("/api/certificate/{run_id}")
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


@app.get("/api/certificates/public-key")
def get_signing_public_key() -> dict[str, Any]:
    """Public half of the certificate signing key, so anyone can verify a certificate offline."""
    signer = signing.get_signer()
    return {"algorithm": "Ed25519", "key_id": signer.key_id, "public_key_b64": signer.public_key_b64}


@app.post("/api/releases/{run_id}/approve")
def approve_production_release(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("cutover:commit")),
) -> dict[str, Any]:
    """Second approval for a production release, bound to the run's current certificate hash."""
    result = _gate(approve_release, AuditStore(), run_id, str(claims.get("sub")))
    return {"ok": True, "run_id": run_id, **result}


@app.get("/api/ledger")
def get_ledger_entries(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """The run's hash-chained evidence entries."""
    entries = ledger.entries(AuditStore().engine, run_id=run_id)
    return {"run_id": run_id, "entries": [{k: v for k, v in e.items() if k != "payload_json"} for e in entries]}


@app.get("/api/ledger/verify")
def verify_ledger(
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """Recompute the whole evidence chain from genesis."""
    engine = AuditStore().engine
    return {**ledger.verify_chain(engine), "head": ledger.head(engine)}


@app.get("/api/workspace/modern-code")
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


@app.get("/api/workspace/{run_id}/app")
def get_workspace_app(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("replay:read")),
) -> dict[str, Any]:
    """Whether the run's code has a web app that can run side by side with the legacy one, and if it runs."""
    _known_run(run_id)
    return {**run_app.status(run_id), "dev": settings.is_dev()}


@app.post("/api/workspace/{run_id}/app/start")
def start_workspace_app(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    """Start the run's migrated app in the sandbox and the legacy app, each on a copy of the baseline DB (dev only)."""
    _require_dev("Running the workspace app")
    _known_run(run_id)
    return {**_gate(run_app.start, run_id), "dev": True}


@app.post("/api/workspace/{run_id}/app/stop")
def stop_workspace_app(
    run_id: str,
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    _require_dev("Running the workspace app")
    run_app.stop(run_id)
    return {"stopped": True}


@app.post("/api/runs/reset")
def reset_demo(
    claims: dict[str, Any] = Depends(require_scopes("workflows:run")),
) -> dict[str, Any]:
    """Wipe all runs, jobs, candidates and evidence for a fresh demo (dev only)."""
    _require_dev("Demo reset")
    from scripts.reset_demo import reset_demo_state

    return {"ok": True, "message": "Demo state reset.", "summary": reset_demo_state()}


if __name__ == "__main__":
    import threading

    import uvicorn

    from control.jobs import build_job_handlers
    from control.worker import start_worker_threads

    worker_count = settings.embedded_workers()
    stop_workers = threading.Event()
    if worker_count:
        # Dev convenience: one command runs API + workers. Deployed setups run `python -m control.worker`.
        start_worker_threads(build_job_handlers(), worker_count, stop_workers)
    try:
        uvicorn.run("app:app", host=settings.bind_host(), port=settings.bind_port(), reload=False)
    finally:
        stop_workers.set()
