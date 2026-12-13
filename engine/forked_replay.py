"""Forked SQLite clone replay harness for Legacy vs. Modern equivalence."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from engine.diff_classifier import classify_replay_diff
from engine.sandbox_runner import run_modern_sandbox
from legacy.entrypoint import run_legacy_batch


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_MASTER_DB = ROOT_DIR / "data" / "legacy_master.db"
DEFAULT_CLONES_DIR = ROOT_DIR / "data" / "clones"
DEFAULT_CLAIMS_PATH = ROOT_DIR / "fixtures" / "claims_50.json"
DEFAULT_MODERN_ENGINE = ROOT_DIR / "workspace" / "modern_claims_engine.py"


LEGACY_CODE_DIR = ROOT_DIR / "legacy"


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def input_set_hashes(
    claims_file: Path | None = None, master_db: Path | None = None, legacy_dir: Path | None = None
) -> dict[str, str]:
    """Hashes of everything a replay's verdict depends on besides the candidate."""
    legacy = legacy_dir or LEGACY_CODE_DIR
    legacy_digest = hashlib.sha256()
    for path in sorted(legacy.glob("*.py")):
        legacy_digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return {
        "claims_sha256": _file_sha256(claims_file or DEFAULT_CLAIMS_PATH),
        "baseline_db_sha256": _file_sha256(master_db or DEFAULT_MASTER_DB),
        "legacy_code_sha256": legacy_digest.hexdigest(),
    }


def snapshot_database(db_path: str | Path) -> dict[str, list[dict[str, Any]]]:
    """Export ordered snapshots of policy_accumulators and claim_ledger from a SQLite DB."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        acc_rows = [
            dict(r)
            for r in cur.execute(
                "SELECT policy_id, annual_limit, annual_payout_used, deductible_remaining, claims_count, last_claim_id "
                "FROM policy_accumulators ORDER BY policy_id"
            ).fetchall()
        ]
        ledger_rows = [
            dict(r)
            for r in cur.execute(
                "SELECT claim_id, policy_id, status, payout_amount, deductible_applied, reason_code, "
                "filing_lag_days, state, storm_tier "
                "FROM claim_ledger ORDER BY claim_id"
            ).fetchall()
        ]
        return {
            "policy_accumulators": acc_rows,
            "claim_ledger": ledger_rows,
        }
    finally:
        conn.close()


def run_forked_replay(
    run_id: str,
    iteration: int,
    enforce_30d_ruling: bool = False,
    master_db_path: str | Path | None = None,
    clones_dir: str | Path | None = None,
    claims_path: str | Path | None = None,
    modern_engine_path: str | Path | None = None,
) -> dict[str, Any]:
    """Clone legacy_master.db into isolated legacy/modern DBs, replay 50 claims, and classify diffs."""
    master_db = Path(master_db_path) if master_db_path else DEFAULT_MASTER_DB
    target_clones_dir = Path(clones_dir) if clones_dir else DEFAULT_CLONES_DIR
    claims_file = Path(claims_path) if claims_path else DEFAULT_CLAIMS_PATH
    modern_file = Path(modern_engine_path) if modern_engine_path else DEFAULT_MODERN_ENGINE

    inputs = input_set_hashes(claims_file, master_db)
    target_clones_dir.mkdir(parents=True, exist_ok=True)
    legacy_clone = target_clones_dir / f"run_{run_id}_iter_{iteration}_legacy.db"
    modern_clone = target_clones_dir / f"run_{run_id}_iter_{iteration}_modern.db"

    shutil.copy2(master_db, legacy_clone)
    shutil.copy2(master_db, modern_clone)

    claims: list[dict[str, Any]] = json.loads(claims_file.read_text(encoding="utf-8"))

    # Legacy baseline run (15-day rule)
    legacy_results = run_legacy_batch(claims, str(legacy_clone), filing_window_days=15)
    legacy_snapshot = snapshot_database(legacy_clone)

    # 30-day deterministic reference evaluation when enforce_30d_ruling=True
    reference_30d_results: list[dict[str, Any]] | None = None
    reference_30d_snapshot: dict[str, list[dict[str, Any]]] | None = None
    if enforce_30d_ruling:
        ref_clone = target_clones_dir / f"run_{run_id}_iter_{iteration}_ref30d.db"
        shutil.copy2(master_db, ref_clone)
        reference_30d_results = run_legacy_batch(claims, str(ref_clone), filing_window_days=30)
        reference_30d_snapshot = snapshot_database(ref_clone)

    # Modern isolated subprocess run
    sandbox_out = run_modern_sandbox(
        claims=claims,
        modern_db_path=modern_clone,
        modern_engine_path=modern_file,
    )

    if not sandbox_out.get("ok"):
        return {
            "status": "SANDBOX_ERROR",
            "run_id": run_id,
            "iteration": iteration,
            "enforce_30d_ruling": enforce_30d_ruling,
            "matched": 0,
            "total": len(claims),
            "migration_bug_count": 0,
            "regulatory_conflict_count": 0,
            "db_row_mismatch_count": 0,
            "total_dollar_drift": "0.00",
            "migration_bugs": [],
            "db_row_diffs": [],
            "regulatory_conflicts": [],
            "error": sandbox_out.get("error", "Unknown sandbox error"),
            "inputs": inputs,
            "legacy_clone_path": str(legacy_clone),
            "modern_clone_path": str(modern_clone),
        }

    modern_results = sandbox_out["results"]
    modern_snapshot = snapshot_database(modern_clone)

    report = classify_replay_diff(
        claims=claims,
        legacy_results=legacy_results,
        modern_results=modern_results,
        legacy_snapshot=legacy_snapshot,
        modern_snapshot=modern_snapshot,
        enforce_30d_ruling=enforce_30d_ruling,
        reference_30d_results=reference_30d_results,
        reference_30d_snapshot=reference_30d_snapshot,
    )
    report["run_id"] = run_id
    report["iteration"] = iteration
    report["inputs"] = inputs
    report["enforce_30d_ruling"] = enforce_30d_ruling
    report["legacy_clone_path"] = str(legacy_clone)
    report["modern_clone_path"] = str(modern_clone)
    report["legacy_results"] = legacy_results
    report["modern_results"] = modern_results
    report["legacy_snapshot"] = legacy_snapshot
    report["modern_snapshot"] = modern_snapshot
    return report
