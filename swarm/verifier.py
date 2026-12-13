"""Module verification against the legacy system's behaviour. Deterministic: no LLM decides a verdict.

A submission passes three checks, in order; the first that fails becomes the Worker's critique.

1. static   the owned files parse, import only the standard library and the modern package, and
            define every name the task's contract requires (the legacy module's interface).
2. probe    function by function: every call the legacy system made into the legacy module while
            running the training cases is recorded (arguments and result, with Decimal scale and
            types kept). The same calls are made to the Worker's functions in the sandbox and the
            results must be identical (or raise the same exception type).
3. replay   the Worker's module is swapped into the legacy system (every other module stays the
            legacy one, re-exported under its modern name), the whole system runs the training cases
            in the sandbox, and every output field and state row must equal the legacy run's.

The entry module's task runs its own entry point with every other module legacy-backed.

A Java or JavaScript legacy system cannot have a Python module swapped in, so its modules are checked
against a recording instead (swarm/polyglot.py): static, then probe with every other module stubbed by
the legacy answers recorded at that point (stateful calls also compare the database rows after the call),
then for the entry module a replay of each training case with every other module stubbed. The whole
system is first run end to end at integration. Any other legacy system has one "whole" task: check 3
on the whole candidate.

Only training cases are used: critiques go back to Workers, and the holdout must stay hidden from
every generator. The integrated candidate still goes through the normal replay and holdout gates.
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import sys
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Sequence

from control.candidates import module_name
from engine.classifier import classify
from engine.coverage import executable_lines_in_files, trace_files
from engine.plugins import PythonFunctionSystem, SandboxedPythonSystem, StateHandle, SystemRunError
from engine.project import Project
from engine.replay import strip_tags
from engine.sandbox_runner import run_candidate_sandbox
from swarm import polyglot as pg
from swarm import protocol as p
from swarm import webapp
from swarm.planner import Plan, _dotted
from swarm.reviewer import MAX_CALLS_PER_PROPOSAL, MAX_PROPOSALS, Proposal, ReviewerBrain, ReviewRequest, parse_value


LEGACY_PKG = "eg_legacy_ref"  # the legacy package's name inside a verification bundle (never importable by workers)
PROBE_MODULE = "swarm_probe_harness"
TRANSPLANT_MODULE = "swarm_transplant_harness"
MAX_PROBES_PER_FUNCTION = 40
SANDBOX_TIMEOUT = 30
SAMPLES_PER_FUNCTION = 3  # recorded legacy calls per function on the board, for the side-by-side view

# One codec, used both here and inside the sandbox, so recorded and replayed values compare exactly.
CODEC_SOURCE = '''
from decimal import Decimal as _Dec


class Unencodable(Exception):
    pass


def encode(value, depth=0):
    if depth > 24:
        raise Unencodable("nested too deeply")
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return {"__float__": repr(value)}
    if isinstance(value, _Dec):
        return {"__decimal__": str(value)}
    if isinstance(value, tuple):
        return {"__tuple__": [encode(v, depth + 1) for v in value]}
    if isinstance(value, list):
        return [encode(v, depth + 1) for v in value]
    if isinstance(value, dict):
        if not all(isinstance(k, str) for k in value):
            raise Unencodable("a dict key is not a string")
        return {"__dict__": sorted([k, encode(v, depth + 1)] for k, v in value.items())}
    raise Unencodable(type(value).__name__)


def decode(value):
    if isinstance(value, list):
        return [decode(v) for v in value]
    if isinstance(value, dict):
        if "__decimal__" in value:
            return _Dec(value["__decimal__"])
        if "__float__" in value:
            return float(value["__float__"])
        if "__tuple__" in value:
            return tuple(decode(v) for v in value["__tuple__"])
        if "__dict__" in value:
            return {k: decode(v) for k, v in value["__dict__"]}
    return value
'''

PROBE_HARNESS = CODEC_SOURCE + '''
import importlib


def swarm_probe(case, db_path):
    try:
        fn = getattr(importlib.import_module(case["module"]), case["function"])
    except Exception as exc:
        return {"import_error": type(exc).__name__ + ": " + str(exc)}
    try:
        out = fn(*decode(case["args"]), **decode(case["kwargs"]))
    except Exception as exc:
        return {"raised": type(exc).__name__, "message": str(exc)[:300]}
    try:
        return {"result": encode(out)}
    except Unencodable as exc:
        return {"unencodable": str(exc)}
'''

_codec: dict[str, Any] = {}
exec(compile(CODEC_SOURCE, "<swarm-codec>", "exec"), _codec)  # noqa: S102 - our own constant source
encode: Callable[[Any], Any] = _codec["encode"]
decode: Callable[[Any], Any] = _codec["decode"]
Unencodable: type[Exception] = _codec["Unencodable"]


def show(encoded: Any) -> str:
    """A recorded value as Python would print it (Decimal('1.50'), not 1.5)."""
    text = repr(decode(encoded))
    return text if len(text) <= 400 else text[:400] + "..."


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


# --- recording legacy calls ---------------------------------------------------------------------


class CallRecorder:
    """Records calls into chosen legacy functions (args at entry, then the result or exception type).

    Uses this thread's trace function only, so concurrent work elsewhere is not affected."""

    def __init__(self, targets: dict[str, tuple[str, set[str]]], cap: int = MAX_PROBES_PER_FUNCTION) -> None:
        self.targets = targets  # absolute filename -> (legacy rel path, function names)
        self.cap = cap
        self.probes: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.unencodable: dict[tuple[str, str], int] = {}
        self._seen: set[str] = set()

    @staticmethod
    def _arguments(frame: Any) -> tuple[list[Any], dict[str, Any]]:
        code, local = frame.f_code, frame.f_locals
        names = code.co_varnames
        npos, nkw = code.co_argcount, code.co_kwonlyargcount
        args = [local[n] for n in names[:npos]]
        kwargs = {n: local[n] for n in names[npos:npos + nkw]}
        i = npos + nkw
        if code.co_flags & 0x04:  # *args
            args += list(local[names[i]])
            i += 1
        if code.co_flags & 0x08:  # **kwargs
            kwargs.update(local[names[i]])
        return args, kwargs

    def _global(self, frame: Any, event: str, arg: Any) -> Any:
        if event != "call":
            return None
        target = self.targets.get(frame.f_code.co_filename)
        if target is None or frame.f_code.co_name not in target[1]:
            return None
        key = (target[0], frame.f_code.co_name)
        try:
            args, kwargs = self._arguments(frame)
            enc_args, enc_kwargs = encode(args), encode(kwargs)
        except Unencodable:
            self.unencodable[key] = self.unencodable.get(key, 0) + 1
            return None
        raised: list[str | None] = [None]

        def local(f: Any, ev: str, a: Any) -> Any:
            if ev == "exception":
                raised[0] = a[0].__name__
            elif ev == "line":
                raised[0] = None  # the exception was caught inside the function
            elif ev == "return":
                if raised[0] is not None and a is None:
                    outcome = {"raised": raised[0]}
                else:
                    try:
                        outcome = {"result": encode(a)}
                    except Unencodable:
                        self.unencodable[key] = self.unencodable.get(key, 0) + 1
                        return local
                self._add(key, enc_args, enc_kwargs, outcome)
            return local

        return local

    def _add(self, key: tuple[str, str], args: Any, kwargs: Any, outcome: dict[str, Any]) -> None:
        sig = _canon([key, args, kwargs])
        bucket = self.probes.setdefault(key, [])
        if sig in self._seen or len(bucket) >= self.cap:
            return
        self._seen.add(sig)
        bucket.append({"legacy_file": key[0], "function": key[1], "args": args, "kwargs": kwargs, "legacy": outcome})

    def __enter__(self) -> "CallRecorder":
        self._previous = sys.gettrace()
        sys.settrace(self._global)
        return self

    def __exit__(self, *exc: Any) -> None:
        sys.settrace(self._previous)


