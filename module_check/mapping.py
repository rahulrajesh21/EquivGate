"""Check single functions of new code whose author chose the names and the inputs. Deterministic: no AI.

A full run fixes every name in its plan (module_check/planner.py), so it knows what to call. Code from ``/migrate`` does
not, so somebody has to say which new function does the job of an old one. That is a mapping, one object per old function:

    {"legacy": "stock.js:checkOrder",
     "modern": "orders.py:can_order",
     "inputs": {"in_stock": "item.quantity", "wanted": "orderQuantity"},
     "output": {"allowed": "result"},
     "not_compared": ["reason"]}

``inputs`` names, for each parameter of the new function, the old value it gets. ``output`` names, for each field of the
old answer, the part of the new one that must equal it; for an old answer without fields it is that part itself. A value
of another type is written as ``{"from": "amountCents", "convert": "cents_decimal"}`` with one of CONVERTERS. Where
nothing fits, ``"modern": null`` with a ``reason`` says so.

Whoever wrote the mapping is not trusted:

* it is data, never code. There is no place for a calculation, a condition or a fixed value, so it cannot repair a wrong
  answer. What is not understood is refused, and what is left out must be named in ``not_compared``;
* a converter never rounds or guesses, and must give every recorded input back unchanged;
* a mapping that does not fit is "refused" or "not_checked", never "same", and does not count against the new code.

The old functions are called by the old system itself while it runs the training cases (module_check/polyglot.py), and the
new ones in the sandbox with the same values. Functions that use the database are not checked yet.

This is an early hint for the author, never a verdict: a wrong mapping can still point at the wrong function, and that a
function is right does not say that the program uses it. Only a check of the whole program, which reads no mapping, can
pass it (control/folder_check.py).
"""

from __future__ import annotations

import ast
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from control.candidates import module_name
from engine.plugins import StateHandle
from engine.project import Project
from engine.replay import strip_tags
from engine.sandbox_runner import run_candidate_sandbox
from module_check import polyglot as pg

SAME, DIFFERENT, NOT_CHECKED, REFUSED = "same", "different", "not_checked", "refused"
CONVERTERS = ("cents_decimal", "iso_date", "enum_value")
HARNESS_MODULE = "check_mapping_harness"
SANDBOX_TIMEOUT = 30
MAX_EXAMPLES = 3

KEYS = {"legacy", "modern", "inputs", "output", "not_compared", "reason"}
_PATH = re.compile(r"[A-Za-z_$][\w$]*(\.[A-Za-z_$][\w$]*)*")
_RESULT_PATH = re.compile(r"result(\.([A-Za-z]\w*|\d+))*")

# Runs on the host (to try a converter on the recorded inputs) and in the sandbox.
CONVERT_SOURCE = r'''
import datetime as _dt
import re as _re
from decimal import Decimal as _D
from enum import Enum as _Enum
from fractions import Fraction as _F


class Unfit(Exception):
    """The value is not one that this converter is for."""


class WrongType(Unfit):
    pass


def to_new(value, convert, enum=None):
    """An old value -> the new type. None stays None."""
    if value is None or convert is None:
        return value
    if convert == "cents_decimal":
        if type(value) is not int:
            raise Unfit("cents_decimal needs a whole number, not " + repr(value))
        return _D((int(value < 0), tuple(int(d) for d in str(abs(value))), -2))
    if convert == "iso_date":
        if not isinstance(value, str) or not _re.fullmatch(r"\d{4}-\d{2}-\d{2}", value, _re.ASCII):
            raise Unfit("iso_date needs a date like 2026-12-15, not " + repr(value))
        try:
            return _dt.date.fromisoformat(value)
        except ValueError as exc:
            raise Unfit("iso_date: " + str(exc) + ": " + repr(value))
    for member in enum:
        if type(member.value) is type(value) and member.value == value:
            return member
    raise Unfit(enum.__name__ + " has no value " + repr(value))


def to_old(value, convert, enum=None):
    """A new value -> the old type, or Unfit: it is never rounded, cut or guessed."""
    if value is None or convert is None:
        return value
    if convert == "cents_decimal":
        if not isinstance(value, _D) or not value.is_finite():
            raise WrongType("not a Decimal amount: " + repr(value)[:200])
        cents = _F(value) * 100
        if cents.denominator != 1:
            raise Unfit(repr(value)[:200] + " has a fraction of a cent")
        return int(cents)
    if convert == "iso_date":
        if type(value) is not _dt.date:
            raise WrongType("not a date without a time: " + repr(value)[:200])
        return value.isoformat()
    if not isinstance(value, enum):
        raise WrongType("not a " + enum.__name__ + ": " + repr(value)[:200])
    return value.value
'''

