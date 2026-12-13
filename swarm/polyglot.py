"""Any-to-Python module migration: a module boundary that does not depend on the legacy language.

A Python legacy module can be swapped into the legacy system to verify its port (swarm/verifier.py). A
Java or JavaScript one cannot, so the boundary is recorded instead:

1. Interface. Each legacy source file is one module: its callable functions (Java: non-private static
   methods; JavaScript: exported functions), its constants and the names other files use from it. The
   Python port keeps that interface under Python names (``declineReason`` -> ``decline_reason``).
2. Recording. The legacy system runs the training cases once under a call recorder (Java: JDI,
   engine/java_runner/.../JdiCallRecorder.java; Node: wrapped exports, engine/node_runner/runner.js).
   Every call one legacy file makes into another is kept: arguments, result or exception, the enclosing
   recorded call, and for calls given the database handle a copy of the database before and after.
3. Verification, one module at a time, in the sandbox. Every other modern module is a stub that answers
   with what the legacy module answered at that point of the recording. So a module's port is checked
   against the recorded calls into it (with the database rows before and after, for stateful calls),
   and the entry point is checked case by case on the training cases, all before any other module exists.
   A stub that is called in a way the legacy code never was raises, and the critique names that call.

Values cross the boundary as tagged JSON (Decimal keeps its scale). Across languages, tuples and lists
are the same, a float with an integral value is an int (JavaScript has one number type), a database
handle is ``{"__state__": ""}`` (a Python ``sqlite3.Connection``) and an exception matches any exception.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Sequence

from engine.plugins import JavaMethodSystem, NodeFunctionSystem


LANGUAGES = {JavaMethodSystem: "java", NodeFunctionSystem: "javascript"}
BRIDGE_MODULE = "swarm_bridge_harness"
MAX_PROBES_PER_FUNCTION = 40


def language_of(legacy: Any) -> str:
    for cls, name in LANGUAGES.items():
        if isinstance(legacy, cls):
            return name
    return "python"


def python_name(name: str) -> str:
    """camelCase -> snake_case; UPPER_CASE constants keep their name."""
    if re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
        return name
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name).lower()
    return "_" + snake if snake in {"class", "def", "lambda", "from", "import", "global", "pass", "in", "is"} else snake


def module_file_name(rel: str) -> str:
    """Legacy file -> a Python file name: WidgetCalc.java -> widget_calc.py, data_store.js -> data_store.py."""
    return python_name(PurePosixPath(rel).stem) + ".py"


# --- the legacy interface -------------------------------------------------------------------------------


@dataclass
class LegacyCodebase:
    language: str
    sources: dict[str, str]  # legacy rel path -> source
    entry_rel: str
    entry_function: str
    functions: dict[str, list[dict[str, Any]]]  # rel -> [{name, legacy_name, signature, legacy_signature, returns, doc}]
    constants: dict[str, list[str]]  # rel -> legacy constant names
    imported_by: dict[str, dict[str, list[str]]]  # rel -> {user rel: [legacy names it uses]}

    def name_map(self, rel: str) -> dict[str, str]:
        """Legacy name -> Python name for one module."""
        names = {f["legacy_name"]: f["name"] for f in self.functions.get(rel, [])}
        names.update({c: python_name(c) for c in self.constants.get(rel, [])})
        return names


def _split_params(text: str) -> list[str]:
    parts, depth, current = [], 0, ""
    for ch in text:
        if ch in "<([{":
            depth += 1
        elif ch in ">)]}":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    if current.strip():
        parts.append(current)
    return [p.strip() for p in parts if p.strip()]


_JAVA_METHOD = re.compile(
    r"^[ \t]*((?:(?:public|protected|private|static|final|synchronized)\s+)+)"
    r"(?!class\b|interface\b|enum\b|record\b)([\w.$<>\[\]?,\s]+?)\s+(\w+)\s*\(([^)]*)\)\s*(?:throws[^{;]*)?\{",
    re.MULTILINE)
_JAVA_CONSTANT = re.compile(
    r"^[ \t]*((?:(?:public|protected|private|static|final)\s+)+)[\w.$<>\[\]?,\s]+?\s+([A-Z][A-Z0-9_]*)\s*=",
    re.MULTILINE)
_JAVA_DOC = re.compile(r"/\*\*\s*(.*?)\s*\*/\s*$", re.DOTALL)


def describe_java(legacy: JavaMethodSystem) -> LegacyCodebase:
    code_dir = Path(legacy.code_dir)
    sources = {p.relative_to(code_dir).as_posix(): p.read_text(encoding="utf-8") for p in legacy.source_files()}
    entry_rel = legacy.main_class.replace(".", "/") + ".java"
    if entry_rel not in sources:
        raise ValueError(f"The legacy main class {legacy.main_class} is not under {code_dir}")
    functions: dict[str, list[dict[str, Any]]] = {}
    constants: dict[str, list[str]] = {}
    for rel, src in sources.items():
        fns = []
        for m in _JAVA_METHOD.finditer(src):
            modifiers, returns, name, params = m.group(1).split(), " ".join(m.group(2).split()), m.group(3), m.group(4)
            if "static" not in modifiers or "private" in modifiers:
                continue
            param_names = [p.split()[-1] for p in _split_params(params)]
            doc = _JAVA_DOC.search(src[:m.start()].rstrip()[-400:])
            fns.append({
                "name": python_name(name), "legacy_name": name,
                "signature": f"{python_name(name)}({', '.join(python_name(p) for p in param_names)})",
                "legacy_signature": f"{returns} {name}({', '.join(_split_params(params))})",
                "params": [python_name(p) for p in param_names], "returns": returns,
                "doc": (doc.group(1).splitlines()[0].strip(" *") if doc else ""),
            })
        functions[rel] = fns
        constants[rel] = [m.group(2) for m in _JAVA_CONSTANT.finditer(src)
                          if {"static", "final"} <= set(m.group(1).split()) and "private" not in m.group(1).split()]
    classes = {PurePosixPath(rel).stem: rel for rel in sources}
    imported_by: dict[str, dict[str, list[str]]] = {rel: {} for rel in sources}
    for user, src in sources.items():
        for cls, rel in classes.items():
            if rel == user:
                continue
            used = sorted(set(re.findall(rf"(?<![\w.]){re.escape(cls)}\.(\w+)", src)))
            if used:
                imported_by[rel][user] = used
    return LegacyCodebase("java", sources, entry_rel, legacy.method, functions, constants, imported_by)


_JS_FUNCTION = re.compile(r"^[ \t]*(?:async\s+)?function\s*\*?\s*(\w+)\s*\(([^)]*)\)", re.MULTILINE)
_JS_EXPORTS = re.compile(r"module\.exports\s*=\s*\{([^}]*)\}", re.DOTALL)
_JS_REQUIRE = re.compile(r"(?:const|let|var)\s+(\{[^}]*\}|\w+)\s*=\s*require\(\s*[\"'](\.{1,2}/[^\"']+)[\"']\s*\)")


def _js_resolve(user: str, target: str, sources: dict[str, str]) -> str | None:
    base = PurePosixPath(user).parent
    parts: list[str] = []
    for piece in (base / target).parts:
        if piece == "..":
            if parts:
                parts.pop()
        elif piece != ".":
            parts.append(piece)
    rel = "/".join(parts)
    for candidate in (rel, rel + ".js", rel + "/index.js"):
        if candidate in sources:
            return candidate
    return None


def describe_node(legacy: NodeFunctionSystem) -> LegacyCodebase:
    code_dir = Path(legacy.code_dir)
    sources = {p.relative_to(code_dir).as_posix(): p.read_text(encoding="utf-8") for p in legacy.source_files()}
    entry_rel = PurePosixPath(legacy.module).as_posix()
    if entry_rel not in sources:
        raise ValueError(f"The legacy entry module {legacy.module} is not under {code_dir}")
    functions: dict[str, list[dict[str, Any]]] = {}
    constants: dict[str, list[str]] = {}
    for rel, src in sources.items():
        declared = {m.group(1): m.group(2) for m in _JS_FUNCTION.finditer(src)}
        exported: list[tuple[str, str]] = []  # (exported name, local name)
        block = _JS_EXPORTS.search(src)
        if block:
            for item in _split_params(block.group(1)):
                key, _, local = item.partition(":")
                exported.append((key.strip(), (local or key).strip()))
        exported += [(m.group(1), m.group(1)) for m in re.finditer(r"(?:module\.)?exports\.(\w+)\s*=", src)]
        fns, consts = [], []
        for name, local in dict(exported).items():
            if local in declared:
                params = [re.split(r"\s*=", p)[0].strip().lstrip(".") for p in _split_params(declared[local])]
                params = [p for p in params if re.fullmatch(r"\w+", p)]
                fns.append({
                    "name": python_name(name), "legacy_name": name,
                    "signature": f"{python_name(name)}({', '.join(python_name(p) for p in params)})",
                    "legacy_signature": f"function {name}({declared[local].strip()})",
                    "params": [python_name(p) for p in params], "returns": None, "doc": "",
                })
            else:
                consts.append(name)
        functions[rel], constants[rel] = fns, consts
    imported_by: dict[str, dict[str, list[str]]] = {rel: {} for rel in sources}
    for user, src in sources.items():
        for m in _JS_REQUIRE.finditer(src):
            target = _js_resolve(user, m.group(2), sources)
            if target is None or target == user:
                continue
            binding = m.group(1)
            if binding.startswith("{"):
                names = [item.partition(":")[0].strip() for item in _split_params(binding.strip("{} \n"))]
            else:
                names = sorted(set(re.findall(rf"(?<![\w.]){re.escape(binding)}\.(\w+)", src)))
            imported_by[target].setdefault(user, [])
            imported_by[target][user] = sorted(set(imported_by[target][user]) | {n for n in names if n})
    return LegacyCodebase("javascript", sources, entry_rel, legacy.function, functions, constants, imported_by)


def describe(legacy: Any) -> LegacyCodebase:
    if isinstance(legacy, JavaMethodSystem):
        return describe_java(legacy)
    if isinstance(legacy, NodeFunctionSystem):
        return describe_node(legacy)
    raise TypeError(f"No module boundary for {type(legacy).__name__}")


# --- values across languages (the same source runs on the host and in the sandbox) ------------------------

BRIDGE_CODEC = r'''
import json as _json
import sqlite3 as _sqlite3
from decimal import Decimal as _Dec

_DB_PATH = [None]


class _Handle:
    """Stands in for a handle a stubbed module returned (a database connection, say): every method is a no-op."""

    def __init__(self, kind):
        self._kind = kind

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *args, **kwargs: None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __repr__(self):
        return "<database>" if self._kind == "state" else "<legacy object>"


def normalize(value):
    """Recorded legacy value (tagged JSON) -> the canonical cross-language form."""
    if isinstance(value, list):
        return [normalize(v) for v in value]
    if isinstance(value, dict):
        if "__state__" in value or "__state_path__" in value:
            return {"__state__" if "__state__" in value else "__state_path__": ""}
        if "__opaque__" in value:
            return {"__opaque__": ""}
        if "__dict__" in value:
            return {"__dict__": sorted([str(k), normalize(v)] for k, v in value["__dict__"])}
        if "__tuple__" in value:
            return [normalize(v) for v in value["__tuple__"]]
        if "__float__" in value:
            return tag(float(value["__float__"]))
        if "__decimal__" in value:
            return {"__decimal__": str(_Dec(value["__decimal__"]))}
        return {"__dict__": sorted([str(k), normalize(v)] for k, v in value.items())}
    return value


def tag(value, depth=0):
    """Python value -> the canonical cross-language form."""
    if depth > 24:
        return {"__opaque__": ""}
    if isinstance(value, _Handle):
        return {"__state__": ""} if value._kind == "state" else {"__opaque__": ""}
    if isinstance(value, (_sqlite3.Connection, _sqlite3.Cursor)):
        return {"__state__": ""}
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return {"__state_path__": ""} if _DB_PATH[0] is not None and value == _DB_PATH[0] else value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value == value and value not in (float("inf"), float("-inf")) and value.is_integer() and abs(value) < 2 ** 53:
            return int(value)
        return {"__float__": repr(value)}
    if isinstance(value, _Dec):
        return {"__decimal__": str(value)}
    if isinstance(value, (list, tuple)):
        return [tag(v, depth + 1) for v in value]
    if isinstance(value, dict):
        return {"__dict__": sorted([str(k), tag(v, depth + 1)] for k, v in value.items())}
    if isinstance(value, _sqlite3.Row):
        return {"__dict__": sorted([k, tag(value[k], depth + 1)] for k in value.keys())}
    return {"__opaque__": ""}


def wire(value, state=None, state_factory=None):
    """Canonical form -> a Python value to call with (the state handle becomes ``state``)."""
    if isinstance(value, list):
        return [wire(v, state, state_factory) for v in value]
    if isinstance(value, dict):
        if "__state__" in value:
            if state is not None:
                return state
            return state_factory() if state_factory is not None else _Handle("state")
        if "__state_path__" in value:
            return _DB_PATH[0]
        if "__opaque__" in value:
            return _Handle("opaque")
        if "__dict__" in value:
            return {k: wire(v, state, state_factory) for k, v in value["__dict__"]}
        if "__decimal__" in value:
            return _Dec(value["__decimal__"])
        if "__float__" in value:
            return float(value["__float__"])
    return value


def canon(value):
    return _json.dumps(value, sort_keys=True, separators=(",", ":"))


def dump_rows(db_path):
    """Every table's rows, canonical and sorted, so two databases compare regardless of row order."""
    conn = _sqlite3.connect(db_path)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        out = {}
        for table in tables:
            cols = [r[1] for r in conn.execute('PRAGMA table_info("' + table + '")')]
            rows = [[v.hex() if isinstance(v, bytes) else v for v in row]
                    for row in conn.execute('SELECT * FROM "' + table + '"')]
            out[table] = {"columns": cols, "rows": sorted(rows, key=canon)}
        return out
    finally:
        conn.close()


