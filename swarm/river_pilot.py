"""RiverPilotBrain: a swarm Worker whose code is written by a River Pilot agent (EQUIVGATE_SWARM_BRAIN=river).

River Pilot (https://github.com/riverai-org/river-pilot) runs coding agents that can run what they write.
This brain only replaces how a Worker's files get written; the Coordinator, the deterministic Verifier,
the attempt cap, integration, the holdout and the certificate are unchanged.

Each task gets its own folder (outside the repository and the data directory) holding that task's legacy
files under ``_legacy/``, the Worker's previous submission at its owned paths, and ``BRIEF.md``. The first
attempt starts a River Pilot thread there through the CLI and waits for its turn to end; later attempts
send the Verifier's critique to the same thread, so the agent keeps its context. Afterwards only the
task's owned files are read back.

The agent sees exactly what the LLM brain sees: the brief and training critiques, never holdout details.
Note that River Pilot agents can run shell commands, so for anything beyond demo plug-ins run River Pilot
on a machine that cannot read this repository's data directory (swarm/river-pilot-integration-plan.md).

Settings:
  EQUIVGATE_RIVER_PILOT_CMD      the CLI as a command prefix (default: the macOS app's ``river-pilot daemon cli``)
  EQUIVGATE_RIVER_PILOT_WORKDIR  parent folder of the task folders (default: <tmp>/equivgate-river-pilot)
  EQUIVGATE_RIVER_PILOT_TIMEOUT  seconds one attempt may take (default 1200, at least 60)
  EQUIVGATE_RIVER_PILOT_MODEL    optional model for new threads (a River Pilot model id or nickname)
  EQUIVGATE_RIVER_PILOT_EFFORT   optional reasoning effort for new threads
"""

from __future__ import annotations

import json
import logging
import os
import shlex
import shutil
import subprocess
import tempfile
import threading
import uuid
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any

from swarm.brains import WorkerModelError, WorkOrder, render_order


log = logging.getLogger(__name__)

DEFAULT_CMD = '"/Applications/River Pilot.app/Contents/MacOS/river-pilot" daemon cli'
DEFAULT_TIMEOUT = 1200.0
LEGACY_DIR = "_legacy"
BRIEF_FILE = "BRIEF.md"
MAX_FILE_BYTES = 512 * 1024  # the candidate registry's per-file limit
GRACE_SECONDS = 60  # extra time the CLI process gets beyond its own --timeout

WRITE_AS_FILES = "Write each as a complete Python file at exactly that path, relative to your working folder."

RIVER_PILOT_INSTRUCTIONS = """\
You are a worker in EquivGate's code migration swarm. You port legacy code to modern Python, one task at a time.

How this works:
- Your working folder holds this task only. The legacy source is under `_legacy/` (read it, never change it).
- Write the files you own at exactly the paths listed below, relative to your working folder. Nothing else you
  write is collected.
- Behaviour must match the legacy code exactly: same outputs, same types, same Decimal scale and rounding, same
  exceptions and the same database changes. A deterministic verifier replays recorded legacy calls against your
  functions, then runs your module inside the legacy system.
- Use the Python standard library and the modern modules in the module map only. Never import legacy code.
- You may run Python here to check your work (for example `python3 -c "import ast; ast.parse(open(p).read())"` or
  small calls to your functions). Do not install packages, use the network, or read or change anything outside
  your working folder.
- Do not ask questions: decide from the legacy code. When you are done, reply with one short sentence.
"""


class RiverPilotError(WorkerModelError):
    """River Pilot could not be reached or refused the call: a setup problem, not a bad attempt."""


def _timeout() -> float:
    raw = os.getenv("EQUIVGATE_RIVER_PILOT_TIMEOUT")
    try:
        return max(60.0, float(raw)) if raw else DEFAULT_TIMEOUT
    except ValueError as exc:
        raise ValueError(f"EQUIVGATE_RIVER_PILOT_TIMEOUT must be a number of seconds, not {raw!r}") from exc


