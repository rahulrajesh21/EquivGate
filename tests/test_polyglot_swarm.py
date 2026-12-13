"""Cross-language (Java and Node.js -> modular Python) swarm verification, Loop 1 & Loop 2 tests."""

from __future__ import annotations

import json
import shutil
import urllib.request
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import mint_persona_token
from control import queue as q, runs as rs
from control.candidates import CandidateRegistry
from control.runs import RunStore
from control.worker import Worker
from engine.project import load_project
from scripts.reset_demo import reset_demo_state
from swarm import polyglot as pg, protocol as p, smoke, webapp
from swarm.board import read_board
from swarm.brains import BuggyBrain, WorkOrder
from swarm.planner import plan_migration
from swarm.runner import run_rule_round, run_swarm
from swarm.verifier import ModuleVerifier
from tests.polyglot_ports import LOAN_PORT, NOTION_PORT

ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}
SECOND = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='release-approver')}"}


class PortBrain:
    """Deterministic WorkerBrain backed by a hand-written Python module map (plus optional rule edits)."""

    def __init__(self, files: dict[str, str], rule_edits: dict[str, tuple[str, str]] | None = None) -> None:
        self.files = files
        self.rule_edits = rule_edits or {}

    def implement(self, order: WorkOrder) -> dict[str, str]:
        path = order.task.owned_files[0]
        code = self.files[path]
        if order.rules and path in self.rule_edits:
            old, new = self.rule_edits[path]
            assert old in code, f"rule anchor {old!r} missing in {path}"
            code = code.replace(old, new, 1)
        return {path: code}


def _port_factory(files: dict[str, str], rule_edits: dict[str, tuple[str, str]] | None = None):
    return lambda worker, run_id: PortBrain(files, rule_edits)


def _buggy_factory(files: dict[str, str], bugs: dict[str, tuple[str, str]], bad_attempts: int = 1):
    return lambda worker, run_id: BuggyBrain(PortBrain(files), bugs, bad_attempts)


# --- polyglot unit tests --------------------------------------------------------------------------------


def test_polyglot_names_and_cross_language_value_normalization() -> None:
    assert pg.python_name("declineReason") == "decline_reason"
    assert pg.python_name("aprBps") == "apr_bps"
    assert pg.python_name("DEFAULT_MIN_CREDIT_SCORE") == "DEFAULT_MIN_CREDIT_SCORE"
    assert pg.python_name("class") == "_class"
    assert pg.module_file_name("com/equivgate/loans/LoanLedger.java") == "loan_ledger.py"
    assert pg.module_file_name("storage_math.js") == "storage_math.py"

    # Decimal scale is preserved, integral JS floats become ints, tuples/lists unify, dicts sort canonically.
    assert pg.canon(pg.tag(Decimal("0.00"))) != pg.canon(pg.tag(Decimal("0")))
    assert pg.normalize({"__decimal__": "0.00"}) == {"__decimal__": "0.00"}
    assert pg.normalize({"__float__": "3.0"}) == 3
    assert pg.tag(3.0) == 3
    assert pg.normalize({"__float__": "1.25"}) == pg.tag(1.25)
    assert pg.normalize({"__tuple__": [1, {"__float__": "2.0"}]}) == [1, 2]
    assert pg.normalize({"b": 1, "a": 2}) == {"__dict__": [["a", 2], ["b", 1]]}
    assert pg.normalize({"__state__": "SqliteClient"}) == {"__state__": ""}
    assert pg.normalize({"__state__": "DatabaseSync"}) == {"__state__": ""}


# --- Java loan_origination bridged swarm ----------------------------------------------------------------


