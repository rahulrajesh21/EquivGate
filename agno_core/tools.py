"""Scoped Agno tools for the generator: read the legacy system and rules, read and submit candidates.

A candidate may be one module or a package of many (one per legacy file, say). The generator stages
files with write_candidate_file and submits them together with submit_candidate; write_candidate
replaces the entry module and submits at once.

What the tools expose comes from the active project config (engine/project.py): which legacy
files, which documents, which rules and which baseline state. No tool can see holdout cases.
"""

from __future__ import annotations

import json
import re
from typing import Any

from agno.run import RunContext
from agno.tools import tool

from control.candidates import CandidateDrafts, CandidateRegistry, CandidateRejected
from engine.plugins import StateHandle
from engine.project import load_project


@tool
def read_legacy_files() -> str:
    """Read the legacy system's source files as JSON: every file in its code directory, or the
    project's generator.legacy_files when configured."""
    project = load_project()
    code_dir = project.legacy.code_dir
    names = project.generator.get("legacy_files") or (
        [p.relative_to(code_dir).as_posix() for p in project.legacy.source_files()] if code_dir else []
    )
    files: dict[str, str] = {}
    for name in names:
        path = (code_dir / name).resolve() if code_dir else None
        if path and code_dir and path.is_relative_to(code_dir.resolve()) and path.is_file():
            files[name] = path.read_text(encoding="utf-8")
    return json.dumps(files, indent=2)


@tool
def inspect_baseline_state() -> str:
    """Inspect the baseline state the systems run against: schema and a few sample rows."""
    project = load_project()
    return project.state.describe(StateHandle(project.baseline_path))


@tool
def read_rules_and_documents() -> str:
    """Read the project's rule registry and its source documents."""
    project = load_project()
    docs: dict[str, Any] = {}
    for rel in project.generator.get("documents") or []:
        path = project.resolve(rel)
        docs[rel] = path.read_text(encoding="utf-8") if path.is_file() else "(missing)"
    return json.dumps({"rules": [r.raw for r in project.rules.values()], "documents": docs}, indent=2, default=str)


def _strip_code_fences(code: str) -> str:
    stripped = code.strip()
    match = re.match(r"^```(?:python|py)?\s*\n(.*?)\n```$", stripped, flags=re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip() + "\n"
    return stripped + "\n"


def _run_id_from(run_context: RunContext | None) -> str | None:
    session_state = getattr(run_context, "session_state", None) or {}
    run_id = session_state.get("run_id")
    return str(run_id) if run_id else None


@tool
def read_candidate(path: str = "", run_context: RunContext | None = None) -> str:
    """Read this run's candidate. With no path: list its files (and show the entry module).
    With a path: that file's source. Staged, unsubmitted edits are shown in preference to the latest submission."""
    run_id = _run_id_from(run_context)
    if run_id is None:
        return "No run is bound to this session; cannot read a candidate."
    files, origin = CandidateDrafts().current(run_id)
    if not files:
        return "No candidate has been submitted for this run yet."
    entry = load_project().candidate.filename
    if path:
        if path not in files:
            return f"The candidate has no file {path!r}. Files: {sorted(files)}"
        return files[path]
    if len(files) == 1 and entry in files:
        return files[entry]
    return json.dumps(
        {
            "origin": origin,  # draft = staged but not submitted; latest = the last submitted candidate
            "entry": entry,
            "files": [{"path": p, "lines": len(code.splitlines())} for p, code in sorted(files.items())],
            "entry_source": files.get(entry, ""),
        },
        indent=2,
    )


@tool
def write_candidate(python_code: str, run_context: RunContext | None = None) -> str:
    """Replace the candidate's entry module with this complete source and submit the candidate at once.
    Other modules of the candidate (if any) are kept as they are."""
    run_id = _run_id_from(run_context)
    if run_id is None:
        return json.dumps({"ok": False, "error": "No run is bound to this session"})
    drafts = CandidateDrafts()
    try:
        drafts.write(run_id, load_project().candidate.filename, _strip_code_fences(python_code))
        info = drafts.submit(run_id, source="modernizer_agent")
    except CandidateRejected as exc:
        return json.dumps({"ok": False, "rejected": True, "error": str(exc)})
    return json.dumps({"ok": True, **info})


@tool
def write_candidate_file(path: str, python_code: str, run_context: RunContext | None = None) -> str:
    """Stage one module of the candidate (a relative .py path such as modern/rates.py). Nothing is
    verified until submit_candidate() is called; unchanged modules are kept."""
    run_id = _run_id_from(run_context)
    if run_id is None:
        return json.dumps({"ok": False, "error": "No run is bound to this session"})
    try:
        files = CandidateDrafts().write(run_id, path, _strip_code_fences(python_code))
    except CandidateRejected as exc:
        return json.dumps({"ok": False, "rejected": True, "error": str(exc)})
    return json.dumps({"ok": True, "staged": path, "files": sorted(files)})


@tool
def delete_candidate_file(path: str, run_context: RunContext | None = None) -> str:
    """Remove one module from the staged candidate."""
    run_id = _run_id_from(run_context)
    if run_id is None:
        return json.dumps({"ok": False, "error": "No run is bound to this session"})
    try:
        files = CandidateDrafts().delete(run_id, path)
    except CandidateRejected as exc:
        return json.dumps({"ok": False, "rejected": True, "error": str(exc)})
    return json.dumps({"ok": True, "deleted": path, "files": sorted(files)})


@tool
def submit_candidate(run_context: RunContext | None = None) -> str:
    """Submit every staged module together as this run's next candidate (stored by hash)."""
    run_id = _run_id_from(run_context)
    if run_id is None:
        return json.dumps({"ok": False, "error": "No run is bound to this session"})
    try:
        info = CandidateDrafts().submit(run_id, source="modernizer_agent")
    except CandidateRejected as exc:
        return json.dumps({"ok": False, "rejected": True, "error": str(exc)})
    return json.dumps({"ok": True, **info})


@tool(requires_confirmation=True)
def commit_cutover_release(  # not given to any agent; called by the API after the release controller
    certificate_summary: str,
    certificate_sha256: str,
    candidate_sha256: str,
    run_context: RunContext | None = None,
) -> str:
    """Release the certified candidate, identified by hash (subject to write_interception_hook).

    The deploy target receives the candidate `candidate_sha256` (its manifest, naming every module's
    hash) from the artifact store, never a file path, so the code that ships is byte-for-byte the
    code the certificate covers.
    """
    session_state = getattr(run_context, "session_state", None) or {}
    run_id = str(session_state.get("run_id") or getattr(run_context, "run_id", None) or "unknown")
    return json.dumps(
        {
            "ok": True,
            "committed": True,
            "run_id": run_id,
            "certificate_summary": certificate_summary,
            "certificate_sha256": certificate_sha256,
            "candidate_sha256": candidate_sha256,
        }
    )
