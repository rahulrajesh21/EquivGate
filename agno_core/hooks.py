"""Runtime write-interception tool_hooks for Shadow vs. Production safety."""

from __future__ import annotations

import json
from typing import Any, Callable

from agno.run import RunContext
from engine.audit_store import AuditStore


PRIVILEGED_WRITE_TOOLS = {"commit_cutover_release", "dispatch_payout_batch"}


def write_interception_hook(
    run_context: RunContext | None,
    function_name: str,
    function_call: Callable[..., Any],
    arguments: dict[str, Any],
) -> Any:
    """Intercept privileged write tools in SHADOW mode or enforce cutover:commit in PRODUCTION."""
    if function_name not in PRIVILEGED_WRITE_TOOLS:
        return function_call(**arguments)

    session_state = getattr(run_context, "session_state", None) or {}
    dependencies = getattr(run_context, "dependencies", None) or {}
    mode = str(session_state.get("mode", "SHADOW")).upper()
    run_id = str(session_state.get("run_id") or getattr(run_context, "run_id", None) or "unknown")
    actor_role = str(dependencies.get("role") or session_state.get("actor_role") or "unknown")
    actor_sub = dependencies.get("sub")

    store = AuditStore()

    if mode == "SHADOW":
        ledger_id = store.record_virtual_write(
            run_id=run_id,
            mode="SHADOW",
            tool_name=function_name,
            actor_role=actor_role,
            args=arguments,
            actor_sub=actor_sub,
            status="INTERCEPTED_SHADOW",
        )
        return json.dumps(
            {
                "intercepted": True,
                "status": "INTERCEPTED_SHADOW",
                "ledger_id": ledger_id,
                "mode": "SHADOW",
                "tool_name": function_name,
                "message": (
                    f"Privileged write '{function_name}' blocked in SHADOW mode and logged to virtual_write_ledger."
                ),
            }
        )

    # PRODUCTION mode: require cutover:commit in verified JWT claims inside run_context.dependencies
    scopes = dependencies.get("scopes")
    if scopes is None and isinstance(dependencies.get("jwt_claims"), dict):
        scopes = dependencies["jwt_claims"].get("scopes")
    scope_set = set(scopes or [])

    if "cutover:commit" not in scope_set:
        store.record_virtual_write(
            run_id=run_id,
            mode="PRODUCTION",
            tool_name=function_name,
            actor_role=actor_role,
            args=arguments,
            actor_sub=actor_sub,
            status="BLOCKED_MISSING_SCOPE",
        )
        raise PermissionError(
            f"Forbidden: '{function_name}' in PRODUCTION mode requires 'cutover:commit' scope in JWT claims."
        )

    result = function_call(**arguments)
    store.record_virtual_write(
        run_id=run_id,
        mode="PRODUCTION",
        tool_name=function_name,
        actor_role=actor_role,
        args=arguments,
        actor_sub=actor_sub,
        status="EXECUTED_PRODUCTION",
    )
    return result
