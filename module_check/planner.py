"""Split a migration into independent, non-overlapping tasks: one per legacy module.

For a Python legacy system each legacy module becomes one task (its modern path comes from the
project's ``systems.candidate.layout``, when given). A task's contract is the legacy module's
interface: the public functions and constants it defines plus every name another legacy module
imports from it. Because each modern module must keep that interface, any one of them can be
verified on its own by swapping it into the legacy system (module_check/verifier.py), so tasks never
wait on each other and never share a file.

A Java or JavaScript legacy system is split the same way, one task per source file, with the interface
read from the source (module_check/polyglot.py) under Python names. Those modules are verified against
recorded legacy calls instead of by swapping them in. Any other legacy system becomes a single task that
writes the whole candidate and is verified as a whole.

Who ports which task is the generator's decision (control/external.py, ``propose_split``).
"""

from __future__ import annotations

import ast
import importlib.util
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from control.candidates import CandidateRejected, module_name, normalize_path
from engine.plugins import PythonFunctionSystem
from engine.project import Project
from module_check import tasks as p
from module_check import webapp
from module_check.polyglot import LegacyCodebase, describe, language_of, module_file_name, python_name


class PlanError(ValueError):
    pass


@dataclass
class Plan:
    tasks: list[p.Task]
    mode: str  # module | whole
    module_map: list[dict[str, Any]] = field(default_factory=list)
    language: str = "python"  # the legacy system's language


def assert_disjoint(tasks: list[p.Task]) -> None:
    """Two tasks must never write the same file."""
    owner: dict[str, str] = {}
    for task in tasks:
        for path in task.owned_files:
            if path in owner:
                raise PlanError(f"{path} is owned by both {owner[path]} and {task.id}")
            owner[path] = task.id


def _is_trivial(source: str) -> bool:
    """An empty package __init__ (docstring at most) is not worth a task."""
    try:
        body = ast.parse(source).body
    except SyntaxError:
        return False
    return all(isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) for n in body)


def _dotted(rel: str) -> str:
    pure = PurePosixPath(rel)
    parts = [*pure.parts[:-1]] + ([] if pure.stem == "__init__" else [pure.stem])
    return ".".join(parts)


def interface_of(source: str) -> dict[str, Any]:
    """Public functions (with signatures) and constants a module defines at top level."""
    tree = ast.parse(source)
    functions, constants = [], []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            doc = (ast.get_docstring(node) or "").strip().splitlines()
            functions.append({"name": node.name, "signature": f"{node.name}({ast.unparse(node.args)})",
                              "returns": ast.unparse(node.returns) if node.returns else None,
                              "doc": doc[0] if doc else ""})
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            constants += [t.id for t in targets if isinstance(t, ast.Name) and t.id.isupper()]
    return {"functions": functions, "constants": constants}


def imports_between(sources: dict[str, str]) -> dict[str, dict[str, list[str]]]:
    """For each legacy module: which names each other legacy module imports from it (relative imports)."""
    by_dotted = {_dotted(rel): rel for rel in sources}
    used: dict[str, dict[str, list[str]]] = {rel: {} for rel in sources}
    for rel, source in sources.items():
        package = _dotted(rel).rpartition(".")[0] if PurePosixPath(rel).stem != "__init__" else _dotted(rel)
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.ImportFrom) or node.level == 0:
                continue
            base = package.split(".") if package else []
            base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
            target = ".".join([*base, *(node.module.split(".") if node.module else [])])
            if node.module and target in by_dotted:
                names = [a.name for a in node.names if a.name != "*"]
                used[by_dotted[target]].setdefault(rel, []).extend(names)
            elif not node.module:  # from . import sibling
                for alias in node.names:
                    sibling = ".".join([*base, alias.name])
                    if sibling in by_dotted:
                        used[by_dotted[sibling]].setdefault(rel, []).append("*module*")
    return used


