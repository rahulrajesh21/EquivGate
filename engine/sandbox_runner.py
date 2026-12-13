"""Isolated execution of generated (untrusted) modern claims engine code.

The candidate never runs with the server's privileges. Each call gets a private
work directory holding only the candidate module and its own state database; the
legacy clones, fixtures, `.env` and the rest of the project are not visible.

Backends (``EQUIVGATE_SANDBOX``):

* ``docker`` (default outside dev): a throwaway container with no network,
  read-only root, no capabilities, non-root user, empty environment and
  CPU/memory/pid limits. Set ``EQUIVGATE_SANDBOX_RUNTIME=runsc`` for gVisor.
* ``local`` (dev only): a subprocess with an empty environment, isolated
  interpreter mode, resource limits and, on macOS, a ``sandbox-exec`` profile
  that denies network access and reads/writes outside the work directory.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

from control import settings


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_MODERN_ENGINE = ROOT_DIR / "workspace" / "modern_claims_engine.py"

CANDIDATE_FILE = "candidate.py"
STATE_FILE = "state.db"
CONTAINER_WORKDIR = "/work"
DEFAULT_IMAGE = "python:3.12-slim"
MEMORY_LIMIT_MB = 512
MAX_OUTPUT_FILE_BYTES = 64 * 1024 * 1024

_SUBPROCESS_HARNESS = """
import importlib.util
import json
import sys
import traceback

engine_path = sys.argv[1]
db_path = sys.argv[2]

