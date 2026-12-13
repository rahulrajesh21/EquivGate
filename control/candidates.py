"""Candidate registry: every submitted candidate is checked, stored by hash and numbered per run.

Generators (AI agents or a developer PR) submit code through ``submit``; nothing writes a
shared file. Each run also gets its own workspace directory holding a readable copy of its
latest candidate, so concurrent runs never see each other's code.
"""

from __future__ import annotations

import ast
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, func, insert, select

from control import db
from control.runs import APPROVED, CREATED, GENERATING, VERIFYING, valid_run_id
from engine import ledger
from engine.artifacts import ArtifactStore


ROOT_DIR = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = ROOT_DIR / "workspace" / "runs"
CANDIDATE_FILENAME = "modern_claims_engine.py"
REQUIRED_ENTRYPOINT = "adjudicate_modern_claim"
MAX_CANDIDATE_BYTES = 512 * 1024
ACCEPTS_CANDIDATES = {CREATED, GENERATING, APPROVED, VERIFYING}


class CandidateRejected(ValueError):
    """The submission does not parse or lacks the required entrypoint; it is not stored."""


def run_workspace(run_id: str, root: Path | None = None) -> Path:
    if not valid_run_id(run_id):
        raise ValueError(f"Invalid run_id '{run_id}'")
    return (root or WORKSPACE_ROOT) / run_id


def check_candidate(code: str) -> None:
    if len(code.encode("utf-8")) > MAX_CANDIDATE_BYTES:
        raise CandidateRejected(f"Candidate exceeds {MAX_CANDIDATE_BYTES} bytes")
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise CandidateRejected(f"Candidate does not parse: line {exc.lineno}: {exc.msg}") from exc
    names = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if REQUIRED_ENTRYPOINT not in names:
        raise CandidateRejected(f"Candidate must define {REQUIRED_ENTRYPOINT}(claim, db_path) at module level")


class CandidateRegistry:
    def __init__(
        self,
        engine: Engine | None = None,
        artifacts: ArtifactStore | None = None,
        workspace_root: Path | None = None,
    ) -> None:
        self.engine = engine or db.get_engine()
        self.artifacts = artifacts or ArtifactStore()
        self.workspace_root = workspace_root or WORKSPACE_ROOT

    def submit(self, run_id: str, code: str, source: str) -> dict[str, Any]:
        """Validate, store by hash, and register as the run's next candidate."""
        check_candidate(code)
        data = code.encode("utf-8")
        digest = self.artifacts.put(data)
        t = db.candidates
        with ledger.transaction(self.engine) as conn:
            state = conn.execute(select(db.runs.c.state).where(db.runs.c.run_id == run_id)).scalar()
            if state is None:
                raise CandidateRejected(f"Unknown run '{run_id}'")
            if state not in ACCEPTS_CANDIDATES:
                # Once a run is awaiting approval or certified its code is frozen: a new candidate
                # would not be the code that was verified. Start a new run instead.
                raise CandidateRejected(f"Run '{run_id}' is {state}; it no longer accepts candidates")
            seq = int(conn.execute(select(func.coalesce(func.max(t.c.seq), 0)).where(t.c.run_id == run_id)).scalar()) + 1
            conn.execute(
                insert(t).values(
                    run_id=run_id,
                    seq=seq,
                    sha256=digest,
                    source=source,
                    line_count=len(code.splitlines()),
                    created_at=datetime.now(timezone.utc).isoformat(),
                )
            )
            ledger.append(
                conn, run_id, "CANDIDATE_SUBMITTED", source,
                {"seq": seq, "sha256": digest, "source": source, "line_count": len(code.splitlines())},
            )
        workspace = run_workspace(run_id, self.workspace_root)
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / CANDIDATE_FILENAME).write_bytes(data)
        return {"run_id": run_id, "seq": seq, "sha256": digest, "line_count": len(code.splitlines())}

    def latest(self, run_id: str) -> dict[str, Any] | None:
        t = db.candidates
        with self.engine.connect() as conn:
            row = conn.execute(select(t).where(t.c.run_id == run_id).order_by(t.c.seq.desc()).limit(1)).first()
        return dict(row._mapping) if row else None

    def history(self, run_id: str) -> list[dict[str, Any]]:
        t = db.candidates
        with self.engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(select(t).where(t.c.run_id == run_id).order_by(t.c.seq))]

    def code(self, digest: str) -> str:
        return self.artifacts.read(digest).decode("utf-8")

    def artifact_path(self, digest: str) -> Path:
        return self.artifacts.path(digest)
