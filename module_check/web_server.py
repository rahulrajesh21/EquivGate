"""Whether a candidate's web server works as a whole: it answers the recorded browser requests as the old server did,
first with the old engine's recorded answers and then with the candidate's own engine and database, carries the old
frontend unchanged, and starts in the sandbox.

``control.verification`` asks this for every candidate of a project with a web app (``app:`` in project.yaml), so a run
cannot be certified with a server that is missing or broken.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from control.candidates import module_name
from engine.project import Project
from engine.sandbox_server import SandboxedServer, ServerFailed
from module_check.planner import plan_migration
from module_check.verifier import ModuleVerifier
from module_check.webapp import AppRecording, AppSpec


def check_web_server(project: Project, files: Mapping[str, str], baseline: Path, work_root: Path,
                     params: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """{"ok", "requests", "matched", "problem"} of the server among ``files``, or None when the project has no web app.
    ``params``: the approved rules' values, with which the old system is run."""
    spec = AppSpec.from_project(project)
    if spec is None:
        return None

    def result(problem: dict[str, Any] | None, matched: int = 0, requests: int = len(spec.requests)) -> dict[str, Any]:
        return {"ok": problem is None, "requests": requests, "matched": matched, "problem": problem}

    if spec.modern not in files:
        return result(_problem(f"{spec.server.name} serves the web app.", f"The code has no {spec.modern}.",
                               f"Port {spec.server.name} to {spec.modern}."))
    for path, text in spec.assets().items():
        if files.get(path) != text:
            return result(_problem("The frontend is carried over unchanged.", f"{path} is {'changed' if path in files else 'missing'}.",
                                   f"Leave {path} out: EquivGate adds the old file."))

    work_root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="web_server_", dir=work_root))
    try:
        plan = plan_migration(project)
        checker = ModuleVerifier(project, plan, [], baseline, work, params=params or None)
        checker.prepare()
        assert checker.app is not None
        task = next(t for t in plan.tasks if spec.modern in t.owned_files)
        for whole in (False, True):  # the server on its own first: then it is clear which side a difference comes from
            critique, stats = checker.app_check(task, dict(files), 0, whole=whole)
            matched, requests = int(stats.get("matched") or 0), int(stats["requests"])
            if critique and whole:
                critique.required_fix = (f"{spec.modern} on its own passes this request, so the difference comes from "
                                         f"{project.candidate.filename} or a module it uses. An option that the server passes "
                                         f"(evidence.request) must be followed, whatever the default is.")
            if critique:
                return result(critique.to_payload(), matched, requests)
        return result(_start_problem(spec, checker.app, files, baseline), matched, requests)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _start_problem(spec: AppSpec, recorded: AppRecording, files: Mapping[str, str], baseline: Path) -> dict[str, Any] | None:
    """Start the server as a person would, with nothing stubbed, and ask for the first page."""
    legacy = f"{spec.server.name} starts and answers on the port in {spec.port_env}."
    fix = (f"Make `python {spec.modern}` serve on the port in {spec.port_env}, with the database in {spec.db_env} "
           f"(`if __name__ == \"__main__\": serve()`).")
    first = next((i for i, sent in enumerate(recorded.requests) if sent["method"] == "GET" and "$" not in sent["path"]), None)
    try:
        with SandboxedServer(files, spec.modern, module_name(spec.modern), baseline, spec.port_env, spec.db_env) as server:
            if first is None:
                return None
            path, want = recorded.requests[first]["path"], recorded.expected[first]["view"]["status"]
            got = server.request("GET", path, [], b"")
            if got.get("status") == want:
                return None
            said = got.get("status") or f"nothing ({got.get('error')})"
            return _problem(f"GET {path} answers {want}.", f"The started server answers {said}.\n{server.printed()}".strip(), fix)
    except ServerFailed as exc:
        return _problem(legacy, f"The new server did not start: {exc}", fix)


def _problem(legacy: str, observed: str, fix: str) -> dict[str, Any]:
    return {"function": "web server", "legacy_behavior": legacy, "observed_divergence": observed, "required_fix": fix}
