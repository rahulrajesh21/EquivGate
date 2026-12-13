"""Deployment settings read from the environment at call time (never cached at import)."""

from __future__ import annotations

import os

DEV_ENV_NAMES = {"dev", "development", "local"}
TRUTHY = {"1", "true", "yes", "on"}


def environment() -> str:
    """Deployment environment. Defaults to 'production' so a missing setting fails closed."""
    return (os.getenv("EQUIVGATE_ENV") or "production").strip().lower()


def is_dev() -> bool:
    return environment() in DEV_ENV_NAMES


def env_flag(name: str) -> bool:
    return (os.getenv(name) or "").strip().lower() in TRUTHY


def mcp_enabled() -> bool:
    """The AgentOS MCP server stays off unless explicitly enabled."""
    return env_flag("EQUIVGATE_ENABLE_MCP")


def agentos_writes_exposed() -> bool:
    """Dev-only escape hatch to let os.agno.com run agents directly (bypasses the gates)."""
    return is_dev() and env_flag("EQUIVGATE_EXPOSE_AGENTOS_RUNS")


def bind_host() -> str:
    return os.getenv("EQUIVGATE_HOST") or "127.0.0.1"


def bind_port() -> int:
    return int(os.getenv("EQUIVGATE_PORT") or "7777")


def sandbox_backend() -> str:
    """'docker' (containers) or 'local' (restricted subprocess, dev only)."""
    configured = (os.getenv("EQUIVGATE_SANDBOX") or "").strip().lower()
    if configured:
        return configured
    return "local" if is_dev() else "docker"


def embedded_workers() -> int:
    """Worker threads started inside `python app.py` (dev default 2; deployed setups run control.worker)."""
    configured = os.getenv("EQUIVGATE_EMBEDDED_WORKERS")
    if configured is not None and configured.strip():
        return max(0, int(configured))
    return 2 if is_dev() else 0