HARNESS = pg.BRIDGE_CODEC + CONVERT_SOURCE + r'''
import importlib as _importlib


def _part(value, path):
    """The part of an answer that a path like result.total or result.0 names."""
    for name in path.split(".")[1:]:
        if name.isdigit():
            if not isinstance(value, (list, tuple)) or int(name) >= len(value):
                raise LookupError(name)
            value = value[int(name)]
        elif isinstance(value, dict):
            if name not in value:
                raise LookupError(name)
            value = value[name]
        else:
            if not hasattr(value, name):
                raise LookupError(name)
            value = getattr(value, name)
    return value


def _enum(ref):
    if ref is None:
        return None
    found = getattr(_importlib.import_module(ref[0]), ref[1])
    if not (isinstance(found, type) and issubclass(found, _Enum)):
        raise Unfit(ref[1] + " is not an Enum")
    return found


def _kind(value):
    if value is None:
        return "nothing"
    if isinstance(value, (_Enum, _D, _dt.date)):
        return type(value).__name__
    for kinds, name in ((bool, "true or false"), ((int, float), "number"), (str, "text"), ((list, tuple), "list"), (dict, "object")):
        if isinstance(value, kinds):
            return name
    return type(value).__name__


def check_mapped(item, db_path):
    try:
        fn = getattr(_importlib.import_module(item["module"]), item["function"])
        enums = [_enum(ref) for ref in item["enums"]]
        given = {}
        for name, (value, convert, enum) in item["given"].items():
            given[name] = to_new(wire(value), convert, None if enum is None else enums[enum])
    except Unfit as exc:
        return {"unfit": str(exc)}
    except Exception as exc:
        return {"broken": type(exc).__name__ + ": " + str(exc)[:300]}
    called = item["function"] + "(" + ", ".join(k + "=" + repr(v)[:300] for k, v in given.items()) + ")"
    try:
        answer = fn(**given)
    except Exception as exc:
        return {"called": called, "raised": type(exc).__name__ + (": " + str(exc)[:300] if str(exc) else "")}
    parts = []
    for path, convert, enum in item["parts"]:
        try:
            value = _part(answer, path)
        except LookupError:
            parts.append({"absent": True})
            continue
        try:
            old = to_old(value, convert, None if enum is None else enums[enum])
            parts.append({"value": tag(old), "kind": _kind(old)})
        except Unfit as exc:
            parts.append({"unfit": str(exc), "wrong_type": isinstance(exc, WrongType)})
    return {"called": called, "answer": repr(answer)[:300], "parts": parts}
'''

_convert: dict[str, Any] = {}
exec(compile(CONVERT_SOURCE, "<mapping-converters>", "exec"), _convert)  # noqa: S102 - our own constant source


class MappingError(ValueError):
    """The mapping is refused; the message says what to correct."""


# --- what the old functions were asked and answered -----------------------------------------------------------