def test_java_loan_verifier_catches_constant_row_and_entry_bugs_and_passes_clean_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/loan_origination/project.yaml")
    project = load_project()
    plan = plan_migration(project, max_workers=4)
    cases = project.inputs.cases("train")

    mv = ModuleVerifier(project, plan, cases, project.baseline_path, tmp_path / "mv")
    ref = mv.prepare()
    assert ref["language"] == "java" and ref["cases"] == 40
    assert ref["probes"] > 300 and ref["stateful_probes"] > 50 and ref["entry_cases"] == 40

    # All 7 tasks pass cleanly on LOAN_PORT.
    for task in plan.tasks:
        path = task.owned_files[0]
        verdict = mv.verify(task, {path: LOAN_PORT[path]}, 1)
        assert verdict.ok, f"{path} failed: {verdict.critique}"

    # 1. Constant scale bug (ZERO = Decimal("0") instead of Decimal("0.00")) is caught.
    money_task = next(t for t in plan.tasks if t.owned_files == ("modern_loans/money.py",))
    bad_zero = LOAN_PORT["modern_loans/money.py"].replace('Decimal("0.00")', 'Decimal("0")', 1)
    v_const = mv.verify(money_task, {"modern_loans/money.py": bad_zero}, 1)
    assert not v_const.ok and v_const.critique is not None
    assert v_const.critique.function == "ZERO" and v_const.critique.check == "probe"

    # 2. Stateful DB row bug in LoanLedger is caught with table + row diff evidence.
    ledger_task = next(t for t in plan.tasks if t.owned_files == ("modern_loans/ledger.py",))
    bad_ledger = LOAN_PORT["modern_loans/ledger.py"].replace('int(account["loans_count"]) + 1', 'int(account["loans_count"]) + 2', 1)
    v_rows = mv.verify(ledger_task, {"modern_loans/ledger.py": bad_ledger}, 1)
    assert not v_rows.ok and v_rows.critique is not None
    assert v_rows.critique.check == "probe" and v_rows.critique.function == "update_account"
    assert v_rows.critique.evidence.get("table") == "borrower_accounts"

    # 3. Entry-point divergence (stub_miss) is caught without any other module present.
    entry_task = next(t for t in plan.tasks if t.is_entry)
    bad_entry = LOAN_PORT["modern_loan_engine.py"].replace("apr_bps(credit_score, term_months, tier)",
                                                          "apr_bps(credit_score, term_months + 12, tier)", 1)
    v_entry = mv.verify(entry_task, {"modern_loan_engine.py": bad_entry}, 1)
    assert not v_entry.ok and v_entry.critique is not None
    assert v_entry.critique.check == "replay" and "apr_bps" in v_entry.critique.observed_divergence

    # 4. Training never hits a half-cent fee, so ROUND_HALF_UP passes deterministic training checks (holdout catches it).
    pricing_task = next(t for t in plan.tasks if t.owned_files == ("modern_loans/pricing.py",))
    half_up_pricing = LOAN_PORT["modern_loans/pricing.py"].replace("ROUND_HALF_EVEN", "ROUND_HALF_UP")
    assert mv.verify(pricing_task, {"modern_loans/pricing.py": half_up_pricing}, 1).ok


