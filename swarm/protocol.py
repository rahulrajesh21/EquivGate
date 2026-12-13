"""The swarm's shared vocabulary: agent names, task states, tasks, critiques and delivered messages."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

COORDINATOR = "Coordinator"
BOARD = "Board"  # the board itself, when it refuses a post
WORKER_PREFIX = "Worker"
VERIFIER_PREFIX = "Verifier"
DEFAULT_MAX_WORKERS = 4
HARD_MAX_WORKERS = 8
MAX_ATTEMPTS = 3  # Worker -> Verifier revision loops per task before the task is escalated

MENTION = re.compile(r"@((?:Coordinator)|(?:Worker|Verifier)-\d+)\b")

# Task states. A task moves ASSIGNED -> IN_REVIEW -> (REVISION_REQUESTED -> IN_REVIEW)* -> DONE | ESCALATED.
ASSIGNED = "ASSIGNED"
IN_REVIEW = "IN_REVIEW"
REVISION_REQUESTED = "REVISION_REQUESTED"
DONE = "DONE"
ESCALATED = "ESCALATED"
TERMINAL = {DONE, ESCALATED}
TASK_STATES = [ASSIGNED, IN_REVIEW, REVISION_REQUESTED, DONE, ESCALATED]


def worker_name(n: int) -> str:
    return f"{WORKER_PREFIX}-{n}"


def verifier_name(n: int) -> str:
    return f"{VERIFIER_PREFIX}-{n}"


def paired_verifier(worker_index: int) -> int:
    """One Verifier per two Workers: Workers 1-2 -> Verifier-1, 3-4 -> Verifier-2, ..."""
    return (worker_index + 1) // 2


def mentions_in(text: str) -> list[str]:
    seen: list[str] = []
    for name in MENTION.findall(text or ""):
        if name not in seen:
            seen.append(name)
    return seen


@dataclass(frozen=True)
class Task:
    """One independent unit of the migration: some legacy files become some modern files, owned by one worker."""

    id: str
    title: str
    legacy_files: tuple[str, ...]  # relative to the legacy code dir
    owned_files: tuple[str, ...]  # modern paths only this task may write
    kind: str  # "module": verified by transplanting into the legacy system; "whole": the full candidate
    is_entry: bool
    contract: dict[str, Any]  # names, signatures and the module map the worker must honour
    worker: str
    verifier: str
    legacy_lines: int = 0

    def to_payload(self) -> dict[str, Any]:
        out = asdict(self)
        out["legacy_files"] = list(self.legacy_files)
        out["owned_files"] = list(self.owned_files)
        return out

    @classmethod
    def from_payload(cls, data: dict[str, Any]) -> "Task":
        return cls(**{**data, "legacy_files": tuple(data["legacy_files"]), "owned_files": tuple(data["owned_files"])})


@dataclass
class Critique:
    """What a Verifier sends back to a Worker when its module does not behave like the legacy code."""

    task_id: str
    attempt: int
    function: str
    legacy_behavior: str
    observed_divergence: str
    required_fix: str
    check: str  # which layer found it: static | probe | replay
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Envelope:
    """Everything an agent ever receives: one message that tagged it, and that message's payload."""

    message_id: int
    sender: str
    text: str
    status: str | None
    task_id: str | None
    payload: dict[str, Any]


def run_usage(response: Any) -> dict[str, Any]:
    """Token counts (and cost, when the gateway reports one) of one agent run, for the board's cost view."""
    metrics = getattr(response, "metrics", None)
    cost = getattr(metrics, "cost", None)
    return {"model_calls": 1, "input_tokens": int(getattr(metrics, "input_tokens", 0) or 0),
            "output_tokens": int(getattr(metrics, "output_tokens", 0) or 0),
            "cost": float(cost) if cost is not None else None}


def add_usage(total: dict[str, Any], more: dict[str, Any]) -> dict[str, Any]:
    out = dict(total)
    for key in ("model_calls", "input_tokens", "output_tokens"):
        out[key] = int(out.get(key) or 0) + int(more.get(key) or 0)
    costs = [c for c in (total.get("cost"), more.get("cost")) if c is not None]
    out["cost"] = round(sum(costs), 6) if costs else None
    return out
