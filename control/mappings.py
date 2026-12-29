"""One mapping job: an AI agent says which new function does the job of an old one, and EquivGate checks them with it.

The mapping itself, and why it cannot repair wrong code, is ``module_check.mapping``. This module keeps the agent that
writes it (the ``equivgate-mapper`` thread of our River Pilot build) to that one task:

* it can open the files that EquivGate chose for it and no others: the old files with a function to map, and the new
  code. Tests, the old main file, settings and everything else on this computer are not among them;
* what it opens is a copy made when the job began, and that same copy is tested. Nobody can change it in between;
* it can send one mapping. A mapping that does not fit is refused with the reason, at most MAX_REFUSALS times. That
  check reads the new code and never runs it, so the agent is not told whether the new code is right;
* once accepted, the mapping is locked and its fingerprint is kept. Only then is anything tested, and the result goes to
  whoever started the job: the agent's token cannot read it;
* when the new code has changed, ``again`` tests it with the same locked mapping. No agent is asked for another one.

Jobs are kept in memory only. Like the check itself they are a hint, never evidence.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
import logging
import os
import subprocess
import threading
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from control import checks
from control import folder_check as fc
from control.gates import GateError
from engine.plugins import SystemRunError
from engine.project import Project
from module_check import mapping as mp

log = logging.getLogger("equivgate.mappings")

WAITING, CHECKING, DONE, NOT_CHECKED = "WAITING_FOR_MAPPING", "CHECKING", "DONE", "NOT_CHECKED"
MAX_REFUSALS = 10
MAX_JOBS = 20
MAX_MAPPING_BYTES = 256 * 1024
MAX_BLAMED_LINES = 20_000
PAGE = 12_000  # characters of a file in one answer: River Pilot cuts a tool's answer at 20,000, as JSON

_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mapping-check")
_JOBS: dict[str, "Job"] = {}
_LOCK = threading.Lock()


@dataclass
class Job:
    mapping_id: str
    folder: str
    project: Project
    requested_by: str
    files: dict[str, str]  # the new code, as it was when the job began
    shown: dict[str, dict[str, str]]  # "old" and "new" -> the files that the agent may open
    functions: list[dict[str, Any]]
    old: mp.OldCalls
    legacy: str | None = None  # the old code's folder inside ``folder``, which is not new code
    params: dict[str, Any] = field(default_factory=dict)  # of the approved rules the old calls were recorded with
    status: str = WAITING
    refused: int = 0
    mappings: list[Any] | None = None
    mapping_sha256: str | None = None
    error: str | None = None
    result: dict[str, Any] | None = None
    opened: list[str] = field(default_factory=list)
    tested: dict[str, int] = field(default_factory=dict)  # an old function -> how many of its calls could be compared


def start(folder: str, project_id: str | None, requested_by: str) -> dict[str, Any]:
    """Record the old functions and choose the files. Without ``project_id``, the settings of the repository say it."""
    if project_id:
        root, legacy = Path(folder).expanduser(), None
        if not root.is_absolute() or not root.is_dir():
            raise fc.FolderError(f"{folder} is not a folder on this computer")
        root = root.resolve()
    else:
        found = checks.repository_code(folder)
        if found is None:
            raise fc.FolderError(f"{folder} is in no repository with {fc.SETTINGS}, so name the project")
        _, root, legacy, settings = found
        project_id = fc.settings_project(settings).id
    project = checks.ready_project(project_id)
    new, params = _new_code(root, project, legacy), _approved(root, project)
    old = _record(project, params)
    functions = mp.to_map(old)
    if not functions:
        raise fc.FolderError("The old app has no function that can be checked one by one, only the whole app")
    rels = dict.fromkeys(f["legacy"].partition(":")[0] for f in functions)
    job = Job(f"mapping-{uuid.uuid4().hex[:12]}", str(root), project, requested_by, new,
              {"old": {rel: old.codebase.sources[rel] for rel in rels}, "new": new}, functions, old, legacy, params)
    with _LOCK:
        while len(_JOBS) >= MAX_JOBS:
            idle = sorted((key for key, j in _JOBS.items() if j.status != CHECKING), key=lambda key: _JOBS[key].status == WAITING)
            if not idle:
                raise GateError(429, "Too many mappings are being checked. Try again in a minute.")
            del _JOBS[idle[0]]
        _JOBS[job.mapping_id] = job
    return {"mapping_id": job.mapping_id, "prompt": prompt(job), "functions": len(functions)}


def _new_code(root: Path, project: Project, legacy: str | None) -> dict[str, str]:
    files, _ = fc.read_folder(root, project, [legacy] if legacy else [])
    new = {rel: text for rel, text in files.items() if rel.endswith(".py")}
    if not new:
        raise fc.FolderError(f"{root} has no Python code to map to")
    return new


def _approved(root: Path, project: Project) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for rule_id, said in checks.CheckStore().rule_decisions(project, root).items():
        if said["decision"] == checks.APPROVED:
            params.update(project.rules[rule_id].params)
    return params


def _record(project: Project, params: dict[str, Any]) -> mp.OldCalls:
    try:
        return mp.OldCalls.record(project, project.baseline_path, params)
    except SystemRunError as exc:
        raise fc.NotReady(f"The old app did not run: {exc}") from exc


def prompt(job: Job) -> str:
    """The agent's whole task. How a mapping is written is in the instructions that come with its tools."""
    lines = ["Write the mapping for these old functions. Under each: its inputs, and what it answers.", ""]
    for f in job.functions:
        answer = f["answer"] if isinstance(f["answer"], str) else \
            ", ".join(f"{name} ({kind})" for name, kind in f["answer"].items()) + " (fields)"
        more = f", and {f['more_inputs']} more fields that are not listed" if "more_inputs" in f else ""
        lines += [f"- {f['legacy']}", "  inputs: " + (", ".join(f"{path} ({kind})" for path, kind in f["inputs"].items()) or "none") + more,
                  f"  answer: {answer}"]
    for side, name in (("old", "Old"), ("new", "New")):
        lines += ["", f"{name} files you can open:", *(f"- {rel}" for rel in job.shown[side])]
    return "\n".join(lines)


