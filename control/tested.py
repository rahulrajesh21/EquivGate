"""Which functions and lines of the old and the new app ran while a check compared them, and which did not.

It says how much of the code the check has looked at. It is not a part of the judgement: a function that ran is not proved
right, only what it led to was compared. Nothing here can change a verdict, and what cannot be counted is left out.

The new code runs in the sandbox and tells its lines itself, so only lines that stand in its files are believed. Of the
hidden cases and the recordings this says which code they ran, never what they were.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import types
import warnings
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from inspect import CO_OPTIMIZED
from pathlib import Path
from typing import Any

from engine.plugins import PythonFunctionSystem, _find_node
from engine.project import Project
from engine.sandbox_runner import run_candidate_sandbox

log = logging.getLogger(__name__)
LISTER = Path(__file__).resolve().parent.parent / "engine" / "node_runner" / "js_functions.js"
GIVEN, HIDDEN, RECORDED = "given", "hidden", "recorded"  # what ran a function
SCRIPTS = {".js", ".mjs", ".cjs"}
SECONDS = 60


@dataclass
class Function:
    name: str
    line: int
    lines: set[int]
    ran: dict[str, set[int]] = field(default_factory=dict)  # by what -> lines

    def add(self, by: str, lines: Iterable[int]) -> None:
        if found := self.lines & set(lines):
            self.ran.setdefault(by, set()).update(found)


Side = dict[str, list[Function]]  # by file


class Seen:
    """What the parts of one check tell, from several threads. ``report`` makes a summary of it."""

    def __init__(self) -> None:
        self.old_web: list[tuple[str, dict[str, Any]]] = []
        self.new: list[tuple[str, list[Any]]] = []
        self.old_cases: list[tuple[str, dict[str, Any]]] = []
        self.complete = True

    def web(self, by: str, old: Any, new: Any) -> None:
        """Both servers after a part of the check. They are asked last, when everything is compared."""
        for app, to in ((old, self.old_web), (new, self.new)):
            try:
                told = app.ran()
            except Exception:
                told = None
            if told is None:
                self.complete = False
            else:
                to.append((by, told))

    def cases(self, by: str, coverage: Mapping[str, Any] | None) -> None:
        """The old code's lines of a replay of cases (``engine.coverage.coverage_report``)."""
        if coverage and coverage["legacy_lines"]["total"]:
            self.old_cases.append((by, coverage["legacy_lines"]))

    def new_cases(self, by: str, project: Project, code: Path, cases: Sequence[dict[str, Any]], start: Path) -> None:
        """The new code does the cases once more, on a copy of the database, and tells its lines."""
        with tempfile.TemporaryDirectory(prefix="equivgate_lines_") as tmp:
            state = shutil.copyfile(start, Path(tmp) / "state.db")
            system = project.candidate_system(code)
            told = run_candidate_sandbox([{k: v for k, v in case.items() if k != "_case"} for case in cases], state, code, system.entrypoint,
                                         system.timeout_seconds, entry_module=system.entry_module, lines=True).get("ran")
        if told is None:
            self.complete = False
        else:
            self.new.append((by, told))

    def report(self, project: Project, files: Mapping[str, str], server: Path | None) -> dict[str, Any] | None:
        """{"old": side, "new": side, "complete"}, where a side that was not counted is None."""
        sides = {}
        for name, count in (("old", lambda: _old(self, project, server)), ("new", lambda: _new(self, files))):
            try:
                sides[name] = count()
            except Exception:
                log.exception("the functions of the %s code were not counted", name)
                sides[name] = None
        return {**sides, "complete": self.complete} if any(sides.values()) else None


# --- Python ---------------------------------------------------------------------------------------------


def python_functions(text: str) -> dict[tuple[int, str], Function]:
    """By first line and name, as a running program names its code. A lambda belongs to the function around it."""
    found: dict[tuple[int, str], Function] = {}

    def walk(code: types.CodeType, own: Function | None) -> None:
        for inner in code.co_consts:
            if not isinstance(inner, types.CodeType):
                continue
            its = own
            if inner.co_flags & CO_OPTIMIZED:  # a function, not the body of a class
                lines = {line for _, _, line in inner.co_lines() if line}
                lines = lines - {inner.co_firstlineno} or lines  # that one is the def, unless all is on one line
                if not inner.co_name.startswith("<"):
                    its = Function(inner.co_qualname.replace("<locals>.", ""), inner.co_firstlineno, lines)
                elif its:
                    its.lines |= lines
                if its:
                    found[inner.co_firstlineno, inner.co_name] = its
            walk(inner, its)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        walk(compile(text, "new code", "exec", dont_inherit=True), None)
    return found


