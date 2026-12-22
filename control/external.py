"""An outside generator (a River Pilot lead agent and its workers) writes the code; EquivGate stays the judge.

A run started with ``generator: "external"`` queues Loop 1 as usual. Its job does not generate anything: it
waits until the outside generator submits its candidate through the API, replays it on the training cases and
hands it to the worker's normal holdout stage, outcome decision and certificate. Loop 2 (after a rule is
approved) works the same way. So an outside generator goes through exactly the gates every other one does.

While the job waits, the outside generator holds a run-scoped ``generator`` token and may only:

* read the module inventory (``tasks``): one entry per legacy module, the unit the Verifiers check, with its brief;
* propose how to split the work (``propose_split``): packages of modules, and extra files for a module worth
  breaking up. The generator decides the split; EquivGate only checks that it covers every module exactly once
  and records it in the ledger;
* check one module (``check_module``): the swarm's ``ModuleVerifier`` (static, probe, replay), training only;
* check the whole candidate (``check_candidate``): a training replay that is not recorded as evidence;
* submit its final candidate for the current loop (``submit_final``), once;
* read the run's progress (``progress``): state and training replays, never holdout details.

None of these reaches approvals, releases, certificates or the hidden holdout cases.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import select

from control import db
from control import runs as rs
from control.candidates import CandidateRegistry, CandidateRejected, check_bundle, is_asset, module_name, normalize_path
from control.gates import approved_rule_ids
from control.verification import CLONES_ROOT, replay_latest_candidate
from swarm import webapp
from engine import ledger
from engine.audit_store import AuditStore
from engine.inputs import baseline_path, load_cases, pinned_inputs
from engine.project import load_project
from engine.replay import run_replay

log = logging.getLogger(__name__)

GENERATOR = "external"
SOURCE = "river-pilot"  # the candidates table's source for an outside generator's submissions
WAITING_STATES = {rs.GENERATING: "loop1", rs.VERIFYING: "loop2"}
POLL_SECONDS = 2.0
MAX_CHECK_FILES_BYTES = 512 * 1024
SPLIT_KIND = "SPLIT_PROPOSED"  # ledger entry: the generator's accepted split of the work
PACKAGE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")
MAX_EXTRA_FILES = 20  # per module


def loop1_timeout() -> int:
    """Seconds Loop 1 waits for an outside generator (EQUIVGATE_EXTERNAL_TIMEOUT, default 2 hours). Loop 2 is
    queued by the approval with the normal job timeout."""
    raw = os.getenv("EQUIVGATE_EXTERNAL_TIMEOUT") or "7200"
    try:
        return max(300, int(raw))
    except ValueError as exc:
        raise ValueError(f"EQUIVGATE_EXTERNAL_TIMEOUT must be whole seconds, not {raw!r}") from exc


class ExternalError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code, self.message = status_code, message


# --- what loop the run is in -----------------------------------------------------------------------------


def _run(store: AuditStore, run_id: str) -> dict[str, Any]:
    run = rs.RunStore(store.engine).get(run_id)
    if run is None:
        raise ExternalError(404, f"Unknown run '{run_id}'")
    return run


def _loop(store: AuditStore, run_id: str) -> str:
    """'loop1' or 'loop2' while a job waits for this run's outside generator; otherwise a 409."""
    run = _run(store, run_id)
    loop = WAITING_STATES.get(run["state"])
    if loop is None:
        raise ExternalError(409, f"Run '{run_id}' is {run['state']}: it is not waiting for code. "
                                 "Poll progress; work resumes when the state is GENERATING or VERIFYING.")
    return loop


def _params(store: AuditStore, run_id: str) -> tuple[list[str], dict[str, Any]]:
    project = load_project()
    rules = approved_rule_ids(store, run_id)
    params: dict[str, Any] = {}
    for rid in rules:
        params.update(project.rule(rid).params)
    return rules, params


def _marker_seq(store: AuditStore, run_id: str, loop: str) -> int:
    """Candidates after this sequence number belong to the current loop (Loop 2: after the approval)."""
    if loop == "loop1":
        return 0
    rulings = store.get_compliance_rulings(run_id)
    shas = {r["candidate_sha256"] for r in rulings if r.get("candidate_sha256")}
    t = db.candidates
    with store.engine.connect() as conn:
        seqs = [row.seq for row in conn.execute(select(t.c.seq, t.c.sha256).where(t.c.run_id == run_id))
                if row.sha256 in shas]
    return max(seqs, default=0)


