"""Deterministic stand-ins for the AI generator, so queue/worker/API tests need no LLM."""

from __future__ import annotations

import re
from typing import Any, Callable

from control import queue as q
from control.candidates import CandidateRegistry
from control.verification import replay_latest_candidate
from control.worker import JobContext
from engine.project import load_project
from module_check.webapp import AppSpec
from tests.polyglot_ports import NOTION_PORT
from tests.reference_port import planted


RULE_ID = "POLICY-2026-11-S3"
ENTRY = "modern_notion_engine.py"
STORAGE = "modern_notion/storage_math.py"
# A migration bug that the known cases show: sizes are cut off instead of rounded.
ROUNDING_BUG = {STORAGE: ("if rem > 5 or (rem == 5 and hundredths % 2 != 0):", "if False:")}

_NOTION = load_project("plugins/notion_workspace/project.yaml")
# The whole new app, with the old page beside its server: trash is kept for 15 days, or for 30 as the rule says.
ENGINE_15D: dict[str, str] = {**NOTION_PORT, **AppSpec.from_project(_NOTION).assets()}
ENGINE_30D = planted(ENGINE_15D, {ENTRY: ("TRASH_RETENTION_DAYS = 15", "TRASH_RETENTION_DAYS = 30")})
ENGINE_BUGGY = planted(ENGINE_15D, ROUNDING_BUG)


def one_file(files: dict[str, str]) -> str:
    """The engine's modules as one, for what takes a single file."""
    modules = [path for path in files if path.startswith("modern_notion/")]
    return "\n".join(re.sub(r"^from modern_notion\.\w+ import (\([^)]*\)|.*)$", "", files[path], flags=re.M) for path in [*modules, ENTRY])


def generator(loop1_code: str | dict[str, str] = ENGINE_15D, loop2_code: str | dict[str, str] = ENGINE_30D,
              before_replay: Callable[[JobContext], None] | None = None) -> dict[str, Any]:
    """Job handlers that submit fixed candidates and replay them, like the agent loop would."""

    def loop(code: str | dict[str, str], apply_approved: bool) -> Callable[[JobContext], None]:
        def handler(ctx: JobContext) -> None:
            ctx.progress("Modernize Code", "Fake Generator")
            CandidateRegistry().submit(ctx.run_id, code, source="fake_generator")
            if before_replay:
                before_replay(ctx)
            ctx.progress("Forked Replay Verification", "Deterministic Replay Engine")
            replay_latest_candidate(ctx.run_id, apply_approved)

        return handler

    return {q.LOOP1: loop(loop1_code, False), q.LOOP2: loop(loop2_code, True)}


def certify_run(client: Any, submitter: dict[str, str], approver: dict[str, str], run_id: str | None = None) -> str:
    """Drive a run through the real API + worker path to CERTIFIED (signed certificate issued)."""
    from control.worker import Worker

    body = {"mode": "SHADOW", **({"run_id": run_id} if run_id else {})}
    res = client.post("/api/runs/start", json=body, headers=submitter)
    assert res.status_code == 200, res.text
    run_id = res.json()["run_id"]
    worker = Worker(generator())
    assert worker.run_once()
    ruling = {"run_id": run_id, "rule_id": RULE_ID, "rationale": "Policy 2026-11 Sec 3"}
    res = client.post("/api/compliance/ruling", json=ruling, headers=approver)
    assert res.status_code == 200, res.text
    assert worker.run_once()
    state = client.get(f"/api/runs/{run_id}/status", headers=submitter).json()["meta"]["state"]
    assert state == "CERTIFIED", state
    return run_id


def latest_replay(replays: list[dict[str, Any]], split: str = "train") -> dict[str, Any]:
    return [r for r in replays if r.get("split", "train") == split][-1]
