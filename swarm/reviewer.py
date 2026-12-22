"""The Verifier's reviewer: a model that reads legacy and modern code side by side and proposes tests.

The deterministic checks (swarm/verifier.py) only see behaviour the training cases reach. A legacy
branch no training case runs is never compared, and the hidden holdout finds it only after the swarm
has finished. The reviewer looks for exactly those gaps, but it never decides anything itself:

  * every suspicion must come with a concrete call (function plus literal arguments);
  * the Verifier makes that call on the legacy function and on the Worker's function in the sandbox;
  * only a call whose results differ becomes a critique (check "review"), with the call as evidence.

A suspicion without a call, or a call whose results match, is posted to the board as a note for
humans and never blocks the task. The reviewer is shown training material only (recorded training
calls and the legacy lines training never ran), never the holdout.

Modes (EQUIVGATE_SWARM_REVIEWER): ``probe`` (default: confirmed divergences are critiques),
``advisory`` (everything is a note) and ``off``.
"""

from __future__ import annotations

import ast
import json
import os
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Protocol

from swarm.protocol import Task, run_usage

REVIEW_MODES = ("off", "advisory", "probe")
MAX_PROPOSALS = 5
MAX_CALLS_PER_PROPOSAL = 3


@dataclass(frozen=True)
class ProposedCall:
    args: tuple[str, ...]  # Python literal expressions, e.g. "Decimal('1.005')" or "{'rcv': '10'}"
    kwargs: tuple[tuple[str, str], ...] = ()

    def render(self, function: str) -> str:
        parts = [*self.args, *(f"{k}={v}" for k, v in self.kwargs)]
        return f"{function}({', '.join(parts)})"


@dataclass(frozen=True)
class Proposal:
    """One suspected difference. With no calls it is only a concern, posted as a note."""

    function: str
    concern: str
    calls: tuple[ProposedCall, ...] = ()


@dataclass
class ReviewRequest:
    task: Task
    attempt: int
    legacy_path: str
    legacy_source: str
    modern_path: str
    modern_source: str
    functions: dict[str, str]  # name -> signature, the functions the Verifier can call
    uncovered: list[tuple[int, str]]  # legacy (line, text) the training cases never ran
    sample_calls: list[str] = field(default_factory=list)  # recorded training calls, as text


class ReviewerBrain(Protocol):
    def review(self, request: ReviewRequest) -> list[Proposal]: ...


ReviewerFactory = Callable[[str, str], ReviewerBrain]  # (verifier name, run id) -> brain


def review_mode() -> str:
    mode = (os.getenv("EQUIVGATE_SWARM_REVIEWER") or "probe").strip().lower()
    if mode not in REVIEW_MODES:
        raise ValueError(f"Unknown EQUIVGATE_SWARM_REVIEWER '{mode}' (expected one of {', '.join(REVIEW_MODES)})")
    return mode


def default_reviewer_factory() -> ReviewerFactory | None:
    """A model reviewer per Verifier, unless the swarm runs without a model (EQUIVGATE_SWARM_BRAIN=reference).

    With River Pilot writing the code (EQUIVGATE_SWARM_BRAIN=river) the reviewer stays EquivGate's own model,
    independent of the agents it checks; set EQUIVGATE_SWARM_REVIEWER=off to run without one."""
    brain = (os.getenv("EQUIVGATE_SWARM_REVIEWER_BRAIN") or os.getenv("EQUIVGATE_SWARM_BRAIN") or "llm").strip().lower()
    if brain == "reference":
        return None
    if brain == "river":
        brain = "llm"
    if brain != "llm":
        raise ValueError(f"Unknown reviewer brain '{brain}' (expected llm or reference)")
    return lambda verifier, run_id: LLMReviewerBrain(verifier, run_id)


# --- arguments ---------------------------------------------------------------------------------------


def parse_value(expr: str) -> Any:
    """A proposed argument: literals, lists, tuples, dicts and Decimal('...') only. Nothing is executed."""

    def ev(node: ast.AST) -> Any:
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, int, float, bool, type(None))):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = ev(node.operand)
            if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
                return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.List):
            return [ev(e) for e in node.elts]
        if isinstance(node, ast.Tuple):
            return tuple(ev(e) for e in node.elts)
        if isinstance(node, ast.Dict) and all(k is not None for k in node.keys):
            return {ev(k): ev(v) for k, v in zip(node.keys, node.values)}  # type: ignore[arg-type]
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Decimal"
                and len(node.args) == 1 and not node.keywords):
            value = ev(node.args[0])
            if isinstance(value, (str, int)) and not isinstance(value, bool):
                try:
                    return Decimal(value)
                except Exception as exc:
                    raise ValueError(f"Decimal({value!r}) is not a number") from exc
        raise ValueError(f"not allowed in a proposed argument: {ast.unparse(node)}")

    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"not a Python expression: {expr!r}") from exc
    return ev(tree.body)


# --- scripted reviewer (tests and demos) -------------------------------------------------------------


@dataclass
class ScriptedReviewer:
    """Returns fixed proposals per modern file, on every attempt. Records what it was shown."""

    proposals: dict[str, list[Proposal]]
    seen: list[ReviewRequest] = field(default_factory=list)

    def review(self, request: ReviewRequest) -> list[Proposal]:
        self.seen.append(request)
        return list(self.proposals.get(request.modern_path, []))