def _entry_rel(project: Project, code_dir: Path) -> str:
    legacy = project.legacy
    assert isinstance(legacy, PythonFunctionSystem)
    spec = importlib.util.find_spec(legacy.module)
    if spec is None or not spec.origin:
        raise PlanError(f"Cannot find the legacy entry module {legacy.module}")
    return Path(spec.origin).resolve().relative_to(code_dir.resolve()).as_posix()


def _check_path(path: str) -> str:
    try:
        return normalize_path(path)
    except CandidateRejected as exc:
        raise PlanError(str(exc)) from exc


def plan_migration(project: Project) -> Plan:
    contract = project.candidate
    layout = {str(item["legacy"]): str(item["modern"]) for item in contract.layout
              if item.get("legacy") and item.get("modern")}
    code_dir = getattr(project.legacy, "code_dir", None)
    if isinstance(project.legacy, PythonFunctionSystem) and code_dir:
        return _plan_modules(project, Path(code_dir), layout)
    if language_of(project.legacy) != "python" and code_dir:
        return _plan_bridged(project, describe(project.legacy), layout)
    return _plan_whole(project, layout)


def _plan_modules(project: Project, code_dir: Path, layout: dict[str, str]) -> Plan:
    contract = project.candidate
    legacy = project.legacy
    assert isinstance(legacy, PythonFunctionSystem)
    sources = {path.relative_to(code_dir).as_posix(): path.read_text(encoding="utf-8")
               for path in legacy.source_files()}
    sources = {rel: src for rel, src in sources.items() if not (PurePosixPath(rel).name == "__init__.py" and _is_trivial(src))}
    entry_rel = _entry_rel(project, code_dir)
    if entry_rel not in sources:
        raise PlanError(f"The legacy entry module {entry_rel} is not under {code_dir}")

    packages = [PurePosixPath(m).parts[0] for m in layout.values() if "/" in m]
    default_pkg = packages[0] if packages else f"{PurePosixPath(contract.filename).stem}_modules"
    modern_of = {rel: (contract.filename if rel == entry_rel else layout.get(rel) or f"{default_pkg}/{rel}")
                 for rel in sources}
    for rel in modern_of:
        modern_of[rel] = _check_path(modern_of[rel])
    if len(set(modern_of.values())) != len(modern_of):
        raise PlanError("Two legacy modules map to the same modern file")

    used_by = imports_between(sources)
    module_map = []
    interfaces: dict[str, dict[str, Any]] = {}
    for rel in sources:
        iface = interface_of(sources[rel])
        imported = sorted({n for names in used_by[rel].values() for n in names if n != "*module*"})
        required = sorted({f["name"] for f in iface["functions"]} | set(iface["constants"]) | set(imported))
        if rel == entry_rel:
            required = [contract.entrypoint]
        interfaces[rel] = {**iface, "imported_by": used_by[rel], "required_names": required}
        module_map.append({"legacy": rel, "modern": modern_of[rel], "module": module_name(modern_of[rel]),
                           "names": required})
    allowed_packages = sorted({module_name(m).split(".")[0] for m in modern_of.values()})
    app = webapp.AppSpec.from_project(project)
    if app is not None:
        _check_path(app.modern)
        if app.modern in modern_of.values():
            raise PlanError(f"The web server module {app.modern} is also a ported engine module")
        module_map.append({"legacy": app.legacy_key, "modern": app.modern, "module": module_name(app.modern),
                           "names": ["handle_request", "serve"]})

    ordered = [rel for rel in layout if rel in sources] + sorted(r for r in sources if r not in layout)
    ordered = [r for r in ordered if r != entry_rel] + [entry_rel]  # the entry module last: it ties the rest together
    ids = {rel: f"T{i}" for i, rel in enumerate(ordered, 1)}

    tasks = []
    for rel in ordered:
        tid = ids[rel]
        iface = interfaces[rel]
        is_entry = rel == entry_rel
        task_contract: dict[str, Any] = {
            "required_names": iface["required_names"],
            "functions": iface["functions"],
            "constants": iface["constants"],
            "imported_by": iface["imported_by"],
            "module_map": module_map,
            "allowed_packages": allowed_packages,
        }
        if is_entry:
            task_contract.update(
                entrypoint=contract.entrypoint,
                signature=contract.signature,
                legacy_entrypoint=legacy.function,
                legacy_params=dict(legacy.params),
                note=(f"{contract.signature} must behave exactly like the legacy {legacy.function} called with "
                      f"{dict(legacy.params) or 'no extra parameters'}."),
            )
        tasks.append(p.Task(
            id=tid,
            title=f"Port {rel} -> {modern_of[rel]}",
            legacy_files=(rel,),
            owned_files=(modern_of[rel],),
            kind="module",
            is_entry=is_entry,
            contract=task_contract,
            legacy_lines=len(sources[rel].splitlines()),
        ))
    assert_disjoint(tasks)
    return Plan(tasks, "module", module_map)


