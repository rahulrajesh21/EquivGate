"""What the module checks work on: a task (one legacy module to port) and the critique of a wrong port."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Task:
    """One independent unit of the migration: some legacy files become some modern files."""

    id: str
    title: str
    legacy_files: tuple[str, ...]  # relative to the legacy code dir
    owned_files: tuple[str, ...]  # modern paths only this task may write
    kind: str  # "module": verified by transplanting into the legacy system; "whole": the full candidate
    is_entry: bool
    contract: dict[str, Any]  # names, signatures and the module map the port must honour
    legacy_lines: int = 0


@dataclass
class Critique:
    """What the generator gets back when a module does not behave like the legacy code."""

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