def _final_for_loop(store: AuditStore, run_id: str, loop: str) -> dict[str, Any] | None:
    marker = _marker_seq(store, run_id, loop)
    t = db.candidates
    with store.engine.connect() as conn:
        row = conn.execute(
            select(t).where(t.c.run_id == run_id, t.c.source == SOURCE, t.c.seq > marker).order_by(t.c.seq.desc())
        ).first()
    return dict(row._mapping) if row else None


# --- the plan the outside generator works from -------------------------------------------------------------


_plans: dict[str, Any] = {}
_plans_lock = threading.Lock()


def _plan(run_id: str) -> Any:
    from swarm.planner import plan_migration
    from swarm.runner import default_max_workers

    with _plans_lock:
        if run_id not in _plans:
            _plans[run_id] = plan_migration(load_project(), default_max_workers())
        return _plans[run_id]


def _split(store: AuditStore, run_id: str) -> dict[str, Any] | None:
    """The generator's latest accepted split, from the ledger, so every process sees the same one."""
    t = db.ledger_entries
    with store.engine.connect() as conn:
        row = conn.execute(select(t.c.payload_json).where(t.c.run_id == run_id, t.c.kind == SPLIT_KIND)
                           .order_by(t.c.id.desc())).first()
    return json.loads(row.payload_json) if row else None


def _tasks(store: AuditStore, run_id: str) -> dict[str, Any]:
    """The planner's tasks by id; a module the split breaks up also owns its extra files."""
    extra = {mid: tuple(paths) for pkg in (_split(store, run_id) or {}).get("packages", [])
             for mid, paths in pkg["extra_files"].items()}
    return {t.id: replace(t, owned_files=t.owned_files + extra.get(t.id, ())) for t in _plan(run_id).tasks}


def _task(store: AuditStore, run_id: str, task_id: str) -> Any:
    task = _tasks(store, run_id).get(task_id)
    if task is None:
        raise ExternalError(404, f"Unknown task '{task_id}'")
    return task


def _imports(plan: Any) -> dict[str, list[str]]:
    """Which other modules (task ids) each module imports from."""
    by_legacy = {rel: t.id for t in plan.tasks for rel in t.legacy_files}
    out: dict[str, set[str]] = {t.id: set() for t in plan.tasks}
    for task in plan.tasks:
        for user in task.contract.get("imported_by") or {}:
            if user in by_legacy and by_legacy[user] != task.id:
                out[by_legacy[user]].add(task.id)
    return {tid: sorted(ids) for tid, ids in out.items()}


def tasks(run_id: str, store: AuditStore | None = None) -> dict[str, Any]:
    """The module inventory, each module with its legacy sources and the brief a swarm Worker would get, and the
    generator's split of it into packages (``split`` is None until one is accepted)."""
    from swarm.brains import WorkOrder, render_order
    from swarm.river_pilot import WRITE_AS_FILES
    from swarm.runner import _legacy_sources

    store = store or AuditStore()
    loop = _loop(store, run_id)
    project = load_project()
    plan = _plan(run_id)
    sources = _legacy_sources(project)
    rules, params = _params(store, run_id) if loop == "loop2" else ([], {})
    rule_brief = [{"id": rid, "title": project.rule(rid).title, "hint": project.rule(rid).generator_hint,
                   "params": dict(project.rule(rid).params)} for rid in rules]
    imports = _imports(plan)
    out = []
    for task in _tasks(store, run_id).values():
        legacy = {rel: sources[rel] for rel in task.legacy_files if rel in sources}
        order = WorkOrder(worker="River Pilot", task=task, legacy_sources=legacy, attempt=1, max_attempts=3,
                          rules=rule_brief)
        out.append({
            "id": task.id, "title": task.title, "legacy_files": list(task.legacy_files),
            "owned_files": list(task.owned_files), "is_entry": task.is_entry, "legacy_lines": task.legacy_lines,
            "functions": [f["name"] for f in task.contract.get("functions") or []], "imports": imports[task.id],
            "brief": render_order(order, delivery=WRITE_AS_FILES), "legacy_sources": legacy,
        })
    split = _split(store, run_id)
    return {
        "run_id": run_id, "loop": loop, "language": plan.language, "mode": plan.mode,
        "entry": {"file": project.candidate.filename, "function": project.candidate.entrypoint,
                  "signature": project.candidate.signature},
        "approved_rules": rule_brief,
        "rule_note": ("The expected behaviour is now the legacy system run with these parameters: "
                      f"{params}. Change only what the rules change." if rules else None),
        "tasks": out, "split": split,
    }


