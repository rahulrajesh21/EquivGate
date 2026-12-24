"""Plug-in contracts and the generic implementations the core ships with.

A new domain implements (or configures) these four interfaces; nothing in the core changes:

  SystemAdapter  how to run one version of the system (legacy or candidate)
  StateAdapter   how to set up and capture the system's side effects
  InputSource    where test cases come from, split so the generator never sees the holdout
  Oracle         expected behaviour for cases an approved rule changes

Domain terms never appear here: cases and observations are plain dicts, and every field name,
table name and parameter comes from the project config (see engine/project.py).
"""

from __future__ import annotations

import fcntl
import hashlib
import importlib
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Literal, Protocol, Sequence

from engine.offline import offline
from engine.sandbox_runner import run_candidate_sandbox

if TYPE_CHECKING:
    from engine.rules import Rule

Case = dict[str, Any]
Observation = dict[str, Any]
Snapshot = dict[str, list[dict[str, Any]]]
Split = Literal["train", "holdout"]


@dataclass(frozen=True)
class StateHandle:
    """One forked copy of the system state (here: a path; a schema name or URL for other adapters)."""

    location: Path


class SystemRunError(RuntimeError):
    """The system under test could not produce outputs (crash, timeout, bad output)."""


# --- contracts ----------------------------------------------------------------------------------


class SystemAdapter(Protocol):
    """How to run one version of the system (legacy or candidate)."""

    def run(self, case: Case, state: StateHandle) -> Observation: ...

    def run_batch(self, cases: Sequence[Case], state: StateHandle) -> list[Observation]: ...


class StateAdapter(Protocol):
    """How to set up, capture and reset the system's side effects."""

    def fork(self, baseline: str | Path, into: Path) -> StateHandle: ...

    def snapshot(self, handle: StateHandle) -> Snapshot: ...


class InputSource(Protocol):
    """Where test cases come from, split so the generator never sees the holdout."""

    def cases(self, split: Split, *, seed: int | None = None, baseline: Path | None = None,
              required_boundary_cases: dict[str, list[Any]] | None = None) -> Iterable[Case]: ...


class Oracle(Protocol):
    """Expected behaviour for cases a rule changes (where legacy is no longer the answer).

    Takes the whole batch, not one case: state carries from case to case, so a rule that changes
    one output can change every later one."""

    def expected(self, cases: Sequence[Case], rules: Sequence["Rule"], state: StateHandle) -> list[Observation]: ...


# --- generic implementations --------------------------------------------------------------------


def import_object(ref: str) -> Any:
    """'package.module:attribute' or 'package.module.attribute'."""
    module_name, _, attr = ref.partition(":") if ":" in ref else ref.rpartition(".")
    return getattr(importlib.import_module(module_name), attr)


@dataclass
class PythonFunctionSystem:
    """A system that is a Python function `fn(case, state_location, **params)` run in-process (trusted code)."""

    module: str
    function: str
    params: dict[str, Any] = field(default_factory=dict)
    code_dir: Path | None = None

    @property
    def callable(self) -> Callable[..., Observation]:
        return import_object(f"{self.module}:{self.function}")

    def source_files(self) -> list[Path]:
        return sorted(self.code_dir.rglob("*.py")) if self.code_dir else []

    def hash_entries(self) -> list[tuple[str, Path]]:
        if not self.code_dir:
            return []
        return [(str(p.relative_to(self.code_dir)), p) for p in self.source_files()]

    def with_params(self, extra: dict[str, Any]) -> "PythonFunctionSystem":
        return PythonFunctionSystem(self.module, self.function, {**self.params, **extra}, self.code_dir)

    def run(self, case: Case, state: StateHandle) -> Observation:
        return self.callable(case, str(state.location), **self.params)

    def run_batch(self, cases: Sequence[Case], state: StateHandle) -> list[Observation]:
        fn = self.callable
        return [fn(case, str(state.location), **self.params) for case in cases]

    def run_batch_with_coverage(
        self, cases: Sequence[Case], state: StateHandle
    ) -> tuple[list[Observation], set[Any], set[Any]]:
        """Outputs plus executable and executed legacy lines. A legacy system of several files is
        traced across all of them ("path:line"); one file reports plain line numbers."""
        from engine.coverage import executable_lines, executable_lines_in_files, trace_files, trace_lines

        fn = self.callable
        files = {name: path for name, path in self.hash_entries()}
        total = executable_lines_in_files(files) if files else set()
        if len({str(t).rpartition(":")[0] for t in total}) <= 1:
            with trace_lines(fn) as hits:
                results = self.run_batch(cases, state)
            return results, executable_lines(fn), hits
        with trace_files(files) as file_hits:
            results = self.run_batch(cases, state)
        return results, total, file_hits


