"""Cutover Certificate builder (JSON + Markdown) for EquivGate."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.audit_store import AuditStore


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_MODERN_ENGINE = ROOT_DIR / "workspace" / "modern_claims_engine.py"


def build_cutover_certificate(
    run_id: str,
    audit_store: AuditStore | None = None,
    modern_engine_path: str | Path | None = None,
    legacy_modules: list[str] | None = None,
    bulletin_clauses: list[str] | None = None,
) -> dict[str, Any]:
    """Generate a structured JSON and Markdown Cutover Certificate for a verified run."""
    store = audit_store or AuditStore()
    modern_file = Path(modern_engine_path) if modern_engine_path else DEFAULT_MODERN_ENGINE

    code_text = modern_file.read_text(encoding="utf-8") if modern_file.exists() else ""
    code_hash = hashlib.sha256(code_text.encode("utf-8")).hexdigest() if code_text else ""
    code_lines = len(code_text.splitlines()) if code_text else 0

    replay_runs = store.get_replay_runs(run_id)
    virtual_writes = store.get_virtual_writes(run_id)
    rulings = store.get_compliance_rulings(run_id)

    clauses = bulletin_clauses or ["Bulletin 2026-04 Sec 4.2 (30-Day Filing Window)"]
    modules = legacy_modules or ["legacy/entrypoint.py"]
    latest_ruling = rulings[-1] if rulings else None
    final_replay = replay_runs[-1] if replay_runs else None

    certificate_json: dict[str, Any] = {
        "certificate_type": "EQUIVGATE_CUTOVER_CERTIFICATE",
        "run_id": run_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "bulletin_clauses": clauses,
        "legacy_modules": modules,
        "modern_artifact": {
            "path": str(modern_file),
            "sha256": code_hash,
            "line_count": code_lines,
        },
        "compliance_ruling": latest_ruling,
        "replay_iterations": [
            {
                "iteration": r["iteration"],
                "status": r["status"],
                "matched": r["matched"],
                "total": r["total"],
                "migration_bug_count": r["migration_bug_count"],
                "regulatory_conflict_count": r["regulatory_conflict_count"],
                "db_row_mismatch_count": r["db_row_mismatch_count"],
                "total_dollar_drift": r["total_dollar_drift"],
            }
            for r in replay_runs
        ],
        "virtual_write_ledger": virtual_writes,
        "cutover_ready": bool(
            final_replay
            and final_replay["status"] == "EQUIVALENT"
            and int(final_replay["matched"]) == int(final_replay["total"])
            and int(final_replay["db_row_mismatch_count"]) == 0
        ),
    }

    lines = [
        f"# EquivGate Cutover Certificate — Run `{run_id}`",
        "",
        f"- **Generated At:** {certificate_json['generated_at']}",
        f"- **Cutover Ready:** `{certificate_json['cutover_ready']}`",
        f"- **Modern Artifact:** `{modern_file.name}` (`{code_lines}` lines, sha256 `{code_hash[:16]}...`)",
        f"- **Legacy Modules:** {', '.join(modules)}",
        f"- **Regulatory Clauses:** {', '.join(clauses)}",
        "",
        "## Compliance Officer Ruling",
    ]
    if latest_ruling:
        lines.extend(
            [
                f"- **Ruling ID:** `{latest_ruling['id']}`",
                f"- **Decision:** `{latest_ruling['decision']}`",
                f"- **Officer (`sub`):** `{latest_ruling['officer_sub']}`",
                f"- **Rationale:** {latest_ruling['rationale']}",
            ]
        )
    else:
        lines.append("- None recorded.")

    lines.extend(["", "## Replay Iteration Proofs"])
    for r in replay_runs:
        lines.append(
            f"- Iter {r['iteration']}: `{r['status']}` "
            f"({r['matched']}/{r['total']}, bugs={r['migration_bug_count']}, "
            f"conflicts={r['regulatory_conflict_count']}, db_diffs={r['db_row_mismatch_count']}, "
            f"drift=${r['total_dollar_drift']})"
        )

    lines.extend(["", "## Virtual Write Ledger"])
    if virtual_writes:
        for vw in virtual_writes:
            lines.append(
                f"- Entry `{vw['id']}`: `{vw['tool_name']}` mode=`{vw['mode']}` "
                f"actor=`{vw['actor_role']}` status=`{vw['status']}`"
            )
    else:
        lines.append("- No intercepted writes recorded.")

    return {
        "json": certificate_json,
        "markdown": "\n".join(lines) + "\n",
    }