# --- the generator's split of the work ------------------------------------------------------------------------


def propose_split(run_id: str, packages: list[dict[str, Any]], store: AuditStore | None = None) -> dict[str, Any]:
    """The outside generator decides who ports what: packages of whole modules, one owner each.

    A module stays the unit EquivGate checks, so a package is a set of modules. A large module may also be
    broken up: ``extra_files`` names further modern files for it, next to the module file that keeps the legacy
    interface. Every module must be in exactly one package and no file may have two owners. The split can be
    revised until Loop 1's candidate is submitted; Loop 2 keeps it, since the code already follows it.
    """
    store = store or AuditStore()
    loop = _loop(store, run_id)
    if loop != "loop1" or _final_for_loop(store, run_id, loop) is not None:
        raise ExternalError(409, "The split is fixed once Loop 1's candidate is submitted; keep the packages you have.")
    plan = _plan(run_id)
    known = {t.id: t for t in plan.tasks}
    tops = {module_name(e["modern"]).split(".")[0] for e in plan.module_map} | {
        module_name(f).split(".")[0] for t in plan.tasks for f in t.owned_files}
    file_owner = {f: t.id for t in plan.tasks for f in t.owned_files}
    if not packages:
        raise ExternalError(422, "A split needs at least one package")
    owner: dict[str, str] = {}
    seen_ids: set[str] = set()
    out = []
    for pkg in packages:
        pid = pkg["id"]
        if not PACKAGE_ID.fullmatch(pid):
            raise ExternalError(422, f"Package id {pid!r} must be 1-32 letters, digits, '-' or '_'")
        if pid.lower() in seen_ids:  # each package gets a folder, and folder names may ignore case
            raise ExternalError(422, f"Two packages are named '{pid}'")
        seen_ids.add(pid.lower())
        if not pkg["modules"]:
            raise ExternalError(422, f"Package '{pid}' has no modules")
        for mid in pkg["modules"]:
            if mid not in known:
                raise ExternalError(422, f"Package '{pid}' names unknown module '{mid}'; the modules are {sorted(known)}")
            if mid in owner:
                raise ExternalError(422, f"Module {mid} is in both '{owner[mid]}' and '{pid}'")
            owner[mid] = pid
        extra: dict[str, list[str]] = {}
        for mid, paths in (pkg.get("extra_files") or {}).items():
            if mid not in pkg["modules"]:
                raise ExternalError(422, f"Package '{pid}' adds files to {mid}, which it does not own")
            if known[mid].kind != "module":
                raise ExternalError(422, f"{mid} is the whole candidate; it needs no extra files")
            if len(paths) > MAX_EXTRA_FILES:
                raise ExternalError(422, f"{mid} may have at most {MAX_EXTRA_FILES} extra files")
            for path in paths:
                extra.setdefault(mid, []).append(_extra_file(path, mid, tops, file_owner))
        out.append({"id": pid, "title": pkg.get("title") or pid, "reason": pkg.get("reason") or "",
                    "modules": list(pkg["modules"]), "extra_files": extra,
                    "legacy_lines": sum(known[m].legacy_lines for m in pkg["modules"])})
    missing = sorted(set(known) - set(owner))
    if missing:
        raise ExternalError(422, f"Every module needs an owner; no package has {missing}")
    split = {"packages": out}
    with ledger.transaction(store.engine) as conn:
        entry = ledger.append(conn, run_id, SPLIT_KIND, SOURCE, split)
    return {**split, "ledger_entry": entry["id"]}