def test_java_loan_swarm_certifies_and_releases_through_loop1_and_loop2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/loan_origination/project.yaml")
    reset_demo_state()
    client = TestClient(app)

    run_id = client.post("/api/runs/start", json={"mode": "SHADOW", "generator": "swarm", "max_workers": 4},
                         headers=ENGINEER).json()["run_id"]
    worker = Worker({
        q.LOOP1: lambda ctx: run_swarm(ctx.run_id, brain_factory=_buggy_factory(
            LOAN_PORT, {"modern_loans/money.py": ('Decimal("0.00")', 'Decimal("0")')}, bad_attempts=1)),
        q.LOOP2: lambda ctx: run_rule_round(ctx.run_id, brain_factory=_port_factory(
            LOAN_PORT, {"modern_loan_engine.py": ("MIN_CREDIT_SCORE = 680", "MIN_CREDIT_SCORE = 640")})),
    })

    # Loop 1: critique on ZERO constant is fixed on attempt 2, all 7 modules merge -> AWAITING_APPROVAL.
    assert worker.run_once()
    assert RunStore().get(run_id)["state"] == rs.AWAITING_APPROVAL, RunStore().get(run_id)["error"]
    first = CandidateRegistry().latest(run_id)
    assert first["source"] == "swarm" and first["file_count"] == 7

    board = read_board(run_id)
    ref_msg = next(m for m in board if m["kind"] == "reference")
    assert "None" not in ref_msg["text"]
    verdicts = [m for m in board if m["kind"] == "verdict"]
    assert all("None" not in m["text"] for m in verdicts)
    critiques = [m for m in board if m["status"] == p.REVISION_REQUESTED]
    assert len(critiques) == 1 and critiques[0]["payload"]["critique"]["function"] == "ZERO"
    loop1_last = board[-1]["id"]

    # Compliance officer approves FCAD-2026-09-S2.1 -> Loop 2 reopens only modern_loan_engine.py.
    res = client.post("/api/compliance/ruling", json={"run_id": run_id, "rule_id": "FCAD-2026-09-S2.1", "rationale": "ok"},
                      headers=OFFICER)
    assert res.status_code == 200, res.text
    assert worker.run_once()
    assert RunStore().get(run_id)["state"] == rs.CERTIFIED, RunStore().get(run_id)["error"]

    rule_round = [m for m in read_board(run_id) if m["id"] > loop1_last]
    triage = {m["task_id"]: m["payload"]["affected"] for m in rule_round if m["kind"] == "triage"}
    plan = plan_migration(load_project(), 4)
    entry = next(t for t in plan.tasks if t.is_entry)
    assert triage == {t.id: t.id == entry.id for t in plan.tasks}

    second = CandidateRegistry().latest(run_id)
    before, after = (CandidateRegistry().files(c["sha256"]) for c in (first, second))
    assert sorted(path for path in after if after[path] != before.get(path)) == ["modern_loan_engine.py"]

    cert = client.get(f"/api/certificate/{run_id}", headers=ENGINEER).json()
    assert cert["verification"]["ok"] is True
    assert client.post("/api/cutover/commit", json={"run_id": run_id, "mode": "SHADOW", "certificate_summary": "loan"},
                       headers=OFFICER).status_code == 200
    assert client.post(f"/api/releases/{run_id}/approve", headers=SECOND).status_code == 200
    assert client.post("/api/cutover/commit", json={"run_id": run_id, "mode": "PRODUCTION", "certificate_summary": "loan"},
                       headers=OFFICER).status_code == 200
    assert RunStore().get(run_id)["state"] == rs.RELEASED


# --- Node.js notion_workspace bridged swarm -------------------------------------------------------------


