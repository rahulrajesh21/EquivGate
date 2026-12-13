"""Deny-by-default guard for state-changing routes.

AgentOS mounts its own run endpoints (POST /workflows/*/runs, /agents/*/runs, ...).
Calling them directly would skip every EquivGate gate: an engineer could start the
post-approval workflow or run the compliance agent without a ruling. Only the
EquivGate API under /api/ may change state; AgentOS stays readable for inspection.
"""

from __future__ import annotations

import json
from typing import Any

from control import settings


READ_METHODS = {"GET", "HEAD", "OPTIONS"}
API_PREFIX = "/api/"


def is_write_allowed(method: str, path: str) -> bool:
    if method.upper() in READ_METHODS:
        return True
    if path.startswith(API_PREFIX):
        return True  # EquivGate routes: each one is scope-checked and gated in code
    if method.upper() == "POST" and path.rstrip("/").endswith("/search"):
        return True  # read-only search endpoints, still scope-checked by AuthMiddleware
    return settings.agentos_writes_exposed()


class RouteGuardMiddleware:
    """Pure ASGI middleware returning 403 for any state-changing request outside /api/."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or is_write_allowed(scope.get("method", "GET"), scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        body = json.dumps(
            {
                "detail": (
                    "AgentOS run and write endpoints are internal-only. "
                    "Use the EquivGate API under /api/, which enforces the approval and release gates."
                )
            }
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
            }
        )
        await send({"type": "http.response.body", "body": body})