@dataclass
class OldCalls:
    """The recorded calls into each function of the old system that another of its files uses."""

    codebase: pg.LegacyCodebase
    calls: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # "stock.js:checkOrder" -> probes
    parameters: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def record(cls, project: Project, baseline: Path, params: Mapping[str, Any] | None = None) -> "OldCalls":
        """Run the old system once on the project's training cases. ``params``: the approved rules' values."""
        legacy = project.legacy.with_params(dict(params)) if params else project.legacy
        return cls.of(legacy, strip_tags(list(project.inputs.cases("train"))), project.state, baseline)

    @classmethod
    def of(cls, legacy: Any, cases: Sequence[dict[str, Any]], states: Any, baseline: Path) -> "OldCalls":
        try:
            codebase = pg.describe(legacy)
        except TypeError as exc:
            raise MappingError("Only the functions of an old system in Java or JavaScript can be checked one by one") from exc
        with tempfile.TemporaryDirectory(prefix="equivgate-mapping-") as tmp:
            raw = legacy.record_calls(cases, states.fork(baseline, Path(tmp) / "old.db"), Path(tmp) / "recording")
            found = pg.BridgeRecording.build(raw, codebase, {rel: rel for rel in codebase.sources}, cases, "", "")
        self = cls(codebase)
        for rel, functions in codebase.functions.items():
            for fn in functions if rel != codebase.entry_rel else []:  # the main function is what a whole check calls
                key = f"{rel}:{fn['legacy_name']}"
                inner = fn["legacy_signature"].partition("(")[2].rpartition(")")[0]
                self.parameters[key] = [re.split(r"\s*=", p)[0].split()[-1].lstrip(".") for p in pg._split_params(inner)]
                self.calls[key] = found.probes.get((rel, fn["name"]), [])
        return self


def _within(value: Any, *names: str) -> bool:
    """Whether a recorded value holds something that cannot be compared or given to another program."""
    if isinstance(value, list):
        return any(_within(v, *names) for v in value)
    if isinstance(value, dict):
        return any(n in value for n in names) or any(_within(v, *names) for v in value.values())
    return False


def _fields(value: Any) -> dict[str, Any] | None:
    return dict(value["__dict__"]) if isinstance(value, dict) and "__dict__" in value else None


_ABSENT = object()


def _old_value(parameters: Sequence[str], args: Sequence[Any], path: str) -> Any:
    root, *rest = path.split(".")
    at = parameters.index(root)
    value = args[at] if at < len(args) else _ABSENT
    for name in rest:
        value = (_fields(value) or {}).get(name, _ABSENT)
    return value


# --- reading a mapping ------------------------------------------------------------------------------------------


@dataclass
class Source:
    path: str
    convert: str | None = None
    enum: tuple[str, str] | None = None  # (module, class)


def _source(value: Any, where: str, pattern: re.Pattern[str], files: Mapping[str, str]) -> Source:
    spec = {"from": value} if isinstance(value, str) else value
    if not isinstance(spec, dict) or not set(spec) <= {"from", "convert", "enum"} or not isinstance(spec.get("from"), str):
        raise MappingError(f"{where} must be a name, or an object with from and convert")
    if not pattern.fullmatch(spec["from"]):
        raise MappingError(f"{where}: {spec['from']!r} is not a name. A calculation or a fixed value is not possible here")
    convert, enum = spec.get("convert"), spec.get("enum")
    if convert is not None and convert not in CONVERTERS:
        raise MappingError(f"{where}: there is no converter {convert!r}, only {', '.join(CONVERTERS)}")
    if (convert == "enum_value") != (enum is not None):
        raise MappingError(f"{where}: enum_value needs enum, as file.py:Class, and no other converter has it")
    if enum is None:
        return Source(spec["from"], convert)
    path, name, tree = _new_name(enum, files, f"{where}.enum")
    if not any(isinstance(n, ast.ClassDef) and n.name == name for n in tree.body):
        raise MappingError(f"{where}: {path} has no class {name}")
    return Source(spec["from"], convert, (module_name(path), name))


def _new_name(ref: Any, files: Mapping[str, str], where: str) -> tuple[str, str, ast.Module]:
    path, _, name = ref.rpartition(":") if isinstance(ref, str) else ("", "", "")
    if not path or not name.isidentifier():
        raise MappingError(f"{where} must be written as file.py:name")
    if path not in files or not path.endswith(".py"):
        raise MappingError(f"{where}: the new code has no Python file {path}")
    try:
        return path, name, ast.parse(files[path])
    except SyntaxError as exc:
        raise MappingError(f"{where}: {path} does not parse, line {exc.lineno}: {exc.msg}") from exc


@dataclass
class Read:
    """A mapping that fits the old and the new code."""

    legacy: str
    module: str
    function: str
    inputs: dict[str, Source]
    output: dict[str | None, Source]  # by field of the old answer; None: the whole answer
    not_compared: list[str]
    notes: list[str]