def _plan_bridged(project: Project, code: LegacyCodebase, layout: dict[str, str]) -> Plan:
    """One task per legacy source file of a non-Python system; each keeps its file's interface under Python names."""
    contract = project.candidate
    legacy = project.legacy
    packages = [PurePosixPath(m).parts[0] for m in layout.values() if "/" in m]
    default_pkg = packages[0] if packages else f"{PurePosixPath(contract.filename).stem}_modules"
    # The layout may name a legacy file by its path or, when that is unambiguous, by its file name alone.
    by_name: dict[str, list[str]] = {}
    for rel in code.sources:
        by_name.setdefault(PurePosixPath(rel).name, []).append(rel)
    layout = {(key if key in code.sources else (by_name.get(key) or [key, key])[0]
               if len(by_name.get(key) or []) == 1 else key): modern for key, modern in layout.items()}
    modern_of = {rel: _check_path(contract.filename if rel == code.entry_rel
                                  else layout.get(rel) or f"{default_pkg}/{module_file_name(rel)}")
                 for rel in code.sources}
    if len(set(modern_of.values())) != len(modern_of):
        raise PlanError("Two legacy files map to the same modern file")

    module_map, interfaces = [], {}
    for rel in code.sources:
        names = code.name_map(rel)
        imported_by = {user: sorted({names.get(n, python_name(n)) for n in used})
                       for user, used in code.imported_by[rel].items()}
        functions = code.functions.get(rel, [])
        constants = [python_name(c) for c in code.constants.get(rel, [])]
        required = sorted({f["name"] for f in functions} | set(constants)
                          | {n for used in imported_by.values() for n in used})
        if rel == code.entry_rel:
            required = [contract.entrypoint]
        interfaces[rel] = {"functions": functions, "constants": constants, "imported_by": imported_by,
                           "required_names": required, "name_map": names}
        module_map.append({"legacy": rel, "modern": modern_of[rel], "module": module_name(modern_of[rel]),
                           "names": required})
    allowed_packages = sorted({module_name(m).split(".")[0] for m in modern_of.values()})
    params = dict(getattr(legacy, "params", {}) or {})
    entry_signature = contract.signature
    if params:  # the legacy options become keyword arguments with the legacy defaults
        extra = ", ".join(f"{python_name(k)}={v!r}" for k, v in params.items())
        entry_signature = f"{contract.signature[:-1]}, {extra})" if contract.signature.endswith(")") else contract.signature
    app = webapp.AppSpec.from_project(project)
    if app is not None:
        _check_path(app.modern)
        if app.modern in modern_of.values():
            raise PlanError(f"The web server module {app.modern} is also a ported engine module")
        module_map.append({"legacy": app.legacy_key, "modern": app.modern, "module": module_name(app.modern),
                           "names": ["handle_request", "serve"]})

    ordered = [rel for rel in layout if rel in code.sources] + sorted(r for r in code.sources if r not in layout)
    ordered = [r for r in ordered if r != code.entry_rel] + [code.entry_rel]
    ids = {rel: f"T{i}" for i, rel in enumerate(ordered, 1)}
    tasks = []
    for rel in ordered:
        iface, is_entry = interfaces[rel], rel == code.entry_rel
        task_contract: dict[str, Any] = {
            "language": code.language,
            "required_names": iface["required_names"],
            "functions": [] if is_entry else iface["functions"],
            "constants": iface["constants"],
            "imported_by": iface["imported_by"],
            "name_map": iface["name_map"],
            "module_map": module_map,
            "allowed_packages": allowed_packages,
        }
        if is_entry:
            task_contract.update(
                entrypoint=contract.entrypoint,
                signature=entry_signature,
                legacy_entrypoint=code.entry_function,
                legacy_params=params,
                note=(f"{entry_signature} must behave exactly like the legacy {code.entry_function} called with "
                      f"{params or 'no extra parameters'}"
                      + (" (the legacy options become keyword arguments with those defaults; callers such as the "
                         "web server pass them explicitly, and the verifier checks both ways)" if params else "")
                      + ". Open the database at "
                      "the state path with sqlite3 (using sqlite3.Row for dict-like rows, or call the store module's "
                      "opener if the legacy code does) and pass the connection where the legacy code passes its "
                      "database handle."),
            )
        tasks.append(p.Task(
            id=ids[rel], title=f"Port {rel} -> {modern_of[rel]}", legacy_files=(rel,), owned_files=(modern_of[rel],),
            kind="module", is_entry=is_entry, contract=task_contract,
            legacy_lines=len(code.sources[rel].splitlines()),
        ))
    if app is not None:
        server_lines = len(app.server.read_text(encoding="utf-8").splitlines())
        tasks.append(p.Task(
            id=f"T{len(tasks) + 1}", title=f"Port {app.legacy_key} -> {app.modern} (serves the frontend)",
            legacy_files=(app.legacy_key,), owned_files=(app.modern,), kind="module", is_entry=False,
            contract={"language": code.language, "module_map": module_map, "name_map": {},
                      **webapp.task_contract(app, module_name(contract.filename), contract.entrypoint,
                                             entry_signature, code.entry_function)},
            legacy_lines=server_lines,
        ))
    assert_disjoint(tasks)
    return Plan(tasks, "module", module_map, code.language)


