"""How a Worker writes code. The Worker role (swarm/agents.py) is the same whichever brain it has.

* LLMWorkerBrain: an Agno agent with one tool, ``write_module``, that may write only the files the
  current task owns. Each worker has its own agent and its own in-memory session, so its history
  holds only its own assignments, critiques and submissions.
* ReferencePortBrain: a mechanical port (relative legacy imports become imports of the modern
  modules, plus an entry point wrapper). No model, so tests and offline demos run the whole swarm
  deterministically. Wrap it with BuggyBrain to rehearse critiques and escalations.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Callable, Protocol

from swarm.planner import _dotted
from swarm.protocol import Task


@dataclass
class WorkOrder:
    worker: str
    task: Task
    legacy_sources: dict[str, str]  # this task's legacy files only
    attempt: int
    max_attempts: int
    previous: dict[str, str] = field(default_factory=dict)  # the last submission ({} on attempt 1)
    critique: dict[str, Any] | None = None
    rules: list[dict[str, Any]] = field(default_factory=list)  # approved rules to apply (a rule round only)


class WorkerBrain(Protocol):
    def implement(self, order: WorkOrder) -> dict[str, str]: ...


# --- deterministic reference port ---------------------------------------------------------------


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


class ReferencePortBrain:
    def implement(self, order: WorkOrder) -> dict[str, str]:
        task = order.task
        if task.kind != "module":
            raise NotImplementedError("The reference port needs a Python legacy system split into modules")
        # Rules whose oracle is "the legacy system run with these parameters" enter through the entry point.
        params: dict[str, Any] = {}
        for rule in order.rules:
            params.update(rule.get("params") or {})
        return {task.owned_files[0]: port_module(task, order.legacy_sources[task.legacy_files[0]], params)}


@dataclass
class BuggyBrain:
    """Test double: plants a bug (a text replacement) in chosen tasks for their first ``bad_attempts`` tries."""

    inner: WorkerBrain
    bugs: dict[str, tuple[str, str]]  # owned file -> (old, new)
    bad_attempts: int = 1
    seen: list[tuple[str, int]] = field(default_factory=list)

    def implement(self, order: WorkOrder) -> dict[str, str]:
        self.seen.append((order.task.id, order.attempt))
        files = self.inner.implement(order)
        if order.attempt <= self.bad_attempts:
            for path, (old, new) in self.bugs.items():
                if path in files:
                    assert old in files[path], f"bug anchor {old!r} not in {path}"
                    files[path] = files[path].replace(old, new, 1)
        return files


# --- LLM worker ------------------------------------------------------------------------------------


def _strip_fences(code: str) -> str:
    stripped = code.strip()
    match = re.match(r"^```(?:python|py)?\s*\n(.*?)\n```$", stripped, flags=re.DOTALL | re.IGNORECASE)
    return (match.group(1) if match else stripped).rstrip() + "\n"


def render_order(order: WorkOrder) -> str:
    task, contract = order.task, order.task.contract
    parts = [f"## Task {task.id} (attempt {order.attempt} of {order.max_attempts}): {task.title}",
             f"You own exactly these files: {list(task.owned_files)}. Write each with write_module(path, python_code)."]
    if task.is_entry:
        parts.append(f"Entry point: {contract['signature']}. {contract.get('note', '')}")
    if contract.get("functions") and not task.is_entry:
        parts.append("Keep this interface (same names, parameters, return types, Decimal scale and exceptions):\n"
                     + "\n".join(f"- {f['signature']}" + (f" -> {f['returns']}" if f.get("returns") else "")
                                 for f in contract["functions"]))
    if contract.get("constants"):
        parts.append(f"Keep these constants with the same values: {contract['constants']}.")
    used = {k: v for k, v in (contract.get("imported_by") or {}).items()}
    if used:
        parts.append(f"Other modules import from this one: {json.dumps(used)}.")
    if contract.get("module_map"):
        naming = ("each keeps its legacy names" if contract.get("language", "python") == "python"
                  else "functions use snake_case and UPPER_CASE constants keep their name, matching each module's interface")
        parts.append(f"Module map (import other modules ONLY by their modern name; {naming}):\n"
                     + "\n".join(f"- legacy {e['legacy']} -> `{e['module']}` ({e['modern']})" for e in contract["module_map"]))
    for rel, source in order.legacy_sources.items():
        parts.append(f"### Legacy source: {rel}\n```\n{source}\n```")
    if order.rules:
        parts.append(
            "## Approved rule change (compliance approved it for this run)\n"
            "Your module was DONE, but the approved rules change what it must do. Change only what the rules need: "
            "the verifier now compares against the legacy system run with the rule parameters below, and everything "
            "else must stay exactly as it is. Apply the rules as defaults; no environment variables or flags.\n"
            + "\n".join(f"- {r['id']}: {r['title']}. {r.get('hint', '')} Parameters: {json.dumps(r.get('params') or {})}"
                        for r in order.rules)
        )
    if order.critique:
        c = order.critique
        parts.append(
            "## The verifier rejected your last submission\n"
            f"- function: {c['function']}\n- legacy behaviour: {c['legacy_behavior']}\n"
            f"- observed divergence: {c['observed_divergence']}\n- required fix: {c['required_fix']}\n"
            f"- evidence: {json.dumps(c.get('evidence') or {}, default=str)[:4000]}"
        )
    if order.previous:
        for path, code in order.previous.items():
            parts.append(f"### Your last submission: {path}\n```python\n{code}\n```")
    return "\n\n".join(parts)


WORKER_INSTRUCTIONS = [
    "You are a worker in a code migration swarm. You port legacy modules to modern Python, one task at a time.",
    "Behaviour must match the legacy code exactly: same outputs, same types, same Decimal scale and rounding, "
    "same exceptions and the same state changes. A verifier replays recorded legacy calls against your functions.",
    "Use the standard library and the modern modules in the task's module map only. Never import legacy code.",
    "Deliver code ONLY by calling write_module(path=..., python_code=...) with the complete module, once per owned "
    "file. Do not paste code in your reply. Reply with one short sentence after writing.",
    "When the verifier sends a critique, fix exactly what it names and keep everything else.",
]


class LLMWorkerBrain:
    def __init__(self, worker: str, run_id: str, model_factory: Callable[[], Any] | None = None) -> None:
        from agno.agent import Agent
        from agno.db.in_memory import InMemoryDb

        from agno_core.agents import get_tokenharbor_model

        self._owned: set[str] = set()
        self._staged: dict[str, str] = {}

        def write_module(path: str, python_code: str) -> str:
            """Write one complete module that your current task owns.

            Args:
                path: the owned file's relative path, e.g. pkg/module.py
                python_code: the complete module source
            """
            if path not in self._owned:
                return json.dumps({"ok": False, "error": f"You may only write {sorted(self._owned)}"})
            code = _strip_fences(python_code)
            try:
                ast.parse(code)
            except SyntaxError as exc:
                return json.dumps({"ok": False, "error": f"Syntax error line {exc.lineno}: {exc.msg}. Fix and retry."})
            self._staged[path] = code
            return json.dumps({"ok": True, "written": path})

        self.session_id = f"swarm-{run_id}-{worker}"
        self.agent = Agent(
            id=f"swarm-{worker.lower()}",
            name=worker,
            role="Ports legacy modules to modern Python for the migration swarm",
            model=(model_factory or get_tokenharbor_model)(),
            db=InMemoryDb(),  # this worker's own history; nothing is shared with other agents
            tools=[write_module],
            instructions=WORKER_INSTRUCTIONS,
            add_history_to_context=True,
            num_history_runs=3,
            tool_call_limit=8,
            markdown=False,
            telemetry=False,
        )

    def implement(self, order: WorkOrder) -> dict[str, str]:
        self._owned = set(order.task.owned_files)
        self._staged = {}
        self.agent.run(render_order(order), session_id=self.session_id)
        missing = [f for f in order.task.owned_files if f not in self._staged and f not in order.previous]
        if missing:
            self.agent.run(f"You have not written {missing}. Call write_module for each now.", session_id=self.session_id)
        return {**{k: v for k, v in order.previous.items() if k in self._owned}, **self._staged}