def load_rows(db_path, tables):
    conn = _sqlite3.connect(db_path)
    try:
        for table, data in tables.items():
            conn.execute('DELETE FROM "' + table + '"')
            if data["rows"]:
                marks = ", ".join("?" for _ in data["columns"])
                cols = ", ".join('"' + c + '"' for c in data["columns"])
                conn.executemany('INSERT INTO "' + table + '" (' + cols + ') VALUES (' + marks + ')', data["rows"])
        conn.commit()
    finally:
        conn.close()
'''

BRIDGE_HARNESS = BRIDGE_CODEC + r'''
import importlib as _importlib


class StubMiss(BaseException):
    """A stubbed module was called in a way the legacy code never was at this point (not an Exception,
    so the code under test cannot swallow it)."""


class LegacyRaised(Exception):
    pass


_CTX = {"children": [], "used": set(), "misses": [], "conns": []}


def _open_stub_conn():
    conn = _sqlite3.connect(_DB_PATH[0])
    conn.row_factory = _sqlite3.Row
    _CTX["conns"].append(conn)
    return conn


def stub(module, function, args):
    key = canon(tag(list(args)))
    matches = [i for i, c in enumerate(_CTX["children"])
               if c["module"] == module and c["function"] == function and canon(c["args"]) == key]
    if not matches:
        _CTX["misses"].append({"module": module, "function": function, "args": tag(list(args))})
        raise StubMiss(module + "." + function)
    fresh = [i for i in matches if i not in _CTX["used"]]
    i = (fresh or matches)[0]  # the same call again gets the same answer
    _CTX["used"].add(i)
    outcome = _CTX["children"][i]["outcome"]
    if "raised" in outcome:
        raise LegacyRaised(outcome["raised"])
    return wire(outcome.get("result"), state_factory=_open_stub_conn if _DB_PATH[0] is not None else None)