def _plan_whole(project: Project, layout: dict[str, str]) -> Plan:
    contract = project.candidate
    legacy = project.legacy
    code_dir = Path(getattr(legacy, "code_dir", "") or ".")
    legacy_files = [path.relative_to(code_dir).as_posix() for path in legacy.source_files()]
    owned = [_check_path(contract.filename)] + [_check_path(m) for m in layout.values() if m != contract.filename]
    owned = list(dict.fromkeys(owned))
    module_map = [{"legacy": leg, "modern": mod, "module": module_name(mod), "names": []} for leg, mod in layout.items()]
    lines = sum(len(path.read_text(encoding="utf-8").splitlines()) for path in legacy.source_files())
    task = p.Task(
        id="T1",
        title=f"Port the legacy system -> {contract.filename} (+{len(owned) - 1} modules)",
        legacy_files=tuple(legacy_files),
        owned_files=tuple(owned),
        kind="whole",
        is_entry=True,
        contract={
            "required_names": [contract.entrypoint],
            "entrypoint": contract.entrypoint,
            "signature": contract.signature,
            "legacy_entrypoint": getattr(legacy, "method", None) or getattr(legacy, "function", None),
            "legacy_params": dict(getattr(legacy, "params", {}) or {}),
            "module_map": module_map,
            "allowed_packages": sorted({module_name(m).split(".")[0] for m in owned}),
            "note": "The legacy system cannot have single modules swapped out, so this task writes the whole "
                    "candidate and is verified against the legacy system as a whole.",
        },
        legacy_lines=lines,
    )
    return Plan([task], "whole", module_map)


def legacy_sources(project: Any) -> dict[str, str]:
    """Every legacy file a task may port, by its path in the plan."""
    code_dir = getattr(project.legacy, "code_dir", None)
    sources = ({path.relative_to(code_dir).as_posix(): path.read_text(encoding="utf-8")
                for path in project.legacy.source_files()} if code_dir else {})
    app = webapp.AppSpec.from_project(project)
    if app is not None:
        sources[app.legacy_key] = app.server.read_text(encoding="utf-8")
    return sources