# --- model reviewer ----------------------------------------------------------------------------------


REVIEWER_INSTRUCTIONS = [
    "You review one module of a code migration: a legacy Python module and a worker's modern port of it. "
    "The port must behave exactly like the legacy code: same results, types, Decimal scale and rounding, "
    "same exceptions.",
    "The port already passed every recorded training call and a full replay of the training cases. Look for "
    "behaviour those cases never exercised: the legacy lines listed as never run by training, boundaries "
    "(<= versus <, exact thresholds, zero, negative values, empty collections), clamping, rounding modes, "
    "Decimal scale and exceptions.",
    "For each difference you suspect, call propose_test(function, concern, args, kwargs) with a concrete call "
    "that should give different results. Arguments are Python literals: numbers, strings, True/False/None, "
    "lists, tuples, dicts and Decimal('...'). Use the shapes of the recorded calls you are shown.",
    "If you suspect a difference but cannot express it as a call with literal arguments, call "
    "report_concern(function, concern) instead.",
    f"Propose at most {MAX_PROPOSALS} tests, only for real suspected differences, never style. If you find "
    "nothing, reply 'No concerns.' Your proposals are run against both versions; you do not decide the verdict.",
]


def render_review(request: ReviewRequest) -> str:
    uncovered = "\n".join(f"{ln:>4}: {text}" for ln, text in request.uncovered) or "(none: training ran every line)"
    samples = "\n".join(f"- {s}" for s in request.sample_calls) or "(none recorded)"
    functions = "\n".join(f"- {sig}" for sig in request.functions.values()) or "(none)"
    return "\n\n".join([
        f"## Review: task {request.task.id}, attempt {request.attempt}: {request.legacy_path} -> {request.modern_path}",
        f"Functions you may call in tests:\n{functions}",
        f"### Legacy lines the training cases never ran\n```\n{uncovered}\n```",
        f"### Recorded training calls (argument shapes)\n{samples}",
        f"### Legacy source: {request.legacy_path}\n```python\n{request.legacy_source}\n```",
        f"### Worker's port: {request.modern_path}\n```python\n{request.modern_source}\n```",
    ])


class LLMReviewerBrain:
    """One Agno agent per Verifier, with its own in-memory session (no other agent's context)."""

    def __init__(self, verifier: str, run_id: str, model_factory: Callable[[], Any] | None = None) -> None:
        from agno.agent import Agent
        from agno.db.in_memory import InMemoryDb

        from swarm.brains import _worker_model  # same provider and timeout as the workers

        self._functions: dict[str, str] = {}
        self._proposals: list[Proposal] = []

        def propose_test(function: str, concern: str, args: list[str], kwargs: dict[str, str] | None = None) -> str:
            """Propose a call whose result you expect to differ between the legacy and modern versions.

            Args:
                function: a function of the module under review
                concern: one sentence: what you expect to differ and why
                args: positional arguments, each a Python literal expression, e.g. "Decimal('1.005')"
                kwargs: keyword arguments, name -> Python literal expression
            """
            if function not in self._functions:
                return json.dumps({"ok": False, "error": f"Call one of {sorted(self._functions)}"})
            if len(self._proposals) >= MAX_PROPOSALS:
                return json.dumps({"ok": False, "error": f"At most {MAX_PROPOSALS} proposals"})
            try:
                for expr in [*args, *(kwargs or {}).values()]:
                    parse_value(expr)
            except ValueError as exc:
                return json.dumps({"ok": False, "error": f"{exc}. Use literals and Decimal('...') only."})
            call = ProposedCall(tuple(args), tuple(sorted((kwargs or {}).items())))
            self._proposals.append(Proposal(function, concern.strip(), (call,)))
            return json.dumps({"ok": True, "queued": call.render(function)})

        def report_concern(function: str, concern: str) -> str:
            """Report a suspected difference you cannot turn into a call with literal arguments.

            Args:
                function: the function concerned
                concern: one sentence: what you expect to differ and why
            """
            if len(self._proposals) >= MAX_PROPOSALS:
                return json.dumps({"ok": False, "error": f"At most {MAX_PROPOSALS} proposals"})
            self._proposals.append(Proposal(function, concern.strip()))
            return json.dumps({"ok": True})

        self.session_id = f"swarm-{run_id}-{verifier}-reviewer"
        self.agent = Agent(
            id=f"swarm-{verifier.lower()}-reviewer",
            name=f"{verifier} reviewer",
            role="Finds behaviour differences between legacy modules and their ports, as concrete tests",
            model=(model_factory or _worker_model)(),
            db=InMemoryDb(),
            tools=[propose_test, report_concern],
            instructions=REVIEWER_INSTRUCTIONS,
            add_history_to_context=False,  # each review stands alone: the module and its evidence
            tool_call_limit=MAX_PROPOSALS + 3,
            markdown=False,
            telemetry=False,
        )

    def review(self, request: ReviewRequest) -> list[Proposal]:
        self._functions = dict(request.functions)
        self._proposals = []
        from agno_core.agents import model_slot

        with model_slot():
            response = self.agent.run(render_review(request), session_id=self.session_id)
        self.last_usage = run_usage(response)
        return list(self._proposals)