def read(mapping: Any, old: OldCalls, files: Mapping[str, str]) -> Read:
    """Check a mapping against the recorded calls and the new code. Raises MappingError."""
    if not isinstance(mapping, dict) or not set(mapping) <= KEYS:
        raise MappingError(f"A mapping is an object with only {', '.join(sorted(KEYS))}")
    legacy = mapping.get("legacy")
    if not isinstance(legacy, str) or legacy not in old.calls:
        raise MappingError(f"The old system has no function {legacy!r} that another file uses")
    calls, parameters = old.calls[legacy], old.parameters[legacy]
    path, name, tree = _new_name(mapping.get("modern"), files, "modern")
    found = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name]
    if not found:
        raise MappingError(f"modern: {path} defines no function {name}")
    if isinstance(found[-1], ast.AsyncFunctionDef) or found[-1].args.posonlyargs:
        raise MappingError(f"modern: {name} cannot be called with its inputs by name")
    inputs = _read_inputs(mapping.get("inputs", {}), found[-1].args, name, parameters, calls, files)
    output, left_out = _read_output(mapping.get("output"), mapping.get("not_compared", []), calls, files)
    notes = []
    used = {s.path.partition(".")[0] for s in inputs.values()}
    if unused := [p for p in parameters if p not in used]:
        notes.append(f"The old input {', '.join(unused)} is given to nothing in the new function")
    optional = [a.arg for a in [*found[-1].args.args, *found[-1].args.kwonlyargs] if a.arg not in inputs]
    if optional:
        notes.append(f"The new function's {', '.join(optional)} had its default")
    return Read(legacy, module_name(path), name, inputs, output, left_out, notes)


def _read_inputs(given: Any, new: ast.arguments, name: str, parameters: Sequence[str], calls: Sequence[dict[str, Any]],
                 files: Mapping[str, str]) -> dict[str, Source]:
    if not isinstance(given, dict):
        raise MappingError("inputs must be an object: a parameter of the new function, and the old value it gets")
    known = [a.arg for a in [*new.args, *new.kwonlyargs]]
    needed = known[:len(new.args) - len(new.defaults)] + [a.arg for a, d in zip(new.kwonlyargs, new.kw_defaults) if d is None]
    if unknown := [k for k in given if k not in known]:
        raise MappingError(f"inputs: {name} has no parameter {', '.join(unknown)}")
    if missing := [k for k in needed if k not in given]:
        raise MappingError(f"inputs: nothing is given for {', '.join(missing)}, which {name} needs")
    inputs = {}
    for param, value in given.items():
        where = f"inputs.{param}"
        source = _source(value, where, _PATH, files)
        if source.path.partition(".")[0] not in parameters:
            raise MappingError(f"{where}: the old function has no input {source.path!r}, only {', '.join(parameters)}")
        values = [_old_value(parameters, c["args"], source.path) for c in calls]
        if values and all(v is _ABSENT for v in values):
            raise MappingError(f"{where}: no recorded call has a value {source.path}")
        if source.convert and source.convert != "enum_value":  # an Enum is new code: it is tried in the sandbox
            for v in values:
                before = None if v is _ABSENT else pg.wire(v)
                try:
                    after = _convert["to_old"](_convert["to_new"](before, source.convert), source.convert)
                except _convert["Unfit"] as exc:
                    raise MappingError(f"{where}: {exc}") from exc
                if after != before:
                    raise MappingError(f"{where}: {source.convert} does not give {before!r} back")
        inputs[param] = source
    return inputs


