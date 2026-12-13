"""Scoped Agno tools for legacy inspection, modern code writing, and HITL compliance."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from agno.run import RunContext
from agno.tools import tool

from control.candidates import CandidateRegistry, CandidateRejected


ROOT_DIR = Path(__file__).resolve().parent.parent
LEGACY_DIR = ROOT_DIR / "legacy"
DOCS_DIR = ROOT_DIR / "docs"
MASTER_DB_PATH = ROOT_DIR / "data" / "legacy_master.db"


@tool
def read_legacy_files() -> str:
    """Read legacy Python modules (entrypoint.py and intake_router.py) as JSON."""
    files: dict[str, str] = {}
    for path in sorted(LEGACY_DIR.glob("*.py")):
        files[path.name] = path.read_text(encoding="utf-8")
    return json.dumps(files, indent=2)


@tool
def inspect_legacy_db_schema() -> str:
    """Inspect SQLite table schemas and sample rows from data/legacy_master.db."""
    conn = sqlite3.connect(str(MASTER_DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        tables = cur.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
        schema_info: dict[str, Any] = {}
        for row in tables:
            tname = row["name"]
            sample = [dict(r) for r in cur.execute(f"SELECT * FROM {tname} LIMIT 3").fetchall()]
            schema_info[tname] = {"ddl": row["sql"], "sample_rows": sample}
        return json.dumps(schema_info, indent=2)
    finally:
        conn.close()


@tool
def read_regulatory_bulletin() -> str:
    """Read Regulatory Bulletin 2026-04 from docs/."""
    bulletin_path = DOCS_DIR / "bulletin_2026_04.md"
    if not bulletin_path.exists():
        return "Bulletin 2026-04 not found."
    return bulletin_path.read_text(encoding="utf-8")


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
def read_modern_module(run_context: RunContext | None = None) -> str:
    """Read this run's latest candidate modern_claims_engine.py, if one has been submitted."""
    run_id = _run_id_from(run_context)
    if run_id is None:
        return "No run is bound to this session; cannot read a candidate."
    registry = CandidateRegistry()
    latest = registry.latest(run_id)
    if latest is None:
        return "No candidate has been submitted for this run yet."
    return registry.code(latest["sha256"])


@tool
def write_modern_module(python_code: str, run_context: RunContext | None = None) -> str:
    """Submit complete modern_claims_engine.py code as this run's next candidate (stored by hash)."""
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
