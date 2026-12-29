"""Stand-in for River Pilot: a correct port of the project, with bugs planted on request. No model is involved.

That of a Python legacy system is mechanical: relative legacy imports become imports of the modern modules, plus an entry
point wrapper. That of the notion sample is tests/polyglot_ports.py."""

from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import Any

from engine.project import Project, load_project
from module_check.planner import _dotted, legacy_sources, plan_migration
from module_check.tasks import Task
from tests.polyglot_ports import NOTION_PORT

Bugs = dict[str, tuple[str, str]]  # modern file -> (old text, new text)


def _resolve_relative(rel: str, level: int, module: str | None) -> str:
    pure = PurePosixPath(rel)
    package = _dotted(rel) if pure.stem == "__init__" else _dotted(rel).rpartition(".")[0]
    base = package.split(".") if package else []
    if level > 1:
        base = base[: len(base) - (level - 1)]
    return ".".join([*base, *(module.split(".") if module else [])])


def port_module(task: Task, source: str, rule_params: dict[str, Any] | None = None) -> str:
    """Rewrite one legacy module's relative imports to the modern module names of the task's map."""
    modern = {_dotted(e["legacy"]): e["module"] for e in task.contract.get("module_map", [])}
    rel = task.legacy_files[0]
    lines = source.splitlines(keepends=True)
    tree = ast.parse(source)
    edits: list[tuple[int, int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.level == 0:
            continue
        target = _resolve_relative(rel, node.level, node.module)
        indent = " " * node.col_offset
        if node.module and target in modern:
            new = ast.unparse(ast.ImportFrom(module=modern[target], names=node.names, level=0))
        elif not node.module:
            parts = [ast.unparse(ast.Import(names=[ast.alias(name=modern[".".join(filter(None, [target, a.name]))],
                                                             asname=a.asname or a.name)]))
                     for a in node.names]
            new = "\n".join(parts)
        else:
            raise ValueError(f"{rel} imports {target}, which is not in the module map")
        edits.append((node.lineno, node.end_lineno or node.lineno, "\n".join(indent + ln for ln in new.splitlines()) + "\n"))
    for start, end, text in sorted(edits, reverse=True):
        lines[start - 1:end] = [text]
    ported = "".join(lines)
    if task.is_entry:
        params = {**(task.contract.get("legacy_params") or {}), **(rule_params or {})}
        ported += (
            f"\n\ndef {task.contract['entrypoint']}(case, state_path):\n"
            f"    return {task.contract['legacy_entrypoint']}(case, state_path, **{params!r})\n"
        )
    return ported


def planted(files: dict[str, str], bugs: Bugs) -> dict[str, str]:
    """The same files with a text replacement in some of them."""
    out = dict(files)
    for path, (old, new) in bugs.items():
        if path in out:
            assert old in out[path], f"bug anchor {old!r} not in {path}"
            out[path] = out[path].replace(old, new, 1)
    return out


def reference_port(project: Project | None = None, params: dict[str, Any] | None = None,
                   bugs: Bugs | None = None) -> dict[str, dict[str, str]]:
    """Every task's files, by task id. ``params``: the approved rules' parameters."""
    project = project or load_project()
    tasks = plan_migration(project).tasks
    if project.id == "notion-workspace":
        rule = {"modern_notion_engine.py": ("TRASH_RETENTION_DAYS = 15", f"TRASH_RETENTION_DAYS = {params['trash_retention_days']}")} if params else {}
        files = planted(planted(NOTION_PORT, rule), bugs or {})
        return {task.id: {path: files[path] for path in task.owned_files} for task in tasks}
    sources = legacy_sources(project)
    return {task.id: planted({task.owned_files[0]: port_module(task, sources[task.legacy_files[0]], params)}, bugs or {})
            for task in tasks}


def merged(by_task: dict[str, dict[str, str]]) -> dict[str, str]:
    return {path: code for files in by_task.values() for path, code in files.items()}
