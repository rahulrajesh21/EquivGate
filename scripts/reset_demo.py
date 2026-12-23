"""Reset EquivGate demo state in under 1 second."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from control import db, settings
from engine.artifacts import ArtifactStore
from engine.plugins import StateHandle
from engine.project import load_project


from control.candidates import WORKSPACE_ROOT as RUN_WORKSPACES_DIR  # noqa: E402
from control.verification import CLONES_ROOT as CLONES_DIR  # noqa: E402


def _empty_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def reset_demo_state() -> dict[str, object]:
    """Dev only: wipe runs, jobs, candidates, evidence, clones, run workspaces and artifacts."""
    if not settings.is_dev():
        raise RuntimeError("reset_demo_state deletes all evidence and only runs with EQUIVGATE_ENV=dev")
    # 1. Per-run clones, workspaces and content-addressed artifacts
    _empty_dir(CLONES_DIR)
    _empty_dir(RUN_WORKSPACES_DIR)
    _empty_dir(ArtifactStore().root)

    # 2. Every control-plane table, including the append-only ledger (dev only: drop and recreate)
    db.reset_schema(db.get_engine())

    # 3. The active project's baseline state and training fixture exist (its seed rebuilds them)
    project = load_project()
    if not project.baseline_path.exists() or (project.inputs and not project.inputs.train_path.exists()):
        project.seed()
    snapshot = project.state.snapshot(StateHandle(project.baseline_path))

    return {
        "ok": True,
        "clones_cleared": True,
        "run_workspaces_cleared": True,
        "control_db_cleared": True,
        "project": project.id,
        "baseline_rows": {table: len(rows) for table, rows in snapshot.items()},
        "train_cases": len(project.inputs.cases("train")) if project.inputs else 0,
    }


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(override=True)
    summary = reset_demo_state()
    print(json.dumps(summary))