# --- verification -----------------------------------------------------------------------------------


@dataclass
class Verdict:
    ok: bool
    critique: p.Critique | None = None
    summary: dict[str, Any] = field(default_factory=dict)


def _shim(target: str) -> str:
    return (
        f'"""Verification shim: re-exports {target}."""\n'
        "import importlib as _il\n"
        f"_m = _il.import_module({target!r})\n"
        "globals().update({k: v for k, v in vars(_m).items() if not (k.startswith('__') and k.endswith('__'))})\n"
    )


def _function_source(source: str, name: str) -> str:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return ast.get_source_segment(source, node) or ""
    return ""


def _defined_names(tree: ast.Module) -> tuple[set[str], bool]:
    names: set[str] = set()
    star = False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                names |= {n.id for n in ast.walk(t) if isinstance(n, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    star = True
                else:
                    names.add((alias.asname or alias.name).split(".")[0])
    return names, star


class ModuleVerifier:
    """Shared by every Verifier of one swarm: the legacy reference is computed once, up front.

    With ``params`` (the parameters of approved rules, in a rule round) the reference is the legacy
    system run with those parameters: the same oracle the replay uses once rules are approved."""

    def __init__(self, project: Project, plan: Plan, cases: Sequence[dict[str, Any]], baseline: Path,
                 work_root: Path, params: dict[str, Any] | None = None) -> None:
        self.project = project
        self.params = dict(params or {})
        self.legacy = project.legacy.with_params(self.params) if self.params else project.legacy
        self.plan = plan
        self.cases = strip_tags(cases)
        self.baseline = Path(baseline)
        self.work_root = Path(work_root)
        self.legacy_sources: dict[str, str] = {}
        self.code_dir: Path | None = None
        self.expected_results: list[dict[str, Any]] = []
        self.expected_snapshot: dict[str, list[dict[str, Any]]] = {}
        self.probes: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.unprobed: dict[tuple[str, str], int] = {}
        self.uncovered: dict[str, list[int]] = {}  # legacy file -> lines the training cases never ran
        self.bridge: pg.BridgeRecording | None = None  # a non-Python legacy system's recorded boundary
        self.codebase: pg.LegacyCodebase | None = None
        self.app_spec: webapp.AppSpec | None = None  # the legacy web server, when the plan ports it
        self.app: webapp.AppRecording | None = None
        self._lock = threading.Lock()

    @property
    def reference_name(self) -> str:
        if not self.params:
            return "the legacy system"
        shown = ", ".join(f"{k}={v!r}" for k, v in self.params.items())
        return f"the legacy system run with the approved rule parameters ({shown})"

    # -- the legacy reference ---------------------------------------------------------------------

    def prepare(self) -> dict[str, Any]:
        """Run the legacy system once on the training cases, recording calls into every legacy module."""
        legacy = self.legacy
        self.work_root.mkdir(parents=True, exist_ok=True)
        state = self.project.state.fork(self.baseline, self.work_root / "legacy_reference.db")
        if self.plan.mode == "module" and isinstance(legacy, PythonFunctionSystem) and legacy.code_dir:
            self.code_dir = Path(legacy.code_dir)
            for path in legacy.source_files():
                self.legacy_sources[path.relative_to(self.code_dir).as_posix()] = path.read_text(encoding="utf-8")
            targets: dict[str, tuple[str, set[str]]] = {}
            for task in self.plan.tasks:
                if task.is_entry:
                    continue
                rel = task.legacy_files[0]
                fns = {f["name"] for f in task.contract.get("functions", [])}
                targets[str((self.code_dir / rel).resolve())] = (rel, fns)
                targets[str(self.code_dir / rel)] = (rel, fns)
            with CallRecorder(targets) as recorder:
                self.expected_results = legacy.run_batch(self.cases, state)
            self.probes, self.unprobed = recorder.probes, recorder.unencodable
            self._trace_uncovered()
        elif self.plan.mode == "module" and self.plan.language != "python":
            self._record_bridge(state)
        else:
            self.expected_results = legacy.run_batch(self.cases, state)
        self.expected_snapshot = self.project.state.snapshot(state)
        if self.bridge is not None:
            return {
                "cases": len(self.cases), "language": self.plan.language,
                "probes": sum(len(v) for v in self.bridge.probes.values()),
                "functions_probed": sorted(f"{rel}:{fn}" for rel, fn in self.bridge.probes),
                "stateful_probes": self.bridge.stateful,
                "entry_cases": sum(1 for e in self.bridge.entries if e.get("case_index") is not None),
                "uncovered_lines": None, "params": self.params, "samples": self.recorded_samples(),
                **({"web_requests": len(self.app.expected),
                    "web_engine_calls": sum(len(v) for v in self.app.engine_calls.values())} if self.app else {}),
            }
        return {
            "cases": len(self.cases),
            "probes": sum(len(v) for v in self.probes.values()),
            "functions_probed": sorted(f"{rel}:{fn}" for rel, fn in self.probes),
            "uncovered_lines": sum(len(v) for v in self.uncovered.values()),
            "params": self.params,
            "samples": self.recorded_samples(),
        }

    def _record_bridge(self, state: StateHandle) -> None:
        """Run the non-Python legacy system once under its call recorder (see swarm/polyglot.py)."""
        legacy = self.legacy
        self.codebase = pg.describe(legacy)
        self.legacy_sources = dict(self.codebase.sources)
        raw = legacy.record_calls(self.cases, state, self.work_root / "legacy_recording")
        self.expected_results = raw["results"]
        module_of = {e["legacy"]: e["module"] for e in self.plan.module_map}
        contract = self.project.candidate
        self.bridge = pg.BridgeRecording.build(raw, self.codebase, module_of, self.cases,
                                               module_name(contract.filename), contract.entrypoint)
        shutil.rmtree(self.work_root / "legacy_recording", ignore_errors=True)
        spec = webapp.AppSpec.from_project(self.project)
        if spec is not None and any(spec.modern in t.owned_files for t in self.plan.tasks):
            # The legacy server as a browser uses it (it runs the legacy system with its own options).
            self.app_spec = spec
            self.legacy_sources[spec.legacy_key] = spec.server.read_text(encoding="utf-8")
            self.app = webapp.record(spec, self.baseline, Path(legacy.code_dir), self.work_root / "legacy_app",
                                     self.codebase, module_of, module_name(contract.filename), contract.entrypoint)
            self.bridge.entries.extend(self.app.entries)
            shutil.rmtree(self.work_root / "legacy_app", ignore_errors=True)

    def _trace_uncovered(self) -> None:
        """Run the legacy system again under a line tracer (one tracer per thread, so not with the recorder)."""
        assert self.code_dir is not None
        files = {rel: self.code_dir / rel for rel in self.legacy_sources if rel.endswith(".py")}
        state = self.project.state.fork(self.baseline, self.work_root / "legacy_coverage.db")
        with trace_files(files) as hits:
            self.legacy.run_batch(self.cases, state)
        for line_id in sorted(executable_lines_in_files(files) - hits):
            rel, _, line = str(line_id).rpartition(":")
            self.uncovered.setdefault(rel, []).append(int(line))

    # -- bundles -------------------------------------------------------------------------------------

    def _new_dir(self, task: p.Task, attempt: int, label: str) -> Path:
        path = self.work_root / f"{task.id}_a{attempt}_{label}_{uuid.uuid4().hex[:8]}"
        path.mkdir(parents=True)
        return path

    def _write(self, root: Path, rel: str, text: str) -> None:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def _module_bundle(self, task: p.Task, files: dict[str, str], root: Path, swap_in: bool) -> None:
        """Legacy package + the worker's module + every other modern module re-exporting its legacy one."""
        legacy_rel = task.legacy_files[0]
        for rel, source in self.legacy_sources.items():
            self._write(root, f"{LEGACY_PKG}/{rel}", source)
        if not (root / LEGACY_PKG / "__init__.py").exists():
            self._write(root, f"{LEGACY_PKG}/__init__.py", "")
        for entry in task.contract.get("module_map", []):
            if entry["modern"] in task.owned_files or entry["legacy"] == self._entry_legacy():
                continue
            self._write(root, entry["modern"], _shim(f"{LEGACY_PKG}.{_dotted(entry['legacy'])}"))
        for path, code in files.items():
            self._write(root, path, code)
        if swap_in and not task.is_entry:
            self._write(root, f"{LEGACY_PKG}/{legacy_rel}", _shim(module_name(task.owned_files[0])))

    def _entry_legacy(self) -> str | None:
        return next((t.legacy_files[0] for t in self.plan.tasks if t.is_entry and t.kind == "module"), None)

    # -- checks ------------------------------------------------------------------------------------

    def static_check(self, task: p.Task, files: dict[str, str], attempt: int) -> p.Critique | None:
        def fail(function: str, legacy: str, observed: str, fix: str, **evidence: Any) -> p.Critique:
            return p.Critique(task.id, attempt, function, legacy, observed, fix, "static", evidence)

        required_files = task.owned_files if task.kind == "module" else (self.project.candidate.filename,)
        missing = [f for f in required_files if f not in files]
        if missing:
            return fail("<module>", f"The task must deliver {list(required_files)}.", f"Missing: {missing}.",
                        f"Submit {missing[0]} with write_module(path=..., python_code=...).")
        allowed = set(task.contract.get("allowed_packages") or [])
        for path, code in files.items():
            try:
                tree = ast.parse(code, filename=path)
            except SyntaxError as exc:
                return fail("<module>", "Every modern module is valid Python.",
                            f"{path} does not parse: line {exc.lineno}: {exc.msg}.", f"Fix the syntax error in {path}.")
            for node in ast.walk(tree):
                mods: list[str] = []
                if isinstance(node, ast.Import):
                    mods = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    mods = [node.module]
                for mod in mods:
                    top = mod.split(".")[0]
                    if top not in sys.stdlib_module_names and top not in allowed:
                        return fail(
                            "<imports>", "The modern system may use the standard library and its own modules only.",
                            f"{path} imports {mod}.",
                            f"Remove the import of {mod}; import sibling modules by their modern names "
                            f"({', '.join(sorted(allowed))}) or reimplement the logic.",
                        )
        if task.kind != "module":
            entry = files[self.project.candidate.filename]
            names, _ = _defined_names(ast.parse(entry))
            if self.project.candidate.entrypoint not in names:
                return fail(self.project.candidate.entrypoint, f"The candidate exposes {task.contract['signature']}.",
                            "It is not defined in the entry module.", f"Define {task.contract['signature']}.")
            return None
        path = task.owned_files[0]
        names, star = _defined_names(ast.parse(files[path]))
        if star:
            return None
        signatures = {f["name"]: f["signature"] for f in task.contract.get("functions", [])}
        if task.is_entry:
            signatures[task.contract["entrypoint"]] = task.contract["signature"]
        for name in task.contract.get("required_names", []):
            if name not in names:
                users = [u for u, used in task.contract.get("imported_by", {}).items() if name in used]
                return fail(
                    name,
                    f"Legacy {task.legacy_files[0]} defines {signatures.get(name, name)}"
                    + (f", which {', '.join(users)} import(s)." if users else "."),
                    f"{path} does not define {name}.",
                    f"Define {signatures.get(name, name)} at module level in {path}, behaving like the legacy one.",
                )
        return None

    def probe_check(self, task: p.Task, files: dict[str, str], attempt: int) -> tuple[p.Critique | None, dict[str, Any]]:
        if task.contract.get("app"):
            return None, {"probes": 0}
        if self.bridge is not None:
            return self.bridge_probe_check(task, files, attempt)
        if task.kind != "module" or task.is_entry:
            return None, {"probes": 0}
        rel = task.legacy_files[0]
        probes = [pr for (r, _), batch in self.probes.items() if r == rel for pr in batch]
        if not probes:
            return None, {"probes": 0}
        modern = module_name(task.owned_files[0])
        out = self._call_in_sandbox(task, files, attempt, "probe", [
            {"module": modern, "function": pr["function"], "args": pr["args"], "kwargs": pr["kwargs"]} for pr in probes])
        if not out.get("ok"):
            return self._crash_critique(task, attempt, "probe", str(out.get("error"))), {"probes": len(probes)}

        diverging: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for probe, got in zip(probes, out["results"]):
            if not _same(probe["legacy"], got):
                diverging.append((probe, got))
        stats = {"probes": len(probes), "functions": sorted({pr["function"] for pr in probes})}
        if not diverging:
            return None, stats
        probe, got = diverging[0]
        fn = probe["function"]
        same_fn = sum(1 for pr, _ in diverging if pr["function"] == fn)
        total_fn = sum(1 for pr in probes if pr["function"] == fn)
        call = _render_args(probe["args"], probe["kwargs"])
        legacy = (f"legacy {fn}({call}) returns {show(probe['legacy']['result'])}" if "result" in probe["legacy"]
                  else f"legacy {fn}({call}) raises {probe['legacy']['raised']}")
        if "result" in got:
            observed = f"{modern}.{fn} returns {show(got['result'])}"
        elif "raised" in got:
            observed = f"{modern}.{fn} raises {got['raised']}: {got.get('message', '')}"
        else:
            observed = f"{modern}.{fn} could not be called: {got.get('import_error') or got.get('unencodable')}"
        fix = (f"Change {fn} in {task.owned_files[0]} so it gives exactly the legacy result for these arguments "
               f"(same type, value and Decimal scale). {same_fn} of {total_fn} recorded calls of {fn} diverge; "
               f"compare with the legacy implementation in evidence.legacy_source.")
        critique = p.Critique(task.id, attempt, fn, legacy, observed, fix, "probe", {
            "calls_checked": len(probes), "diverging_calls": len(diverging), "diverging_calls_of_function": same_fn,
            "legacy_source": _function_source(self.legacy_sources.get(rel, ""), fn),
        })
        return critique, stats

    def replay_check(self, task: p.Task, files: dict[str, str], attempt: int) -> tuple[p.Critique | None, dict[str, Any]]:
        if task.contract.get("app"):
            return self.app_check(task, files, attempt)
        if self.bridge is not None:
            if task.is_entry:
                return self.bridge_entry_check(task, files, attempt)
            return None, {"deferred": True}  # the whole system first runs at integration
        root = self._new_dir(task, attempt, "replay")
        contract = self.project.candidate
        try:
            if task.kind == "module":
                self._module_bundle(task, files, root, swap_in=True)
                if task.is_entry:
                    entry_module, entrypoint = contract.entry_module, contract.entrypoint
                else:
                    entry_rel = self._entry_legacy() or ""
                    legacy = self.legacy  # the legacy entry calls the swapped-in module, with any rule parameters
                    assert isinstance(legacy, PythonFunctionSystem)
                    self._write(root, f"{TRANSPLANT_MODULE}.py", (
                        f"from {LEGACY_PKG}.{_dotted(entry_rel)} import {legacy.function} as _legacy_entry\n\n"
                        f"_PARAMS = {dict(legacy.params)!r}\n\n\n"
                        "def swarm_entry(case, db_path):\n"
                        "    return _legacy_entry(case, db_path, **_PARAMS)\n"
                    ))
                    entry_module, entrypoint = TRANSPLANT_MODULE, "swarm_entry"
            else:
                for path, code in files.items():
                    self._write(root, path, code)
                entry_module, entrypoint = contract.entry_module, contract.entrypoint
            state = self.project.state.fork(self.baseline, root.parent / f"{root.name}.db")
            try:
                actual = SandboxedPythonSystem(root, entrypoint, SANDBOX_TIMEOUT, entry_module).run_batch(self.cases, state)
            except SystemRunError as exc:
                return self._crash_critique(task, attempt, "replay", str(exc)), {"cases": len(self.cases)}
            snapshot = self.project.state.snapshot(state)
        finally:
            shutil.rmtree(root, ignore_errors=True)
            (root.parent / f"{root.name}.db").unlink(missing_ok=True)

        report = classify(
            cases=self.cases, id_field=self.project.case_id_field, spec=self.project.comparison,
            tables=self.project.state.tables, rules={}, approved=set(),
            legacy_results=self.expected_results, expected_results=self.expected_results, actual_results=actual,
            expected_snapshot=self.expected_snapshot, actual_snapshot=snapshot,
        )
        stats = {"cases": report["total"], "matched": report["matched"], "db_row_diffs": report["db_row_mismatch_count"]}
        bugs, rows = report["migration_bugs"], report["db_row_diffs"]
        if not bugs and not rows:
            return None, stats
        function = self._suspects(task)
        id_field = self.project.case_id_field
        if bugs:
            bug = bugs[0]
            fields = bug.get("fields") or sorted(self.project.comparison.output_fields)
            exp = {f: (bug.get("expected") or {}).get(f) for f in fields}
            act = {f: (bug.get("actual") or {}).get(f) for f in fields}
            legacy_text = f"For {id_field}={bug['case_id']} {self.reference_name} returns {exp}."
            observed = f"With {task.owned_files[0]} swapped in it returns {act}."
        else:
            row = rows[0]
            legacy_text = f"{self.reference_name[0].upper()}{self.reference_name[1:]} leaves {row['table']} row {row['primary_key']} as {row['expected']}."
            observed = f"With {task.owned_files[0]} swapped in the row is {row['actual']}."
        fix = (f"Make {function} reproduce the behaviour of {self.reference_name} for this input: {len(bugs)} of {report['total']} "
               f"training cases give different outputs and {len(rows)} state rows differ. The failing input is "
               f"in evidence.case.")
        case = next((c for c in self.cases if str(c.get(id_field)) == str(bugs[0]["case_id"])), None) if bugs else None
        critique = p.Critique(task.id, attempt, function, legacy_text, observed, fix, "replay", {
            "case": case, "output_diffs": bugs[:5], "row_diffs": rows[:5],
            "matched": report["matched"], "total": report["total"],
        })
        return critique, stats

    # -- a non-Python legacy system: recorded calls, stubbed neighbours ---------------------------------

    def _bridge_call(self, task: p.Task, files: dict[str, str], attempt: int, label: str,
                     items: list[dict[str, Any]]) -> dict[str, Any]:
        """Run items in the sandbox with the worker's files and every other modern module as a stub."""
        assert self.bridge is not None and self.codebase is not None
        root = self._new_dir(task, attempt, label)
        try:
            for entry in self.plan.module_map:
                if entry["modern"] in task.owned_files or entry["legacy"] == self.codebase.entry_rel:
                    continue
                self._write(root, entry["modern"], pg.stub_module_source(
                    entry["module"], self.codebase.functions.get(entry["legacy"], []),
                    self.bridge.constants.get(entry["legacy"], {})))
            for path, code in files.items():
                self._write(root, path, code)
            self._write(root, f"{pg.BRIDGE_MODULE}.py", pg.BRIDGE_HARNESS)
            state = self.project.state.fork(self.baseline, root.parent / f"{root.name}.db")
            sendable = [{k: v for k, v in item.items() if k not in ("legacy", "rows_after", "legacy_call")}
                        for item in items]
            return run_candidate_sandbox(sendable, state.location, root, "swarm_bridge", SANDBOX_TIMEOUT,
                                         entry_module=pg.BRIDGE_MODULE)
        finally:
            shutil.rmtree(root, ignore_errors=True)
            (root.parent / f"{root.name}.db").unlink(missing_ok=True)

    def _legacy_name(self, task: p.Task, function: str) -> str:
        names = {v: k for k, v in (task.contract.get("name_map") or {}).items()}
        return f"{PurePosixPath(task.legacy_files[0]).stem}.{names.get(function, function)}"

    def bridge_probe_check(self, task: p.Task, files: dict[str, str], attempt: int) -> tuple[p.Critique | None, dict[str, Any]]:
        assert self.bridge is not None
        rel = task.legacy_files[0]
        if task.is_entry:
            return None, {"probes": 0}
        probes = [pr for (r, _), batch in sorted(self.bridge.probes.items()) if r == rel for pr in batch]
        modern = module_name(task.owned_files[0])
        legacy_consts = {python_name: legacy for legacy, python_name in (task.contract.get("name_map") or {}).items()}
        probes += [{"kind": "constant", "module": modern, "function": name, "legacy": {"result": value},
                    "children": [], "compare_rows": False, "args": [],
                    "legacy_call": f"{PurePosixPath(rel).stem}.{legacy_consts.get(name, name)}"}
                   for name, value in sorted(self.bridge.constants.get(rel, {}).items())
                   if name in task.contract.get("constants", [])]
        if not probes:
            return None, {"probes": 0}
        out = self._bridge_call(task, files, attempt, "probe", probes)
        if not out.get("ok"):
            return self._crash_critique(task, attempt, "probe", str(out.get("error"))), {"probes": len(probes)}
        stateful = sum(1 for pr in probes if pr["compare_rows"])
        stats = {"probes": len(probes), "stateful": stateful, "functions": sorted({pr["function"] for pr in probes})}
        diverging = []
        for probe, got in zip(probes, out["results"]):
            problem = _bridge_problem(probe, got)
            if problem:
                diverging.append((probe, got, problem))
        if not diverging:
            return None, stats
        probe, got, problem = diverging[0]
        fn = probe["function"]
        if probe["kind"] == "constant":
            return p.Critique(
                task.id, attempt, fn, f"legacy {probe['legacy_call']} is {pg.show(probe['legacy']['result'])}",
                f"{modern}.{fn} {'is ' + pg.show(got['result']) if 'result' in got else _bridge_describe(got)}",
                f"Define {fn} in {task.owned_files[0]} with exactly the legacy value (same type, and the same scale "
                f"for a Decimal); other modules use it.", "probe",
                {"legacy_source": self.legacy_sources.get(rel, "")[:6000]}), stats
        same_fn = sum(1 for pr, _, _ in diverging if pr["function"] == fn)
        total_fn = sum(1 for pr in probes if pr["function"] == fn)
        call = ", ".join(pg.show(a) for a in probe["args"])
        legacy_text = f"legacy {probe['legacy_call']}({call}) {_bridge_describe(probe['legacy'])}"
        evidence: dict[str, Any] = {
            "calls_checked": len(probes), "diverging_calls": len(diverging), "diverging_calls_of_function": same_fn,
            "legacy_function": probe["legacy_call"], "legacy_source": self.legacy_sources.get(rel, "")[:6000],
            "legacy_calls_into_other_modules": [_render_child(c) for c in probe["children"]][:20],
        }
        if problem == "stub_miss":
            miss = got["stub_miss"]
            observed = (f"{modern}.{fn}({call}) called {miss['module']}.{miss['function']}"
                        f"({', '.join(pg.show(a) for a in miss['args'])}), which the legacy code never did at this point.")
            fix = (f"Make {fn} call the other modules the way the legacy code does: the same functions with the same "
                   f"argument values and types (evidence.legacy_calls_into_other_modules lists what the legacy "
                   f"{probe['legacy_call']} called here), or compute the value itself.")
        elif problem == "rows":
            table, missing, extra = pg.first_row_diff(probe["rows_after"], got.get("rows_after") or {})  # type: ignore[misc]
            legacy_text += f", leaving these {table} rows: {missing or 'none'}"
            observed = f"{modern}.{fn}({call}) leaves {table} rows {extra or 'none'} instead."
            fix = (f"Make {fn} write the database exactly as the legacy {probe['legacy_call']} does (same tables, "
                   f"columns, values and value types; it receives a sqlite3 connection where the legacy code gets its "
                   f"database handle). {same_fn} of {total_fn} recorded calls of {fn} diverge.")
            evidence.update(table=table, legacy_rows=missing, modern_rows=extra)
        else:
            observed = f"{modern}.{fn}({call}) {_bridge_describe(got)}"
            fix = (f"Change {fn} in {task.owned_files[0]} so it gives exactly the legacy result for these arguments "
                   f"(same value and type: Decimal with the same scale where the legacy code returns a BigDecimal or "
                   f"decimal string, int for integers, dict for maps and objects, None for null, and an exception "
                   f"where the legacy code throws). {same_fn} of {total_fn} recorded calls of {fn} diverge.")
        return p.Critique(task.id, attempt, fn, legacy_text, observed, fix, "probe", evidence), stats

    def bridge_entry_check(self, task: p.Task, files: dict[str, str], attempt: int) -> tuple[p.Critique | None, dict[str, Any]]:
        """Each training case through the worker's entry point, every other module answering as the legacy one did."""
        assert self.bridge is not None
        entries = self.bridge.entries
        if not entries:
            return None, {"cases": 0}
        out = self._bridge_call(task, files, attempt, "entry", entries)
        if not out.get("ok"):
            return self._crash_critique(task, attempt, "replay", str(out.get("error"))), {"cases": len(entries)}
        fields = sorted(self.project.comparison.output_fields)
        failures = []
        for item, got in zip(entries, out["results"]):
            problem = _bridge_problem(item, got, fields)
            if problem:
                failures.append((item, got, problem))
        stats = {"cases": len(entries), "matched": len(entries) - len(failures), "db_row_diffs": 0, "stubbed": True,
                 "web_calls": sum(1 for e in entries if e.get("case_index") is None)}
        if not failures:
            return None, stats
        item, got, problem = failures[0]
        web = item.get("case_index") is None
        case = pg.wire(item["case"]) if web else self.cases[item["case_index"]]
        id_field = self.project.case_id_field
        entrypoint = task.contract["entrypoint"]
        legacy_out = _pick(pg.wire(item["legacy"].get("result")), fields)
        kwargs = {k: pg.wire(v) for k, v in (item.get("kwargs") or {}).items()}
        legacy_text = (f"For {id_field}={case.get(id_field)} called by the legacy web server with {kwargs}, the legacy "
                       f"system returns {legacy_out}." if web
                       else f"For {id_field}={case.get(id_field)} {self.reference_name} returns {legacy_out}.")
        evidence: dict[str, Any] = {
            "case": case, "matched": stats["matched"], "total": len(entries),
            **({"keyword_arguments": kwargs} if web else {}),
            "legacy_calls_into_other_modules": [_render_child(c) for c in item["children"]][:25],
        }
        if problem == "stub_miss":
            miss = got["stub_miss"]
            observed = (f"{entrypoint} called {miss['module']}.{miss['function']}"
                        f"({', '.join(pg.show(a) for a in miss['args'])}), which the legacy entry point never did "
                        f"for this case.")
            fix = ("Call the other modules the way the legacy entry point does for this case: the same functions with "
                   "the same argument values and types (listed in evidence.legacy_calls_into_other_modules).")
        elif "result" in got:
            observed = f"{entrypoint} returns {_pick(pg.wire(got['result']), fields)}."
            fix = (f"Make {entrypoint} combine the other modules' results exactly as the legacy entry point does: "
                   f"{len(failures)} of {len(entries)} training cases give different outputs. The other modules "
                   f"answered as the legacy ones did (evidence.legacy_calls_into_other_modules), so the difference is "
                   f"in {task.owned_files[0]}.")
        else:
            observed = f"{entrypoint} {_bridge_describe(got)}."
            fix = f"Fix {entrypoint} so it runs this case like the legacy entry point."
        return p.Critique(task.id, attempt, entrypoint, legacy_text, observed, fix, "replay", evidence), stats

    # -- the legacy web server -------------------------------------------------------------------------

    def app_check(self, task: p.Task, files: dict[str, str], attempt: int) -> tuple[p.Critique | None, dict[str, Any]]:
        """The browser's requests through the modern server, the engine answering as the legacy one did."""
        if self.app is None or self.app_spec is None:
            return None, {"requests": 0}
        spec, rec = self.app_spec, self.app
        contract = self.project.candidate
        root = self._new_dir(task, attempt, "app")
        try:
            for path, code in files.items():
                self._write(root, path, code)
            engine = module_name(contract.filename)
            params = ", ".join(task.contract["app"]["engine_signature"].split("(", 1)[1].rstrip(")").split(", ")[:2])
            self._write(root, contract.filename, (
                f'"""Verification stub for {engine}: answers as the legacy engine did for this request."""\n'
                f"from {webapp.APP_MODULE} import engine_call as _engine_call\n\n\n"
                f"def {contract.entrypoint}({params}, **kwargs):\n"
                f"    return _engine_call({params}, kwargs)\n"))
            self._write(root, f"{webapp.APP_MODULE}.py", webapp.APP_HARNESS)
            self._write(root, "swarm_app_assets.py", webapp.assets_module(spec))
            state = self.project.state.fork(self.baseline, root.parent / f"{root.name}.db")
            out = run_candidate_sandbox([rec.item(spec, module_name(task.owned_files[0]))], state.location, root,
                                        "swarm_app", SANDBOX_TIMEOUT, entry_module=webapp.APP_MODULE)
        finally:
            shutil.rmtree(root, ignore_errors=True)
            (root.parent / f"{root.name}.db").unlink(missing_ok=True)
        total = len(rec.expected)
        if not out.get("ok"):
            return self._crash_critique(task, attempt, "replay", str(out.get("error"))), {"requests": total}
        result = out["results"][0]
        if "import_error" in result:
            return self._crash_critique(task, attempt, "replay",
                                        result.get("traceback") or result["import_error"]), {"requests": total}
        got_all = result.get("requests") or []
        matched = 0
        for i, want in enumerate(rec.expected):
            got = got_all[i] if i < len(got_all) else None
            problem = self._app_problem(want, got, rec.engine_calls.get(i, []))
            if problem is None:
                matched += 1
                continue
            stats = {"requests": total, "matched": matched}
            return self._app_critique(task, attempt, i, want, got, problem), stats
        return None, {"requests": total, "matched": matched,
                      "engine_calls": sum(len(v) for v in rec.engine_calls.values()),
                      "assets": len(spec.assets())}

    @staticmethod
    def _app_problem(want: dict[str, Any], got: dict[str, Any] | None, calls: list[dict[str, Any]]) -> str | None:
        if got is None:
            return "not_reached"
        if "stub_miss" in got:
            return "engine_call"
        if "raised" in got:
            return "raised"
        if got.get("engine_calls_missing"):
            return "engine_missing"
        for key in ("status", "content_type", "body"):
            if pg.canon(want["view"].get(key)) != pg.canon(got["view"].get(key)):
                return key
        if pg.first_row_diff(want["rows"] or {}, got["rows"] or {}):
            return "rows"
        return None

    def _app_critique(self, task: p.Task, attempt: int, i: int, want: dict[str, Any], got: dict[str, Any] | None,
                      problem: str) -> p.Critique:
        sent = want["sent"]
        request = f"{sent['method']} {sent['path']}" + (f" with body {sent['body'][:300]}" if sent.get("body") else "")
        modern = task.owned_files[0]
        wv = want["view"]
        legacy = (f"For request #{i} ({request}) the legacy server answers {wv['status']} "
                  f"{wv['content_type'] or '(no Content-Type)'}.")
        evidence: dict[str, Any] = {"request_index": i, "request": sent, "legacy_response": _trim(wv),
                                    "legacy_source": self.legacy_sources.get(task.legacy_files[0], "")[:8000]}
        fix = f"Make handle_request in {modern} answer this request exactly like the legacy server (evidence.legacy_source)."
        if problem == "not_reached":
            observed = "handle_request stopped before this request."
        elif problem == "engine_call":
            miss = got["stub_miss"]
            observed = (f"handle_request called the engine with {pg.show(miss['got']['event'])} and keyword arguments "
                        f"{pg.show(miss['got']['kwargs'])}"
                        + (f"; the legacy server called it with {pg.show(miss['expected']['event'])} and options "
                           f"{pg.show(miss['expected']['kwargs'])}." if miss.get("expected")
                           else "; the legacy server made no (further) engine call for this request."))
            fix = ("Build the engine event exactly like the legacy server: the same keys (a missing body field is None), "
                   "the same values and types, and pass the options as keyword arguments.")
            evidence["engine_call"] = miss
        elif problem == "engine_missing":
            observed = f"handle_request did not call the engine; the legacy server called {got['engine_calls_missing']} time(s) more."
            fix = "Call the engine for this request where the legacy server does."
        elif problem == "raised":
            observed = f"handle_request raised {got['raised']}."
            fix = f"Fix the error in {modern}; the traceback is in evidence.error."
            evidence["error"] = got.get("traceback", "")
        elif problem == "rows":
            table, missing, extra = pg.first_row_diff(want["rows"] or {}, got["rows"] or {}) or ("", [], [])
            observed = (f"After this request the {table} rows differ: the legacy server leaves {missing}, "
                        f"yours leaves {extra}.")
            fix = f"Write {table} exactly as the legacy server does for this request (same SQL effect, same values)."
            evidence.update(table=table, legacy_rows=missing, modern_rows=extra)
        else:
            gv = got["view"]
            evidence["modern_response"] = _trim(gv)
            if problem == "body" and "json" in (wv.get("body") or {}) and "json" in (gv.get("body") or {}):
                where, w, g = webapp.first_json_diff(wv["body"]["json"], gv["body"]["json"]) or ("", None, None)
                observed = f"The JSON body differs at {where}: legacy {json.dumps(w, default=str)[:300]}, yours {json.dumps(g, default=str)[:300]}."
            else:
                observed = (f"Yours answers {gv['status']} {gv['content_type'] or '(no Content-Type)'}"
                            + (f" with a different body ({_brief_body(gv.get('body'))} instead of {_brief_body(wv.get('body'))})"
                               if problem == "body" else "") + ".")
        return p.Critique(task.id, attempt, "handle_request", legacy, observed, fix, "replay", evidence)

    def _suspects(self, task: p.Task) -> str:
        """Which functions a whole-system divergence points at, given that the probes passed."""
        if task.is_entry or task.kind != "module":
            return str(task.contract.get("entrypoint") or self.project.candidate.entrypoint)
        rel = task.legacy_files[0]
        names = [f["name"] for f in task.contract.get("functions", [])]
        unprobed = [n for n in names if (rel, n) not in self.probes]
        return ", ".join(unprobed or names) or task.owned_files[0]

    def _crash_critique(self, task: p.Task, attempt: int, check: str, error: str) -> p.Critique:
        frames = re.findall(r'File "([^"]+)", line (\d+), in (\S+)', error)
        owned = [f for f in frames if any(f[0].endswith(o) for o in task.owned_files)]
        where = owned[-1] if owned else (frames[-1] if frames else None)
        function = where[2] if where else "<module>"
        location = f" ({PurePosixPath(where[0]).name}:{where[1]})" if where else ""
        return p.Critique(
            task.id, attempt, function,
            f"The legacy system runs all {len(self.cases)} training cases without an error.",
            f"Running the submission failed{location}: {error.strip().splitlines()[-1] if error.strip() else error}",
            f"Fix the error in {function}{location}; the traceback is in evidence.error.",
            check, {"error": error[-1500:]},
        )

    def _call_in_sandbox(self, task: p.Task, files: dict[str, str], attempt: int, label: str,
                         calls: list[dict[str, Any]]) -> dict[str, Any]:
        """Call functions by module name in the sandbox, with the worker's files, the other modules legacy-backed
        and the legacy package itself (as LEGACY_PKG) importable side by side."""
        root = self._new_dir(task, attempt, label)
        try:
            self._module_bundle(task, files, root, swap_in=False)
            self._write(root, f"{PROBE_MODULE}.py", PROBE_HARNESS)
            state = self.project.state.fork(self.baseline, root.parent / f"{root.name}.db")
            return run_candidate_sandbox(calls, state.location, root, "swarm_probe", SANDBOX_TIMEOUT,
                                         entry_module=PROBE_MODULE)
        finally:
            shutil.rmtree(root, ignore_errors=True)
            (root.parent / f"{root.name}.db").unlink(missing_ok=True)

    # -- the reviewer's proposals ---------------------------------------------------------------------

    def recorded_samples(self, per_function: int = SAMPLES_PER_FUNCTION) -> dict[str, list[dict[str, Any]]]:
        """A few recorded legacy calls per function, as Python would print them: {legacy file: [...]}.

        Shown next to the legacy and modern code in the console's side-by-side view."""
        bridged = self.bridge is not None
        probes = self.bridge.probes if self.bridge is not None else self.probes
        out: dict[str, list[dict[str, Any]]] = {}
        for (rel, fn), batch in sorted(probes.items()):
            for probe in batch[:per_function]:
                outcome = probe["legacy"]
                try:
                    if bridged:
                        call = ", ".join(pg.show(a) for a in probe["args"])
                        result = pg.show(outcome["result"]) if "result" in outcome else None
                    else:
                        call = _render_args(probe["args"], probe["kwargs"])
                        result = show(outcome["result"]) if "result" in outcome else None
                except Exception:  # a value the console cannot print: leave the sample out
                    continue
                out.setdefault(rel, []).append({
                    "function": fn, "call": _clip(f"{fn}({call})"),
                    "result": _clip(result) if result is not None else f"raises {outcome.get('raised')}",
                    "state": bool(probe.get("compare_rows")),
                })
        return out

    def review_request(self, task: p.Task, files: dict[str, str], attempt: int) -> ReviewRequest | None:
        """What the reviewer is shown: both versions, the uncovered legacy lines and recorded training calls."""
        if task.kind != "module" or task.is_entry or self.bridge is not None:
            # an entry point or a whole candidate cannot be called with literal arguments, and a non-Python
            # legacy function cannot be called from the sandbox
            return None
        rel, path = task.legacy_files[0], task.owned_files[0]
        functions = {f["name"]: f["signature"] for f in task.contract.get("functions", [])}
        if rel not in self.legacy_sources or path not in files or not functions:
            return None
        source_lines = self.legacy_sources[rel].splitlines()
        uncovered = [(ln, source_lines[ln - 1].rstrip()) for ln in self.uncovered.get(rel, [])
                     if 0 < ln <= len(source_lines)]
        samples = []
        for (r, fn), batch in sorted(self.probes.items()):
            if r != rel:
                continue
            for pr in batch[:2]:
                outcome = pr["legacy"]
                result = show(outcome["result"]) if "result" in outcome else f"raises {outcome.get('raised')}"
                samples.append(f"{fn}({_render_args(pr['args'], pr['kwargs'])}) -> {result}")
        return ReviewRequest(task, attempt, rel, self.legacy_sources[rel], path, files[path], functions,
                             uncovered, samples[:10])

    def review_check(self, task: p.Task, files: dict[str, str], attempt: int, reviewer: ReviewerBrain,
                     mode: str) -> "ReviewOutcome":
        """Ask the reviewer for suspected differences, then make every proposed call on both versions.

        Only a call whose legacy and modern results differ can become a critique (in "probe" mode).
        Everything else is a note for humans."""
        request = self.review_request(task, files, attempt)
        if request is None:
            return ReviewOutcome(None, [], {"skipped": True})
        try:
            proposals = list(reviewer.review(request))[:MAX_PROPOSALS]
        except Exception as exc:  # a failing reviewer never blocks a task that passed the checks
            return ReviewOutcome(None, [{"outcome": "reviewer_error", "concern": f"{type(exc).__name__}: {exc}"[:500]}],
                                 {"error": True})

        notes: list[dict[str, Any]] = []
        runnable: list[tuple[int, str, dict[str, Any]]] = []  # (proposal index, rendered call, encoded call)
        for i, prop in enumerate(proposals):
            note = {"function": prop.function, "concern": prop.concern, "calls": [], "outcome": "concern"}
            notes.append(note)
            if prop.function not in request.functions:
                note["outcome"] = "not_callable"
                continue
            for call in prop.calls[:MAX_CALLS_PER_PROPOSAL]:
                rendered = call.render(prop.function)
                try:
                    args = encode([parse_value(a) for a in call.args])
                    kwargs = encode({k: parse_value(v) for k, v in call.kwargs})
                except (ValueError, Unencodable) as exc:
                    note["calls"].append({"call": rendered, "error": str(exc)})
                    continue
                runnable.append((i, rendered, {"function": prop.function, "args": args, "kwargs": kwargs}))

        critique: p.Critique | None = None
        if runnable:
            legacy_module = f"{LEGACY_PKG}.{_dotted(task.legacy_files[0])}"
            modern_module = module_name(task.owned_files[0])
            calls = [{**c, "module": m} for _, _, c in runnable for m in (legacy_module, modern_module)]
            out = self._call_in_sandbox(task, files, attempt, "review", calls)
            if not out.get("ok"):
                for i, rendered, _ in runnable:
                    notes[i]["calls"].append({"call": rendered, "error": str(out.get("error"))[-300:]})
            else:
                results = out["results"]
                for k, (i, rendered, _) in enumerate(runnable):
                    want, got = results[2 * k], results[2 * k + 1]
                    entry = {"call": rendered, "legacy": _describe(want), "modern": _describe(got)}
                    if not ("result" in want or "raised" in want):
                        entry["same"] = None  # the legacy function itself could not be called this way
                    else:
                        entry["same"] = _same(want, got)
                    notes[i]["calls"].append(entry)
                    if entry["same"] is False and critique is None and mode == "probe":
                        critique = self._review_critique(task, attempt, proposals[i], rendered, want, got)
        for note in notes:
            outcomes = [c.get("same") for c in note["calls"]]
            if False in outcomes:
                note["outcome"] = "diverges"
            elif outcomes and all(o is True for o in outcomes):
                note["outcome"] = "equal"
            elif note["calls"]:
                note["outcome"] = "inconclusive"
        stats = {
            "proposals": len(proposals), "calls": len(runnable),
            "diverging": sum(1 for n in notes for c in n["calls"] if c.get("same") is False),
            "equal": sum(1 for n in notes for c in n["calls"] if c.get("same") is True),
        }
        return ReviewOutcome(critique, notes, stats)

    def _review_critique(self, task: p.Task, attempt: int, prop: Proposal, call: str, want: dict[str, Any],
                         got: dict[str, Any]) -> p.Critique:
        rel, path = task.legacy_files[0], task.owned_files[0]
        modern = module_name(path)
        legacy_text = f"legacy {call} {_describe(want)}"
        observed = f"{modern}.{call} {_describe(got)}"
        fix = (f"Change {prop.function} in {path} so this call gives exactly the legacy result (same type, value, "
               f"Decimal scale and exception). The reviewer's concern: {prop.concern} The training cases never "
               f"reach this input; the legacy lines they never ran are in evidence.uncovered_legacy_lines.")
        source_lines = self.legacy_sources.get(rel, "").splitlines()
        uncovered = [f"{ln}: {source_lines[ln - 1].strip()}" for ln in self.uncovered.get(rel, [])
                     if 0 < ln <= len(source_lines)]
        return p.Critique(task.id, attempt, prop.function, legacy_text, observed, fix, "review", {
            "proposed_by": "reviewer", "concern": prop.concern, "call": call,
            "legacy_source": _function_source(self.legacy_sources.get(rel, ""), prop.function),
            "uncovered_legacy_lines": uncovered[:40],
        })

    def verify(self, task: p.Task, files: dict[str, str], attempt: int) -> Verdict:
        critique = self.static_check(task, files, attempt)
        if critique:
            return Verdict(False, critique, {"failed": "static"})
        critique, probe_stats = self.probe_check(task, files, attempt)
        if critique:
            return Verdict(False, critique, {"failed": "probe", "probe": probe_stats})
        critique, replay_stats = self.replay_check(task, files, attempt)
        if critique:
            return Verdict(False, critique, {"failed": "replay", "probe": probe_stats, "replay": replay_stats})
        return Verdict(True, None, {"probe": probe_stats, "replay": replay_stats})


@dataclass
class ReviewOutcome:
    critique: p.Critique | None
    notes: list[dict[str, Any]]
    stats: dict[str, Any]


def _same(want: dict[str, Any], got: dict[str, Any]) -> bool:
    """Same result (canonical encoding, so Decimal scale and types count) or the same exception type."""
    return (("raised" in want and got.get("raised") == want["raised"])
            or ("result" in want and "result" in got and _canon(got["result"]) == _canon(want["result"])))


def _describe(outcome: dict[str, Any]) -> str:
    if "result" in outcome:
        return f"returns {show(outcome['result'])}"
    if "raised" in outcome:
        message = outcome.get("message")
        return f"raises {outcome['raised']}" + (f": {message}" if message else "")
    return f"could not be called: {outcome.get('import_error') or outcome.get('unencodable')}"


def _clip(text: str, limit: int = 240) -> str:
    return text if len(text) <= limit else text[:limit] + "..."


def _render_args(args: Any, kwargs: Any) -> str:
    return ", ".join([*(show(a) for a in args), *(f"{k}={show(v)}" for k, v in decode_pairs(kwargs))])


def decode_pairs(encoded_kwargs: Any) -> list[tuple[str, Any]]:
    return [(k, v) for k, v in (encoded_kwargs or {}).get("__dict__", [])]


def _bridge_problem(item: dict[str, Any], got: dict[str, Any], fields: list[str] | None = None) -> str | None:
    """What differs between a recorded legacy call and the modern one (None: they behave the same)."""
    if "stub_miss" in got:
        return "stub_miss"
    want = item["legacy"]
    if "raised" in want:
        return None if "raised" in got else "outcome"  # exception types differ between languages
    if "result" not in got:
        return "outcome"
    if fields:
        same = pg.canon(_pick_tagged(got["result"], fields)) == pg.canon(_pick_tagged(want.get("result"), fields))
    else:
        same = pg.canon(got["result"]) == pg.canon(want.get("result"))
    if not same:
        return "outcome"
    if item.get("compare_rows") and pg.first_row_diff(item["rows_after"], got.get("rows_after") or {}):
        return "rows"
    return None


def _pick_tagged(value: Any, fields: list[str]) -> Any:
    if isinstance(value, dict) and "__dict__" in value:
        return {"__dict__": [kv for kv in value["__dict__"] if kv[0] in fields]}
    return value


def _pick(value: Any, fields: list[str]) -> Any:
    return {k: v for k, v in value.items() if k in fields} if isinstance(value, dict) and fields else value


def _bridge_describe(outcome: dict[str, Any]) -> str:
    if "result" in outcome:
        return f"returns {pg.show(outcome['result'])}"
    if "raised" in outcome:
        message = outcome.get("message")
        return f"raises {outcome['raised']}" + (f": {message}" if message else "")
    return f"could not be called: {outcome.get('import_error') or outcome}"


def _render_child(child: dict[str, Any]) -> str:
    return (f"{child['module']}.{child['function']}({', '.join(pg.show(a) for a in child['args'])}) "
            f"{_bridge_describe(child['outcome'])}  [legacy {child['legacy']}]")


def _trim(shown: dict[str, Any]) -> dict[str, Any]:
    text = json.dumps(shown, default=str)
    return shown if len(text) <= 3000 else {**shown, "body": _brief_body(shown.get("body"))}


def _brief_body(body: Any) -> str:
    if not isinstance(body, dict):
        return str(body)
    if "json" in body:
        return "JSON " + json.dumps(body["json"], default=str)[:200]
    if "text" in body and body["text"] is not None:
        return repr(body["text"])
    if "length" in body:
        return f"{body['length']} bytes (sha256 {str(body.get('sha256'))[:12]})"
    return json.dumps(body)