def _read_output(given: Any, left_out: Any, calls: Sequence[dict[str, Any]],
                 files: Mapping[str, str]) -> tuple[dict[str | None, Source], list[str]]:
    if not isinstance(left_out, list) or not all(isinstance(n, str) for n in left_out):
        raise MappingError("not_compared must be a list of fields of the old answer")
    answers = [c["legacy"]["result"] for c in calls if c["legacy"].get("result") is not None]
    if not answers or any(_fields(a) is None for a in answers):
        if left_out:
            raise MappingError("not_compared: the old answer has no fields, so it is compared whole")
        return {None: _source(given, "output", _RESULT_PATH, files)}, []
    fields = {name for a in answers for name in _fields(a) or {}}
    if not isinstance(given, dict) or not given:
        raise MappingError(f"output must name at least one of the fields {', '.join(sorted(fields))} of the old answer")
    if unknown := sorted((set(given) | set(left_out)) - fields):
        raise MappingError(f"output: the old answer has no field {', '.join(unknown)}, only {', '.join(sorted(fields))}")
    if both := sorted(set(given) & set(left_out)):
        raise MappingError(f"not_compared: {', '.join(both)} is in output too")
    if silent := sorted(fields - set(given) - set(left_out)):
        raise MappingError(f"output says nothing about {', '.join(silent)}: compare it, or name it in not_compared")
    return {name: _source(value, f"output.{name}", _RESULT_PATH, files) for name, value in given.items()}, sorted(left_out)


# --- calling the new function and comparing ------------------------------------------------------------------


def check_functions(files: Mapping[str, str], mappings: Sequence[Any], old: OldCalls, states: Any, baseline: Path) -> dict[str, Any]:
    """{"functions": one result per mapping, "unmapped": the old functions that no mapping speaks of}."""
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for mapping in mappings:
        legacy = mapping.get("legacy") if isinstance(mapping, dict) else None
        if isinstance(legacy, str) and legacy in seen:
            results.append(_result(mapping, REFUSED, f"There is a mapping of {legacy} already"))
            continue
        results.append(check_function(files, mapping, old, states, baseline))
        if isinstance(legacy, str):
            seen.add(legacy)
    return {"functions": results, "unmapped": [name for name in old.calls if name not in seen]}


def _result(mapping: Any, status: str, reason: str | None = None, **more: Any) -> dict[str, Any]:
    named = mapping if isinstance(mapping, dict) else {}
    return {"legacy": named.get("legacy"), "modern": named.get("modern"), "status": status, "reason": reason, "calls": 0,
            "different": 0, "answers": 0, "differences": [], "not_compared": [], "converted": [], "notes": [], **more}


def check_function(files: Mapping[str, str], mapping: Any, old: OldCalls, states: Any, baseline: Path) -> dict[str, Any]:
    legacy = mapping.get("legacy") if isinstance(mapping, dict) else None
    calls = old.calls.get(legacy, []) if isinstance(legacy, str) else []
    if isinstance(legacy, str) and legacy in old.calls and mapping.get("modern", "") is None:
        return _result(mapping, NOT_CHECKED, "No match: " + (str(mapping.get("reason") or "") or "no reason given"))
    if any(c["compare_rows"] or _within(c["args"], "__state__", "__state_path__") for c in calls):
        return _result(mapping, NOT_CHECKED, "The old function uses the database")
    try:
        found = read(mapping, old, files)
    except MappingError as exc:
        return _result(mapping, REFUSED, str(exc))
    if not calls:
        return _result(mapping, NOT_CHECKED, "No training case makes the old system call this function")
    if any(_within(c["legacy"].get("result"), "__opaque__", "__state__", "__state_path__") for c in calls):
        return _result(mapping, NOT_CHECKED, "The old answer holds something that is not plain data")
    sources = [*found.inputs.values(), *found.output.values()]
    enums = sorted({s.enum for s in sources if s.enum})

    def spec(s: Source) -> tuple[str | None, int | None]:
        return s.convert, enums.index(s.enum) if s.enum else None

    def given(call: dict[str, Any], s: Source) -> Any:
        value = _old_value(old.parameters[found.legacy], call["args"], s.path)
        return None if value is _ABSENT else value

    items = [{"module": found.module, "function": found.function, "enums": enums,
              "given": {name: [given(call, s), *spec(s)] for name, s in found.inputs.items()},
              "parts": [[s.path, *spec(s)] for s in found.output.values()]} for call in calls]
    out = _run(files, items, states, baseline)
    about = {"calls": len(calls), "answers": len({pg.canon(c["legacy"]) for c in calls}), "not_compared": found.not_compared,
             "converted": sorted({s.convert for s in sources if s.convert}), "notes": found.notes}
    if not out.get("ok"):
        return _result(mapping, NOT_CHECKED, f"The new code did not run: {out.get('error')}", **about)
    return _compare(mapping, found, calls, out["results"], about)


