"""RiverPilotBrain (EQUIVGATE_SWARM_BRAIN=river): a swarm Worker whose files a River Pilot agent writes.

Done when:
  * the first attempt starts a thread in a task folder holding only that task's legacy files and the brief,
    through ``thread new - --cwd ... --json --wait``, and only the task's owned files come back;
  * later attempts continue the same thread with ``thread send``, carrying the Verifier's critique and the
    Worker's previous files on disk;
  * every CLI exit code maps to an attempt failure or a setup error, and a timed-out turn is stopped;
  * a whole swarm run with River Pilot workers (a fake CLI here) reaches the normal gates.

No real River Pilot runs in tests: a small fake CLI script plays the agent.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import mint_persona_token
from engine.project import load_project
from scripts.reset_demo import reset_demo_state
from swarm.brains import BuggyBrain, ReferencePortBrain, WorkerModelError, WorkOrder
from swarm.planner import plan_migration
from swarm.river_pilot import BRIEF_FILE, LEGACY_DIR, RiverPilotBrain, RiverPilotError, _slug
from swarm.runner import default_brain_factory, run_swarm

ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}

FAKE_CLI = textwrap.dedent('''\
    """A stand-in for `river-pilot daemon cli`: logs each call, then plays the agent as FAKE_RP_MODE says."""
    import json, os, shutil, sys
    from pathlib import Path

    args, message = sys.argv[1:], sys.stdin.read()
    log = os.environ["FAKE_RP_LOG"]
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"args": args, "stdin": message}) + "\\n")
    if args[:2] == ["thread", "stop"]:
        sys.exit(0)
    if args[:2] == ["thread", "new"]:
        cwd = args[args.index("--cwd") + 1]
        thread = "t:" + cwd
    else:
        thread = args[2]
        cwd = thread[2:]
    mode = os.environ.get("FAKE_RP_MODE", "solve")
    status = {"threadId": thread, "requestId": "r1", "state": "completed", "outcome": "replied", "reply": "Done."}
    if mode == "down":
        print("River Pilot is not running", file=sys.stderr)
        sys.exit(69)
    if mode == "fail":
        status["outcome"] = "failed"
        status["reply"] = "provider error"
        print(json.dumps(status)); sys.exit(1)
    if mode == "ask":
        status["state"] = "running"
        status["question"] = {"threadId": thread, "id": "q1", "text": "Which rounding mode?"}
        print(json.dumps(status)); sys.exit(2)
    if mode == "timeout":
        status["state"] = "running"
        print(json.dumps(status)); sys.exit(3)
    if mode == "solve":
        # The "agent" copies the answer the test left for this task, plus a stray note nobody collects.
        answer = Path(os.environ["FAKE_RP_SOLUTIONS"]) / Path(cwd).name
        for src in answer.rglob("*"):
            if src.is_file():
                dst = Path(cwd) / src.relative_to(answer)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
        (Path(cwd) / "NOTES.md").write_text("scratch", encoding="utf-8")
    print(json.dumps(status))
''')


@pytest.fixture()
def fake_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    script = tmp_path / "fake_river_pilot.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    paths = {"log": tmp_path / "calls.jsonl", "solutions": tmp_path / "solutions", "work": tmp_path / "work"}
    paths["solutions"].mkdir()
    monkeypatch.setenv("EQUIVGATE_RIVER_PILOT_CMD", f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}")
    monkeypatch.setenv("EQUIVGATE_RIVER_PILOT_WORKDIR", str(paths["work"]))
    monkeypatch.setenv("EQUIVGATE_RIVER_PILOT_TIMEOUT", "120")
    monkeypatch.setenv("FAKE_RP_LOG", str(paths["log"]))
    monkeypatch.setenv("FAKE_RP_SOLUTIONS", str(paths["solutions"]))
    monkeypatch.delenv("EQUIVGATE_RIVER_PILOT_MODEL", raising=False)
    monkeypatch.delenv("EQUIVGATE_RIVER_PILOT_EFFORT", raising=False)
    return paths


def calls(paths: dict[str, Path]) -> list[dict[str, Any]]:
    if not paths["log"].exists():
        return []
    return [json.loads(line) for line in paths["log"].read_text(encoding="utf-8").splitlines()]


def leave_answer(paths: dict[str, Path], task_id: str, files: dict[str, str]) -> None:
    folder = paths["solutions"] / _slug(task_id)
    for rel, code in files.items():
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(code, encoding="utf-8")


def a_module_order() -> WorkOrder:
    project = load_project()
    task = next(t for t in plan_migration(project, 4).tasks if not t.is_entry and t.contract.get("functions"))
    sources = {rel: (project.legacy.code_dir / rel).read_text(encoding="utf-8") for rel in task.legacy_files}
    return WorkOrder(worker=task.worker, task=task, legacy_sources=sources, attempt=1, max_attempts=3)


# --- one attempt ---------------------------------------------------------------------------------------------


def test_first_attempt_starts_a_thread_in_a_task_folder_and_collects_only_owned_files(fake_cli) -> None:
    order = a_module_order()
    answer = ReferencePortBrain().implement(order)
    leave_answer(fake_cli, order.task.id, answer)
    brain = RiverPilotBrain(order.worker, "run-1")

    files = brain.implement(order)

    assert files == answer  # owned files only: the agent's NOTES.md is not collected
    [call] = calls(fake_cli)
    args = call["args"]
    folder = fake_cli["work"] / "run-1" / _slug(order.worker) / _slug(order.task.id)
    assert args[:3] == ["thread", "new", "-"] and args[args.index("--cwd") + 1] == str(folder)
    assert {"--json", "--wait"} <= set(args) and args[args.index("--timeout") + 1] == "120"
    key = args[args.index("--key") + 1]
    assert key == f"equivgate-run-1-{order.worker}-{order.task.id}-{brain.session}-attempt-1"
    # A second brain for the same run, worker, task and attempt (a rule round) must not reuse the key:
    # River Pilot derives the thread id from it and refuses a thread that already exists.
    assert RiverPilotBrain(order.worker, "run-1").session != brain.session
    # The folder holds this task's legacy files and the brief, and the brief says to write files, not call a tool.
    for rel, source in order.legacy_sources.items():
        assert (folder / LEGACY_DIR / rel).read_text(encoding="utf-8") == source
    brief = (folder / BRIEF_FILE).read_text(encoding="utf-8")
    assert brief == call["stdin"] and "write_module" not in brief
    assert "relative to your working folder" in brief and str(list(order.task.owned_files)) in brief
    assert brain.threads == {order.task.id: f"t:{folder}"}


def test_a_retry_continues_the_same_thread_with_the_critique_and_the_previous_files(fake_cli) -> None:
    order = a_module_order()
    answer = ReferencePortBrain().implement(order)
    leave_answer(fake_cli, order.task.id, answer)
    brain = RiverPilotBrain(order.worker, "run-2")
    brain.implement(order)

    previous = {path: code + "# attempt 1\n" for path, code in answer.items()}
    critique = {"function": "item_actual_cash_value", "legacy_behavior": "returns 12.50",
                "observed_divergence": "returns 12.51", "required_fix": "round half down", "evidence": {}}
    retry = WorkOrder(order.worker, order.task, order.legacy_sources, 2, 3, previous, critique)
    folder = fake_cli["work"] / "run-2" / _slug(order.worker) / _slug(order.task.id)

    files = brain.implement(retry)

    first, second = calls(fake_cli)
    thread = first["args"][first["args"].index("--cwd") + 1]
    assert second["args"][:4] == ["thread", "send", f"t:{thread}", "-"]
    assert second["args"][second["args"].index("--key") + 1].endswith("-attempt-2")
    message = second["stdin"]
    assert "The verifier checked your files" in message and "returns 12.51" in message
    assert "### Legacy source" not in message and "### Your last submission" not in message
    assert files == answer  # the fake agent rewrote the files from the previous version on disk
    assert (folder / LEGACY_DIR).is_dir()


def test_previous_files_are_on_disk_before_a_retry(fake_cli, monkeypatch) -> None:
    order = a_module_order()
    leave_answer(fake_cli, order.task.id, ReferencePortBrain().implement(order))
    brain = RiverPilotBrain(order.worker, "run-3")
    brain.implement(order)
    monkeypatch.setenv("FAKE_RP_MODE", "idle")  # replies without touching any file
    previous = {path: "x = 1\n" for path in order.task.owned_files}
    retry = WorkOrder(order.worker, order.task, order.legacy_sources, 2, 3, previous, {"function": "f",
                      "legacy_behavior": "a", "observed_divergence": "b", "required_fix": "c"})
    assert brain.implement(retry) == previous


@pytest.mark.parametrize(("mode", "error", "text"), [
    ("fail", WorkerModelError, "request failed"),
    ("ask", WorkerModelError, "waiting for a person"),
    ("timeout", WorkerModelError, "still working"),
    ("down", RiverPilotError, "not running"),
    ("idle", WorkerModelError, "wrote none of"),
])
def test_each_cli_outcome_is_an_attempt_failure_or_a_setup_error(fake_cli, monkeypatch, mode, error, text) -> None:
    monkeypatch.setenv("FAKE_RP_MODE", mode)
    order = a_module_order()
    with pytest.raises(error, match=text):
        RiverPilotBrain(order.worker, f"run-{mode}").implement(order)
    stops = [c for c in calls(fake_cli) if c["args"][:2] == ["thread", "stop"]]
    assert len(stops) == (1 if mode == "timeout" else 0)


def test_a_failed_first_turn_still_keeps_its_thread_for_the_next_attempt(fake_cli, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_RP_MODE", "fail")
    order = a_module_order()
    brain = RiverPilotBrain(order.worker, "run-keep")
    with pytest.raises(WorkerModelError):
        brain.implement(order)
    assert order.task.id in brain.threads


def test_a_missing_cli_is_a_setup_error(fake_cli, monkeypatch) -> None:
    monkeypatch.setenv("EQUIVGATE_RIVER_PILOT_CMD", "/nonexistent/river-pilot daemon cli")
    order = a_module_order()
    with pytest.raises(RiverPilotError, match="CLI not found"):
        RiverPilotBrain(order.worker, "run-missing").implement(order)


def test_model_and_effort_are_passed_to_new_threads(fake_cli, monkeypatch) -> None:
    monkeypatch.setenv("EQUIVGATE_RIVER_PILOT_MODEL", "kimi")
    monkeypatch.setenv("EQUIVGATE_RIVER_PILOT_EFFORT", "high")
    order = a_module_order()
    leave_answer(fake_cli, order.task.id, ReferencePortBrain().implement(order))
    RiverPilotBrain(order.worker, "run-model").implement(order)
    args = calls(fake_cli)[0]["args"]
    assert args[args.index("--model") + 1] == "kimi" and args[args.index("--effort") + 1] == "high"


def test_settings_are_validated(monkeypatch) -> None:
    monkeypatch.setenv("EQUIVGATE_RIVER_PILOT_TIMEOUT", "soon")
    with pytest.raises(ValueError, match="EQUIVGATE_RIVER_PILOT_TIMEOUT"):
        RiverPilotBrain("Worker-1", "run")
    monkeypatch.setenv("EQUIVGATE_RIVER_PILOT_TIMEOUT", "5")
    assert RiverPilotBrain("Worker-1", "run").timeout == 60.0


def test_river_is_a_swarm_brain_and_keeps_equivgates_own_reviewer(monkeypatch) -> None:
    from swarm.reviewer import default_reviewer_factory

    monkeypatch.setenv("EQUIVGATE_SWARM_BRAIN", "river")
    assert isinstance(default_brain_factory()("Worker-1", "run"), RiverPilotBrain)
    monkeypatch.delenv("EQUIVGATE_SWARM_REVIEWER_BRAIN", raising=False)
    assert default_reviewer_factory() is not None  # an LLM reviewer, not built until a Verifier needs it


# --- a whole swarm run --------------------------------------------------------------------------------------


class AnsweringRiverBrain(RiverPilotBrain):
    """Leaves the fake agent its answer (a reference port with one bug on the first attempt), then runs as usual."""

    def __init__(self, worker: str, run_id: str, solutions: Path, source: Any) -> None:
        super().__init__(worker, run_id)
        self.solutions, self.source = solutions, source

    def implement(self, order: WorkOrder) -> dict[str, str]:
        answer = self.source.implement(order)
        folder = self.solutions / _slug(order.task.id)
        for rel, code in answer.items():
            target = folder / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(code, encoding="utf-8")
        return super().implement(order)


def test_a_swarm_of_river_pilot_workers_reaches_the_normal_gates(fake_cli) -> None:
    reset_demo_state()
    client = TestClient(app)
    res = client.post("/api/runs/start", json={"mode": "SHADOW", "generator": "swarm", "max_workers": 3},
                      headers=ENGINEER)
    assert res.status_code == 200, res.text
    run_id = res.json()["run_id"]
    rounding = {"modern_claims/money.py": ("rounding=ROUND_DOWN)", 'rounding="ROUND_HALF_UP")')}
    buggy = BuggyBrain(ReferencePortBrain(), rounding, bad_attempts=1)  # shared: the bug fires once

    outcome = run_swarm(run_id, max_workers=3,
                        brain_factory=lambda worker, rid: AnsweringRiverBrain(worker, rid, fake_cli["solutions"], buggy))

    assert outcome.ok, outcome.escalated
    assert outcome.replay["migration_bug_count"] == 0 and outcome.replay["db_row_mismatch_count"] == 0
    log = calls(fake_cli)
    news = [c for c in log if c["args"][:2] == ["thread", "new"]]
    sends = [c for c in log if c["args"][:2] == ["thread", "send"]]
    assert len(news) == len(outcome.plan.tasks)  # one thread per task
    assert len(sends) == 1 and "The verifier checked your files" in sends[0]["stdin"]  # the money.py retry
    assert all(os.path.basename(c["args"][c["args"].index("--cwd") + 1]) for c in news)
