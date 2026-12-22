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


def is_this_machine(host: str) -> bool:
    """Whether a Host header names this computer: a loopback name, the address the server listens on, or one of
    EQUIVGATE_ALLOWED_HOSTS."""
    name = host.strip().lower()
    name = name[1:].partition("]")[0] if name.startswith("[") else name.partition(":")[0]
    return (name in {"localhost", "127.0.0.1", "::1", settings.bind_host().lower(), *settings.allowed_hosts()}
            or name.endswith(".localhost"))


class LocalNamesMiddleware:
    """In dev the API hands a token to whoever asks. A web page elsewhere can point its own name at this machine (DNS
    rebinding) and would then be allowed to ask, so a request must name this machine."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        host = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"host"), "")
        if scope["type"] != "http" or not settings.is_dev() or is_this_machine(host):
            await self.app(scope, receive, send)
            return
        await _refuse(send, 421, f"This development server does not answer to the name {host[:200]!r}. "
                                 "Open it as localhost, or list the name in EQUIVGATE_ALLOWED_HOSTS.")


async def _refuse(send: Any, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


class RouteGuardMiddleware:
    """Pure ASGI middleware returning 403 for any state-changing request outside /api/."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or is_write_allowed(scope.get("method", "GET"), scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        await _refuse(send, 403, "AgentOS run and write endpoints are internal-only. "
                                 "Use the EquivGate API under /api/, which enforces the approval and release gates.")
