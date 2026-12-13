"""Scoped Agno tools for the generator: read the legacy system and rules, read and submit candidates.

What the tools expose comes from the active project config (engine/project.py): which legacy
files, which documents, which rules and which baseline state. No tool can see holdout cases.
"""

from __future__ import annotations

import json
import re
from typing import Any

from agno.run import RunContext
from agno.tools import tool

from control.candidates import CandidateRegistry, CandidateRejected
from engine.plugins import StateHandle
from engine.project import load_project


@tool
def read_legacy_files() -> str:
    """Read the legacy system's source files (as configured for this project) as JSON."""
    project = load_project()
    code_dir = project.legacy.code_dir
    names = project.generator.get("legacy_files") or []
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
def read_candidate(run_context: RunContext | None = None) -> str:
    """Read this run's latest candidate module, if one has been submitted."""
    run_id = _run_id_from(run_context)
    if run_id is None:
        return "No run is bound to this session; cannot read a candidate."
    registry = CandidateRegistry()
    latest = registry.latest(run_id)
    if latest is None:
        return "No candidate has been submitted for this run yet."
    return registry.code(latest["sha256"])


@tool
def write_candidate(python_code: str, run_context: RunContext | None = None) -> str:
    """Submit the complete candidate module as this run's next candidate (stored by hash)."""
    run_id = _run_id_from(run_context)
    if run_id is None:
        return json.dumps({"ok": False, "error": "No run is bound to this session"})
    try:
        info = CandidateRegistry().submit(run_id, _strip_code_fences(python_code), source="modernizer_agent")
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

    The deploy target receives the artifact `candidate_sha256` from the artifact store, never a
    file path, so the code that ships is byte-for-byte the code the certificate covers.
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
