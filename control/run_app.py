"""The web app of a run, next to the old one, for a person to try: the console's "Run side by side" (dev only).

The new server is the run's latest code, read from the store, and runs in the sandbox (``control.web_apps``).
"""

from __future__ import annotations

from typing import Any

from control import web_apps
from control.candidates import CandidateRegistry
from control.gates import GateError
from control.web_check import CannotCompare
from engine.project import load_project
from engine.sandbox_server import SandboxDown, ServerFailed
from module_check.webapp import AppSpec


def _key(run_id: str) -> str:
    return f"run:{run_id}"  # a folder's pair is named by its path


def status(run_id: str) -> dict[str, Any]:
    """Whether the run's code has a web app, and the addresses of the old and the new one if they run."""
    spec, latest = AppSpec.from_project(load_project()), CandidateRegistry().latest(run_id)
    if spec is None:
        return {"available": False, "reason": "This project has no web app (no app: section in project.yaml)."}
    if latest is None or spec.modern not in CandidateRegistry().manifest(latest["sha256"])["files"]:
        return {"available": False, "reason": f"The run's code has no {spec.modern} yet."}
    return {"available": True, "modern_module": spec.modern, "running": web_apps.links(_key(run_id))}


def start(run_id: str) -> dict[str, Any]:
    now = status(run_id)
    if not now["available"]:
        raise GateError(409, now["reason"])
    project, registry = load_project(), CandidateRegistry()
    spec, latest = web_apps.AppSpec.of(project), registry.latest(run_id)
    assert spec and latest
    try:
        running = web_apps.start(_key(run_id), project, spec, registry.files(latest["sha256"]), now["modern_module"], latest["sha256"])
    except ServerFailed as exc:
        raise GateError(409, f"The modernized app did not start:\n{exc}") from exc
    except (ValueError, OSError, CannotCompare, SandboxDown) as exc:
        raise GateError(409, str(exc)) from exc
    return {**now, "running": running}


def stop(run_id: str) -> None:
    web_apps.stop(_key(run_id))
