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

The new code is not trusted either. It runs in the same process as the harness, so it could write its own results: only one
well-formed result for each call is accepted, and the old answers never go into the sandbox.

The old functions are called by the old system itself while it runs the training cases (module_check/polyglot.py), and the
new ones in the sandbox with the same values. Functions that use the database are not checked yet. Only answers and errors
are compared, not what a function changes in its inputs.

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
from pathlib import Path, PurePosixPath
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
MAX_CALLS = 500  # of one old function

KEYS = {"legacy", "modern", "inputs", "output", "not_compared", "reason"}
_PATH = re.compile(r"[A-Za-z_$][\w$]*(\.[A-Za-z_$][\w$]*)*")
_RESULT_PATH = re.compile(r"result(\.([A-Za-z]\w*|\d{1,9}))*")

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


import functools as _functools
import signal as _signal

_CALL_SECONDS, _MAX_LATE = 5, 3
_late = [0]
_PLAIN = (bool, int, float, complex, str, bytes, bytearray, list, tuple, set, frozenset, dict, _D, _F, _dt.date, _dt.time,
          _dt.timedelta, _Enum, type)


class _Absent(Exception):
    pass


class _Late(BaseException):
    pass


def _ring(*_):
    raise _Late()


def _has(value, name):
    """Whether the new code gave its own object this field. What every number or text has (1 .denominator) is not one."""
    if isinstance(value, tuple):
        return name in getattr(type(value), "_fields", ())
    if isinstance(value, _PLAIN):
        return False
    if name in getattr(value, "__dict__", ()):
        return True
    for cls in type(value).__mro__:
        if name in vars(cls):
            slots = vars(cls).get("__slots__", ())
            slots = (slots,) if isinstance(slots, str) else slots
            return isinstance(vars(cls)[name], (property, _functools.cached_property)) or name in slots
    return False


def _part(value, path):
    """The part of an answer that a path like result.total or result.0 names."""
    for name in path.split(".")[1:]:
        if name.isdigit():
            if not isinstance(value, (list, tuple)) or int(name) >= len(value):
                raise _Absent(name)
            value = value[int(name)]
        elif isinstance(value, dict):
            if name not in value:
                raise _Absent(name)
            value = value[name]
        else:
            if not _has(value, name):
                raise _Absent(name)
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


def _say(value):
    try:
        return repr(value)[:300]
    except Exception:
        return "<" + type(value).__name__ + ">"


def _why(exc):
    said = _say(exc) if not isinstance(exc, SystemExit) else "sys.exit(" + _say(exc.code) + ")"
    try:
        said = type(exc).__name__ + (": " + str(exc)[:300] if str(exc) else "")
    except Exception:
        pass
    return said


def _answers(item, answer, enums):
    parts = []
    for path, convert, enum in item["parts"]:
        try:
            value = _part(answer, path)
            old = to_old(value, convert, None if enum is None else enums[enum])
            parts.append({"value": tag(old), "kind": _kind(old), "shown": _say(old)})
        except _Absent:
            parts.append({"absent": True})
        except Unfit as exc:
            parts.append({"unfit": str(exc), "wrong_type": isinstance(exc, WrongType)})
        except _Late:
            raise
        except BaseException as exc:  # the new code's own properties run here too
            parts.append({"failed": _why(exc)})
    return parts


def check_mapped(item, db_path):
    """One call. What goes wrong in it is the answer to it, so that the other calls are still compared."""
    try:
        fn = getattr(_importlib.import_module(item["module"]), item["function"])
        enums = [_enum(ref) for ref in item["enums"]]
        given = {}
        for name, (value, convert, enum) in item["given"].items():
            given[name] = to_new(wire(value), convert, None if enum is None else enums[enum])
    except Unfit as exc:
        return {"unfit": str(exc)}
    except Exception as exc:
        return {"broken": _why(exc)}
    called = item["function"] + "(" + ", ".join(k + "=" + _say(v) for k, v in given.items()) + ")"
    if _late[0] >= _MAX_LATE:
        return {"called": called, "skipped": True}
    try:
        _signal.signal(_signal.SIGALRM, _ring)
        _signal.setitimer(_signal.ITIMER_REAL, _CALL_SECONDS, 1)  # again each second: the code could catch the first
        try:
            answer = fn(**given)
        except _Late:
            raise
        except Exception as exc:
            return {"called": called, "raised": _why(exc)}
        except BaseException as exc:
            return {"called": called, "failed": _why(exc)}
        return {"called": called, "none": answer is None, "shown": _say(answer), "parts": _answers(item, answer, enums)}
    except _Late:
        _late[0] += 1
        return {"called": called, "failed": "no answer after " + str(_CALL_SECONDS) + " seconds"}
    finally:
        _signal.setitimer(_signal.ITIMER_REAL, 0)