def _run(files: Mapping[str, str], items: list[dict[str, Any]], states: Any, baseline: Path) -> dict[str, Any]:
    tmp = Path(tempfile.mkdtemp(prefix="equivgate-mapping-"))
    try:
        code = tmp / "code"
        for rel, text in {**files, f"{HARNESS_MODULE}.py": HARNESS}.items():
            target = code / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", errors="surrogateescape")
        state: StateHandle = states.fork(baseline, tmp / "state.db")
        return run_candidate_sandbox(items, state.location, code, "check_mapped", SANDBOX_TIMEOUT, entry_module=HARNESS_MODULE)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _compare(mapping: Any, found: Read, calls: Sequence[dict[str, Any]], results: Sequence[dict[str, Any]],
             about: dict[str, Any]) -> dict[str, Any]:
    for got in results:
        if "unfit" in got or "broken" in got:
            return _result(mapping, NOT_CHECKED, got.get("unfit") or f"The new code did not run: {got['broken']}", **about)
    for i, (name, source) in enumerate(found.output.items()):
        if misfit := _misfit(name, source, i, calls, results):
            return _result(mapping, NOT_CHECKED, misfit, **about)
    differences = []
    for call, got in zip(calls, results):
        want = call["legacy"]
        fields: dict[str, Any] = {}
        if "raised" in want or "raised" in got:
            if not ("raised" in want and "raised" in got):  # exception types differ between languages
                fields["error"] = {"old": want.get("raised", "no error"), "new": got.get("raised", "no error")}
        else:
            for (name, _), part in zip(found.output.items(), got["parts"]):
                old = want.get("result") if name is None else (_fields(want.get("result")) or {}).get(name)
                if "value" not in part or pg.canon(part["value"]) != pg.canon(old):
                    new = part.get("unfit") or ("nothing there" if "absent" in part else pg.show(part["value"]))
                    fields[name or "answer"] = {"old": pg.show(old), "new": new}
        if fields:
            old_call = f"{call['legacy_call']}({', '.join(pg.show(a) for a in call['args'])})"
            differences.append({"old_call": old_call, "new_call": f"{found.module}.{got['called']}", "fields": fields})
    return _result(mapping, DIFFERENT if differences else SAME, None, **about, different=len(differences)) | {
        "differences": differences[:MAX_EXAMPLES]}


_OLD_KINDS = {"__dict__": "object", "__decimal__": "Decimal", "__float__": "number"}


def _misfit(name: str | None, source: Source, i: int, calls: Sequence[dict[str, Any]], results: Sequence[dict[str, Any]]) -> str | None:
    """Why this part of the new answer cannot be what the mapping says: it is never there, or always of another kind.
    A single call like that is a difference; all of them say that the mapping is wrong, not the code."""
    olds, news = set(), set()
    for call, got in zip(calls, results):
        if "parts" not in got or "raised" in call["legacy"]:
            continue
        old = call["legacy"].get("result")
        old = old if name is None else (_fields(old) or {}).get(name)
        part = got["parts"][i]
        kind = ("nothing there" if "absent" in part else part["kind"] if "kind" in part else
                "another type" if part["wrong_type"] else "converted")
        if old is None or kind == "nothing":  # says nothing about the kind
            continue
        olds.add(next(iter(_OLD_KINDS[k] for k in old if k in _OLD_KINDS)) if isinstance(old, dict) else
                 "true or false" if isinstance(old, bool) else "text" if isinstance(old, str) else
                 "list" if isinstance(old, list) else "number")
        news.add(kind)
    if news == {"nothing there"}:
        return f"The new answer has no {source.path}"
    if news == {"another type"}:
        return f"{source.path} is never what {source.convert} is for"
    if olds and news and not olds & news and not news & {"another type", "converted"}:
        return (f"{source.path} is always {' or '.join(sorted(news))}, but {'the old answer' if name is None else name} is "
                f"{' or '.join(sorted(olds))}: another part, or a converter, is needed")
    return None
