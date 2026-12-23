"""Candidate registry: every submitted candidate is checked, stored by hash and numbered per run.

A candidate is a bundle of one or more Python modules (``{relative_path: source}``): a legacy
system made of many files can become a modern package of many modules. Each file is stored by
hash, and so is a canonical manifest naming every file's hash and the entry point. The manifest's
hash is the candidate's identity, so changing any one file is a different candidate.

Generators (AI agents or a developer PR) submit code through ``submit``; nothing writes a
shared file. Each run also gets its own workspace directory holding a readable copy of its
latest candidate, so concurrent runs never see each other's code.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from sqlalchemy import Engine, func, insert, select

from control import db
from control.runs import APPROVED, CREATED, GENERATING, VERIFYING, valid_run_id
from engine import ledger
from engine.artifacts import ArtifactStore
from engine.program import ProgramSpec
from engine.project import CandidateContract, load_project
from engine.sandbox_runner import ASSET_SUFFIXES, file_bytes


ROOT_DIR = Path(__file__).resolve().parent.parent
# EQUIVGATE_WORKSPACE_DIR moves the readable run copies and drafts elsewhere (the test suite uses a temp dir).
WORKSPACE_DIR = Path(os.getenv("EQUIVGATE_WORKSPACE_DIR") or ROOT_DIR / "workspace")
WORKSPACE_ROOT = WORKSPACE_DIR / "runs"
DRAFTS_ROOT = WORKSPACE_DIR / "drafts"
MAX_CANDIDATE_BYTES = 512 * 1024  # per file
MAX_BUNDLE_BYTES = 4 * 1024 * 1024
MAX_BUNDLE_FILES = 256
MANIFEST_FORMAT = "equivgate-candidate/1"
ACCEPTS_CANDIDATES = {CREATED, GENERATING, APPROVED, VERIFYING}


class CandidateRejected(ValueError):
    """The submission does not parse or lacks the required entrypoint; it is not stored."""


def run_workspace(run_id: str, root: Path | None = None) -> Path:
    if not valid_run_id(run_id):
        raise ValueError(f"Invalid run_id '{run_id}'")
    return (root or WORKSPACE_ROOT) / run_id


def normalize_path(path: str, program: ProgramSpec | None = None) -> str:
    """A bundle path: relative, forward slashes; a module (.py, importable parts) or a frontend asset. For a
    ``program``: any of its source files or an asset, wherever it is."""
    if not isinstance(path, str) or not path or "\\" in path or "\x00" in path:
        raise CandidateRejected(f"Invalid candidate file path {path!r}")
    pure = PurePosixPath(path)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in path.split("/")):
        raise CandidateRejected(f"Candidate file path {path!r} must be relative, without '.' or '..'")
    if program:
        if not (program.is_source(path) or is_asset(path)):
            raise CandidateRejected(f"Candidate file {path!r} must be one of {', '.join(program.sources)}")
        if not path.isprintable():
            raise CandidateRejected(f"Invalid candidate file path {path!r}")
        return pure.as_posix()
    if is_asset(path):
        if len(pure.parts) < 2 or pure.parts[0].endswith(".py"):
            raise CandidateRejected(f"Frontend file {path!r} must sit in a folder, e.g. web/{pure.name}")
        return pure.as_posix()
    if pure.suffix != ".py":
        raise CandidateRejected(f"Candidate file {path!r} must be a .py module")
    parts = [*pure.parts[:-1], pure.stem]
    if not all(part.isidentifier() for part in parts):
        raise CandidateRejected(f"Candidate file path {path!r} is not importable (use identifiers for each part)")
    if parts[0] in sys.stdlib_module_names:
        # It would shadow (or be shadowed by) the standard library module of the same name.
        raise CandidateRejected(f"Candidate file path {path!r} uses the standard library name '{parts[0]}'")
    return pure.as_posix()


def is_asset(path: str) -> bool:
    return PurePosixPath(path).suffix in ASSET_SUFFIXES


def module_name(path: str) -> str:
    """modern/engine.py -> modern.engine; pkg/__init__.py -> pkg."""
    pure = PurePosixPath(path)
    parts = [*pure.parts[:-1]] + ([] if pure.stem == "__init__" else [pure.stem])
    return ".".join(parts)


def check_bundle(files: Mapping[str, str], contract: CandidateContract | None = None) -> dict[str, str]:
    """Validate a bundle and return it with normalized paths; raises CandidateRejected.

    `contract` (default: the active project's) names the entry file and function it must have."""
    if not isinstance(files, Mapping) or not files:
        raise CandidateRejected("A candidate needs at least one file")
    if len(files) > MAX_BUNDLE_FILES:
        raise CandidateRejected(f"Candidate has {len(files)} files; at most {MAX_BUNDLE_FILES} are allowed")
    contract = contract or load_project().candidate
    out: dict[str, str] = {}
    total = 0
    for raw_path, code in files.items():
        path = normalize_path(raw_path, contract.program)
        if path in out:
            raise CandidateRejected(f"Candidate file {path!r} appears twice")
        if not isinstance(code, str):
            raise CandidateRejected(f"Candidate file {path!r} must be text")
        size = len(file_bytes(code))
        total += size
        if size > MAX_CANDIDATE_BYTES:
            raise CandidateRejected(f"Candidate file {path!r} exceeds {MAX_CANDIDATE_BYTES} bytes")
        if contract.program or is_asset(path):
            out[path] = code
            continue
        try:
            tree = ast.parse(code, filename=path)
        except SyntaxError as exc:
            raise CandidateRejected(f"Candidate file {path} does not parse: line {exc.lineno}: {exc.msg}") from exc
        if path == contract.filename and contract.entrypoint:
            names = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
            if contract.entrypoint not in names:
                raise CandidateRejected(f"Candidate must define {contract.signature} at module level in {path}")
        out[path] = code
    if total > MAX_BUNDLE_BYTES:
        raise CandidateRejected(f"Candidate exceeds {MAX_BUNDLE_BYTES} bytes in total")
    if contract.filename not in out:
        raise CandidateRejected(
            f"Candidate must include its entry module {contract.filename} defining {contract.signature}"
        )
    modules = [] if contract.program else [module_name(p) for p in out if not is_asset(p)]
    if len(set(modules)) != len(modules):
        raise CandidateRejected("Two candidate files map to the same module name")
    return dict(sorted(out.items()))


def check_candidate(code: str) -> None:
    """A single-module candidate: the project's entry file alone."""
    check_bundle({load_project().candidate.filename: code})


def as_bundle(code: str | Mapping[str, str]) -> dict[str, str]:
    """A plain string is a one-file candidate: the project's entry file."""
    if isinstance(code, str):
        return {load_project().candidate.filename: code}
    return dict(code)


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

    def submit(self, run_id: str, code: str | Mapping[str, str], source: str) -> dict[str, Any]:
        """Validate, store by hash, and register as the run's next candidate.

        `code` is either the entry module's source or a bundle {relative_path: source}."""
        files = check_bundle(as_bundle(code))
        contract = load_project().candidate
        file_entries = []
        for path, text in files.items():
            file_entries.append({
                "path": path, "sha256": self.artifacts.put(text.encode("utf-8")), "lines": len(text.splitlines()),
            })
        manifest = {
            "format": MANIFEST_FORMAT,
            "entry": {"path": contract.filename, "module": module_name(contract.filename),
                      "function": contract.entrypoint},
            "files": {f["path"]: f["sha256"] for f in file_entries},
        }
        digest = self.artifacts.put(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        line_count = sum(f["lines"] for f in file_entries)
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
                    line_count=line_count,
                    file_count=len(file_entries),
                    created_at=datetime.now(timezone.utc).isoformat(),
                )
            )
            ledger.append(
                conn, run_id, "CANDIDATE_SUBMITTED", source,
                {"seq": seq, "sha256": digest, "source": source, "line_count": line_count,
                 "entry": manifest["entry"], "files": file_entries},
            )
        self._write_workspace(run_id, files)
        return {"run_id": run_id, "seq": seq, "sha256": digest, "line_count": line_count,
                "file_count": len(file_entries), "files": [f["path"] for f in file_entries]}

    def _write_workspace(self, run_id: str, files: Mapping[str, str]) -> None:
        """Replace the run's readable copy with this candidate's files (no stale modules left)."""
        workspace = run_workspace(run_id, self.workspace_root)
        staging = workspace.with_name(f".{run_id}.{uuid.uuid4().hex[:8]}")
        for path, text in files.items():
            target = staging / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        shutil.rmtree(workspace, ignore_errors=True)
        staging.rename(workspace)

    def latest(self, run_id: str) -> dict[str, Any] | None:
        t = db.candidates
        with self.engine.connect() as conn:
            row = conn.execute(select(t).where(t.c.run_id == run_id).order_by(t.c.seq.desc()).limit(1)).first()
        return dict(row._mapping) if row else None

    def history(self, run_id: str) -> list[dict[str, Any]]:
        t = db.candidates
        with self.engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(select(t).where(t.c.run_id == run_id).order_by(t.c.seq))]

    def manifest(self, digest: str) -> dict[str, Any]:
        """The candidate's manifest, read from the store (integrity-checked)."""
        manifest = json.loads(self.artifacts.read(digest).decode("utf-8"))
        if not isinstance(manifest, dict) or manifest.get("format") != MANIFEST_FORMAT:
            raise ValueError(f"Artifact {digest} is not a candidate manifest")
        return manifest

    def files(self, digest: str) -> dict[str, str]:
        """Every file of the candidate, each read and hash-checked from the store."""
        return {path: self.artifacts.read(sha).decode("utf-8")
                for path, sha in sorted(self.manifest(digest)["files"].items())}

    def code(self, digest: str) -> str:
        """The entry module's source."""
        manifest = self.manifest(digest)
        return self.artifacts.read(manifest["files"][manifest["entry"]["path"]]).decode("utf-8")

    def materialize(self, digest: str, into: Path) -> Path:
        """Write the candidate's files under `into` (replacing what is there) for a replay."""
        files = self.files(digest)
        shutil.rmtree(into, ignore_errors=True)
        for path, text in files.items():
            normalize_path(path)  # the manifest came from the store, but never write outside `into`
            target = into / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return into