_JAVA_COMPILE_LOCK = threading.Lock()
JAVA_MULTI_FILE_STRIDE = 100_000  # must match JdiLineTracer.MULTI_FILE_STRIDE


@dataclass
class JavaMethodSystem:
    """A legacy system implemented as a static Java method run in an isolated JVM batch process."""

    main_class: str
    method: str
    code_dir: Path
    params: dict[str, Any] = field(default_factory=dict)
    runner_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent / "java_runner")
    cache_root: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent / "data" / "java_cache")
    timeout_seconds: int = 30

    def source_files(self) -> list[Path]:
        return sorted(self.code_dir.rglob("*.java")) if self.code_dir else []

    def hash_entries(self) -> list[tuple[str, Path]]:
        runner_sources = sorted(self.runner_dir.rglob("*.java"))
        legacy_sources = self.source_files()
        entries = [(f"runner/{p.relative_to(self.runner_dir)}", p) for p in runner_sources]
        if self.code_dir:
            entries.extend((f"legacy/{p.relative_to(self.code_dir)}", p) for p in legacy_sources)
        return entries

    def with_params(self, extra: dict[str, Any]) -> "JavaMethodSystem":
        return JavaMethodSystem(
            self.main_class,
            self.method,
            self.code_dir,
            {**self.params, **extra},
            self.runner_dir,
            self.cache_root,
            self.timeout_seconds,
        )

    def _all_sources(self) -> list[Path]:
        runner_sources = sorted(self.runner_dir.rglob("*.java"))
        legacy_sources = self.source_files()
        if not legacy_sources:
            raise SystemRunError(f"No Java source files found in {self.code_dir}")
        return runner_sources + legacy_sources

    def _compile_digest(self, sources: Sequence[Path]) -> str:
        digest = hashlib.sha256()
        for path in sources:
            base = self.runner_dir if path.is_relative_to(self.runner_dir) else self.code_dir
            digest.update(str(path.relative_to(base)).encode() + b"\0" + path.read_bytes() + b"\0")
        return digest.hexdigest()

    def ensure_compiled(self) -> Path:
        javac = shutil.which("javac")
        if javac is None:
            raise SystemRunError("Java compiler (javac) is required to run Java legacy systems")
        sources = self._all_sources()
        digest = self._compile_digest(sources)
        classes_dir = self.cache_root / digest
        marker = classes_dir / ".compiled"
        if marker.exists():
            return classes_dir
        with _JAVA_COMPILE_LOCK:
            if marker.exists():
                return classes_dir
            self.cache_root.mkdir(parents=True, exist_ok=True)
            lock_path = self.cache_root / f".{digest}.lock"
            with open(lock_path, "a+", encoding="utf-8") as lock_file:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    if marker.exists():
                        return classes_dir
                    staging = Path(tempfile.mkdtemp(prefix=f".compiling-{digest[:8]}-", dir=self.cache_root))
                    try:
                        proc = subprocess.run(
                            [javac, "-g", "-d", str(staging), *(str(p) for p in sources)],
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        if proc.returncode != 0:
                            raise SystemRunError(
                                f"Java compilation failed:\n{(proc.stderr or proc.stdout).strip()}"
                            )
                        (staging / ".compiled").write_text(digest, encoding="utf-8")
                        if not marker.exists():
                            if classes_dir.exists():
                                shutil.rmtree(classes_dir, ignore_errors=True)
                            staging.rename(classes_dir)
                    except OSError as exc:
                        if marker.exists():
                            return classes_dir
                        raise SystemRunError(f"Java compilation failed: {exc}") from exc
                    finally:
                        shutil.rmtree(staging, ignore_errors=True)
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        return classes_dir

    @staticmethod
    def _kill_process_group(proc: subprocess.Popen[str]) -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            proc.kill()
        try:
            proc.communicate(timeout=2)
        except Exception:
            pass

    def _invoke(
        self, cases: Sequence[Case], state: StateHandle, *, trace_coverage: bool
    ) -> tuple[list[Observation], set[Any], set[Any]]:
        java_bin = shutil.which("java")
        if java_bin is None:
            raise SystemRunError("Java runtime (java) is required to run Java legacy systems")
        if shutil.which("sqlite3") is None:
            raise SystemRunError("sqlite3 CLI is required by the Java legacy state bridge")
        classes_dir = self.ensure_compiled()
        legacy_sources = [str(p.relative_to(self.code_dir)).replace(os.sep, "/") for p in self.source_files()]
        with tempfile.TemporaryDirectory(prefix="equivgate-java-") as tmpdir:
            tmp = Path(tmpdir)
            in_path = tmp / "input.json"
            out_path = tmp / "output.json"
            cov_path = tmp / "coverage.json"
            in_path.write_text(
                json.dumps(
                    {
                        "class_name": self.main_class,
                        "method_name": self.method,
                        "db_path": str(state.location),
                        "params": self.params,
                        "cases": list(cases),
                        "legacy_sources": legacy_sources,
                        "preload_legacy_classes": trace_coverage,
                    }
                ),
                encoding="utf-8",
            )
            if trace_coverage:
                cmd = [
                    java_bin,
                    "-cp",
                    str(classes_dir),
                    "com.equivgate.runtime.JdiLineTracer",
                    str(classes_dir),
                    self.main_class,
                    str(in_path),
                    str(out_path),
                    str(cov_path),
                ]
            else:
                cmd = [
                    java_bin,
                    "-cp",
                    str(classes_dir),
                    "com.equivgate.runtime.EquivGateRunner",
                    str(in_path),
                    str(out_path),
                ]
            proc = subprocess.Popen(
                offline(cmd, local=trace_coverage),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            try:
                stdout, stderr = proc.communicate(timeout=self.timeout_seconds)
            except subprocess.TimeoutExpired as exc:
                self._kill_process_group(proc)
                raise SystemRunError(f"Java legacy system exceeded {self.timeout_seconds}s timeout") from exc
            except Exception:
                self._kill_process_group(proc)
                raise
            if proc.returncode != 0:
                err = (stderr or stdout or f"Exit code {proc.returncode}").strip()
                raise SystemRunError(f"Java legacy system failed: {err}")
            try:
                results = json.loads(out_path.read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError) as exc:
                raise SystemRunError(f"Java legacy system returned invalid JSON output: {exc}") from exc
            if not isinstance(results, list):
                raise SystemRunError(f"Expected list output from Java legacy system, got {type(results).__name__}")
            if not trace_coverage:
                return results, set(), set()
            cov = json.loads(cov_path.read_text(encoding="utf-8"))
            total = {int(x) for x in cov.get("total") or []}
            covered = {int(x) for x in cov.get("covered") or []}
            if len(legacy_sources) > 1:
                # The tracer numbers lines (file index + 1) * stride + line, files in sorted order.
                ordered = sorted(legacy_sources)

                def label(line_id: int) -> str:
                    return f"{ordered[line_id // JAVA_MULTI_FILE_STRIDE - 1]}:{line_id % JAVA_MULTI_FILE_STRIDE}"

                return results, {label(x) for x in total}, {label(x) for x in covered}
            return results, total, covered

    def run(self, case: Case, state: StateHandle) -> Observation:
        return self.run_batch([case], state)[0]

    def run_batch(self, cases: Sequence[Case], state: StateHandle) -> list[Observation]:
        return self._invoke(cases, state, trace_coverage=False)[0]

    def run_batch_with_coverage(
        self, cases: Sequence[Case], state: StateHandle
    ) -> tuple[list[Observation], set[Any], set[Any]]:
        return self._invoke(cases, state, trace_coverage=True)

    def record_calls(
        self, cases: Sequence[Case], state: StateHandle, work_dir: Path, timeout_seconds: int = 300
    ) -> dict[str, Any]:
        """Run the cases under JdiCallRecorder: the results plus every call one legacy file makes into another
        (see swarm/polyglot.py), with database snapshots (in ``work_dir``) around calls given the state handle."""
        java_bin = shutil.which("java")
        if java_bin is None:
            raise SystemRunError("Java runtime (java) is required to run Java legacy systems")
        if shutil.which("sqlite3") is None:
            raise SystemRunError("sqlite3 CLI is required by the Java legacy state bridge")
        classes_dir = self.ensure_compiled()
        legacy_sources = [str(p.relative_to(self.code_dir)).replace(os.sep, "/") for p in self.source_files()]
        work_dir = Path(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        in_path, out_path, calls_path = work_dir / "input.json", work_dir / "output.json", work_dir / "calls.json"
        in_path.write_text(json.dumps({
            "class_name": self.main_class, "method_name": self.method, "db_path": str(state.location),
            "params": self.params, "cases": list(cases), "legacy_sources": legacy_sources,
            "preload_legacy_classes": True,
        }), encoding="utf-8")
        cmd = [java_bin, "-cp", str(classes_dir), "com.equivgate.runtime.JdiCallRecorder", str(classes_dir),
               str(in_path), str(out_path), str(calls_path), str(work_dir / "snapshots")]
        proc = subprocess.Popen(offline(cmd, local=True), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            stdout, stderr = proc.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            self._kill_process_group(proc)
            raise SystemRunError(f"Recording the Java legacy system exceeded {timeout_seconds}s") from exc
        except Exception:
            self._kill_process_group(proc)
            raise
        if proc.returncode != 0:
            raise SystemRunError(f"Recording the Java legacy system failed: {(stderr or stdout).strip()[-2000:]}")
        recorded = json.loads(calls_path.read_text(encoding="utf-8"))
        return {"results": json.loads(out_path.read_text(encoding="utf-8")), **recorded}


def _find_node() -> str | None:
    """EQUIVGATE_NODE (a node executable, for machines with several versions), else node on PATH."""
    explicit = os.getenv("EQUIVGATE_NODE")
    if explicit:
        return explicit if Path(explicit).is_file() else shutil.which(explicit)
    found = shutil.which("node")
    if found:
        return found
    for candidate in ("/opt/homebrew/bin/node", "/usr/local/bin/node", "/usr/bin/node"):
        if Path(candidate).is_file():
            return candidate
    return None


@dataclass
class NodeFunctionSystem:
    """A legacy system implemented as an exported Node.js function `fn(case, db_path, params)`."""

    module: str
    function: str
    code_dir: Path
    params: dict[str, Any] = field(default_factory=dict)
    runner_path: Path = field(default_factory=lambda: Path(__file__).resolve().parent / "node_runner" / "runner.js")
    timeout_seconds: int = 30

    def source_files(self) -> list[Path]:
        return sorted(self.code_dir.rglob("*.js")) if self.code_dir else []

    def hash_entries(self) -> list[tuple[str, Path]]:
        entries: list[tuple[str, Path]] = []
        if self.runner_path.is_file():
            entries.append((f"runner/{self.runner_path.name}", self.runner_path))
        if self.code_dir:
            entries.extend((f"legacy/{p.relative_to(self.code_dir)}", p) for p in self.source_files())
        return entries

    def with_params(self, extra: dict[str, Any]) -> "NodeFunctionSystem":
        return NodeFunctionSystem(
            self.module,
            self.function,
            self.code_dir,
            {**self.params, **extra},
            self.runner_path,
            self.timeout_seconds,
        )

    def _invoke(
        self, cases: Sequence[Case], state: StateHandle, *, trace_coverage: bool
    ) -> tuple[list[Observation], set[Any], set[Any]]:
        node_bin = _find_node()
        if node_bin is None:
            raise SystemRunError("Node.js runtime (node) is required to run Node legacy systems")
        if not self.runner_path.is_file():
            raise SystemRunError(f"Node legacy runner missing: {self.runner_path}")
        sources = [str(p.relative_to(self.code_dir)).replace(os.sep, "/") for p in self.source_files()]
        if not sources:
            raise SystemRunError(f"No JavaScript source files found in {self.code_dir}")
        with tempfile.TemporaryDirectory(prefix="equivgate-node-") as tmpdir:
            tmp = Path(tmpdir)
            in_path = tmp / "input.json"
            out_path = tmp / "output.json"
            cov_path = tmp / "coverage.json"
            in_path.write_text(
                json.dumps(
                    {
                        "code_dir": str(self.code_dir),
                        "module": self.module,
                        "function": self.function,
                        "db_path": str(state.location),
                        "params": self.params,
                        "cases": list(cases),
                        "sources": sources,
                        "trace_coverage": trace_coverage,
                    }
                ),
                encoding="utf-8",
            )
            cmd = [node_bin, str(self.runner_path), str(in_path), str(out_path), str(cov_path)]
            proc = subprocess.Popen(
                offline(cmd),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            try:
                stdout, stderr = proc.communicate(timeout=self.timeout_seconds)
            except subprocess.TimeoutExpired as exc:
                JavaMethodSystem._kill_process_group(proc)
                raise SystemRunError(f"Node legacy system exceeded {self.timeout_seconds}s timeout") from exc
            except Exception:
                JavaMethodSystem._kill_process_group(proc)
                raise
            if proc.returncode != 0:
                err = (stderr or stdout or f"Exit code {proc.returncode}").strip()
                raise SystemRunError(f"Node legacy system failed: {err}")
            try:
                results = json.loads(out_path.read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError) as exc:
                raise SystemRunError(f"Node legacy system returned invalid JSON output: {exc}") from exc
            if not isinstance(results, list):
                raise SystemRunError(f"Expected list output from Node legacy system, got {type(results).__name__}")
            if not trace_coverage:
                return results, set(), set()
            cov = json.loads(cov_path.read_text(encoding="utf-8"))
            return results, set(cov.get("total") or []), set(cov.get("covered") or [])

    def record_calls(
        self, cases: Sequence[Case], state: StateHandle, work_dir: Path, timeout_seconds: int = 300
    ) -> dict[str, Any]:
        """Run the cases with every legacy module's exports wrapped: the results plus every call one module makes
        into another (see swarm/polyglot.py), with database snapshots (in ``work_dir``) around calls given the
        database handle."""
        node_bin = _find_node()
        if node_bin is None:
            raise SystemRunError("Node.js runtime (node) is required to run Node legacy systems")
        sources = [str(p.relative_to(self.code_dir)).replace(os.sep, "/") for p in self.source_files()]
        work_dir = Path(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        in_path, out_path, calls_path = work_dir / "input.json", work_dir / "output.json", work_dir / "calls.json"
        in_path.write_text(json.dumps({
            "code_dir": str(self.code_dir), "module": self.module, "function": self.function,
            "db_path": str(state.location), "params": self.params, "cases": list(cases), "sources": sources,
            "trace_coverage": False, "record_calls_path": str(calls_path), "snapshot_dir": str(work_dir / "snapshots"),
        }), encoding="utf-8")
        proc = subprocess.Popen(offline([node_bin, str(self.runner_path), str(in_path), str(out_path)]),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            stdout, stderr = proc.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            JavaMethodSystem._kill_process_group(proc)
            raise SystemRunError(f"Recording the Node legacy system exceeded {timeout_seconds}s") from exc
        except Exception:
            JavaMethodSystem._kill_process_group(proc)
            raise
        if proc.returncode != 0:
            raise SystemRunError(f"Recording the Node legacy system failed: {(stderr or stdout).strip()[-2000:]}")
        recorded = json.loads(calls_path.read_text(encoding="utf-8"))
        return {"results": json.loads(out_path.read_text(encoding="utf-8")), **recorded}

    def run(self, case: Case, state: StateHandle) -> Observation:
        return self.run_batch([case], state)[0]

    def run_batch(self, cases: Sequence[Case], state: StateHandle) -> list[Observation]:
        return self._invoke(cases, state, trace_coverage=False)[0]

    def run_batch_with_coverage(
        self, cases: Sequence[Case], state: StateHandle
    ) -> tuple[list[Observation], set[Any], set[Any]]:
        return self._invoke(cases, state, trace_coverage=True)


@dataclass
class SandboxedPythonSystem:
    """Untrusted candidate code (one or more modules): `entrypoint(case, state_location)` run in the sandbox."""

    code_path: Path  # a directory of modules, or a single .py file
    entrypoint: str
    timeout_seconds: int = 8
    entry_module: str | None = None  # dotted module defining `entrypoint`, when code_path is a directory

    def run(self, case: Case, state: StateHandle) -> Observation:
        return self.run_batch([case], state)[0]

    def run_batch(self, cases: Sequence[Case], state: StateHandle) -> list[Observation]:
        out = run_candidate_sandbox(list(cases), state.location, self.code_path, self.entrypoint, self.timeout_seconds,
                                    entry_module=self.entry_module)
        if not out.get("ok"):
            raise SystemRunError(out.get("error", "Unknown sandbox error"))
        return out["results"]


@dataclass
class SqliteFileState:
    """State is one SQLite file; forking copies it, snapshots read the configured tables."""

    tables: dict[str, dict[str, Any]]  # name -> {key, columns, case_key?}

    def fork(self, baseline: str | Path, into: Path) -> StateHandle:
        into.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(baseline, into)  # copyfile: the baseline may be a read-only artifact
        return StateHandle(into)

    def snapshot(self, handle: StateHandle) -> Snapshot:
        conn = sqlite3.connect(str(handle.location))
        conn.row_factory = sqlite3.Row
        try:
            snap: Snapshot = {}
            for name, spec in self.tables.items():
                cols = ", ".join(f'"{c}"' for c in spec["columns"])
                rows = conn.execute(f'SELECT {cols} FROM "{name}" ORDER BY "{spec["key"]}"').fetchall()
                snap[name] = [dict(r) for r in rows]
            return snap
        finally:
            conn.close()

    def describe(self, handle: StateHandle, sample_rows: int = 3) -> str:
        """Schema and a few rows, for generators that need to see the state's shape."""
        conn = sqlite3.connect(str(handle.location))
        try:
            parts = []
            for (name, sql) in conn.execute("SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name"):
                rows = conn.execute(f'SELECT * FROM "{name}" LIMIT {int(sample_rows)}').fetchall()
                parts.append(f"{sql};\n-- sample rows: {json.dumps(rows)}")
            return "\n\n".join(parts)
        finally:
            conn.close()


@dataclass
class FixtureInputSource:
    """Training cases from a JSON fixture; holdout cases from the plug-in's generator."""

    train_path: Path
    holdout_generator: str  # import reference

    def cases(self, split: Split, *, seed: int | None = None, baseline: Path | None = None,
              required_boundary_cases: dict[str, list[Any]] | None = None) -> list[Case]:
        if split == "train":
            return json.loads(self.train_path.read_text(encoding="utf-8"))
        if seed is None or baseline is None:
            raise ValueError("A holdout needs a seed and the baseline state")
        return list(import_object(self.holdout_generator)(seed, baseline, required_boundary_cases or {}))


@dataclass
class LegacyWithParamsOracle:
    """Expected outputs under approved rules: the legacy system re-run with the rules' parameters."""

    legacy: Any  # a system with `with_params` and `run_batch_with_coverage`

    def expected(self, cases: Sequence[Case], rules: Sequence["Rule"], state: StateHandle) -> list[Observation]:
        return self.expected_with_coverage(cases, rules, state)[0]

    def expected_with_coverage(
        self, cases: Sequence[Case], rules: Sequence["Rule"], state: StateHandle
    ) -> tuple[list[Observation], set[Any], set[Any]]:
        params: dict[str, Any] = {}
        for rule in rules:
            if rule.oracle != "legacy_with_params":
                raise ValueError(f"Rule {rule.id} needs oracle '{rule.oracle}', which this project does not provide")
            params.update(rule.params)
        return self.legacy.with_params(params).run_batch_with_coverage(cases, state)
