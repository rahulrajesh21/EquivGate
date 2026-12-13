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

import importlib
import json
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Literal, Protocol, Sequence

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

    def with_params(self, extra: dict[str, Any]) -> "PythonFunctionSystem":
        return PythonFunctionSystem(self.module, self.function, {**self.params, **extra}, self.code_dir)

    def run(self, case: Case, state: StateHandle) -> Observation:
        return self.callable(case, str(state.location), **self.params)

    def run_batch(self, cases: Sequence[Case], state: StateHandle) -> list[Observation]:
        fn = self.callable
        return [fn(case, str(state.location), **self.params) for case in cases]


@dataclass
class SandboxedPythonSystem:
    """Untrusted candidate code: `entrypoint(case, state_location)` run in the isolated sandbox."""

    code_path: Path
    entrypoint: str
    timeout_seconds: int = 8

    def run(self, case: Case, state: StateHandle) -> Observation:
        return self.run_batch([case], state)[0]

    def run_batch(self, cases: Sequence[Case], state: StateHandle) -> list[Observation]:
        out = run_candidate_sandbox(list(cases), state.location, self.code_path, self.entrypoint, self.timeout_seconds)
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

    legacy: PythonFunctionSystem

    def expected(self, cases: Sequence[Case], rules: Sequence["Rule"], state: StateHandle) -> list[Observation]:
        params: dict[str, Any] = {}
        for rule in rules:
            if rule.oracle != "legacy_with_params":
                raise ValueError(f"Rule {rule.id} needs oracle '{rule.oracle}', which this project does not provide")
            params.update(rule.params)
        return self.legacy.with_params(params).run_batch(cases, state)
