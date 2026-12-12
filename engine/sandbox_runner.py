"""Isolated subprocess runner for generated modern claims engine code."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_MODERN_ENGINE = ROOT_DIR / "workspace" / "modern_claims_engine.py"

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


def run_modern_sandbox(
    claims: list[dict[str, Any]],
    modern_db_path: str | Path,
    modern_engine_path: str | Path | None = None,
    timeout_seconds: int = 8,
) -> dict[str, Any]:
    """Execute modern_claims_engine.py in an isolated subprocess against modern_db_path."""
    engine_file = Path(modern_engine_path) if modern_engine_path else DEFAULT_MODERN_ENGINE
    if not engine_file.exists():
        return {"ok": False, "error": f"Modern engine file not found: {engine_file}"}

    try:
        claims_stdin = json.dumps(claims)
    except (TypeError, ValueError) as exc:
        return {"ok": False, "error": f"Failed to serialize claims input: {exc}"}

    try:
        proc = subprocess.run(
            [sys.executable, "-c", _SUBPROCESS_HARNESS, str(engine_file), str(modern_db_path)],
            input=claims_stdin,
            text=True,
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": f"TimeoutExpired: modern_claims_engine exceeded {timeout_seconds}s execution limit",
        }
    except Exception as exc:
        return {"ok": False, "error": f"Subprocess launch failure: {exc}"}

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

    return {"ok": True, "results": results}
