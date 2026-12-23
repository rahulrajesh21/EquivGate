"""Phase 5 ("Extract plug-ins") acceptance tests.

Done when: the core has no insurance terms in it.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import mint_persona_token
from control import runs as rs
from control.gates import GateError, check_can_approve
from control.queue import JobQueue
from control.runs import RunStore
from control.worker import Worker
from engine.audit_store import AuditStore
from engine.comparison import ComparisonSpec, parse_comparator
from engine.project import ROOT_DIR, load_project
from engine.rules import Condition, RuleConfigError
from scripts.reset_demo import reset_demo_state
from tests.fakes import RULE_ID, certify_run, generator, latest_replay

ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}

CORE = [
    *(ROOT_DIR / d for d in ("control", "engine", "auth", "agno_core", "scripts", "swarm")),
    ROOT_DIR / "app.py",
    *(ROOT_DIR / "frontend" / d for d in ("app", "components", "lib")),
]
CORE_SUFFIXES = {".py", ".ts", ".tsx", ".java", ".js"}
# Plain English words a domain may also use for its own fields; they say nothing about domain logic.
GENERIC = {"status", "state", "name", "id", "action", "actor_role", "revision", "role", "title", "workspaces"}
# Insurance words that might appear in the core without being one of the plug-in's identifiers.
# r"\bpolicy" keeps camelCase JDI names like "SuspendPolicy" from tripping on "policy".
INSURANCE_WORDS = [
    "insurance", "insurer", "claimant", "claim_id", "claims_50", r"\bpolicy", "policies", "deductible", "payout",
    "premium", "underwrit", "adjudicat", "hurricane", "storm", "depreciat", "bulletin", "filing", "carrier",
    "late_filing", "legacy_master",
]
# The same for the second domain (Phase 6): the core must not know payroll either.
# Matched at the start of a word ("fica" is inside "certificate").
PAYROLL_WORDS = [r"\b" + w for w in ("payroll", "paystub", "withholding", "medicare", "social.security", r"fica\b",
                                     "salar", "employee", "wage", "senior", "pretax", "revenue.notice")]
# And for the third domain (Java loan origination): core must have no loan terms either.
LOAN_WORDS = [r"\b" + w for w in (
    "loan", "borrower", "amortiz", "origination", "apr_bps", "collateral", "credit_score", "credit_limit",
    "below_floor", "fair_credit", "principal_outstanding", "monthly_payment", "total_interest",
)]
# And for the fourth domain (Node.js Notion workspace): core must have no Notion/workspace-rule terms either.
NOTION_WORDS = [r"\b" + w for w in (
    "notion", "notion_master", "executeNotionAction", "execute_modern_notion_action",
    "trash_retention_days", "days_in_trash", "page_permissions", "activity_ledger",
    "storage_kb", "block_delta", "free_block_limit", "free_guest_limit",
    "trash_expired_15d", "trash_expired_30d", "page_locked", "page_in_trash", "already_in_trash",
)]


def _plugin_vocabulary(name: str = "insurance_claims") -> set[str]:
    """Identifiers that only one plug-in defines: fields, tables, columns, codes, functions."""
    project = load_project(ROOT_DIR / "plugins" / name / "project.yaml")
    cfg = project.config
    legacy_cfg = cfg["systems"]["legacy"]
    legacy_name = legacy_cfg.get("function") or legacy_cfg.get("method", "")
    words = {project.case_id_field, legacy_name, cfg["systems"]["candidate"]["entrypoint"],
             Path(cfg["systems"]["candidate"]["filename"]).stem, project.coverage.get("outcome_field", "")}
    words |= set(project.state.tables)
    for table in project.state.tables.values():
        words |= set(table["columns"]) | {table["key"]}
    words |= set(project.comparison.output_fields) | set(project.coverage.get("partitions") or {})
    words |= set(project.coverage.get("categorical") or [])
    for rule in project.rules.values():
        words |= rule.applies_when.fields | {str(p) for p in rule.params}
        for change in rule.also_changes:
            words |= change.when.fields | {change.field, str(change.from_value), str(change.to_value)}
    return {w for w in words if w and w.lower() not in GENERIC}


def _core_files() -> list[Path]:
    files: list[Path] = []
    for root in CORE:
        files += [root] if root.is_file() else [p for p in root.rglob("*") if p.suffix in CORE_SUFFIXES]
    return [f for f in files if "node_modules" not in f.parts and "__pycache__" not in f.parts]


# --- Done when: the core has no insurance terms in it -------------------------------------------------


def test_core_has_no_insurance_terms() -> None:
    vocabulary = (
        _plugin_vocabulary()
        | _plugin_vocabulary("payroll_tax")
        | _plugin_vocabulary("loan_origination")
        | _plugin_vocabulary("notion_workspace")
    )
    assert {"claim_id", "deductible_applied", "filing_lag_days", "policy_accumulators"} <= vocabulary  # sanity
    assert {"stub_id", "employee_ytd", "net_pay", "age", "SENIOR_67"} <= vocabulary
    assert {"loan_id", "borrower_accounts", "monthly_payment", "credit_score", "BELOW_FLOOR_680"} <= vocabulary
    assert {"event_id", "page_permissions", "activity_ledger", "days_in_trash", "TRASH_EXPIRED_15D"} <= vocabulary
    exact = re.compile(r"\b(" + "|".join(sorted(map(re.escape, vocabulary), key=len, reverse=True)) + r")\b")
    loose = re.compile("|".join(INSURANCE_WORDS + PAYROLL_WORDS + LOAN_WORDS + NOTION_WORDS), re.IGNORECASE)
    hits = []
    for path in _core_files():
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.replace("--webrtc-ip-handling-policy", "").replace("max-age", "")  # names of a Chrome setting and a cookie's
            for match in (exact.search(line), loose.search(line)):
                if match:
                    hits.append(f"{path.relative_to(ROOT_DIR)}:{n}: {match.group(0)!r}: {line.strip()[:100]}")
    assert not hits, "Insurance terms in the core:\n" + "\n".join(hits)


def test_everything_domain_specific_lives_in_the_plugin() -> None:
    plugin = ROOT_DIR / "plugins" / "insurance_claims"
    for rel in ("project.yaml", "rules", "legacy", "fixtures", "docs", "holdout.py"):
        assert (plugin / rel).exists(), rel
    for gone in ("legacy", "fixtures", "docs", "engine/forked_replay.py", "engine/diff_classifier.py"):
        assert not (ROOT_DIR / gone).exists(), gone


# --- Rules and comparisons are config -----------------------------------------------------------------


def _temp_project(tmp_path: Path, mutate_rule=None, extra_rules: list[dict] | None = None) -> Path:
    """A copy of the insurance project whose rule registry lives in tmp_path."""
    src = ROOT_DIR / "plugins" / "insurance_claims"
    rules_dir = tmp_path / "rules"
    shutil.copytree(src / "rules", rules_dir)
    if mutate_rule:
        path = next(rules_dir.glob("*.yaml"))
        raw = yaml.safe_load(path.read_text())
        mutate_rule(raw)
        path.write_text(yaml.safe_dump(raw))
    for i, extra in enumerate(extra_rules or []):
        (rules_dir / f"extra-{i}.yaml").write_text(yaml.safe_dump(extra))
    config = yaml.safe_load((src / "project.yaml").read_text())
    config["rules_dir"] = str(rules_dir)
    project_file = tmp_path / "project.yaml"
    project_file.write_text(yaml.safe_dump(config))
    return project_file


def test_changing_a_rule_file_changes_the_verdict(tmp_path: Path) -> None:
    from engine.replay import run_replay
    from tests.fakes import ENGINE_15D

    def narrow(raw: dict) -> None:
        raw["applies_when"] = "20 < filing_lag_days <= 30"  # same rule, narrower window

    narrowed = load_project(_temp_project(tmp_path, narrow))
    original = load_project()
    code = tmp_path / "candidate.py"
    code.write_text(ENGINE_15D)
    reports = {
        name: run_replay(p, run_id=name, iteration=1, cases=p.inputs.cases("train"), candidate_code=code,
                         clones_dir=tmp_path / name)
        for name, p in (("original", original), ("narrowed", narrowed))
    }
    assert reports["original"]["awaiting_rules"] == {RULE_ID: 3}  # lags 18, 22, 30
    assert reports["narrowed"]["awaiting_rules"] == {RULE_ID: 2}  # lags 22, 30
    assert narrowed.sha256 != original.sha256  # and the run would pin a different config hash


def test_comparison_spec_is_config() -> None:
    spec = ComparisonSpec.from_config({
        "outputs": {"fields": {"amount": "decimal(places=2)", "note": "ignore", "tags": "unordered",
                               "msg": "normalise(strip_timestamps)"}, "drift_field": "amount"},
        "tables": {"default": "exact", "ledger": {"updated_at": "ignore"}},
    })
    exp = {"amount": "10.00", "note": "a", "tags": [1, 2], "msg": "done at 2026-01-01T10:00:00Z"}
    assert spec.differing_fields(exp, {"amount": "10", "note": "b", "tags": [2, 1], "msg": "done at 2027-05-05 09:00:00"}) == set()
    assert spec.differing_fields(exp, {**exp, "amount": "10.01"}) == {"amount"}
    assert str(spec.drift(exp, {"amount": "12.50"})) == "2.50"
    assert spec.rows_equal("ledger", {"k": 1, "updated_at": "x"}, {"k": 1, "updated_at": "y"})
    assert not spec.rows_equal("other", {"k": 1, "updated_at": "x"}, {"k": 1, "updated_at": "y"})
    with pytest.raises(ValueError):
        parse_comparator("fuzzy")


def test_rule_conditions_cannot_run_code() -> None:
    cond = Condition("10 < days <= 20 and kind in ('a', 'b')")
    assert cond({"days": 15, "kind": "a"}) and not cond({"days": 21, "kind": "a"})
    assert not cond({"days": 15})  # a missing field never matches
    for bad in ("__import__('os').system('true')", "case.__class__", "x[0]", "lambda: 1", "open('f')"):
        with pytest.raises(RuleConfigError):
            Condition(bad)


# --- Approvals are per registry rule ------------------------------------------------------------------


@pytest.fixture()
def client() -> TestClient:
    reset_demo_state()
    return TestClient(app)


def test_every_rule_the_evidence_waits_on_must_be_approved(client: TestClient, tmp_path: Path,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    extra = {"id": "TEST-LATE-REVIEW", "title": "Late cases need review", "applies_when": "filing_lag_days > 30",
             "approver_role": "compliance_officer", "expected_change": {"oracle": "legacy_with_params", "params": {}}}
    monkeypatch.setenv("EQUIVGATE_PROJECT", str(_temp_project(tmp_path, extra_rules=[extra])))
    run_id = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER).json()["run_id"]
    assert Worker(generator()).run_once()
    train = latest_replay(AuditStore().get_replay_runs(run_id))
    assert RunStore().get(run_id)["state"] == rs.AWAITING_APPROVAL, RunStore().get(run_id)["error"]

    first = client.post("/api/compliance/ruling", headers=OFFICER,
                        json={"run_id": run_id, "rule_id": RULE_ID, "rationale": "ok"})
    assert first.status_code == 200 and first.json()["pending_rules"] == ["TEST-LATE-REVIEW"]
    assert first.json()["job_id"] is None and RunStore().get(run_id)["state"] == rs.AWAITING_APPROVAL
    second = client.post("/api/compliance/ruling", headers=OFFICER,
                         json={"run_id": run_id, "rule_id": "TEST-LATE-REVIEW", "rationale": "ok"})
    assert second.status_code == 200 and second.json()["job_id"] is not None
    assert RunStore().get(run_id)["state"] == rs.APPROVED
    assert [j["kind"] for j in JobQueue().for_run(run_id)] == ["LOOP1", "LOOP2"]
    assert train["regulatory_conflict_count"] == 5  # 3 in the 30-day window + 2 late cases


def test_approval_needs_the_rules_approver_role(client: TestClient) -> None:
    run_id = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER).json()["run_id"]
    assert Worker(generator()).run_once()
    with pytest.raises(GateError) as err:
        check_can_approve(AuditStore(), run_id, RULE_ID, "someone-else", "auditor", "ok")
    assert err.value.status_code == 403 and "compliance_officer" in err.value.message


def test_release_refuses_after_a_config_change(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id = certify_run(client, submitter=ENGINEER, approver=OFFICER)
    import control.release as release

    monkeypatch.setattr(release, "load_project", lambda: SimpleNamespace(sha256="0" * 64))
    res = client.post("/api/cutover/commit", headers=OFFICER,
                      json={"run_id": run_id, "mode": "SHADOW", "certificate_summary": "x"})
    assert res.status_code == 409 and "Project config or rule registry changed" in res.json()["detail"]


def test_project_endpoint_describes_the_plugin_without_case_data(client: TestClient) -> None:
    info = client.get("/api/project", headers=ENGINEER).json()
    assert info["id"] == "insurance-claims" and info["case"]["id_field"] == "claim_id"
    assert [r["id"] for r in info["rules"]] == [RULE_ID]
    assert "HX-" not in str(info) and "CLM-" not in str(info)