def _command() -> list[str]:
    cmd = shlex.split(os.getenv("EQUIVGATE_RIVER_PILOT_CMD") or DEFAULT_CMD)
    if not cmd:
        raise ValueError("EQUIVGATE_RIVER_PILOT_CMD is empty")
    return cmd


def _workdir() -> Path:
    raw = os.getenv("EQUIVGATE_RIVER_PILOT_WORKDIR")
    return Path(raw).expanduser() if raw else Path(tempfile.gettempdir()) / "equivgate-river-pilot"


def _safe_rel(rel: str) -> PurePosixPath:
    path = PurePosixPath(rel)
    if path.is_absolute() or not path.parts or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError(f"unsafe relative path {rel!r}")
    return path


def _slug(text: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in text)[:80] or "x"


class RiverPilotBrain:
    """One per swarm Worker. Keeps one River Pilot thread per task, reused across attempts."""

    def __init__(self, worker: str, run_id: str) -> None:
        self.worker = worker
        self.run_id = run_id
        self.timeout = _timeout()
        self.command = _command()
        self.root = _workdir() / _slug(run_id) / _slug(worker)
        self.threads: dict[str, str] = {}  # task id -> River Pilot thread id
        # River Pilot derives the thread and request ids from --key, so a key must never repeat across brains:
        # a rule round builds new brains for the same run, worker, task and attempt number.
        self.session = uuid.uuid4().hex[:8]
        self.last_usage: dict[str, Any] = {}  # the CLI reports no token counts, so the cost view stays empty
        self.last_thread: str | None = None
        self._lock = threading.Lock()

    # --- one attempt ---------------------------------------------------------------------------------------

    def implement(self, order: WorkOrder) -> dict[str, str]:
        task = order.task
        owned = [_safe_rel(f) for f in task.owned_files]
        if any(p.parts[0] == LEGACY_DIR for p in owned):
            raise ValueError(f"task {task.id} owns a file under {LEGACY_DIR}/, which this brain reserves")
        self.last_usage = {}
        folder = self.root / _slug(task.id)
        thread = self.threads.get(task.id)
        if thread is None:
            self._prepare(folder, order)
        self._reset_owned(folder, order, owned)
        key = f"equivgate-{self.run_id}-{self.worker}-{task.id}-{self.session}-attempt-{order.attempt}"
        if thread is None:
            message = self._first_message(order)
            (folder / BRIEF_FILE).write_text(message, encoding="utf-8")
            args = ["thread", "new", "-", "--cwd", str(folder), "--title", f"EquivGate {task.id} ({self.worker})"]
            if model := (os.getenv("EQUIVGATE_RIVER_PILOT_MODEL") or "").strip():
                args += ["--model", model]
            if effort := (os.getenv("EQUIVGATE_RIVER_PILOT_EFFORT") or "").strip():
                args += ["--effort", effort]
        else:
            message = self._retry_message(order)
            args = ["thread", "send", thread, "-"]
        self._call(args + ["--json", "--wait", "--timeout", str(int(self.timeout)), "--key", key], message,
                   task_id=task.id)
        return self._collect(folder, order, owned)

    def _first_message(self, order: WorkOrder) -> str:
        return RIVER_PILOT_INSTRUCTIONS + "\n" + render_order(order, delivery=WRITE_AS_FILES)

    def _retry_message(self, order: WorkOrder) -> str:
        # The thread already has the legacy source and its own files on disk: send the task header, the
        # interface and the critique (or the approved rules), not the whole source again.
        brief = render_order(replace(order, legacy_sources={}, previous={}), delivery=WRITE_AS_FILES)
        lead = ("The verifier checked your files. Fix exactly what it names, keep everything else, and update the "
                "files in place." if order.critique else
                "New instructions for this task. Update the files in place.")
        return f"{lead}\n\n{brief}"

    # --- the task folder -------------------------------------------------------------------------------------

    def _prepare(self, folder: Path, order: WorkOrder) -> None:
        """A fresh folder for a task this brain has not started: its legacy files under _legacy/."""
        if folder.exists():
            shutil.rmtree(folder)
        for rel, source in order.legacy_sources.items():
            target = folder / LEGACY_DIR / _safe_rel(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source, encoding="utf-8")
        folder.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _reset_owned(folder: Path, order: WorkOrder, owned: list[PurePosixPath]) -> None:
        """Owned files on disk are exactly the Worker's last submission (absent on attempt 1)."""
        for rel in owned:
            path = folder / rel
            code = order.previous.get(str(rel))
            if code is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(code, encoding="utf-8")

    def _collect(self, folder: Path, order: WorkOrder, owned: list[PurePosixPath]) -> dict[str, str]:
        files: dict[str, str] = {}
        for rel in owned:
            path = folder / rel
            if not path.is_file():
                continue
            if path.stat().st_size > MAX_FILE_BYTES:
                raise WorkerModelError(f"{rel} is larger than {MAX_FILE_BYTES // 1024} KB")
            files[str(rel)] = path.read_text(encoding="utf-8", errors="replace")
        if not files:
            raise WorkerModelError(f"the River Pilot agent wrote none of {[str(r) for r in owned]} "
                                   f"(thread {self.last_thread})")
        return files

    # --- the CLI ---------------------------------------------------------------------------------------------

    def _call(self, args: list[str], message: str, task_id: str | None = None) -> dict[str, Any]:
        """Run one CLI command with ``message`` on stdin; returns its JSON status when the turn replied.

        A new thread's id is kept for ``task_id`` even when the turn fails, so the next attempt continues it."""
        cmd = self.command + args
        try:
            proc = subprocess.run(cmd, input=message, capture_output=True, text=True,
                                  timeout=self.timeout + GRACE_SECONDS, check=False)
        except FileNotFoundError as exc:
            raise RiverPilotError(f"River Pilot CLI not found ({self.command[0]}); set EQUIVGATE_RIVER_PILOT_CMD") from exc
        except subprocess.TimeoutExpired as exc:
            raise WorkerModelError(f"the River Pilot CLI did not return within {int(self.timeout)} s") from exc
        status = self._parse(proc.stdout)
        thread = status.get("threadId")
        if thread:
            self.last_thread = str(thread)
            if task_id is not None:
                with self._lock:
                    self.threads.setdefault(task_id, str(thread))
        code = proc.returncode
        if code == 0:
            return status
        reply = str(status.get("reply") or "")[:300]
        where = f" (thread {thread})" if thread else ""
        if code == 1:
            raise WorkerModelError(f"the River Pilot request {status.get('outcome') or 'failed'}{where}: {reply}")
        if code == 2:
            question = (status.get("question") or status.get("approval") or {})
            text = str(question.get("text") or question.get("prompt") or reply or "")[:300]
            raise WorkerModelError(f"the River Pilot agent is waiting for a person{where}: {text}")
        if code == 3:
            if thread:
                self._stop(str(thread))
            raise WorkerModelError(f"the River Pilot agent was still working after {int(self.timeout)} s{where}; stopped")
        detail = (proc.stderr or proc.stdout or "").strip()[:300]
        hint = {64: "CLI usage error", 69: "River Pilot is not running or too old", 70: "River Pilot refused the call"}
        raise RiverPilotError(f"{hint.get(code, f'River Pilot CLI exited {code}')}: {detail}")

    def _stop(self, thread: str) -> None:
        try:
            subprocess.run(self.command + ["thread", "stop", thread], capture_output=True, text=True,
                           timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired):
            log.warning("could not stop River Pilot thread %s", thread)

    @staticmethod
    def _parse(stdout: str) -> dict[str, Any]:
        for line in reversed((stdout or "").strip().splitlines()):
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                return value
        return {}