def _has_state(value):
    if isinstance(value, list):
        return any(_has_state(v) for v in value)
    if isinstance(value, dict):
        return "__state__" in value or any(_has_state(v) for v in value.values())
    return False


def swarm_bridge(item, db_path):
    _DB_PATH[0] = db_path
    _CTX.update(children=item.get("children") or [], used=set(), misses=[], conns=[])
    if item.get("rows") is not None:
        load_rows(db_path, item["rows"])
    try:
        fn = getattr(_importlib.import_module(item["module"]), item["function"])
    except Exception as exc:
        return {"import_error": type(exc).__name__ + ": " + str(exc)}
    if item["kind"] == "constant":
        return {"result": tag(fn)}
    conn = None
    kwargs = {}
    if item["kind"] == "entry":
        args = [wire(item["case"]), db_path]
        kwargs = {k: wire(v) for k, v in (item.get("kwargs") or {}).items()}
    else:
        if _has_state(item["args"]):
            conn = _sqlite3.connect(db_path)
            conn.row_factory = _sqlite3.Row
        args = wire(item["args"], conn)
    out = None
    try:
        out = fn(*args, **kwargs)
    except StubMiss:
        result = {"stub_miss": _CTX["misses"][-1]}
    except Exception as exc:
        result = {"raised": type(exc).__name__, "message": str(exc)[:300]}
    else:
        result = {"result": tag(out)}
    if isinstance(out, _sqlite3.Connection):
        try:
            out.close()
        except Exception:
            pass
    for c in _CTX["conns"]:
        try:
            c.close()
        except Exception:
            pass
    if conn is not None:
        try:
            conn.commit()
            conn.close()
        except Exception:
            pass
    if item.get("compare_rows"):
        result["rows_after"] = dump_rows(db_path)
    return result