def _job(mapping_id: str) -> Job:
    with _LOCK:
        job = _JOBS.get(mapping_id)
    if job is None:
        raise GateError(404, f"There is no mapping job {mapping_id}. Jobs end when EquivGate restarts: start a new one")
    return job


def open_file(mapping_id: str, code: str, path: str, start_at: int = 0) -> dict[str, Any]:
    """A part of one of the files chosen for this job. ``path`` is looked up in that list and never on the disk."""
    job = _job(mapping_id)
    if job.status != WAITING:
        raise GateError(409, "The mapping is locked, so no more files can be opened. You are done")
    text = job.shown.get(code, {}).get(path)
    if text is None:
        raise GateError(404, f"{path!r} is not one of the {code} files you can open: {', '.join(job.shown.get(code, {}))}")
    job.opened.append(f"{code} {path}")
    end = start_at + PAGE
    return {"text": text[start_at:end]} | ({"more_from": end} if end < len(text) else {})


def submit(mapping_id: str, mappings: Any) -> dict[str, Any]:
    """Refuse a mapping that does not fit, or lock it and test the functions. The answer never tells what was found."""
    job = _job(mapping_id)
    text = json.dumps(mappings, sort_keys=True, separators=(",", ":"))
    with _LOCK:  # two answers at once must not both be accepted
        if job.status != WAITING:
            raise GateError(409, "The mapping is locked already and cannot be changed. You are done")
        try:
            wrong = (["It is too large"] if len(text) > MAX_MAPPING_BYTES else mp.refusals(mappings, job.old, job.files))
        except (RecursionError, MemoryError):
            wrong = ["The new code is nested too deeply to read"]
        if wrong:
            job.refused += 1
            if job.refused >= MAX_REFUSALS:
                job.status, job.error = NOT_CHECKED, f"The agent sent {job.refused} mappings that do not fit. The last: {'; '.join(wrong)[:2000]}"
                raise GateError(409, "Refused too many times. The job has ended, so stop here")
            raise GateError(422, "Nothing is saved yet. Correct this and send the whole list again:\n- " + "\n- ".join(wrong))
        job.mappings, job.mapping_sha256, job.status = json.loads(text), hashlib.sha256(text.encode()).hexdigest(), CHECKING
    _POOL.submit(_check, job)
    return {"accepted": True, "note": "The mapping is locked. You are done."}


def _check(job: Job) -> None:
    try:
        result = mp.check_functions(job.files, job.mappings or [], job.old, job.project.state, job.project.baseline_path)
        for one in result["functions"]:
            _still_tested(job, one)
            if one["status"] == mp.DIFFERENT:
                one["commits"] = _commits(job, one["modern"])
        job.result = {"functions": result["functions"], "unmapped": [], "not_comparable": mp.not_comparable(job.old)}
        job.status = DONE
    except Exception as exc:  # the caller polls the job, so it must always end
        log.exception("mapping check %s failed", job.mapping_id)
        job.error, job.status = f"EquivGate could not finish the check ({type(exc).__name__}: {exc})", NOT_CHECKED


