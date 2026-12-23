"""The legacy and the modernized web app of a checked folder, running for a person to open and try.

Each has its own copy of the starting database, which is gone when the pair stops. The new server runs in the sandbox,
as in the check (``control.web_check``). A pair runs until it is stopped, EquivGate stops, or too many others start.
"""

from __future__ import annotations

import atexit
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from control.candidates import module_name
from control.web_check import OldServer, fixed_now
from engine.project import Project
from engine.sandbox_server import Gateway, SandboxedServer

MAX_PAIRS = 3


@dataclass(frozen=True)
class AppSpec:
    """The old server, and the environment variables that tell a server its port and database."""

    server: Path
    port_env: str
    db_env: str
    now: float | None = None

    @classmethod
    def of(cls, project: Project) -> "AppSpec | None":
        cfg = project.config.get("web") or project.config.get("app") or {}
        if not all(cfg.get(key) for key in ("server", "port_env", "db_env")):
            return None
        return cls(project.resolve(cfg["server"]), cfg["port_env"], cfg["db_env"], fixed_now(project, cfg))


class _Pair:
    def __init__(self, project: Project, spec: AppSpec, files: Mapping[str, str], server: str, code_sha256: str) -> None:
        self.code_sha256 = code_sha256
        self._old = OldServer(spec, project.baseline_path)
        try:
            self._new = SandboxedServer(files, server, module_name(server), project.baseline_path, spec.port_env, spec.db_env, spec.now)
        except BaseException:
            self._old.stop()
            raise
        self._gateway = Gateway(self._new)

    def running(self) -> bool:
        return self._old.running and self._new.running

    def links(self) -> dict[str, str]:
        return {"legacy": self._old.url, "modernized": self._gateway.url, "code_sha256": self.code_sha256}

    def stop(self) -> None:
        self._gateway.stop()
        self._new.stop()
        self._old.stop()


_PAIRS: dict[str, _Pair] = {}  # by folder, oldest first
_LOCK = threading.Lock()  # starting and stopping, one at a time


def _stop(folder: str) -> None:
    pair = _PAIRS.pop(folder, None)
    if pair:
        pair.stop()


def start(folder: str, project: Project, spec: AppSpec, files: Mapping[str, str], server: str,
          code_sha256: str) -> dict[str, str]:
    """The addresses of the folder's pair, which is started unless it already runs this code."""
    with _LOCK:
        pair = _PAIRS.get(folder)
        if pair is None or pair.code_sha256 != code_sha256 or not pair.running():
            _stop(folder)
            while len(_PAIRS) >= MAX_PAIRS:
                _stop(next(iter(_PAIRS)))
            pair = _PAIRS[folder] = _Pair(project, spec, files, server, code_sha256)
        return pair.links()


def links(folder: str) -> dict[str, str] | None:
    """The addresses of the folder's pair if it runs."""
    pair = _PAIRS.get(folder)
    return pair.links() if pair and pair.running() else None


def stop(folder: str) -> None:
    with _LOCK:
        _stop(folder)


@atexit.register
def stop_all() -> None:
    with _LOCK:
        for folder in list(_PAIRS):
            _stop(folder)
