"""The release itself: logged but not executed in SHADOW mode, and only with cutover:commit in PRODUCTION."""

from __future__ import annotations

from typing import Any

from engine.audit_store import AuditStore

TOOL_NAME = "commit_cutover_release"  # the name the virtual write ledger records


def commit_release(store: AuditStore, run_id: str, mode: str, claims: dict[str, Any], *, certificate_summary: str,
                   certificate_sha256: str, candidate_sha256: str) -> dict[str, Any]:
    """Release the certified candidate, identified by hash.

    The deploy target receives the candidate ``candidate_sha256`` (its manifest, naming every module's hash)
    from the artifact store, never a file path, so the code that ships is byte-for-byte the code the
    certificate covers."""
    args = {"certificate_summary": certificate_summary, "certificate_sha256": certificate_sha256,
            "candidate_sha256": candidate_sha256}

    def log(status: str) -> int:
        return store.record_virtual_write(run_id=run_id, mode=mode, tool_name=TOOL_NAME,
                                          actor_role=str(claims.get("role") or "unknown"), args=args,
                                          actor_sub=claims.get("sub"), status=status)

    if mode == "SHADOW":
        return {
            "intercepted": True, "status": "INTERCEPTED_SHADOW", "ledger_id": log("INTERCEPTED_SHADOW"),
            "mode": "SHADOW", "tool_name": TOOL_NAME,
            "message": f"Privileged write '{TOOL_NAME}' blocked in SHADOW mode and logged to virtual_write_ledger.",
        }
    if "cutover:commit" not in set(claims.get("scopes") or []):
        log("BLOCKED_MISSING_SCOPE")
        raise PermissionError(f"Forbidden: '{TOOL_NAME}' in PRODUCTION mode requires 'cutover:commit' scope in JWT claims.")
    log("EXECUTED_PRODUCTION")
    return {"ok": True, "committed": True, "run_id": run_id, **args}
