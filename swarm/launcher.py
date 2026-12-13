"""Run a migrated web app from its run workspace, next to the legacy app, each on its own copy of the database.

The console's "Run side by side" button uses this (dev only), and so does the browser smoke check after
integration. The modern server is started through the contract every web-app task must keep,
``serve(port, db_path, web_dir)``; the legacy one through ``createServer(dbPath)``, as the recorder does.
Environment variables the legacy server reads (its port and database path) are left out of both children,
so the ports and databases chosen here always win.
"""

from __future__ import annotations

import atexit
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from control.candidates import WORKSPACE_ROOT
from engine.plugins import _find_node as find_node
from swarm.webapp import AppSpec

START_TIMEOUT = 15.0
MAX_RUNNING = 3  # side-by-side launches at once; the oldest is stopped first


class LaunchError(RuntimeError):
    """The app cannot be started (no web app in the project, no workspace, or a server that exits)."""


@dataclass
class Server:
    name: str
    url: str
    port: int
    process: subprocess.Popen
    log: Path

    def alive(self) -> bool:
        return self.process.poll() is None

    def log_tail(self, lines: int = 20) -> str:
        try:
            return "\n".join(self.log.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
        except OSError:
            return ""


@dataclass
class Launch:
    run_id: str
    root: Path  # temp dir: the database copies and the logs
    servers: dict[str, Server] = field(default_factory=dict)
    started_at: float = field(default_factory=time.time)

    def describe(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id, "running": all(s.alive() for s in self.servers.values()),
            "started_at": self.started_at,
            **{name: {"url": s.url, "port": s.port, "alive": s.alive(), "pid": s.process.pid}
               for name, s in self.servers.items()},
        }


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_listening(server: Server, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not server.alive():
            raise LaunchError(f"The {server.name} server exited (code {server.process.returncode}):\n"
                              f"{server.log_tail()}")
        try:
            with socket.create_connection(("127.0.0.1", server.port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.15)
    raise LaunchError(f"The {server.name} server did not listen on port {server.port} within {timeout:.0f}s:\n"
                      f"{server.log_tail()}")


def _child_env(spec: AppSpec) -> dict[str, str]:
    """This process's environment without the variables the legacy server reads (they would override ours)."""
    names = set(re.findall(r"process\.env\.([A-Za-z_][A-Za-z0-9_]*)", spec.server.read_text(encoding="utf-8")))
    return {k: v for k, v in os.environ.items() if k not in names}


def _spawn(name: str, cmd: list[str], cwd: Path, env: dict[str, str], port: int, root: Path) -> Server:
    log = root / f"{name}.log"
    handle = log.open("wb")
    try:
        process = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=handle, stderr=subprocess.STDOUT,
                                   stdin=subprocess.DEVNULL, start_new_session=True)
    finally:
        handle.close()
    return Server(name, f"http://127.0.0.1:{port}/", port, process, log)


def start_modern(spec: AppSpec, workspace: Path, db_path: Path, root: Path, port: int | None = None) -> Server:
    """The modern server from a run workspace: serve(port, db_path, web_dir) of the ported module."""
    workspace = workspace.resolve()
    module = workspace / spec.modern
    if not module.is_file():
        raise LaunchError(f"{spec.modern} is not in {workspace}; the run has no integrated web app yet.")
    port = port or free_port()
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import importlib; "
            "importlib.import_module(sys.argv[2]).serve(port=int(sys.argv[3]), db_path=sys.argv[4], web_dir=sys.argv[5])")
    cmd = [sys.executable, "-u", "-c", code, str(workspace), Path(spec.modern).stem, str(port), str(Path(db_path).resolve()),
           str(workspace / spec.static)]
    return _spawn("modern", cmd, workspace, _child_env(spec), port, root)


def start_legacy(spec: AppSpec, db_path: Path, root: Path, port: int | None = None) -> Server:
    """The legacy server: createServer(dbPath).listen(port), as the request recorder runs it."""
    node = find_node()
    if node is None:
        raise LaunchError("node is not installed, so the legacy server cannot run.")
    port = port or free_port()
    code = ("const s = require(process.argv[1]).createServer(process.argv[2]);"
            "s.listen(Number(process.argv[3]), '127.0.0.1');")
    cmd = [node, "-e", code, str(spec.server.resolve()), str(Path(db_path).resolve()), str(port)]
    return _spawn("legacy", cmd, spec.server.parent, _child_env(spec), port, root)


def stop_server(server: Server) -> None:
    if not server.alive():
        return
    try:
        os.killpg(server.process.pid, signal.SIGTERM)
        server.process.wait(timeout=5)
    except (ProcessLookupError, PermissionError):
        pass
    except subprocess.TimeoutExpired:
        os.killpg(server.process.pid, signal.SIGKILL)
        server.process.wait(timeout=5)


class AppLauncher:
    """The side-by-side launches of this process, one per run."""

    def __init__(self, workspace_root: Path | None = None) -> None:
        self.workspace_root = workspace_root or WORKSPACE_ROOT
        self._launches: dict[str, Launch] = {}
        self._lock = threading.Lock()

    def available(self, project: Any, run_id: str) -> dict[str, Any]:
        spec = AppSpec.from_project(project)
        if spec is None:
            return {"available": False, "reason": "This project has no web app (no app: section in project.yaml)."}
        if not (self.workspace_root / run_id / spec.modern).is_file():
            return {"available": False, "reason": f"The run's workspace has no {spec.modern} yet."}
        return {"available": True, "modern_module": spec.modern}

    def status(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            launch = self._launches.get(run_id)
            return launch.describe() if launch else None

    def start(self, project: Any, run_id: str) -> dict[str, Any]:
        spec = AppSpec.from_project(project)
        if spec is None:
            raise LaunchError("This project has no web app (no app: section in project.yaml).")
        workspace = self.workspace_root / run_id
        with self._lock:
            current = self._launches.get(run_id)
            if current is not None and all(s.alive() for s in current.servers.values()):
                return current.describe()
            if current is not None:
                self._stop(run_id)
            while len(self._launches) >= MAX_RUNNING:
                self._stop(min(self._launches.values(), key=lambda launch: launch.started_at).run_id)
            root = Path(tempfile.mkdtemp(prefix=f"equivgate-live-{run_id}-"))
            launch = Launch(run_id, root)
            try:
                for name in ("legacy", "modern"):  # each on its own copy, so edits in one never show in the other
                    shutil.copyfile(project.baseline_path, root / f"{name}.db")
                launch.servers["modern"] = start_modern(spec, workspace, root / "modern.db", root)
                launch.servers["legacy"] = start_legacy(spec, root / "legacy.db", root)
                for server in launch.servers.values():
                    _wait_listening(server, START_TIMEOUT)
            except Exception:
                for server in launch.servers.values():
                    stop_server(server)
                shutil.rmtree(root, ignore_errors=True)
                raise
            self._launches[run_id] = launch
            return launch.describe()

    def stop(self, run_id: str) -> bool:
        with self._lock:
            return self._stop(run_id)

    def _stop(self, run_id: str) -> bool:
        launch = self._launches.pop(run_id, None)
        if launch is None:
            return False
        for server in launch.servers.values():
            stop_server(server)
        shutil.rmtree(launch.root, ignore_errors=True)
        return True

    def stop_all(self) -> None:
        with self._lock:
            for run_id in list(self._launches):
                self._stop(run_id)


LAUNCHER = AppLauncher()
atexit.register(LAUNCHER.stop_all)