def _extra_file(path: str, mid: str, tops: set[str], file_owner: dict[str, str]) -> str:
    try:
        path = normalize_path(path)
    except CandidateRejected as exc:
        raise ExternalError(422, str(exc)) from exc
    if is_asset(path) or module_name(path).split(".")[0] not in tops:
        raise ExternalError(422, f"Extra file {path!r} must be a .py module inside {sorted(tops)}")
    if path in file_owner:
        raise ExternalError(422, f"{path} already belongs to {file_owner[path]}")
    # a/b.py and a/b/c.py cannot both be imported: one name would be a module and a package.
    name = module_name(path)
    for other in file_owner:
        taken = module_name(other)
        if name == taken or name.startswith(taken + ".") or taken.startswith(name + "."):
            raise ExternalError(422, f"{path} clashes with {other}: a module and a package cannot share a name")
    file_owner[path] = mid
    return path


# --- checking one module ------------------------------------------------------------------------------------


_verifiers: dict[tuple[str, str], Any] = {}
_verifiers_lock = threading.Lock()
_attempts: dict[tuple[str, str, str], int] = {}


def _verifier(store: AuditStore, run_id: str, loop: str) -> Any:
    """One ModuleVerifier per run and loop: its legacy reference is recorded once, on training cases only."""
    from swarm.verifier import ModuleVerifier

    key = (run_id, loop)
    with _verifiers_lock:
        checker = _verifiers.get(key)
        if checker is None:
            pinned = pinned_inputs(store.engine, run_id)
            _, params = _params(store, run_id) if loop == "loop2" else ([], {})
            checker = ModuleVerifier(load_project(), _plan(run_id), load_cases(pinned, "train"),
                                     baseline_path(pinned), CLONES_ROOT / run_id / f"external_{loop}",
                                     params=params or None)
            checker.prepare()
            _verifiers[key] = checker
        return checker


def check_module(run_id: str, task_id: str, files: dict[str, str], store: AuditStore | None = None) -> dict[str, Any]:
    store = store or AuditStore()
    loop = _loop(store, run_id)
    task = _task(store, run_id, task_id)
    stray = sorted(set(files) - set(task.owned_files))
    if stray:
        raise ExternalError(422, f"Task {task_id} owns only {list(task.owned_files)}; not {stray}")
    if any(len(code.encode("utf-8")) > MAX_CHECK_FILES_BYTES for code in files.values()):
        raise ExternalError(413, "A file is over 512 KB")
    checker = _verifier(store, run_id, loop)
    with _verifiers_lock:
        attempt = _attempts[(run_id, loop, task_id)] = _attempts.get((run_id, loop, task_id), 0) + 1
    verdict = checker.verify(task, files, attempt)
    return {"task": task_id, "loop": loop, "check": attempt, "ok": verdict.ok,
            "critique": verdict.critique.to_payload() if verdict.critique else None, "summary": verdict.summary,
            "untested_legacy_lines": _untested(checker, task)}


def _untested(checker: Any, task: Any, limit: int = 60) -> list[str]:
    """Legacy lines no training case ran: a pass says nothing about them, so a reviewer should compare them."""
    out = []
    for rel in task.legacy_files:
        lines = checker.legacy_sources.get(rel, "").splitlines()
        out += [f"{rel}:{n}: {lines[n - 1].strip()}" for n in checker.uncovered.get(rel, []) if 0 < n <= len(lines)]
    return out[:limit]


# --- the whole candidate --------------------------------------------------------------------------------------


def _with_assets(files: dict[str, str]) -> dict[str, str]:
    """A ported web server gets the legacy frontend next to it, unchanged, as the swarm does."""
    app = webapp.AppSpec.from_project(load_project())
    if app is not None and app.modern in files:
        return {**app.assets(), **files}
    return dict(files)


REPORT_KEYS = ("status", "matched", "total", "migration_bug_count", "db_row_mismatch_count",
               "regulatory_conflict_count", "awaiting_rules", "approved_rules", "error")


def _summary(report: dict[str, Any], details: int = 5) -> dict[str, Any]:
    out = {k: report.get(k) for k in REPORT_KEYS}
    for key in ("migration_bugs", "db_row_diffs"):
        items = report.get(key) or []
        out[key] = items[:details]
        if len(items) > details:
            out[f"{key}_more"] = len(items) - details
    return out