class CandidateDrafts:
    """A generator's unsubmitted edits for one run: files staged one at a time, then submitted together.

    A draft starts as a copy of the run's latest candidate, so patching one module keeps the others.
    Drafts are working copies only; nothing is evidence until `CandidateRegistry.submit`."""

    _lock = threading.Lock()

    def __init__(self, registry: CandidateRegistry | None = None, root: Path | None = None) -> None:
        self.registry = registry or CandidateRegistry()
        self.root = root or DRAFTS_ROOT

    def _path(self, run_id: str) -> Path:
        if not valid_run_id(run_id):
            raise ValueError(f"Invalid run_id '{run_id}'")
        return self.root / f"{run_id}.json"

    def _save(self, run_id: str, files: dict[str, str]) -> None:
        path = self._path(run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}")
        tmp.write_text(json.dumps(files, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)

    def get(self, run_id: str) -> dict[str, str] | None:
        path = self._path(run_id)
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    def current(self, run_id: str) -> tuple[dict[str, str], str]:
        """The files a generator is working on, and where they come from: draft, latest or empty."""
        draft = self.get(run_id)
        if draft is not None:
            return draft, "draft"
        latest = self.registry.latest(run_id)
        if latest is not None:
            return self.registry.files(latest["sha256"]), "latest"
        return {}, "empty"

    def write(self, run_id: str, path: str, code: str) -> dict[str, str]:
        path = normalize_path(path)
        if len(code.encode("utf-8")) > MAX_CANDIDATE_BYTES:
            raise CandidateRejected(f"Candidate file {path!r} exceeds {MAX_CANDIDATE_BYTES} bytes")
        with self._lock:
            files, _ = self.current(run_id)
            files[path] = code
            if len(files) > MAX_BUNDLE_FILES:
                raise CandidateRejected(f"A candidate may have at most {MAX_BUNDLE_FILES} files")
            self._save(run_id, files)
            return files

    def delete(self, run_id: str, path: str) -> dict[str, str]:
        path = normalize_path(path)
        with self._lock:
            files, _ = self.current(run_id)
            if path not in files:
                raise CandidateRejected(f"The candidate has no file {path!r}")
            del files[path]
            self._save(run_id, files)
            return files

    def submit(self, run_id: str, source: str) -> dict[str, Any]:
        """Submit the draft as the run's next candidate; the draft is kept if it is rejected."""
        with self._lock:
            draft = self.get(run_id)
            if draft is None:
                raise CandidateRejected("Nothing staged: write files with write_candidate_file(...) first")
            info = self.registry.submit(run_id, draft, source=source)
            self.discard(run_id)
            return info

    def discard(self, run_id: str) -> None:
        self._path(run_id).unlink(missing_ok=True)