def test_notion_node_verifier_catches_constant_row_and_entry_bugs_and_passes_clean_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/notion_workspace/project.yaml")
    project = load_project()
    plan = plan_migration(project, max_workers=4)
    cases = project.inputs.cases("train")

    mv = ModuleVerifier(project, plan, cases, project.baseline_path, tmp_path / "mv")
    ref = mv.prepare()
    assert ref["language"] == "javascript" and ref["cases"] == 40
    assert ref["probes"] > 200 and ref["stateful_probes"] > 100 and ref["entry_cases"] == 40
    assert ref["web_requests"] == 25 and ref["web_engine_calls"] >= 10

    # 7 tasks: one per engine file, plus the web server that serves the frontend.
    app_task = plan.tasks[-1]
    assert app_task.owned_files == ("modern_notion_app.py",) and app_task.legacy_files == ("server.js",)
    assert app_task.contract["app"]["assets"] == ["web/app.js", "web/index.html", "web/styles.css"]

    # All 7 tasks pass cleanly on NOTION_PORT.
    for task in plan.tasks:
        path = task.owned_files[0]
        verdict = mv.verify(task, {path: NOTION_PORT[path]}, 1)
        assert verdict.ok, f"{path} failed: {verdict.critique}"

    # 1. Dict constant bug in permissions.py is caught.
    perms_task = next(t for t in plan.tasks if t.owned_files == ("modern_notion/permissions.py",))
    bad_perms = NOTION_PORT["modern_notion/permissions.py"].replace('"OWNER": 4', '"OWNER": 5', 1)
    v_const = mv.verify(perms_task, {"modern_notion/permissions.py": bad_perms}, 1)
    assert not v_const.ok and v_const.critique is not None
    assert v_const.critique.function == "ROLE_RANK" and v_const.critique.check == "probe"

    # 2. Stateful DB row bug in page_store.py is caught with table + row diff evidence.
    store_task = next(t for t in plan.tasks if t.owned_files == ("modern_notion/page_store.py",))
    bad_store = NOTION_PORT["modern_notion/page_store.py"].replace(
        "(is_trashed, days_in_trash, is_locked, public_access, block_count, revision, page_id)",
        "(is_trashed, days_in_trash, is_locked, public_access, block_count + 1, revision, page_id)",
        1,
    )
    v_rows = mv.verify(store_task, {"modern_notion/page_store.py": bad_store}, 1)
    assert not v_rows.ok and v_rows.critique is not None
    assert v_rows.critique.check == "probe" and v_rows.critique.function == "update_page_state"
    assert v_rows.critique.evidence.get("table") == "pages"

    # 3. Entry-point divergence (stub_miss) is caught without any other module present.
    entry_task = next(t for t in plan.tasks if t.is_entry)
    bad_entry = NOTION_PORT["modern_notion_engine.py"].replace("round_half_even_kb(content_bytes)",
                                                              "round_half_even_kb(content_bytes + 10)", 1)
    v_entry = mv.verify(entry_task, {"modern_notion_engine.py": bad_entry}, 1)
    assert not v_entry.ok and v_entry.critique is not None
    assert v_entry.critique.check == "replay" and "round_half_even_kb" in v_entry.critique.observed_divergence

    # 4. The web server: a missing charset, a dropped option and an unsaved block are each caught.
    app_src = NOTION_PORT["modern_notion_app.py"]
    for old, new, expect in [
        ('".css": "text/css; charset=utf-8"', '".css": "text/css"', "text/css"),
        ("trash_retention_days=retention_days)", "trash_retention_days=15)", "keyword arguments"),
        ('str(b.get("content") or "")', '""', ".snapshot.blocks"),
    ]:
        v_app = mv.verify(app_task, {"modern_notion_app.py": app_src.replace(old, new, 1)}, 1)
        assert not v_app.ok and v_app.critique is not None and v_app.critique.function == "handle_request"
        assert expect in v_app.critique.observed_divergence, v_app.critique

    # 5. The entry point must honour the options the web server passes (retention picked in the browser).
    ignores_option = NOTION_PORT["modern_notion_engine.py"].replace(
        "evaluate_restore(page, retention_days)", "evaluate_restore(page, TRASH_RETENTION_DAYS)", 1)
    v_opt = mv.verify(entry_task, {"modern_notion_engine.py": ignores_option}, 1)
    assert not v_opt.ok and v_opt.critique is not None
    assert v_opt.critique.evidence.get("keyword_arguments") == {"trash_retention_days": 30}

    # 6. Training never lands on .xx5 KB, so HALF_UP passes deterministic training checks (holdout catches it).
    math_task = next(t for t in plan.tasks if t.owned_files == ("modern_notion/storage_math.py",))
    half_up_math = NOTION_PORT["modern_notion/storage_math.py"].replace(
        "if rem > 5 or (rem == 5 and hundredths % 2 != 0):", "if rem >= 5:", 1
    )
    assert mv.verify(math_task, {"modern_notion/storage_math.py": half_up_math}, 1).ok