def check_candidate(run_id: str, files: dict[str, str], store: AuditStore | None = None) -> dict[str, Any]:
    """A training replay of the whole candidate, for the generator only: not stored, not evidence."""
    store = store or AuditStore()
    loop = _loop(store, run_id)
    try:
        bundle = check_bundle(_with_assets(files))
    except CandidateRejected as exc:
        raise ExternalError(422, str(exc)) from exc
    pinned = pinned_inputs(store.engine, run_id)
    rules = approved_rule_ids(store, run_id) if loop == "loop2" else []
    scratch = Path(tempfile.mkdtemp(prefix="check_", dir=_ensure(CLONES_ROOT / run_id)))
    try:
        code = scratch / "candidate"
        for path, text in bundle.items():
            target = code / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        report = run_replay(load_project(), run_id=run_id, iteration=0, cases=load_cases(pinned, "train"),
                            candidate_code=code, clones_dir=scratch, approved_rules=rules,
                            baseline=baseline_path(pinned), split="train")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return {"loop": loop, "recorded": False, "replay": _summary(report)}


def _ensure(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def submit_final(run_id: str, files: dict[str, str], store: AuditStore | None = None) -> dict[str, Any]:
    """The outside generator's final candidate for this loop. The waiting job takes it through the gates."""
    store = store or AuditStore()
    loop = _loop(store, run_id)
    if _final_for_loop(store, run_id, loop) is not None:
        raise ExternalError(409, f"A final candidate was already submitted for {loop}; poll progress.")
    try:
        info = CandidateRegistry(store.engine).submit(run_id, _with_assets(files), source=SOURCE)
    except CandidateRejected as exc:
        raise ExternalError(422, str(exc)) from exc
    return {"loop": loop, "candidate": {k: info.get(k) for k in ("seq", "sha256", "file_count", "line_count")},
            "next": "EquivGate now replays it on the training cases, then on the hidden holdout. Poll progress."}


def progress(run_id: str, store: AuditStore | None = None) -> dict[str, Any]:
    """State and training replays only: holdout results are reported as pass or fail, never as cases."""
    store = store or AuditStore()
    run = _run(store, run_id)
    replays = store.get_replay_runs(run_id)
    train = [json.loads(r["report_json"]) for r in replays if r.get("split", "train") == "train"]
    holdouts = [r for r in replays if r.get("split") == "holdout"]
    loop = WAITING_STATES.get(run["state"])
    return {
        "run_id": run_id, "state": run["state"], "stage": run["current_stage"], "error": run["error"],
        "waiting_for_code": loop is not None and _final_for_loop(store, run_id, loop) is None,
        "loop": loop, "approved_rules": approved_rule_ids(store, run_id),
        "latest_training_replay": _summary(train[-1]) if train else None,
        "holdout_replays": len(holdouts),  # how many ran; their cases and outputs stay hidden
    }


# --- the jobs that wait -------------------------------------------------------------------------------------


def wait_and_replay(run_id: str, loop: str, check: Callable[[], None], progress_cb: Callable[[str], None],
                    store: AuditStore | None = None, poll: float = POLL_SECONDS) -> dict[str, Any]:
    """Block (checking for cancel and timeout) until the generator's final candidate for this loop arrives,
    then record its training replay. The worker's holdout stage and outcome decision follow as usual."""
    store = store or AuditStore()
    progress_cb("Waiting for the external generator's candidate" + (" (approved rules)" if loop == "loop2" else ""))
    while True:
        check()
        final = _final_for_loop(store, run_id, loop)
        if final is not None:
            break
        time.sleep(poll)
    progress_cb("Forked Replay Verification" if loop == "loop1" else "Post-Approval Replay")
    return replay_latest_candidate(run_id, loop == "loop2", store=store)


def is_external_run(run_id: str, store: AuditStore | None = None) -> bool:
    from control import queue as q

    store = store or AuditStore()
    return any(j["kind"] == q.LOOP1 and json.loads(j.get("payload_json") or "{}").get("generator") == GENERATOR
               for j in q.JobQueue(store.engine).for_run(run_id))


def reset_caches() -> None:
    with _verifiers_lock:
        _verifiers.clear()
        _attempts.clear()
    with _plans_lock:
        _plans.clear()


__all__ = ["ExternalError", "GENERATOR", "SOURCE", "tasks", "propose_split", "check_module", "check_candidate", "submit_final",
           "progress", "wait_and_replay", "is_external_run", "reset_caches"]