'''

_codec: dict[str, Any] = {}
exec(compile(BRIDGE_CODEC, "<swarm-bridge-codec>", "exec"), _codec)  # noqa: S102 - our own constant source
normalize: Callable[[Any], Any] = _codec["normalize"]
tag: Callable[[Any], Any] = _codec["tag"]
wire: Callable[[Any], Any] = _codec["wire"]
canon: Callable[[Any], str] = _codec["canon"]
dump_rows: Callable[[str], dict[str, Any]] = _codec["dump_rows"]


def normalize_outcome(outcome: dict[str, Any]) -> dict[str, Any]:
    """{"result": value} or {"raised": type}, the value in canonical form."""
    return {k: (normalize(v) if k == "result" else v) for k, v in outcome.items()}


def show(value: Any) -> str:
    """A canonical value as Python would print it."""
    text = repr(wire(value))
    return text if len(text) <= 400 else text[:400] + "..."


def stub_module_source(module: str, functions: list[dict[str, Any]], constants: dict[str, Any]) -> str:
    lines = [f'"""Verification stub for {module}: answers with what the legacy module answered at this point."""',
             f"from {BRIDGE_MODULE} import stub as _stub, wire as _wire", "", "_MISSING = object()", ""]
    for name, value in constants.items():
        lines.append(f"{name} = _wire({json.loads(json.dumps(value))!r})")
    for fn in functions:
        params = fn.get("params")
        if params is None:
            lines += ["", "", f"def {fn['name']}(*args):", f"    return _stub({module!r}, {fn['name']!r}, list(args))"]
            continue
        sig = ", ".join(f"{p}=_MISSING" for p in params)
        given = "[a for a in (" + "".join(f"{p}, " for p in params) + ") if a is not _MISSING]"
        lines += ["", "", f"def {fn['name']}({sig}):", f"    return _stub({module!r}, {fn['name']!r}, {given})"]
    return "\n".join(lines) + "\n"


# --- the recording, ready for checks ----------------------------------------------------------------------


@dataclass
class BridgeRecording:
    """The legacy recording keyed by modern names: probes per function and one entry check per case."""

    probes: dict[tuple[str, str], list[dict[str, Any]]] = field(default_factory=dict)  # (legacy rel, py fn) -> items
    unprobed: dict[tuple[str, str], int] = field(default_factory=dict)
    entries: list[dict[str, Any]] = field(default_factory=list)
    constants: dict[str, dict[str, Any]] = field(default_factory=dict)  # legacy rel -> {py name: canonical value}
    stateful: int = 0

    @classmethod
    def build(cls, raw: dict[str, Any], codebase: LegacyCodebase, module_of: dict[str, str],
              cases: Sequence[dict[str, Any]], entry_module: str, entrypoint: str) -> "BridgeRecording":
        names = {rel: codebase.name_map(rel) for rel in codebase.sources}
        calls = [c for c in raw.get("calls") or [] if "outcome" in c]
        children: dict[int, list[dict[str, Any]]] = {}
        for c in calls:
            if c.get("parent") is not None and c["file"] in module_of:
                children.setdefault(c["parent"], []).append({
                    "module": module_of[c["file"]],
                    "function": names[c["file"]].get(c["function"], python_name(c["function"])),
                    "args": normalize(c["args"]), "outcome": normalize_outcome(c["outcome"]),
                    "legacy": f"{PurePosixPath(c['file']).stem}.{c['function']}",
                })
        rows_cache: dict[str, dict[str, Any]] = {}

        def rows(path: str | None) -> dict[str, Any] | None:
            if not path or not Path(path).exists():
                return None
            if path not in rows_cache:
                rows_cache[path] = dump_rows(path)
            return rows_cache[path]

        rec = cls()
        seen: set[str] = set()
        for c in calls:
            rel = c["file"]
            if c.get("parent") is None:
                if rel != codebase.entry_rel or c["case"] >= len(cases):
                    continue
                state = c.get("state") or {}
                rec.entries.append({
                    "kind": "entry", "module": entry_module, "function": entrypoint,
                    "case": tag(cases[c["case"]]), "case_index": c["case"], "children": children.get(c["id"], []),
                    "rows": rows(state.get("before")), "legacy": normalize_outcome(c["outcome"]),
                })
                continue
            if rel not in module_of or rel == codebase.entry_rel:
                continue
            fn = names[rel].get(c["function"], python_name(c["function"]))
            key = (rel, fn)
            args = normalize(c["args"])
            if "__opaque__" in canon(args):
                rec.unprobed[key] = rec.unprobed.get(key, 0) + 1
                continue
            sig = canon([rel, fn, args, c["case"] if c.get("state") else None])
            bucket = rec.probes.setdefault(key, [])
            if sig in seen or len(bucket) >= MAX_PROBES_PER_FUNCTION:
                continue
            seen.add(sig)
            state = c.get("state") or {}
            before, after = rows(state.get("before")), rows(state.get("after"))
            stateful = before is not None and after is not None
            rec.stateful += int(stateful)
            bucket.append({
                "kind": "probe", "module": module_of[rel], "function": fn, "args": args,
                "children": children.get(c["id"], []), "rows": before if stateful else None,
                "compare_rows": stateful, "legacy": normalize_outcome(c["outcome"]), "rows_after": after if stateful else None,
                "legacy_call": f"{PurePosixPath(rel).stem}.{c['function']}", "case_index": c["case"],
            })
        for rel, values in (raw.get("constants") or {}).items():
            rec.constants[rel] = {python_name(k): normalize(v) for k, v in values.items()
                                  if k in codebase.constants.get(rel, []) or not codebase.constants.get(rel)}
        return rec


def first_row_diff(want: dict[str, Any], got: dict[str, Any]) -> tuple[str, Any, Any] | None:
    """(table, legacy rows not produced, modern rows not expected) for the first table that differs."""
    for table in sorted(set(want) | set(got)):
        w = {canon(r) for r in (want.get(table) or {}).get("rows", [])}
        g = {canon(r) for r in (got.get(table) or {}).get("rows", [])}
        if w != g:
            cols = (want.get(table) or got.get(table) or {}).get("columns", [])
            missing = [dict(zip(cols, json.loads(r))) for r in sorted(w - g)][:3]
            extra = [dict(zip(cols, json.loads(r))) for r in sorted(g - w)][:3]
            return table, missing, extra
    return None
