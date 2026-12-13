"""Browser smoke check of an integrated web app: the page loads and a short scripted session works in a real
(headless) browser, on the legacy app and on the migrated one, with the same visible results.

The HTTP replay already proves every response matches; this proves the frontend actually runs on the new
server: scripts load, no console errors, no failed requests, clicks reach the API and the page updates.
The script is the project's ``app.smoke`` list (see engine/node_runner/browser_smoke.js for the step kinds).

EQUIVGATE_BROWSER_SMOKE: ``auto`` (default: run it when a Chromium-family browser is found) or ``off``.
EQUIVGATE_BROWSER: the browser executable, when it is not in a usual place.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from engine.plugins import _find_node as find_node
from swarm import launcher
from swarm.webapp import AppSpec

SMOKE_JS = Path(__file__).resolve().parents[1] / "engine" / "node_runner" / "browser_smoke.js"
SMOKE_TIMEOUT = 120
BROWSER_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
)
BROWSER_COMMANDS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge")


def smoke_mode() -> str:
    mode = (os.getenv("EQUIVGATE_BROWSER_SMOKE") or "auto").strip().lower()
    if mode not in {"auto", "off"}:
        raise ValueError(f"Unknown EQUIVGATE_BROWSER_SMOKE '{mode}' (expected auto or off)")
    return mode


def find_browser() -> str | None:
    explicit = os.getenv("EQUIVGATE_BROWSER")
    if explicit:
        return explicit if Path(explicit).exists() or shutil.which(explicit) else None
    for path in BROWSER_PATHS:
        if Path(path).exists():
            return path
    for name in BROWSER_COMMANDS:
        found = shutil.which(name)
        if found:
            return found
    return None


def smoke_steps(project: Any) -> list[dict[str, Any]]:
    return list((project.config.get("app") or {}).get("smoke") or [])


def drive(browser: str, url: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Run the steps in a headless browser against a running app."""
    node = find_node()
    if node is None:
        return {"ok": False, "error": "node is not installed", "steps": []}
    payload = json.dumps({"browser": browser, "url": url, "steps": steps})
    try:
        proc = subprocess.run([node, str(SMOKE_JS)], input=payload, capture_output=True, text=True,
                              timeout=SMOKE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"the browser session took longer than {SMOKE_TIMEOUT}s", "steps": []}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "error": (proc.stderr or proc.stdout or "no output")[-400:], "steps": []}


def _mask(text: str, patterns: list[str]) -> str:
    for pattern in patterns:
        text = re.sub(pattern, "<generated id>", text)
    return text


def run_smoke(project: Any, workspace: Path) -> dict[str, Any]:
    """Smoke-check the app in ``workspace`` against the legacy app. Never raises: the outcome is a report.

    status: passed | failed (the migrated app) | script_broken (the legacy app fails the script too) | skipped"""
    spec = AppSpec.from_project(project)
    steps = smoke_steps(project)
    if spec is None or not steps:
        return {"status": "skipped", "reason": "The project defines no browser smoke script (app.smoke)."}
    if smoke_mode() == "off":
        return {"status": "skipped", "reason": "EQUIVGATE_BROWSER_SMOKE=off."}
    browser = find_browser()
    if browser is None:
        return {"status": "skipped", "reason": "No Chromium-family browser found (set EQUIVGATE_BROWSER)."}
    root = Path(tempfile.mkdtemp(prefix="equivgate-smoke-"))
    servers: list[launcher.Server] = []
    report: dict[str, Any] = {"steps": len(steps), "browser": Path(browser).name}
    try:
        for name in ("legacy", "modern"):
            shutil.copyfile(project.baseline_path, root / f"{name}.db")
        try:
            legacy = launcher.start_legacy(spec, root / "legacy.db", root)
            servers.append(legacy)
            launcher._wait_listening(legacy, launcher.START_TIMEOUT)
        except launcher.LaunchError as exc:
            return {**report, "status": "script_broken", "reason": f"The legacy app did not start: {exc}"}
        try:
            modern = launcher.start_modern(spec, workspace, root / "modern.db", root)
            servers.append(modern)
            launcher._wait_listening(modern, launcher.START_TIMEOUT)
        except launcher.LaunchError as exc:
            return {**report, "status": "failed", "reason": f"The migrated app did not start: {exc}"}
        report["legacy"] = drive(browser, legacy.url, steps)
        if not report["legacy"].get("ok"):
            return {**report, "status": "script_broken",
                    "reason": "The legacy app fails the smoke script too: " + _first_problem(report["legacy"])}
        report["modern"] = drive(browser, modern.url, steps)
        if not report["modern"].get("ok"):
            return {**report, "status": "failed", "reason": _first_problem(report["modern"])}
        want = {k: _mask(v, spec.generated_ids) for k, v in report["legacy"].get("captures", {}).items()}
        got = {k: _mask(v, spec.generated_ids) for k, v in report["modern"].get("captures", {}).items()}
        differs = [k for k in want if want[k] != got.get(k)]
        if differs:
            key = differs[0]
            return {**report, "status": "failed",
                    "reason": f"The page shows different text in {key}: legacy {want[key]!r}, migrated {got.get(key)!r}."}
        return {**report, "status": "passed", "captures": len(want)}
    finally:
        for server in servers:
            launcher.stop_server(server)
        shutil.rmtree(root, ignore_errors=True)


def _first_problem(outcome: dict[str, Any]) -> str:
    if outcome.get("error"):
        return str(outcome["error"])
    failed = next((s for s in outcome.get("steps", []) if not s.get("ok")), None)
    if failed is not None:
        return f"step {failed['index'] + 1} ({json.dumps(failed['step'])}) failed: {failed.get('error')}"
    if outcome.get("console_errors"):
        return f"console error: {outcome['console_errors'][0]}"
    if outcome.get("failed_requests"):
        return f"request failed: {outcome['failed_requests'][0]}"
    return "unknown problem"


def describe(report: dict[str, Any]) -> str:
    """One board line for the report."""
    status = report.get("status")
    if status == "passed":
        return (f"Browser smoke check passed: the frontend loaded and ran {report['steps']} scripted steps on the "
                f"migrated server in headless {report.get('browser')}, with no console errors or failed requests, "
                f"and showed the same text as the legacy app ({report.get('captures', 0)} captures).")
    if status == "failed":
        return f"Browser smoke check FAILED on the migrated app: {report.get('reason')}"
    if status == "script_broken":
        return f"Browser smoke check not conclusive: {report.get('reason')}"
    return f"Browser smoke check skipped: {report.get('reason')}"
