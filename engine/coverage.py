"""Coverage report for a replay: how much of the legacy logic and the input space the cases exercised.

* legacy_lines: lines of the legacy decision logic executed while computing expected outputs
  (traced, so it measures the reference behaviour the candidate is compared against). A legacy
  system of one file reports line numbers; one of several files reports "path:line" labels.
* outcomes: how often each value of the project's outcome field occurred in the expected outputs.
* partitions: case counts per configured input partition (numeric ranges) and categorical field.
* required_boundary_cases: values the rule requires, and any missing. A holdout replay with a
  missing required boundary case cannot support a certificate.
"""

from __future__ import annotations

import inspect
import os
import sys
import types
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

LineId = int | str  # a line number, or "relative/path:line" for a legacy system of several files



def executable_lines(func: Callable[..., Any]) -> set[int]:
    code = func.__code__
    lines: set[int] = set()
    stack = [code]
    while stack:
        co = stack.pop()
        lines.update(ln for _, _, ln in co.co_lines() if ln is not None)
        stack.extend(c for c in co.co_consts if isinstance(c, types.CodeType))
    lines.discard(code.co_firstlineno)  # the def line runs at import, not per call
    return lines


@contextmanager
def trace_lines(func: Callable[..., Any]) -> Iterator[set[int]]:
    """Collect executed line numbers of `func`'s file while the block runs (current thread only)."""
    target = os.path.realpath(func.__code__.co_filename)
    hits: set[int] = set()

    def local(frame: types.FrameType, event: str, arg: Any) -> Any:
        if event == "line":
            hits.add(frame.f_lineno)
        return local

    def global_(frame: types.FrameType, event: str, arg: Any) -> Any:
        if frame.f_code.co_filename == target or os.path.realpath(frame.f_code.co_filename) == target:
            return local
        return None

    previous = sys.gettrace()
    sys.settrace(global_)
    try:
        yield hits
    finally:
        sys.settrace(previous)


def _function_lines(code: types.CodeType) -> Iterator[int]:
    """Lines of every function (and method) defined in a module, without their def lines."""
    stack = [code]
    while stack:
        co = stack.pop()
        if co.co_flags & inspect.CO_NEWLOCALS:  # a function body (not the module or a class body)
            yield from (ln for _, _, ln in co.co_lines() if ln is not None and ln != co.co_firstlineno)
        stack.extend(c for c in co.co_consts if isinstance(c, types.CodeType))


def executable_lines_in_files(files: Mapping[str, Path]) -> set[LineId]:
    """Executable lines of every function in these files, labelled "label:line" ({label: path})."""
    lines: set[LineId] = set()
    for label, path in files.items():
        code = compile(path.read_text(encoding="utf-8"), os.path.realpath(path), "exec")
        lines.update(f"{label}:{ln}" for ln in _function_lines(code))
    return lines


@contextmanager
def trace_files(files: Mapping[str, Path]) -> Iterator[set[LineId]]:
    """Collect executed "label:line" ids in any of these files while the block runs (current thread only)."""
    targets = {os.path.realpath(path): label for label, path in files.items()}
    hits: set[LineId] = set()

    def tracer_for(label: str) -> Callable[..., Any]:
        def local(frame: types.FrameType, event: str, arg: Any) -> Any:
            if event == "line":
                hits.add(f"{label}:{frame.f_lineno}")
            return local
        return local

    locals_by_file = {path: tracer_for(label) for path, label in targets.items()}

    def global_(frame: types.FrameType, event: str, arg: Any) -> Any:
        filename = frame.f_code.co_filename
        return locals_by_file.get(filename) or locals_by_file.get(os.path.realpath(filename))

    previous = sys.gettrace()
    sys.settrace(global_)
    try:
        yield hits
    finally:
        sys.settrace(previous)


def line_sort_key(line: LineId) -> tuple[str, int]:
    if isinstance(line, int):
        return ("", line)
    path, _, number = str(line).rpartition(":")
    return (path, int(number) if number.isdigit() else 0)


def _bucket(value: float, buckets: list[dict[str, Any]]) -> str:
    for bucket in buckets:
        low, high = bucket.get("min"), bucket.get("max")
        if (low is None or value >= low) and (high is None or value <= high):
            return str(bucket["label"])
    return "other"


def coverage_report(
    cases: list[dict[str, Any]],
    expected_results: list[dict[str, Any]],
    legacy_func: Callable[..., Any] | set[LineId] | frozenset[LineId],
    legacy_hits: set[LineId],
    required_boundary_cases: dict[str, list[Any]],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """`config` is the project's coverage section: {partitions: {field: [{label, min, max}]},
    categorical: [field], outcome_field: field}."""
    config = config or {}
    total_lines = set(legacy_func) if isinstance(legacy_func, (set, frozenset)) else executable_lines(legacy_func)
    covered = total_lines & legacy_hits
    partitions: dict[str, dict[str, int]] = {}
    for field, buckets in (config.get("partitions") or {}).items():
        partitions[field] = dict(Counter(_bucket(float(c[field]), buckets) for c in cases if field in c))
    for field in config.get("categorical") or []:
        partitions[field] = dict(Counter(str(c.get(field)) for c in cases))
    outcome_field = config.get("outcome_field")
    boundaries = {}
    for field, required in required_boundary_cases.items():
        present = {int(c[field]) for c in cases if field in c}
        boundaries[field] = {"required": list(required), "missing": [v for v in required if v not in present]}
    return {
        "cases": len(cases),
        "legacy_lines": {
            "covered": len(covered),
            "total": len(total_lines),
            "percent": round(100.0 * len(covered) / len(total_lines), 1) if total_lines else None,  # not measured
            "uncovered": sorted(total_lines - covered, key=line_sort_key),
            "ran": sorted(covered, key=line_sort_key),
        },
        "outcome_field": outcome_field,
        "outcomes": dict(sorted(Counter(str(r.get(outcome_field)) for r in expected_results).items()))
        if outcome_field else {},
        "partitions": partitions,
        "required_boundary_cases": boundaries,
        "boundary_cases_complete": all(not b["missing"] for b in boundaries.values()),
    }


def coverage_summary(report: dict[str, Any] | None) -> dict[str, Any] | None:
    """The parts of a coverage report safe to show anyone (no case contents)."""
    if not report:
        return None
    return {
        "cases": report["cases"],
        "legacy_lines_percent": report["legacy_lines"]["percent"],
        "legacy_lines_uncovered": report["legacy_lines"]["uncovered"],
        "outcomes": report["outcomes"],
        "boundary_cases_complete": report["boundary_cases_complete"],
        "boundary_cases_missing": {f: b["missing"] for f, b in report["required_boundary_cases"].items() if b["missing"]},
    }
