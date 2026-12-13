"""Reset EquivGate demo state in under 1 second."""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from control import db, settings
from engine.artifacts import ArtifactStore
from fixtures.seed_data import CLAIMS_50_PATH, MASTER_DB_PATH, seed_all


CLONES_DIR = ROOT_DIR / "data" / "clones"
RUN_WORKSPACES_DIR = ROOT_DIR / "workspace" / "runs"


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

    # 4. Re-verify data/legacy_master.db and fixtures/claims_50.json
    if not MASTER_DB_PATH.exists() or not CLAIMS_50_PATH.exists():
        seed_all()

    claims = json.loads(CLAIMS_50_PATH.read_text(encoding="utf-8"))
    if len(claims) != 50:
        seed_all()
        claims = json.loads(CLAIMS_50_PATH.read_text(encoding="utf-8"))

    conn = sqlite3.connect(str(MASTER_DB_PATH))
    try:
        policy_count = conn.execute("SELECT COUNT(*) FROM policy_accumulators").fetchone()[0]
        ledger_count = conn.execute("SELECT COUNT(*) FROM claim_ledger").fetchone()[0]
    finally:
        conn.close()

    return {
        "ok": True,
        "clones_cleared": True,
        "run_workspaces_cleared": True,
        "control_db_cleared": True,
        "master_policies": policy_count,
        "master_ledger_rows": ledger_count,
        "claims_count": len(claims),
    }


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(override=True)
    summary = reset_demo_state()
    print(json.dumps(summary))