def _new(seen: Seen, files: Mapping[str, str]) -> dict[str, Any] | None:
    if not seen.new:
        return None
    side: Side = {}
    known = {}
    for file, text in files.items():
        if file.endswith(".py"):
            try:
                known[file] = python_functions(text)
            except (SyntaxError, ValueError, RecursionError, MemoryError):
                continue
            side[file] = list({id(f): f for f in known[file].values()}.values())
    loaded = set()
    for by, told in seen.new:
        for file, first, name, lines in told:
            if file in known:
                loaded.add(file)
                if function := known[file].get((first, name)):
                    function.add(by, lines)
    return _summary(side, loaded)


# --- the old code ---------------------------------------------------------------------------------------


def _scripts(files: Sequence[Path], ran: Sequence[tuple[str, dict[str, Any]]]) -> dict[Path, list[Function]]:
    node = _find_node()
    if node is None or not files:
        return {}
    asked = {"files": [str(file) for file in files], "ran": [{"by": by, "scripts": scripts} for by, scripts in ran]}
    done = subprocess.run([node, "--expose-internals", str(LISTER)], input=json.dumps(asked), capture_output=True, text=True,
                          timeout=SECONDS, check=True)
    return {Path(file): [Function(f["name"], f["line"], set(f["lines"]), {by: set(lines) for by, lines in f["ran"].items()}) for f in functions]
            for file, functions in json.loads(done.stdout).items()}


def _own_files(folder: Path) -> list[Path]:
    out = []
    for at, folders, names in os.walk(folder):
        folders[:] = [name for name in folders if name != "node_modules" and not name.startswith(".")]
        out += [Path(at) / name for name in names if Path(name).suffix in SCRIPTS]
    return out


def _old(seen: Seen, project: Project, server: Path | None) -> dict[str, Any] | None:
    legacy = project.legacy
    folders = [Path(os.path.realpath(server)).parent] if seen.old_web and server else []
    if seen.old_cases and getattr(legacy, "code_dir", None):
        folders.append(Path(os.path.realpath(legacy.code_dir)))
    if not folders:
        return None
    root = Path(os.path.commonpath(folders))
    scripts = {file for folder in folders for file in _own_files(folder)}
    found = _scripts(sorted(scripts), seen.old_web)
    loaded = {Path(file) for _, told in seen.old_web for file in told}
    if seen.old_cases:
        if isinstance(legacy, PythonFunctionSystem):
            for file in legacy.source_files():
                functions = python_functions(file.read_text(encoding="utf-8"))
                found[Path(os.path.realpath(file))] = list({id(f): f for f in functions.values()}.values())
        sources = legacy.source_files()
        for by, lines in seen.old_cases:
            for place, ran in _by_file(lines, sources, Path(legacy.code_dir)).items():
                loaded.add(place)
                for function in found.get(place, []):
                    function.add(by, ran)
    if not found and seen.old_cases:  # a language whose functions are not known here
        total = max(lines["total"] for _, lines in seen.old_cases)
        ran = len({str(line) for _, lines in seen.old_cases for line in lines["ran"]})
        return {"functions": None, "lines": {"total": total, "ran": ran}, "files": [], "not_loaded": []}
    return _summary({str(file.relative_to(root)): functions for file, functions in found.items()},
                    {str(file.relative_to(root)) for file in loaded if file.is_relative_to(root)})


def _by_file(lines: Mapping[str, Any], sources: Sequence[Path], folder: Path) -> dict[Path, set[int]]:
    """The lines that ran, by file, for a replay that measured these files: one file has plain numbers, several "path:line"."""
    out: dict[Path, set[int]] = {}
    for measured, ran in ((lines["uncovered"], False), (lines["ran"], True)):
        for line in measured:
            path, _, number = str(line).rpartition(":")
            place = Path(os.path.realpath(folder / path if path else sources[0]))
            out.setdefault(place, set()).update({int(number)} if ran else ())
    return out


# --- the summary ----------------------------------------------------------------------------------------


def _summary(side: Side, loaded: set[str]) -> dict[str, Any]:
    """Files that were never loaded are apart: what the server does not use, or a script for the page or for a person."""
    files, functions, lines = [], [0, 0], [0, 0]
    for file, its in sorted(side.items()):
        if file not in loaded or not its:
            continue
        told = []
        for f in sorted(its, key=lambda f: f.line):
            ran = len(set().union(*f.ran.values()))
            told.append({"name": f.name, "line": f.line, "lines": len(f.lines), "ran": ran, "by": [by for by in (GIVEN, HIDDEN, RECORDED) if by in f.ran]})
        files.append({"file": file, "functions": told})
        functions = [functions[0] + len(told), functions[1] + sum(f["ran"] > 0 for f in told)]
        lines = [lines[0] + sum(f["lines"] for f in told), lines[1] + sum(f["ran"] for f in told)]
    return {"functions": {"total": functions[0], "ran": functions[1]}, "lines": {"total": lines[0], "ran": lines[1]}, "files": files,
            "not_loaded": [{"file": file, "functions": len(its)} for file, its in sorted(side.items()) if file not in loaded and its]}
