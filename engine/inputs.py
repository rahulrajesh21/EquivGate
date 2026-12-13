"""Input sets for replays: a visible training set and a hidden, per-run holdout set.

At run creation the project config and inputs are pinned by hash (INPUTS_PINNED ledger entry):
  * project_sha256 / rules: the configuration (adapters, comparison spec, rule registry) in force.
  * train: the project's training fixture. The generator gets diffs on these and may iterate.
  * holdout: generated for this run by the project's InputSource from a random seed that is never
    stored, so nobody can predict it. It must include every rule's required boundary cases. The
    generator never sees it; only approvers who did not submit the run can see its details.
  * baseline_db: the state every replay forks from.
  * legacy_code_sha256: the legacy code the expected outputs come from.

Holdout and baseline are stored in the content-addressed artifact store, so a replay can be
reproduced exactly from the ledger.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import Connection, Engine

from engine import ledger
from engine.artifacts import ArtifactStore
from engine.project import Project, load_project


Split = Literal["train", "holdout"]


class InputsNotPinned(RuntimeError):
    pass


def legacy_code_sha256(project: Project | None = None) -> str:
    code_dir = (project or load_project()).legacy.code_dir
    digest = hashlib.sha256()
    for path in sorted(code_dir.rglob("*.py")) if code_dir else []:
        digest.update(str(path.relative_to(code_dir)).encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def pin_inputs(conn: Connection, run_id: str, actor: str, artifacts: ArtifactStore | None = None,
               seed: int | None = None, project: Project | None = None) -> dict[str, Any]:
    """Store this run's configuration hash and train/holdout/baseline inputs, and record them in the ledger."""
    project = project or load_project()
    artifacts = artifacts or ArtifactStore()
    train = project.inputs.cases("train")
    boundaries = project.required_boundary_cases()
    holdout = project.inputs.cases(
        "holdout", seed=seed if seed is not None else secrets.randbits(64), baseline=project.baseline_path,
        required_boundary_cases=boundaries,
    )
    payload = {
        "project_id": project.id,
        "project_sha256": project.sha256,
        "rules": {rid: rule.sha256 for rid, rule in sorted(project.rules.items())},
        "train_sha256": artifacts.put(ledger.canonical_json(train)),
        "train_count": len(train),
        "holdout_sha256": artifacts.put(ledger.canonical_json(holdout)),
        "holdout_count": len(holdout),
        "holdout_generator": project.inputs.holdout_generator,
        "baseline_db_sha256": artifacts.put(project.baseline_path.read_bytes()),
        "legacy_code_sha256": legacy_code_sha256(project),
        "required_boundary_cases": boundaries,
    }
    ledger.append(conn, run_id, "INPUTS_PINNED", actor, payload)
    return payload


def pinned_inputs(engine: Engine, run_id: str, conn: Connection | None = None) -> dict[str, Any]:
    pinned = ledger.entries(engine, run_id=run_id, kinds={"INPUTS_PINNED"}, conn=conn)
    if not pinned:
        raise InputsNotPinned(f"Run '{run_id}' has no pinned inputs")
    return pinned[-1]["payload"]


def load_cases(pinned: dict[str, Any], split: Split, artifacts: ArtifactStore | None = None) -> list[dict[str, Any]]:
    """The split's cases, read by hash (the read fails if the stored bytes were altered)."""
    return json.loads((artifacts or ArtifactStore()).read(pinned[f"{split}_sha256"]))


def baseline_path(pinned: dict[str, Any], artifacts: ArtifactStore | None = None) -> Path:
    store = artifacts or ArtifactStore()
    store.read(pinned["baseline_db_sha256"])  # verifies the bytes before anything forks from them
    return store.path(pinned["baseline_db_sha256"])