def _still_tested(job: Job, one: dict[str, Any]) -> None:
    """Changed code can put a function, or some of its calls, out of the test's reach. That is ``lost`` and no pass."""
    legacy, before = one["legacy"], job.tested.get(one["legacy"], 0)
    now = one["calls"] if one["status"] in (mp.SAME, mp.DIFFERENT) else 0
    job.tested[legacy] = max(before, now)
    if now < before and one["status"] != mp.DIFFERENT:
        one["lost"] = True
        if one["status"] == mp.SAME:
            one["status"], one["reason"] = mp.NOT_CHECKED, f"Only {now} of the {before} calls that were compared before still can be"


def _outcome(job: Job) -> str | None:
    if not job.result:
        return None
    found = mp.outcome(job.result)
    return mp.NOT_CHECKED if found == mp.SAME and any(one.get("lost") for one in job.result["functions"]) else found


def _commits(job: Job, modern: str) -> dict[str, int]:
    """The commits the lines of a new function come from, the one with most lines first; "" for lines in no commit. Empty
    when git cannot say it."""
    rel, _, name = modern.partition(":")
    found = [node for node in ast.parse(job.files[rel]).body if getattr(node, "name", None) == name]
    lines = _line_commits(job.folder, rel, job.files[rel]) if found else []
    if not lines:
        return {}
    first = min([found[-1].lineno, *(d.lineno for d in getattr(found[-1], "decorator_list", []))])
    return dict(Counter(lines[first - 1:found[-1].end_lineno]).most_common())


def _line_commits(folder: str, rel: str, text: str) -> list[str]:
    """For each line of ``text`` the commit it comes from, or "". Empty when git cannot say it.

    git reads only what is committed, and the lines are matched here: for a file in the folder, git would run the filters
    that the repository's own settings name."""
    try:
        done = subprocess.run(["git", "-C", folder, "-c", "core.fsmonitor=false", "blame", "--no-textconv", "--line-porcelain", "HEAD", "--", rel],
                              capture_output=True, timeout=20, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    if done.returncode:
        return []
    shas, committed = [], []
    head = True  # each line of code comes after a tab; what follows it starts the next one, with its commit
    for line in done.stdout.split(b"\n")[:-1]:
        if head:
            shas.append(line.split(b" ")[0].decode())
        head = line.startswith(b"\t")
        if head:
            committed.append(line[1:].rstrip(b"\r"))
    tested = [line.rstrip(b"\r") for line in text.encode("utf-8", "surrogateescape").split(b"\n")]
    if max(len(tested), len(committed)) > MAX_BLAMED_LINES:
        return []
    from_commit = [""] * len(tested)
    for at, new, size in difflib.SequenceMatcher(None, committed, tested, autojunk=False).get_matching_blocks():
        from_commit[new:new + size] = shas[at:at + size]
    return from_commit


def again(mapping_id: str) -> dict[str, bool]:
    """Test the folder as it is now with the mapping that is locked already, unless nothing has changed."""
    job = _job(mapping_id)
    with _LOCK:
        if job.mappings is None:
            raise GateError(409, "This job has no mapping to test with")
        if job.status == CHECKING:
            raise GateError(409, "The functions are being tested")
        before, job.status = job.status, CHECKING
    testing = False
    try:
        files, params = _new_code(Path(job.folder), job.project, job.legacy), _approved(Path(job.folder), job.project)
        if files != job.files or params != job.params:
            if params != job.params:
                job.old, job.params = _record(job.project, params), params
            job.files, job.error, job.result, testing = files, None, None, True
    finally:
        if not testing:
            job.status = before
    if testing:
        _POOL.submit(_check_again, job)
    return {"testing": testing}


def _check_again(job: Job) -> None:
    try:
        wrong = mp.refusals(job.mappings, job.old, job.files)
    except (RecursionError, MemoryError):
        wrong = ["The new code is nested too deeply to read"]
    if wrong:
        job.error = "The code has changed so much that the locked mapping no longer fits. Start a new one.\n- " + "\n- ".join(wrong)[:2000]
        job.status = NOT_CHECKED
    else:
        _check(job)


def get(mapping_id: str) -> dict[str, Any]:
    """The job as whoever started it sees it."""
    job = _job(mapping_id)
    return {"mapping_id": job.mapping_id, "status": job.status, "project": job.project.id, "folder": job.folder,
            "code_sha256": fc.code_sha256(job.files), "mapping_sha256": job.mapping_sha256, "mappings": job.mappings,
            "opened": list(dict.fromkeys(job.opened)), "refused": job.refused, "error": job.error, "result": job.result,
            "outcome": _outcome(job)}