def test_notion_node_swarm_certifies_and_releases_through_loop1_and_loop2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/notion_workspace/project.yaml")
    reset_demo_state()
    client = TestClient(app)

    run_id = client.post("/api/runs/start", json={"mode": "SHADOW", "generator": "swarm", "max_workers": 4},
                         headers=ENGINEER).json()["run_id"]
    worker = Worker({
        q.LOOP1: lambda ctx: run_swarm(ctx.run_id, brain_factory=_buggy_factory(
            NOTION_PORT, {"modern_notion/quota.py": ("FREE_BLOCK_LIMIT = 1000", "FREE_BLOCK_LIMIT = 999")},
            bad_attempts=1)),
        q.LOOP2: lambda ctx: run_rule_round(ctx.run_id, brain_factory=_port_factory(
            NOTION_PORT, {"modern_notion_engine.py": ("TRASH_RETENTION_DAYS = 15", "TRASH_RETENTION_DAYS = 30")})),
    })

    # Loop 1: critique on FREE_BLOCK_LIMIT is fixed on attempt 2, all 7 modules merge with the frontend
    # -> AWAITING_APPROVAL.
    assert worker.run_once()
    assert RunStore().get(run_id)["state"] == rs.AWAITING_APPROVAL, RunStore().get(run_id)["error"]
    first = CandidateRegistry().latest(run_id)
    assert first["source"] == "swarm" and first["file_count"] == 10
    workspace = CandidateRegistry().workspace_root / run_id
    assert (workspace / "modern_notion_app.py").is_file()
    assert (workspace / "web" / "index.html").read_text(encoding="utf-8") == (
        Path("plugins/notion_workspace/legacy/web/index.html").read_text(encoding="utf-8"))

    board = read_board(run_id)
    ref_msg = next(m for m in board if m["kind"] == "reference")
    assert "None" not in ref_msg["text"]
    verdicts = [m for m in board if m["kind"] == "verdict"]
    assert all("None" not in m["text"] for m in verdicts)
    critiques = [m for m in board if m["status"] == p.REVISION_REQUESTED]
    assert len(critiques) == 1 and critiques[0]["payload"]["critique"]["function"] == "FREE_BLOCK_LIMIT"
    loop1_last = board[-1]["id"]

    # Cost and time per attempt, recorded legacy calls for the side-by-side view, the (disabled) smoke check.
    submissions = [m for m in board if m["kind"] == "submission"]
    assert len(submissions) == 8 and all(m["payload"]["usage"]["seconds"] >= 0 for m in submissions)
    assert all(m["payload"]["usage"]["seconds"] >= 0 for m in verdicts + critiques)
    samples = ref_msg["payload"]["samples"]
    assert sorted(samples) == ["page_store.js", "permissions.js", "quota.js", "retention.js", "storage_math.js"]
    assert any(s["call"].startswith("normalize_role(") for s in samples["permissions.js"])
    smoke_msg = next(m for m in board if m["kind"] == "smoke")
    assert smoke_msg["payload"]["smoke"]["status"] == "skipped" and "skipped" in smoke_msg["text"]

    # The migrated app runs from the workspace next to the legacy one, each on its own database copy.
    app_info = client.get(f"/api/workspace/{run_id}/app", headers=ENGINEER).json()
    assert app_info["available"] is True and app_info["launch"] is None
    launch = client.post(f"/api/workspace/{run_id}/app/start", headers=ENGINEER).json()["launch"]
    try:
        for side in ("modern", "legacy"):
            with urllib.request.urlopen(launch[side]["url"] + "api/workspace", timeout=10) as res:
                assert json.loads(res.read())["pages"]
        assert client.get(f"/api/workspace/{run_id}/app", headers=ENGINEER).json()["launch"]["running"] is True
    finally:
        assert client.post(f"/api/workspace/{run_id}/app/stop", headers=ENGINEER).json() == {"stopped": True}

    # Compliance officer approves POLICY-2026-11-S3 -> Loop 2 reopens only modern_notion_engine.py.
    res = client.post("/api/compliance/ruling", json={"run_id": run_id, "rule_id": "POLICY-2026-11-S3", "rationale": "ok"},
                      headers=OFFICER)
    assert res.status_code == 200, res.text
    assert worker.run_once()
    assert RunStore().get(run_id)["state"] == rs.CERTIFIED, RunStore().get(run_id)["error"]

    rule_round = [m for m in read_board(run_id) if m["id"] > loop1_last]
    triage = {m["task_id"]: m["payload"]["affected"] for m in rule_round if m["kind"] == "triage"}
    plan = plan_migration(load_project(), 4)
    entry = next(t for t in plan.tasks if t.is_entry)
    assert triage == {t.id: t.id == entry.id for t in plan.tasks}

    second = CandidateRegistry().latest(run_id)
    before, after = (CandidateRegistry().files(c["sha256"]) for c in (first, second))
    assert sorted(path for path in after if after[path] != before.get(path)) == ["modern_notion_engine.py"]

    cert = client.get(f"/api/certificate/{run_id}", headers=ENGINEER).json()
    assert cert["verification"]["ok"] is True
    assert client.post("/api/cutover/commit", json={"run_id": run_id, "mode": "SHADOW", "certificate_summary": "notion"},
                       headers=OFFICER).status_code == 200
    assert client.post(f"/api/releases/{run_id}/approve", headers=SECOND).status_code == 200
    assert client.post("/api/cutover/commit", json={"run_id": run_id, "mode": "PRODUCTION", "certificate_summary": "notion"},
                       headers=OFFICER).status_code == 200
    assert RunStore().get(run_id)["state"] == rs.RELEASED