'''

_convert: dict[str, Any] = {}
exec(compile(CONVERT_SOURCE, "<mapping-converters>", "exec"), _convert)  # noqa: S102 - our own constant source


class MappingError(ValueError):
    """The mapping is refused; the message says what to correct."""


# --- what the old functions were asked and answered -----------------------------------------------------------


@dataclass(frozen=True)
class Place:
    """Where an old function's input is among the arguments of a recorded call."""

    at: int
    key: str | None = None  # the property, for an input written as {key}
    rest: bool = False  # ...name: a list of this argument and all after it
    default: bool = False  # the old function has its own value for when the caller gives none


def _places(signature: str, language: str) -> dict[str, Place] | None:
    """The inputs in the text of an old function's signature, by name, or None where it cannot be read."""
    inner = re.sub(r"/\*.*?\*/|//[^\n]*", " ", signature.partition("(")[2].rpartition(")")[0], flags=re.DOTALL)
    parts = pg._split_params(inner)
    if language == "java":
        return {p.split()[-1].lstrip("."): Place(i) for i, p in enumerate(parts)}
    if re.search(r"[()<>\[\]\"'`]", inner):  # a default that is more than a plain value: where it ends is not certain
        return None
    found: list[tuple[str, Place]] = []
    for i, part in enumerate(parts):
        if part.startswith("{"):
            depth = [part[:n].count("{") - part[:n].count("}") for n in range(1, len(part) + 1)]
            for item in pg._split_params(part[1:depth.index(0)] if 0 in depth else "?"):
                key = re.match(r"[A-Za-z_$][\w$]*", item)
                if key is None:
                    return None
                found.append((key[0], Place(i, key=key[0], default="=" in item)))
        else:
            name = re.fullmatch(r"(\.\.\.)?\s*([A-Za-z_$][\w$]*)\s*(=.*)?", part, re.DOTALL)
            if name is None:
                return None
            found.append((name[2], Place(i, rest=bool(name[1]), default=bool(name[3]))))
    return dict(found) if len({name for name, _ in found}) == len(found) else None


@dataclass
class OldCalls:
    """The recorded calls into each function of the old system that another of its files uses."""

    codebase: pg.LegacyCodebase
    calls: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # "stock.js:checkOrder" -> its calls
    parameters: dict[str, dict[str, Place]] = field(default_factory=dict)
    problems: dict[str, str] = field(default_factory=dict)  # why a function cannot be checked at all
    notes: dict[str, list[str]] = field(default_factory=dict)  # the calls that are missing from ``calls``

    @classmethod
    def record(cls, project: Project, baseline: Path, params: Mapping[str, Any] | None = None) -> "OldCalls":
        """Run the old system once on the project's training cases. ``params``: the approved rules' values."""
        if project.inputs is None:
            raise MappingError("The single functions of a web app cannot be checked, only the whole app")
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
        self = cls(codebase)
        recorded: dict[str, list[dict[str, Any]]] = {}
        for call in raw.get("calls") or []:
            if call.get("parent") is not None and call["file"] != codebase.entry_rel:  # a whole check calls the main function
                recorded.setdefault(f"{call['file']}:{call['function']}", []).append(call)
        for rel in codebase.sources:
            if rel == codebase.entry_rel:
                continue
            described: dict[str, list[str]] = {}
            for fn in codebase.functions.get(rel, []):
                described.setdefault(fn["legacy_name"], []).append(fn["legacy_signature"])
            names = [*described, *(name.partition(":")[2] for name in recorded if name.startswith(f"{rel}:"))]
            if codebase.language == "javascript" and rel in (raw.get("constants") or {}):
                # Exported, but neither a function with a signature nor a value: a function written in another way.
                names += [name for name in codebase.constants.get(rel, []) if name not in raw["constants"][rel]]
            for name in dict.fromkeys(names):
                self._add(f"{rel}:{name}", described.get(name, []), recorded.get(f"{rel}:{name}", []))
        return self

    def _add(self, key: str, signatures: list[str], recorded: list[dict[str, Any]]) -> None:
        places = _places(signatures[0], self.codebase.language) if len(signatures) == 1 else None
        self.parameters[key], self.calls[key], self.notes[key] = places or {}, [], []
        java = self.codebase.language == "java"
        if any(c.get("state") or c.get("database") or _within(c["args"], "__state__", "__state_path__") for c in recorded):
            self.problems[key] = "The old function uses the database"
        elif len(signatures) > 1 or java and places is not None and any(len(c["args"]) != len(places) for c in recorded):
            self.problems[key] = "The old code has several functions with this name, and their calls cannot be told apart"
        elif places is None:
            self.problems[key] = "The inputs of the old function cannot be read from its code"
        if key in self.problems:
            return
        seen: dict[str, str] = {}
        not_plain = unfinished = more = 0
        for call in recorded:
            args = pg.normalize(call["args"])
            missing = call.get("undefined") or []
            if "outcome" not in call:
                unfinished += 1
            elif _within(args, "__opaque__"):
                not_plain += 1
            else:
                asked, outcome = pg.canon([args, missing]), pg.normalize_outcome(call["outcome"])
                if asked in seen:
                    if seen[asked] != pg.canon(outcome):
                        self.problems[key] = "The old function answered the same input in different ways, so it uses more than its inputs"
                    continue
                seen[asked] = pg.canon(outcome)
                if len(self.calls[key]) >= MAX_CALLS:
                    more += 1
                    continue
                self.calls[key].append({"args": args, "undefined": missing, "legacy": outcome,
                                        "legacy_call": f"{PurePosixPath(call['file']).stem}.{call['function']}"})
        for count, why in ((not_plain, "an input is not plain data, for example a date object or a function"),
                           (unfinished, "the recording has no answer"), (more, f"only the first {MAX_CALLS} are")):
            if count:
                self.notes[key].append(f"{count} more recorded call{'s were' if count != 1 else ' was'} not compared: {why}")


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


def _old_value(parameters: Mapping[str, Place], call: Mapping[str, Any], path: str) -> Any:
    """The value at a path like order.total in a recorded call, or _ABSENT where the caller gave none."""
    root, *names = path.split(".")
    place, args = parameters[root], call["args"]
    if place.rest:
        value: Any = args[place.at:]
    else:
        value = args[place.at] if place.at < len(args) and str(place.at) not in call["undefined"] else _ABSENT
        names = [place.key, *names] if place.key else names
        if names and f"{place.at}.{names[0]}" in call["undefined"]:
            return _ABSENT
    for name in names:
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
    optional: set[str]  # the new function's inputs that have a default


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
    return Read(legacy, module_name(path), name, inputs, output, left_out, notes, _with_default(found[-1].args))


def _with_default(new: ast.arguments) -> set[str]:
    return {a.arg for a in new.args[len(new.args) - len(new.defaults):]} | {
        a.arg for a, default in zip(new.kwonlyargs, new.kw_defaults) if default is not None}


def _read_inputs(given: Any, new: ast.arguments, name: str, parameters: Mapping[str, Place], calls: Sequence[dict[str, Any]],
                 files: Mapping[str, str]) -> dict[str, Source]:
    if not isinstance(given, dict):
        raise MappingError("inputs must be an object: a parameter of the new function, and the old value it gets")
    known = [a.arg for a in [*new.args, *new.kwonlyargs]]
    needed = [name for name in known if name not in _with_default(new)]
    if unknown := [k for k in given if k not in known]:
        raise MappingError(f"inputs: {name} has no parameter {', '.join(map(repr, unknown))}")
    if missing := [k for k in needed if k not in given]:
        raise MappingError(f"inputs: nothing is given for {', '.join(missing)}, which {name} needs")
    inputs = {}
    for param, value in given.items():
        where = f"inputs.{param}"
        source = _source(value, where, _PATH, files)
        if source.path.partition(".")[0] not in parameters:
            raise MappingError(f"{where}: the old function has no input {source.path!r}, only {', '.join(parameters)}")
        values = [v for c in calls if (v := _old_value(parameters, c, source.path)) is not _ABSENT]
        if not values and "." in source.path:  # an input without a property can be one that no caller gives
            raise MappingError(f"{where}: no recorded call has a value {source.path}")
        if source.convert and source.convert != "enum_value":  # an Enum is new code: it is tried in the sandbox
            for v in values:
                before = pg.wire(v)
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


# --- what somebody who writes the mappings must know, and what is refused before anything runs --------------------

MAX_REASON = 300
MAX_PATHS = 60  # of the inputs of one old function


def _old_kind(value: Any) -> str:
    """What a recorded value is, in the words that the results use."""
    if value is None:
        return "nothing"
    if isinstance(value, dict):
        return next((_OLD_KINDS[k] for k in value if k in _OLD_KINDS), "object")
    return ("true or false" if isinstance(value, bool) else "text" if isinstance(value, str) else
            "list" if isinstance(value, list) else "number")


def _paths(value: Any, path: str, depth: int, found: dict[str, set[str]]) -> None:
    found.setdefault(path, set()).add(_old_kind(value))
    for name, inner in ((_fields(value) if depth else None) or {}).items():
        if _PATH.fullmatch(name):
            _paths(inner, f"{path}.{name}", depth - 1, found)


def to_map(old: OldCalls) -> list[dict[str, Any]]:
    """The old functions whose calls can be compared, with the names and kinds of their inputs and answers. No values."""
    functions = []
    for legacy, calls in old.calls.items():
        if _nothing_to_compare(legacy, old):
            continue
        inputs: dict[str, set[str]] = {}
        for name in old.parameters[legacy]:
            inputs.setdefault(name, set())
            for call in calls:
                value = _old_value(old.parameters[legacy], call, name)
                if value is _ABSENT:
                    inputs[name].add("not given")
                else:
                    _paths(value, name, 3, inputs)
        answers = [c["legacy"]["result"] for c in calls if c["legacy"].get("result") is not None]
        answer: dict[str, set[str]] = {}
        whole = any(_fields(a) is None for a in answers)
        for a in answers:
            for name, value in ({"": a} if whole else _fields(a) or {}).items():
                answer.setdefault(name, set()).add(_old_kind(value))
        listed = sorted(inputs, key=lambda path: "." in path)  # every input itself, then their fields
        listed = listed[:max(MAX_PATHS, len(old.parameters[legacy]))]
        functions.append({"legacy": legacy, "inputs": _said({path: inputs[path] for path in listed}),
                          "answer": "nothing, or an error" if not answers else _said(answer)[""] if whole else _said(answer)}
                         | ({"more_inputs": len(inputs) - len(listed)} if len(listed) < len(inputs) else {}))
    return functions


def not_comparable(old: OldCalls) -> dict[str, str]:
    """The other old functions, and why their recorded calls say nothing about new code."""
    return {legacy: reason for legacy in old.calls if (reason := _nothing_to_compare(legacy, old))}


def _said(kinds: Mapping[str, set[str]]) -> dict[str, str]:
    return {name: " or ".join(sorted(seen)) or "not given" for name, seen in kinds.items()}


def refusals(mappings: Any, old: OldCalls, files: Mapping[str, str]) -> list[str]:
    """Why these mappings cannot be used, or nothing. It reads the new code but never runs it, so whoever writes them
    does not learn whether the new code is right."""
    wanted = [f["legacy"] for f in to_map(old)]
    if not isinstance(mappings, list):
        return ["mappings must be a list with one mapping for each old function"]
    if len(mappings) > len(wanted):
        return [f"There are {len(mappings)} mappings for {len(wanted)} old functions: write one for each"]
    wrong, seen = [], set()
    for mapping in mappings:
        legacy = mapping.get("legacy") if isinstance(mapping, dict) else None
        if not isinstance(legacy, str) or legacy not in wanted:
            wrong.append(f"{str(legacy)[:100]!r} is not one of the old functions to map")
            continue
        if legacy in seen:
            wrong.append(f"{legacy}: there is a mapping of it already")
        seen.add(legacy)
        reason = mapping.get("reason")
        if reason is not None and (not isinstance(reason, str) or len(reason) > MAX_REASON or not reason.isprintable()):
            wrong.append(f"{legacy}: reason must be one line of at most {MAX_REASON} characters")
        elif mapping.get("modern", "") is None:
            if not reason or not reason.strip() or not set(mapping) <= {"legacy", "modern", "reason"}:
                wrong.append(f"{legacy}: a mapping to nothing has only legacy, modern and a reason")
        else:
            try:
                read(mapping, old, files)
            except MappingError as exc:
                wrong.append(f"{legacy}: {exc}")
    if missing := [name for name in wanted if name not in seen]:
        wrong.append(f"Nothing is said about {', '.join(missing)}: map it, or say with \"modern\": null and a reason that nothing fits")
    return wrong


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


def outcome(result: Mapping[str, Any]) -> str:
    """All the results in one word: DIFFERENT when one function is, SAME when every function that was tested is, and
    NOT_CHECKED when none was, or when new code did not run or a mapping was refused."""
    found = {one["status"] for one in result["functions"]}
    if DIFFERENT in found:
        return DIFFERENT
    return NOT_CHECKED if REFUSED in found or SAME not in found or not all(one["ran"] for one in result["functions"]) else SAME


def _result(mapping: Any, status: str, reason: str | None = None, **more: Any) -> dict[str, Any]:
    """``ran``: False when the new code itself is the reason that it was not checked."""
    named = mapping if isinstance(mapping, dict) else {}
    return {"legacy": named.get("legacy"), "modern": named.get("modern"), "status": status, "reason": reason, "ran": True, "calls": 0,
            "different": 0, "answers": 0, "differences": [], "not_compared": [], "converted": [], "notes": [], **more}


def _nothing_to_compare(legacy: str, old: OldCalls) -> str | None:
    """Why the recorded calls of an old function say nothing about a new one, whatever the mapping is."""
    if legacy in old.problems:
        return old.problems[legacy]
    outcomes = [c["legacy"] for c in old.calls[legacy]]
    if not outcomes:
        return "; ".join(old.notes[legacy]) or "No training case makes the old system call this function"
    if all("raised" in o for o in outcomes):
        return "Every recorded call of the old function ended in an error, so there is no answer to compare"
    if all("raised" not in o and o.get("result") is None for o in outcomes):
        return "The old function never answers anything. What it changes in its inputs cannot be compared"
    return None


def check_function(files: Mapping[str, str], mapping: Any, old: OldCalls, states: Any, baseline: Path) -> dict[str, Any]:
    legacy = mapping.get("legacy") if isinstance(mapping, dict) else None
    if isinstance(legacy, str) and legacy in old.calls:
        if mapping.get("modern", "") is None:
            return _result(mapping, NOT_CHECKED, "No match: " + (str(mapping.get("reason") or "") or "no reason given"))
        if reason := _nothing_to_compare(legacy, old):
            return _result(mapping, NOT_CHECKED, reason)
    if any(PurePosixPath(rel).parts[0].partition(".")[0].casefold() == HARNESS_MODULE for rel in files):
        return _result(mapping, NOT_CHECKED, f"The new code has a file or folder {HARNESS_MODULE}, a name that EquivGate uses: "
                       "rename it", ran=False)
    try:
        found = read(mapping, old, files)
    except MappingError as exc:
        return _result(mapping, REFUSED, str(exc))
    if any(_within(c["legacy"].get("result"), "__opaque__", "__state__", "__state_path__") for c in old.calls[found.legacy]):
        return _result(mapping, NOT_CHECKED, "The old answer holds something that is not plain data")
    sources = [*found.inputs.values(), *found.output.values()]
    enums = sorted({s.enum for s in sources if s.enum})

    def spec(s: Source) -> tuple[str | None, int | None]:
        return s.convert, enums.index(s.enum) if s.enum else None

    calls, items = [], []
    defaults: dict[str, int] = {}  # a new input -> in how many calls the old caller gave nothing for it
    nothing: dict[str, int] = {}  # the same, for an input without a default: it got None, as the old one got undefined
    unanswerable: dict[str, int] = {}  # and where the old function has a default, which the new one does not say
    for call in old.calls[found.legacy]:
        given = {name: _old_value(old.parameters[found.legacy], call, s.path) for name, s in found.inputs.items()}
        absent = [name for name, value in given.items() if value is _ABSENT]
        places = old.parameters[found.legacy]
        if lost := [n for n in absent if n not in found.optional and places[found.inputs[n].path.partition(".")[0]].default]:
            unanswerable[lost[0]] = unanswerable.get(lost[0], 0) + 1
            continue
        for name in absent:
            count = defaults if name in found.optional else nothing
            count[name] = count.get(name, 0) + 1
            if name not in found.optional:
                given[name] = None
        calls.append(call)
        items.append({"module": found.module, "function": found.function, "enums": enums,
                      "given": {name: [value, *spec(found.inputs[name])] for name, value in given.items() if value is not _ABSENT},
                      "parts": [[s.path, *spec(s)] for s in found.output.values()]})
    notes = [*found.notes, *old.notes[found.legacy]]
    notes += [f"{_calls(n)} had no {found.inputs[name].path}, so the default of {name} was used" for name, n in defaults.items()]
    notes += [f"{_calls(n)} had no {found.inputs[name].path}, so {name} was None" for name, n in nothing.items()]
    notes += [f"{_calls(n)} not compared: the old call had no {found.inputs[name].path}, and {name} has no default"
              for name, n in unanswerable.items()]
    about = {"answers": len({pg.canon(c["legacy"]) for c in calls}), "not_compared": found.not_compared,
             "converted": sorted({s.convert for s in sources if s.convert}), "notes": notes}
    if not calls:
        return _result(mapping, NOT_CHECKED, "No recorded call gives every input that the new function needs", **about)
    out = _run(files, items, states, baseline)
    about["calls"] = len(calls)
    if not out.get("ok"):
        return _result(mapping, NOT_CHECKED, f"The new code did not run: {out.get('error')}", ran=False, **about)
    if not _well_formed(out["results"], len(calls), len(found.output)):
        return _result(mapping, NOT_CHECKED, "The new code changed how EquivGate reads its answers", ran=False, **about)
    return _compare(mapping, found, calls, out["results"], about)


def _calls(n: int) -> str:
    return f"{n} recorded call{'s' if n != 1 else ''}"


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
    except RecursionError:  # what came back is nested too deeply to read; the harness never sends that
        return {"ok": False, "error": "its answers could not be read"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _well_formed(results: Any, calls: int, parts: int) -> bool:
    """Whether this is what the harness writes: one result for each call. The new code runs in the same process, so it can
    write something else. It never gets the old answers, so a made-up result of the right form is just another answer."""
    def text(value: Any) -> bool:
        return isinstance(value, str)

    def part(p: Any) -> bool:
        if not isinstance(p, dict):
            return False
        if set(p) == {"value", "kind", "shown"}:
            try:
                return text(p["kind"]) and text(p["shown"]) and pg.tag(pg.wire(p["value"])) == p["value"]
            except Exception:  # noqa: BLE001 - whatever it is, it is not a value in our form
                return False
        return p == {"absent": True} or set(p) == {"failed"} and text(p["failed"]) or (
            set(p) == {"unfit", "wrong_type"} and text(p["unfit"]) and isinstance(p["wrong_type"], bool))

    def result(r: Any) -> bool:
        if not isinstance(r, dict):
            return False
        if set(r) in ({"unfit"}, {"broken"}, {"called", "raised"}, {"called", "failed"}):
            return all(text(v) for v in r.values())
        if set(r) == {"called", "skipped"}:
            return text(r["called"]) and r["skipped"] is True
        return (set(r) == {"called", "none", "shown", "parts"} and text(r["called"]) and text(r["shown"]) and isinstance(r["none"], bool)
                and isinstance(r["parts"], list) and len(r["parts"]) == parts and all(part(p) for p in r["parts"]))

    return isinstance(results, list) and len(results) == calls and all(result(r) for r in results)


def _compare(mapping: Any, found: Read, calls: Sequence[dict[str, Any]], results: Sequence[dict[str, Any]],
             about: dict[str, Any]) -> dict[str, Any]:
    for got in results:
        if "unfit" in got or "broken" in got:
            return _result(mapping, NOT_CHECKED, got.get("unfit") or f"The new code did not run: {got['broken']}",
                           ran="unfit" in got, **about)
    for i, (name, source) in enumerate(found.output.items()):
        if misfit := _misfit(name, source, i, calls, results):
            return _result(mapping, NOT_CHECKED, misfit, **about)
    differences = []
    errors: dict[str, int] = {}
    for call, got in zip(calls, results, strict=True):
        if "skipped" in got:
            continue
        fields = _differences(found, call["legacy"], got)
        if "raised" in got and not fields:
            errors[f"old {call['legacy']['raised']}, new {got['raised']}"] = 1
        if fields:
            old_call = f"{call['legacy_call']}({', '.join(pg.show(a) for a in call['args'])})"
            differences.append({"old_call": old_call, "new_call": f"{found.module}.{got['called']}", "fields": fields})
    notes = list(about["notes"])
    if errors:
        notes.append("Where both ended in an error, the errors were not compared: " + "; ".join(list(errors)[:MAX_EXAMPLES]))
    if all(c["legacy"].get("result") is None for c in calls):
        notes.append("The old function answers nothing: only whether it ended in an error was compared")
    skipped = sum("skipped" in got for got in results)
    if skipped:
        notes.append(f"{_calls(skipped)} not tried, because others did not end")
    about = {**about, "notes": notes, "calls": len(calls) - skipped}
    return _result(mapping, DIFFERENT if differences else SAME, None, **about, different=len(differences)) | {
        "differences": differences[:MAX_EXAMPLES]}


def _differences(found: Read, want: dict[str, Any], got: dict[str, Any]) -> dict[str, Any]:
    """The parts of one answer that are not the same: {field: {"old": ..., "new": ...}}."""
    if "failed" in got or ("raised" in want) != ("raised" in got):
        return {"error": {"old": want.get("raised", "no error"), "new": got.get("failed") or got.get("raised", "no error")}}
    if "raised" in want:  # exception types differ between languages
        return {}
    if want.get("result") is None and got["none"]:
        return {}
    if want.get("result") is None and None not in found.output:  # an answer with fields, or nothing at all
        return {"answer": {"old": "None", "new": got["shown"]}}
    fields = {}
    for (name, _), part in zip(found.output.items(), got["parts"], strict=True):
        old = want.get("result") if name is None else (_fields(want.get("result")) or {}).get(name)
        if "value" not in part or pg.canon(part["value"]) != pg.canon(old):
            if "value" in part:
                new = part["shown"] if _within(part["value"], "__opaque__") else pg.show(part["value"])
            else:
                new = part.get("unfit") or part.get("failed") or "nothing there"
            fields[name or "answer"] = {"old": pg.show(old), "new": new}
    return fields


_OLD_KINDS = {"__dict__": "object", "__decimal__": "Decimal", "__float__": "number"}


def _holds_other_types(new: Any, old: Any) -> bool:
    if not isinstance(new, list) and not (isinstance(new, dict) and "__dict__" in new):
        return False
    return _within(new, "__opaque__") or _within(new, "__decimal__") and not _within(old, "__decimal__")


def _misfit(name: str | None, source: Source, i: int, calls: Sequence[dict[str, Any]], results: Sequence[dict[str, Any]]) -> str | None:
    """Why this part of the new answer cannot be what the mapping says: it is never there, or always of another kind.
    A single call like that is a difference; all of them say that the mapping is wrong, not the code."""
    olds, news = set(), set()
    inner: list[str | None] = []  # for lists and objects: the new one, when it holds a type that cannot be compared
    for call, got in zip(calls, results, strict=True):
        if "parts" not in got or "raised" in call["legacy"]:
            continue
        old = call["legacy"].get("result")
        old = old if name is None else (_fields(old) or {}).get(name)
        part = got["parts"][i]
        if "failed" in part:
            continue
        if "value" in part and old and isinstance(old, (list, dict)) and isinstance(part["value"], (list, dict)) and part["value"]:
            inner.append(part["shown"] if _holds_other_types(part["value"], old) else None)
        kind = ("nothing there" if "absent" in part else part["kind"] if "kind" in part else
                "another type" if part["wrong_type"] else "converted")
        if old is None or kind == "nothing":  # says nothing about the kind
            continue
        olds.add(_old_kind(old))
        news.add(kind)
    if news == {"nothing there"}:
        return f"The new answer has no {source.path}"
    if inner and all(inner):
        return f"{source.path} always holds values of another type inside it, which no converter can reach: {inner[0]}"
    if news == {"another type"}:
        return f"{source.path} is never what {source.convert} is for"
    if olds and news and not olds & news and not news & {"another type", "converted"}:
        return (f"{source.path} is always {' or '.join(sorted(news))}, but {'the old answer' if name is None else name} is "
                f"{' or '.join(sorted(olds))}: another part, or a converter, is needed")
    return None
