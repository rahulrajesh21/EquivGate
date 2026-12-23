"""Phase 6 ("Prove it's general") acceptance tests.

Done when: the second domain passes end to end with config and plug-ins only.

The payroll plug-in (plugins/payroll_tax) runs on the unchanged core: same API, queue, worker, replay,
classifier, gates, certificate and release controller as insurance claims. Nothing here imports core
code that knows about payroll; the project is selected with EQUIVGATE_PROJECT alone.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import mint_persona_token
from control.worker import Worker
from engine.project import ROOT_DIR, load_project
from scripts.reset_demo import reset_demo_state
from tests.fakes import generator, latest_replay

PAYROLL = "plugins/payroll_tax/project.yaml"
RULE_ID = "DOR-2026-07-S3"
ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}
SECOND = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='release-approver')}"}

# Fake generator output: multi-module candidates that are self-contained copies of the legacy package
# (the sandbox cannot import plug-in code): every legacy module under modern_payroll/, plus an entry
# module. One keeps the age-67 exemption and one applies the approved rule.
_LEGACY_DIR = ROOT_DIR / "plugins/payroll_tax/legacy"
_PACKAGE = {f"modern_payroll/{p.name}": p.read_text(encoding="utf-8") for p in sorted(_LEGACY_DIR.glob("*.py"))}


def _payroll_candidate(age: int, package: dict[str, str] = _PACKAGE) -> dict[str, str]:
    entry = (
        "from modern_payroll.payroll_calc import calculate_legacy_paystub\n\n\n"
        "def calculate_modern_paystub(stub, db_path):\n"
        f"    return calculate_legacy_paystub(stub, db_path, senior_exemption_age={age})\n"
    )
    return {**package, "modern_payroll_engine.py": entry}


PAYROLL_67 = _payroll_candidate(67)
PAYROLL_65 = _payroll_candidate(65)
# A migration bug only the holdout exposes: state tax rounded half up instead of half to even.
_STATE = _PACKAGE["modern_payroll/state_tax.py"]
assert "quantize(CENT, rounding=ROUND_HALF_EVEN)" in _STATE
PAYROLL_HALF_UP = _payroll_candidate(67, {
    **_PACKAGE,
    "modern_payroll/state_tax.py": _STATE.replace("import ROUND_DOWN, ROUND_HALF_EVEN,", "import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP,")
    .replace("quantize(CENT, rounding=ROUND_HALF_EVEN)", "quantize(CENT, rounding=ROUND_HALF_UP)"),
})

@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("EQUIVGATE_PROJECT", PAYROLL)
    summary = reset_demo_state()
    assert summary["project"] == "payroll-tax" and summary["train_cases"] == 40
    assert summary["baseline_rows"] == {"employee_ytd": 16, "paystub_ledger": 0}
    yield TestClient(app)


def _report(row: dict) -> dict:
    """The full replay report behind a replay row's summary columns."""
    raw = row["report_json"]
    return {**row, **(json.loads(raw) if isinstance(raw, str) else raw)}


def _meta(client: TestClient, run_id: str) -> dict:
    return client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()["meta"]