def test_notion_holdout_catches_half_up_kb_trap_after_swarm_passes_training(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/notion_workspace/project.yaml")
    reset_demo_state()
    client = TestClient(app)

    run_id = client.post("/api/runs/start", json={"mode": "SHADOW", "generator": "swarm", "max_workers": 4},
                         headers=ENGINEER).json()["run_id"]
    buggy_port = {
        **NOTION_PORT,
        "modern_notion/storage_math.py": NOTION_PORT["modern_notion/storage_math.py"].replace(
            "if rem > 5 or (rem == 5 and hundredths % 2 != 0):", "if rem >= 5:", 1
        ),
    }
    worker = Worker({q.LOOP1: lambda ctx: run_swarm(ctx.run_id, brain_factory=_port_factory(buggy_port)),
                     q.LOOP2: lambda ctx: None})
    assert worker.run_once()
    run = RunStore().get(run_id)
    assert run["state"] == rs.FAILED and "Holdout replay failed" in run["error"]


def test_worker_brief_translates_java_and_reference_brain_refuses_non_python() -> None:
    from swarm.brains import ReferencePortBrain, render_order

    project = load_project("plugins/loan_origination/project.yaml")
    plan = plan_migration(project, 4)
    task = next(t for t in plan.tasks if not t.is_entry and t.contract["functions"])
    rel = task.legacy_files[0]
    order = WorkOrder(worker=task.worker, task=task, attempt=1, max_attempts=3,
                      legacy_sources={rel: "final class Legacy {}"})
    brief = render_order(order)
    assert "The legacy code is java" in brief and "decimal.Decimal" in brief
    assert "```java" in brief and "(legacy: " in brief
    with pytest.raises(NotImplementedError, match="java"):
        ReferencePortBrain().implement(order)


def test_worker_resends_the_brief_after_a_model_timeout_and_never_resubmits_stale_code(monkeypatch) -> None:
    """A timed-out model call is not in the agent's history: a bare "you have not written X" reminder made the
    model invent an unrelated module from the file name, and later attempts resubmitted that code unchanged."""
    from agno.models.openai import OpenAIChat
    from agno.run.agent import RunOutput
    from agno.run.base import RunStatus

    from swarm import brains

    task = plan_migration(load_project("plugins/notion_workspace/project.yaml")).tasks[-2]
    owned = task.owned_files[0]
    brain = brains.LLMWorkerBrain(task.worker, "t", model_factory=lambda: OpenAIChat(id="m", api_key="k"))
    sent: list[str] = []

    def run(message, session_id=None, outcomes=None):
        sent.append(message)
        ok, write = outcomes.pop(0)
        if write:
            brain._staged[owned] = "def execute_modern_notion_action(event, db_path, trash_retention_days=15):\n    pass\n"
        return RunOutput(status=RunStatus.completed if ok else RunStatus.error,
                         content="done" if ok else "Request timed out.")

    order = WorkOrder(task.worker, task, {"entrypoint.js": "function executeNotionAction() {}"}, 1, 3)
    plan = [(False, False), (True, True)]
    monkeypatch.setattr(brain.agent, "run", lambda m, session_id=None: run(m, session_id, plan))
    assert brain.implement(order) == {owned: brain._staged[owned]}
    assert "Request timed out" in sent[1] and "executeNotionAction" in sent[1]  # the whole task again

    stale = WorkOrder(task.worker, task, order.legacy_sources, 2, 3, {owned: "OLD = 1\n"})
    plan[:] = [(False, False), (False, False)]
    with pytest.raises(brains.WorkerModelError, match="failed twice"):
        brain.implement(stale)
    plan[:] = [(True, False), (True, False)]
    with pytest.raises(brains.WorkerModelError, match="did not call write_module"):
        brain.implement(stale)

    monkeypatch.setenv("EQUIVGATE_SWARM_MODEL_TIMEOUT", "900")
    assert brains.worker_timeout() == 900.0
    monkeypatch.delenv("EQUIVGATE_SWARM_MODEL_TIMEOUT")
    assert brains.worker_timeout() == brains.DEFAULT_WORKER_TIMEOUT


@pytest.mark.skipif(smoke.find_browser() is None or smoke.find_node() is None,
                    reason="needs node and a Chromium-family browser")
def test_browser_smoke_runs_the_frontend_on_the_migrated_server_and_catches_a_broken_route(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/notion_workspace/project.yaml")
    monkeypatch.setenv("EQUIVGATE_BROWSER_SMOKE", "auto")
    project = load_project()
    spec = webapp.AppSpec.from_project(project)
    assert spec is not None
    for rel, code in {**NOTION_PORT, **spec.assets()}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(code, encoding="utf-8")

    report = smoke.run_smoke(project, tmp_path)
    assert report["status"] == "passed", report
    assert report["modern"]["captures"]["toast after adding a block"].startswith("BLOCK_CREATED")
    assert report["modern"]["captures"] == report["legacy"]["captures"]

    app_py = tmp_path / "modern_notion_app.py"
    app_py.write_text(app_py.read_text(encoding="utf-8").replace(
        'return _create_page(_read_body(body), db_path)', 'raise RuntimeError("page creation is broken")'),
        encoding="utf-8")
    broken = smoke.run_smoke(project, tmp_path)
    assert broken["status"] == "failed" and "Untitled" in broken["reason"], broken
    assert any(r.startswith("500 /api/pages/create") for r in broken["modern"]["failed_requests"])
    assert "FAILED" in smoke.describe(broken)


def test_runs_list_shows_earlier_runs_newest_first_with_their_generator() -> None:
    from control import db as dbmod
    from engine.ledger import transaction

    reset_demo_state()
    store = RunStore()
    with transaction(store.engine) as conn:
        for run_id, created, generator in (("run-aaaa0001", "2026-01-01T00:00:00+00:00", "agent"),
                                           ("run-aaaa0002", "2026-01-02T00:00:00+00:00", "swarm")):
            conn.execute(dbmod.runs.insert().values(
                run_id=run_id, created_at=created, updated_at=created, submitter_sub="demo-engineer",
                submitter_role="engineer", mode="SHADOW", state="CERTIFIED", version=0, stage_history="[]"))
            conn.execute(dbmod.jobs.insert().values(
                run_id=run_id, kind="LOOP1", status="succeeded", attempts=1,
                payload_json=json.dumps({"generator": generator, "max_workers": 4}),
                created_at=created, updated_at=created))
    client = TestClient(app)
    resp = client.get("/api/runs", headers=ENGINEER)
    assert resp.status_code == 200
    runs = resp.json()["runs"]
    assert [r["run_id"] for r in runs] == ["run-aaaa0002", "run-aaaa0001"]
    assert runs[0]["generator"] == "swarm" and runs[0]["max_workers"] == 4 and runs[0]["state"] == "CERTIFIED"
    assert runs[1]["generator"] == "agent"
    assert client.get("/api/runs").status_code in (401, 403)