try:
    claims = json.load(sys.stdin)
    spec = importlib.util.spec_from_file_location("modern_claims_engine", engine_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load module from {engine_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "adjudicate_modern_claim"):
        raise AttributeError("Missing required symbol: adjudicate_modern_claim(claim, db_path)")
    fn = getattr(mod, "adjudicate_modern_claim")
    results = [fn(claim, db_path) for claim in claims]
    print(json.dumps(results))
except Exception:
    traceback.print_exc()
    sys.exit(1)
"""


def _trim_traceback(text: str, max_chars: int = 1500) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return "...\n" + cleaned[-max_chars:]


# ---------------------------------------------------------------------------
# Local backend (dev only)
# ---------------------------------------------------------------------------


def _sbpl_quote(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _macos_profile(workdir: str) -> str:
    """Seatbelt profile: no network, no forks, no writes outside workdir, no reading file contents in
    the home directory, project or temp dirs except the interpreter and workdir (metadata stays visible)."""
    interpreter_paths = {
        os.path.realpath(p)
        for p in (sys.prefix, sys.base_prefix, sys.exec_prefix, os.path.dirname(os.path.realpath(sys.executable)))
    }
    home = os.path.realpath(os.path.expanduser("~"))
    root = os.path.realpath(ROOT_DIR)
    allowed_reads = " ".join(f"(subpath {_sbpl_quote(p)})" for p in sorted(interpreter_paths))
    return f"""
(version 1)
(allow default)
(deny network*)
(deny process-fork)
(deny file-write*)
(deny file-read-data (subpath {_sbpl_quote(home)}) (subpath {_sbpl_quote(root)}) (subpath "/private/var/folders") (subpath "/private/tmp") (subpath "/Volumes"))
(allow file-read-data {allowed_reads})
(allow file-read* file-read-data file-write* (subpath {_sbpl_quote(workdir)}))
(allow file-write* (literal "/dev/null"))
"""


def _limit_resources(cpu_seconds: int) -> None:
    """preexec_fn: cap CPU, memory, file size and open files for the candidate process."""
    import resource

    limits = [
        (resource.RLIMIT_CPU, cpu_seconds),
        (resource.RLIMIT_FSIZE, MAX_OUTPUT_FILE_BYTES),
        (resource.RLIMIT_NOFILE, 64),
        (resource.RLIMIT_CORE, 0),
    ]
    if sys.platform.startswith("linux"):
        limits.append((resource.RLIMIT_AS, MEMORY_LIMIT_MB * 1024 * 1024))
    for res, value in limits:
        try:
            resource.setrlimit(res, (value, value))
        except (ValueError, OSError):
            pass


def _local_command(workdir: str) -> list[str]:
    cmd = [
        sys.executable,
        "-I",  # isolated: ignore PYTHON* env vars, user site-packages and the script dir
        "-B",
        "-c",
        _SUBPROCESS_HARNESS,
        os.path.join(workdir, CANDIDATE_FILE),
        os.path.join(workdir, STATE_FILE),
    ]
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        cmd = [shutil.which("sandbox-exec") or "/usr/bin/sandbox-exec", "-p", _macos_profile(workdir)] + cmd
    return cmd


def _run_local(workdir: str, stdin_text: str, timeout_seconds: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        _local_command(workdir),
        input=stdin_text,
        text=True,
        capture_output=True,
        timeout=timeout_seconds,
        check=False,
        cwd=workdir,
        env={},  # empty environment: no API keys, tokens or proxies reach the candidate
        preexec_fn=lambda: _limit_resources(timeout_seconds + 1),
        close_fds=True,
    )


# ---------------------------------------------------------------------------
# Docker backend
# ---------------------------------------------------------------------------


def docker_command(workdir: str, container_name: str) -> list[str]:
    """Build the `docker run` invocation for one candidate execution."""
    image = os.getenv("EQUIVGATE_SANDBOX_IMAGE") or DEFAULT_IMAGE
    runtime = os.getenv("EQUIVGATE_SANDBOX_RUNTIME")
    cmd = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--name",
        container_name,
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--user",
        "65534:65534",
        "--memory",
        f"{MEMORY_LIMIT_MB}m",
        "--memory-swap",
        f"{MEMORY_LIMIT_MB}m",
        "--cpus",
        "1",
        "--pids-limit",
        "64",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=16m",
        "--env-file",
        os.devnull,  # explicit: no environment variables are passed through
        "-v",
        f"{workdir}:{CONTAINER_WORKDIR}:rw",
        "-w",
        CONTAINER_WORKDIR,
    ]
    if runtime:
        cmd += ["--runtime", runtime]
    cmd += [
        image,
        "python",
        "-I",
        "-B",
        "-c",
        _SUBPROCESS_HARNESS,
        f"{CONTAINER_WORKDIR}/{CANDIDATE_FILE}",
        f"{CONTAINER_WORKDIR}/{STATE_FILE}",
    ]
    return cmd


def _run_docker(workdir: str, stdin_text: str, timeout_seconds: int) -> subprocess.CompletedProcess[str]:
    if shutil.which("docker") is None:
        raise RuntimeError("Docker sandbox requested but the docker CLI is not installed")
    # The container user (nobody) must be able to write the state DB and its journal.
    os.chmod(workdir, 0o777)
    os.chmod(os.path.join(workdir, STATE_FILE), 0o666)
    os.chmod(os.path.join(workdir, CANDIDATE_FILE), 0o644)
    name = f"equivgate-sbx-{uuid.uuid4().hex[:12]}"
    try:
        return subprocess.run(
            docker_command(workdir, name),
            input=stdin_text,
            text=True,
            capture_output=True,
            timeout=timeout_seconds + 20,  # allow container start-up; the CPU limit bounds the candidate
            check=False,
            env={k: v for k, v in os.environ.items() if k.startswith("DOCKER_") or k in {"PATH", "HOME"}},
        )
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "kill", name], capture_output=True, check=False)
        raise


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def run_modern_sandbox(
    claims: list[dict[str, Any]],
    modern_db_path: str | Path,
    modern_engine_path: str | Path | None = None,
    timeout_seconds: int = 8,
    backend: str | None = None,
) -> dict[str, Any]:
    """Execute the candidate against a private copy of modern_db_path; copy the resulting state back."""
    engine_file = Path(modern_engine_path) if modern_engine_path else DEFAULT_MODERN_ENGINE
    if not engine_file.exists():
        return {"ok": False, "error": f"Modern engine file not found: {engine_file}"}

    chosen = (backend or settings.sandbox_backend()).lower()
    if chosen not in {"docker", "local"}:
        return {"ok": False, "error": f"Unknown sandbox backend '{chosen}'"}
    if chosen == "local" and not settings.is_dev():
        return {
            "ok": False,
            "error": "The local sandbox is dev-only; set EQUIVGATE_SANDBOX=docker outside EQUIVGATE_ENV=dev",
        }

    try:
        claims_stdin = json.dumps(claims)
    except (TypeError, ValueError) as exc:
        return {"ok": False, "error": f"Failed to serialize claims input: {exc}"}

    db_target = Path(modern_db_path)
    workdir = os.path.realpath(tempfile.mkdtemp(prefix="equivgate-sbx-"))
    try:
        shutil.copy2(engine_file, os.path.join(workdir, CANDIDATE_FILE))
        shutil.copy2(db_target, os.path.join(workdir, STATE_FILE))
        try:
            runner = _run_docker if chosen == "docker" else _run_local
            proc = runner(workdir, claims_stdin, timeout_seconds)
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "error": f"TimeoutExpired: modern_claims_engine exceeded {timeout_seconds}s execution limit",
            }
        except Exception as exc:
            return {"ok": False, "error": f"Sandbox launch failure ({chosen}): {exc}"}

        if proc.returncode != 0:
            err_msg = _trim_traceback(proc.stderr or proc.stdout or f"Exit code {proc.returncode}")
            return {"ok": False, "error": err_msg}

        try:
            results = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            return {
                "ok": False,
                "error": f"JSON parse error from modern sandbox stdout: {exc}\n{_trim_traceback(proc.stdout, 400)}",
            }

        if not isinstance(results, list):
            return {"ok": False, "error": f"Expected list of claim results, got {type(results).__name__}"}

        # Bring the candidate's side effects back for snapshotting by the replay harness.
        shutil.copy2(os.path.join(workdir, STATE_FILE), db_target)
        return {"ok": True, "results": results, "backend": chosen}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