def test_payroll_passes_end_to_end_on_the_unchanged_core(client: TestClient) -> None:
    project = client.get("/api/project", headers=ENGINEER).json()
    assert project["id"] == "payroll-tax" and project["case"]["noun"] == "paystub"
    assert [r["id"] for r in project["rules"]] == [RULE_ID]

    worker = Worker(generator(PAYROLL_67, PAYROLL_65))
    run_id = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER).json()["run_id"]

    # Loop 1: equivalent to legacy except the 8 paystubs of employees aged 65-66, which wait on the rule.
    assert worker.run_once()
    status = client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()
    assert status["meta"]["state"] == "AWAITING_APPROVAL", status["meta"].get("error")
    train = _report(latest_replay(status["replay_runs"], "train"))
    assert (train["matched"], train["total"], train["migration_bug_count"]) == (32, 40, 0)
    assert train["awaiting_rules"] == {RULE_ID: 8}
    assert {c["case_id"][:2] for c in train["regulatory_conflicts"]} == {"PS"}
    holdout = latest_replay(status["replay_runs"], "holdout")
    assert holdout["migration_bug_count"] == 0 and holdout["regulatory_conflict_count"] > 0

    # The engineer cannot approve; the compliance officer approves the rule by id, which queues Loop 2.
    ruling = {"run_id": run_id, "rule_id": RULE_ID, "rationale": "Revenue Notice 2026-07 Sec 3 verified."}
    assert client.post("/api/compliance/ruling", json=ruling, headers=ENGINEER).status_code == 403
    wrong_domain = {**ruling, "rule_id": "BULLETIN-2026-04-S4.2"}  # the other plug-in's rule is unknown here
    assert client.post("/api/compliance/ruling", json=wrong_domain, headers=OFFICER).status_code == 422
    approved = client.post("/api/compliance/ruling", json=ruling, headers=OFFICER)
    assert approved.status_code == 200 and approved.json()["pending_rules"] == []
    assert _meta(client, run_id)["state"] == "APPROVED"

    # Loop 2: the age-65 candidate matches the oracle (legacy with the rule's parameters) on both splits.
    assert worker.run_once()
    status = client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()
    assert status["meta"]["state"] == "CERTIFIED", status["meta"].get("error")
    train2 = _report(latest_replay(status["replay_runs"], "train"))
    holdout2 = latest_replay(status["replay_runs"], "holdout")
    assert (train2["status"], train2["matched"], train2["total"]) == ("EQUIVALENT", 40, 40)
    assert holdout2["status"] == "EQUIVALENT" and holdout2["matched"] == holdout2["total"] > 40
    # 8 paystubs move into the exemption; 4 for the 68-year-old change code SENIOR_67 -> SENIOR_65.
    assert train2["expected_change_count"] == 12
    assert train2["total_dollar_drift"] == "0.00" and train2["db_row_mismatch_count"] == 0

    # Signed certificate names the payroll project, its rule and approval, and complete boundary ages.
    cert = client.get(f"/api/certificate/{run_id}", headers=ENGINEER).json()
    body = cert["json"]
    assert cert["verification"]["ok"] is True, cert["verification"]
    assert body["cutover_ready"] is True and body["signature"]["algorithm"] == "Ed25519"
    assert body["project"]["id"] == "payroll-tax" and body["project"]["sha256"] == load_project().sha256
    [rule] = body["rules"]
    assert rule["id"] == RULE_ID and rule["applied"] and rule["approval"]["officer_sub"] == "demo-compliance_officer"
    assert body["coverage"]["holdout"]["boundary_cases_complete"] is True
    assert body["coverage"]["holdout"]["outcomes"].keys() >= {"STANDARD", "SENIOR_65", "BELOW_ALLOWANCE", "INVALID_AMOUNT"}
    assert "40/40" in cert["markdown"] and "DOR-2026-07-S3" in cert["markdown"]

    # Release: SHADOW, then PRODUCTION with a second approver, exactly as for the first domain.
    commit = {"run_id": run_id, "certificate_summary": "Payroll cutover"}
    assert client.post("/api/cutover/commit", json={**commit, "mode": "SHADOW"}, headers=OFFICER).status_code == 200
    assert client.post(f"/api/releases/{run_id}/approve", headers=SECOND).status_code == 200
    prod = client.post("/api/cutover/commit", json={**commit, "mode": "PRODUCTION"}, headers=OFFICER)
    assert prod.status_code == 200, prod.text
    assert _meta(client, run_id)["state"] == "RELEASED"
    assert client.get("/api/ledger/verify", headers=ENGINEER).json()["ok"] is True


def test_payroll_holdout_catches_a_rounding_bug_training_missed(client: TestClient) -> None:
    run_id = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER).json()["run_id"]
    assert Worker(generator(PAYROLL_HALF_UP, PAYROLL_65)).run_once()
    status = client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()
    train = latest_replay(status["replay_runs"], "train")
    assert train["migration_bug_count"] == 0  # training never produces a half-cent state tax
    assert status["meta"]["state"] == "FAILED"
    assert "Holdout replay failed" in status["meta"]["error"]


def test_each_plugin_is_self_contained() -> None:
    """No plug-in reaches into any other; all load through the same core loader."""
    projects = {p.parent.name: load_project(p) for p in sorted((ROOT_DIR / "plugins").glob("*/project.yaml"))}
    assert {"insurance_claims", "payroll_tax", "loan_origination", "notion_workspace"} <= set(projects)
    for name, project in projects.items():
        others = set(projects) - {name}
        for path in (ROOT_DIR / "plugins" / name).rglob("*"):
            if "node_modules" not in path.parts and path.suffix in {".py", ".java", ".js", ".html", ".css", ".yaml", ".md"}:
                text = path.read_text(encoding="utf-8")
                for other in others:
                    assert f"plugins.{other}" not in text and f"plugins/{other}" not in text, path
        for other in others:
            assert project.baseline_path.name != projects[other].baseline_path.name
            assert not set(project.rules) & set(projects[other].rules)


def test_without_a_selection_two_installed_plugins_are_ambiguous(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.project import ProjectConfigError, project_path

    monkeypatch.delenv("EQUIVGATE_PROJECT", raising=False)
    with pytest.raises(ProjectConfigError, match="EQUIVGATE_PROJECT"):
        project_path()
    monkeypatch.setenv("EQUIVGATE_PROJECT", PAYROLL)
    assert project_path() == (ROOT_DIR / PAYROLL).resolve()
    assert Path(PAYROLL).parts[0] == "plugins"
