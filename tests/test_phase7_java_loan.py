"""Phase 7 (Java legacy -> Python modern candidate) acceptance tests for plugins/loan_origination."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Iterator

import pytest
import yaml
from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import mint_persona_token
from control.worker import Worker
from engine.inputs import legacy_code_sha256
from engine.plugins import JavaMethodSystem, StateHandle, SystemRunError
from engine.project import ProjectConfigError, ROOT_DIR, load_project
from scripts.reset_demo import reset_demo_state
from tests.fakes import generator, latest_replay

LOAN_PROJECT = "plugins/loan_origination/project.yaml"
RULE_ID = "FCAD-2026-09-S2.1"
ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}
SECOND = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='release-approver')}"}

_CANDIDATE_TEMPLATE = """
import sqlite3
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP

CENT = Decimal("0.01")
SCALE_10 = Decimal("0.0000000001")
SCALE_12 = Decimal("0.000000000001")
ZERO = Decimal("0.00")
REVENUE_CAP_RATE = Decimal("0.40")
SECURED_FEE_RATE = Decimal("0.015")
UNSECURED_FEE_RATE = Decimal("0.0225")
MONTHS_PER_YEAR_BPS = Decimal("120000")
MIN_CREDIT_SCORE = __MIN_SCORE__


def _money(val: Decimal) -> str:
    return f"{val.quantize(CENT, rounding=ROUND_HALF_UP):.2f}"


def _compute_apr_bps(credit_score: int, term_months: int, collateral_tier: str) -> int:
    if credit_score >= 760:
        base_bps = 650
    elif credit_score >= 720:
        base_bps = 775
    elif credit_score >= 680:
        base_bps = 925
    else:
        base_bps = 1150
    if term_months > 36:
        base_bps += 75
    if collateral_tier == "SECURED":
        base_bps -= 50
    return max(500, base_bps)


def _record_decline(conn, loan_id, account_id, orig_date, credit_score, collateral_tier, reason_code):
    result = {
        "loan_id": loan_id,
        "account_id": account_id,
        "status": "DECLINED",
        "reason_code": reason_code,
        "approved_principal": "0.00",
        "apr_bps": 0,
        "origination_fee": "0.00",
        "monthly_payment": "0.00",
        "total_interest": "0.00",
    }
    _insert_ledger(conn, result, orig_date, credit_score, collateral_tier)
    conn.commit()
    return result


def _insert_ledger(conn, result, orig_date, credit_score, collateral_tier):
    conn.execute(
        "INSERT INTO loan_ledger (loan_id, account_id, origination_date, status, reason_code, "
        "approved_principal, apr_bps, origination_fee, monthly_payment, total_interest, "
        "credit_score, collateral_tier) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            result["loan_id"],
            result["account_id"],
            orig_date,
            result["status"],
            result["reason_code"],
            result["approved_principal"],
            result["apr_bps"],
            result["origination_fee"],
            result["monthly_payment"],
            result["total_interest"],
            credit_score,
            collateral_tier,
        ),
    )


def adjudicate_modern_loan(loan: dict, db_path: str) -> dict:
    loan_id = str(loan["loan_id"])
    account_id = str(loan["account_id"])
    orig_date = str(loan["origination_date"])
    requested_principal = Decimal(str(loan["requested_principal"]))
    term_months = int(loan["term_months"])
    credit_score = int(loan["credit_score"])
    annual_revenue = Decimal(str(loan["annual_revenue"]))
    collateral_tier = str(loan["collateral_tier"])

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT credit_limit, principal_outstanding, ytd_fees_paid, loans_count "
            "FROM borrower_accounts WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown account_id: {account_id}")

        credit_limit = Decimal(row["credit_limit"])
        principal_outstanding = Decimal(row["principal_outstanding"])
        ytd_fees_paid = Decimal(row["ytd_fees_paid"])
        loans_count = int(row["loans_count"])

        if requested_principal <= ZERO or term_months <= 0 or term_months > 120 or annual_revenue <= ZERO:
            return _record_decline(
                conn, loan_id, account_id, orig_date, credit_score, collateral_tier, "INVALID_APPLICATION"
            )

        if credit_score < MIN_CREDIT_SCORE:
            return _record_decline(
                conn, loan_id, account_id, orig_date, credit_score, collateral_tier, f"BELOW_FLOOR_{MIN_CREDIT_SCORE}"
            )

        revenue_cap = (annual_revenue * REVENUE_CAP_RATE).quantize(CENT, rounding=ROUND_DOWN)
        line_remaining = max(ZERO, credit_limit - principal_outstanding)
        approved_principal = min(requested_principal, revenue_cap, line_remaining).quantize(CENT, rounding=ROUND_DOWN)
        if approved_principal <= ZERO:
            reason = "CREDIT_LINE_EXHAUSTED" if line_remaining <= ZERO else "REVENUE_CAP_EXCEEDED"
            return _record_decline(conn, loan_id, account_id, orig_date, credit_score, collateral_tier, reason)

        apr_bps = _compute_apr_bps(credit_score, term_months, collateral_tier)
        fee_rate = SECURED_FEE_RATE if collateral_tier == "SECURED" else UNSECURED_FEE_RATE
        origination_fee = (approved_principal * fee_rate).quantize(CENT, rounding=__FEE_ROUNDING__)

        monthly_rate = (Decimal(apr_bps) / MONTHS_PER_YEAR_BPS).quantize(SCALE_10, rounding=ROUND_HALF_EVEN)
        one_plus_r = Decimal("1") + monthly_rate
        factor = Decimal("1")
        for _ in range(term_months):
            factor = (factor * one_plus_r).quantize(SCALE_12, rounding=ROUND_HALF_EVEN)

        monthly_payment = (approved_principal * monthly_rate * factor / (factor - Decimal("1"))).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        total_interest = max(ZERO, (monthly_payment * term_months) - approved_principal).quantize(
            CENT, rounding=ROUND_HALF_UP
        )

        reason_code = "APPROVED_PRIME" if credit_score >= 760 else "APPROVED_STANDARD"
        result = {
            "loan_id": loan_id,
            "account_id": account_id,
            "status": "APPROVED",
            "reason_code": reason_code,
            "approved_principal": _money(approved_principal),
            "apr_bps": apr_bps,
            "origination_fee": _money(origination_fee),
            "monthly_payment": _money(monthly_payment),
            "total_interest": _money(total_interest),
        }
        conn.execute(
            "UPDATE borrower_accounts SET principal_outstanding = ?, ytd_fees_paid = ?, "
            "loans_count = ?, last_loan_id = ? WHERE account_id = ?",
            (
                _money(principal_outstanding + approved_principal),
                _money(ytd_fees_paid + origination_fee),
                loans_count + 1,
                loan_id,
                account_id,
            ),
        )
        _insert_ledger(conn, result, orig_date, credit_score, collateral_tier)
        conn.commit()
        return result
    finally:
        conn.close()
"""

LOAN_680 = _CANDIDATE_TEMPLATE.replace("__MIN_SCORE__", "680").replace("__FEE_ROUNDING__", "ROUND_HALF_EVEN")
LOAN_640 = _CANDIDATE_TEMPLATE.replace("__MIN_SCORE__", "640").replace("__FEE_ROUNDING__", "ROUND_HALF_EVEN")
# Training never lands on a .xx5 fee, so HALF_UP passes training but fails the holdout trap.
LOAN_HALF_UP_FEE = _CANDIDATE_TEMPLATE.replace("__MIN_SCORE__", "680").replace("__FEE_ROUNDING__", "ROUND_HALF_UP")


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("EQUIVGATE_PROJECT", LOAN_PROJECT)
    summary = reset_demo_state()
    assert summary["project"] == "loan-origination" and summary["train_cases"] == 40
    assert summary["baseline_rows"] == {"borrower_accounts": 16, "loan_ledger": 0}
    yield TestClient(app)


def _report(row: dict) -> dict:
    raw = row["report_json"]
    return {**row, **(json.loads(raw) if isinstance(raw, str) else raw)}


def _meta(client: TestClient, run_id: str) -> dict:
    return client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()["meta"]


def test_loan_plugin_passes_end_to_end_java_legacy_to_python_candidate(client: TestClient) -> None:
    project = client.get("/api/project", headers=ENGINEER).json()
    assert project["id"] == "loan-origination" and project["case"]["noun"] == "loan"
    assert [r["id"] for r in project["rules"]] == [RULE_ID]

    worker = Worker(generator(LOAN_680, LOAN_640))
    run_id = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER).json()["run_id"]

    # Loop 1: Java legacy (680 floor) vs Python candidate (680 floor); 11 loans in 640-679 wait on FCAD-2026-09-S2.1.
    assert worker.run_once()
    status = client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()
    assert status["meta"]["state"] == "AWAITING_APPROVAL", status["meta"].get("error")
    train = _report(latest_replay(status["replay_runs"], "train"))
    assert (train["matched"], train["total"], train["migration_bug_count"]) == (29, 40, 0)
    assert train["db_row_mismatch_count"] == 0
    assert train["awaiting_rules"] == {RULE_ID: 11}
    assert {c["case_id"][:2] for c in train["regulatory_conflicts"]} == {"LN"}
    holdout = latest_replay(status["replay_runs"], "holdout")
    assert holdout["migration_bug_count"] == 0 and holdout["regulatory_conflict_count"] > 0

    # RBAC approval gate: engineer 403, wrong rule 422, compliance officer 200 -> Loop 2 queued.
    ruling = {"run_id": run_id, "rule_id": RULE_ID, "rationale": "Fair Credit Access Directive Sec 2.1 verified."}
    assert client.post("/api/compliance/ruling", json=ruling, headers=ENGINEER).status_code == 403
    assert client.post("/api/compliance/ruling", json={**ruling, "rule_id": "DOR-2026-07-S3"}, headers=OFFICER).status_code == 422
    approved = client.post("/api/compliance/ruling", json=ruling, headers=OFFICER)
    assert approved.status_code == 200 and approved.json()["pending_rules"] == []
    assert _meta(client, run_id)["state"] == "APPROVED"

    # Loop 2: Python 640-floor candidate matches the Java oracle on both train and hidden holdout.
    assert worker.run_once()
    status = client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()
    assert status["meta"]["state"] == "CERTIFIED", status["meta"].get("error")
    train2 = _report(latest_replay(status["replay_runs"], "train"))
    holdout2 = latest_replay(status["replay_runs"], "holdout")
    assert (train2["status"], train2["matched"], train2["total"]) == ("EQUIVALENT", 40, 40)
    assert holdout2["status"] == "EQUIVALENT" and holdout2["matched"] == holdout2["total"] > 40
    # 11 applications in 640-679 + 4 sub-640 applications (BELOW_FLOOR_680 -> 640) + 1 knock-on cap on ACC-2008.
    assert train2["expected_change_count"] == 16
    assert train2["total_dollar_drift"] == "0.00" and train2["db_row_mismatch_count"] == 0

    # Signed certificate cites Java legacy hash, complete boundary credit scores, and JDI line coverage.
    cert = client.get(f"/api/certificate/{run_id}", headers=ENGINEER).json()
    body = cert["json"]
    assert cert["verification"]["ok"] is True, cert["verification"]
    assert body["cutover_ready"] is True and body["signature"]["algorithm"] == "Ed25519"
    assert body["project"]["id"] == "loan-origination" and body["project"]["sha256"] == load_project().sha256
    assert body["legacy_code_sha256"] == legacy_code_sha256(load_project())
    [rule] = body["rules"]
    assert rule["id"] == RULE_ID and rule["applied"] and rule["approval"]["officer_sub"] == "demo-compliance_officer"
    assert body["coverage"]["holdout"]["boundary_cases_complete"] is True
    assert body["coverage"]["holdout"]["legacy_lines_percent"] >= 95.0
    assert body["coverage"]["holdout"]["outcomes"].keys() >= {
        "APPROVED_STANDARD", "APPROVED_PRIME", "BELOW_FLOOR_640",
        "CREDIT_LINE_EXHAUSTED", "REVENUE_CAP_EXCEEDED", "INVALID_APPLICATION",
    }
    assert "40/40" in cert["markdown"] and RULE_ID in cert["markdown"]

    # Release controller: SHADOW -> second approver -> PRODUCTION -> ledger verification.
    commit = {"run_id": run_id, "certificate_summary": "Loan origination Java->Python cutover"}
    assert client.post("/api/cutover/commit", json={**commit, "mode": "SHADOW"}, headers=OFFICER).status_code == 200
    assert client.post(f"/api/releases/{run_id}/approve", headers=SECOND).status_code == 200
    prod = client.post("/api/cutover/commit", json={**commit, "mode": "PRODUCTION"}, headers=OFFICER)
    assert prod.status_code == 200, prod.text
    assert _meta(client, run_id)["state"] == "RELEASED"
    assert client.get("/api/ledger/verify", headers=ENGINEER).json()["ok"] is True


def test_loan_holdout_catches_half_up_fee_rounding_bug_training_missed(client: TestClient) -> None:
    run_id = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER).json()["run_id"]
    assert Worker(generator(LOAN_HALF_UP_FEE, LOAN_640)).run_once()
    status = client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()
    train = latest_replay(status["replay_runs"], "train")
    assert train["migration_bug_count"] == 0
    assert status["meta"]["state"] == "FAILED"
    assert "Holdout replay failed" in status["meta"]["error"]


def test_java_legacy_code_tampering_blocks_release(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    worker = Worker(generator(LOAN_680, LOAN_640))
    run_id = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER).json()["run_id"]
    assert worker.run_once()
    assert client.post(
        "/api/compliance/ruling",
        json={"run_id": run_id, "rule_id": RULE_ID, "rationale": "ok"},
        headers=OFFICER,
    ).status_code == 200
    assert worker.run_once()

    import control.release as release

    monkeypatch.setattr(release, "legacy_code_sha256", lambda: "f" * 64)
    res = client.post(
        "/api/cutover/commit",
        json={"run_id": run_id, "mode": "SHADOW", "certificate_summary": "x"},
        headers=OFFICER,
    )
    assert res.status_code == 409 and "Legacy code changed since certification" in res.json()["detail"]


def test_java_adapter_validation_and_compile_errors(tmp_path: Path) -> None:
    # Missing required Java config key fails cleanly.
    src = ROOT_DIR / "plugins" / "loan_origination"
    cfg = yaml.safe_load((src / "project.yaml").read_text(encoding="utf-8"))
    del cfg["systems"]["legacy"]["main_class"]
    bad_cfg = tmp_path / "bad_project.yaml"
    bad_cfg.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="main_class"):
        load_project(bad_cfg)

    # Bad Java syntax produces SystemRunError instead of crashing.
    bad_java_dir = tmp_path / "java_src"
    bad_java_dir.mkdir()
    (bad_java_dir / "Broken.java").write_text("public class Broken { void nope(", encoding="utf-8")
    bad_db = tmp_path / "empty.db"
    shutil.copyfile(ROOT_DIR / "data" / "loan_master.db", bad_db)
    sys_adapter = JavaMethodSystem(
        main_class="Broken",
        method="run",
        code_dir=bad_java_dir,
        cache_root=tmp_path / "cache",
    )
    with pytest.raises(SystemRunError, match="Java compilation failed"):
        sys_adapter.run_batch([], StateHandle(bad_db))


def test_java_traced_timeout_kills_debugged_jvm_without_orphan(tmp_path: Path) -> None:
    tag = uuid.uuid4().hex[:10]
    code_dir = tmp_path / "loop_src"
    code_dir.mkdir()
    (code_dir / "LoopLegacy.java").write_text(
        """
import com.equivgate.runtime.SqliteClient;
import java.util.Map;

public final class LoopLegacy {
    public static Map<String, Object> run(Map<String, Object> c, SqliteClient db, Map<String, Object> p) {
        while (true) {
            if (System.nanoTime() == 0L) {
                break;
            }
        }
        return c;
    }
}
""",
        encoding="utf-8",
    )
    db_file = tmp_path / "loop.db"
    sqlite3.connect(db_file).close()
    cache_root = tmp_path / f"orphan_cache_{tag}"
    adapter = JavaMethodSystem(
        main_class="LoopLegacy",
        method="run",
        code_dir=code_dir,
        cache_root=cache_root,
        timeout_seconds=1,
    )
    adapter.ensure_compiled()
    with pytest.raises(SystemRunError, match="exceeded 1s timeout"):
        adapter.run_batch_with_coverage([{"id": 1}], StateHandle(db_file))

    time.sleep(0.2)
    ps = subprocess.run(["ps", "-ax", "-o", "pid=,command="], capture_output=True, text=True, check=True)
    leftovers = [line for line in ps.stdout.splitlines() if f"orphan_cache_{tag}" in line]
    assert not leftovers, f"Orphaned JVM processes remained after timeout:\n{leftovers}"


def test_java_concurrent_multiprocess_compile_race(tmp_path: Path) -> None:
    cache_root = tmp_path / "race_cache"
    code_dir = ROOT_DIR / "plugins" / "loan_origination" / "legacy"
    worker_code = (
        "import sys; from pathlib import Path; from engine.plugins import JavaMethodSystem; "
        "sys_adapter = JavaMethodSystem('com.equivgate.loans.LegacyLoanEngine', 'adjudicateLoan', "
        f"Path({str(code_dir)!r}), cache_root=Path({str(cache_root)!r})); "
        "print(sys_adapter.ensure_compiled())"
    )
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", worker_code],
            cwd=str(ROOT_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(4)
    ]
    outs = [p.communicate(timeout=30) for p in procs]
    for p, (out, err) in zip(procs, outs):
        assert p.returncode == 0, f"Concurrent compile failed ({p.returncode}): {err}"
    compiled_paths = {out.strip() for out, _ in outs}
    assert len(compiled_paths) == 1
    assert (Path(compiled_paths.pop()) / ".compiled").exists()


def test_java_runner_changes_update_legacy_code_sha256(tmp_path: Path) -> None:
    runner_copy = tmp_path / "java_runner"
    shutil.copytree(ROOT_DIR / "engine" / "java_runner", runner_copy)
    adapter = JavaMethodSystem(
        main_class="com.equivgate.loans.LegacyLoanEngine",
        method="adjudicateLoan",
        code_dir=ROOT_DIR / "plugins" / "loan_origination" / "legacy",
        runner_dir=runner_copy,
    )
    proj = SimpleNamespace(legacy=adapter)
    before = legacy_code_sha256(proj)
    sqlite_client = runner_copy / "com" / "equivgate" / "runtime" / "SqliteClient.java"
    sqlite_client.write_text(sqlite_client.read_text(encoding="utf-8") + "\n// modified runner\n", encoding="utf-8")
    after = legacy_code_sha256(proj)
    assert after != before


def test_java_coverage_traces_all_classes_in_code_dir(tmp_path: Path) -> None:
    code_dir = tmp_path / "multi_src"
    pkg_dir = code_dir / "com" / "example"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "HelperPricing.java").write_text(
        """package com.example;

public final class HelperPricing {
    public static int compute(int x) {
        if (x > 10) {
            return x * 2;
        }
        return x + 1;
    }
}
""",
        encoding="utf-8",
    )
    (pkg_dir / "MultiMain.java").write_text(
        """package com.example;

import com.equivgate.runtime.Json;
import com.equivgate.runtime.SqliteClient;
import java.util.LinkedHashMap;
import java.util.Map;

public final class MultiMain {
    public static Map<String, Object> run(Map<String, Object> item, SqliteClient db, Map<String, Object> p) {
        int val = HelperPricing.compute(Json.asInt(item.get("x")));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("val", val);
        return out;
    }
}
""",
        encoding="utf-8",
    )
    db_file = tmp_path / "multi.db"
    sqlite3.connect(db_file).close()
    adapter = JavaMethodSystem(
        main_class="com.example.MultiMain",
        method="run",
        code_dir=code_dir,
        cache_root=tmp_path / "cache",
    )
    res_partial, total_partial, hits_partial = adapter.run_batch_with_coverage([{"x": 5}], StateHandle(db_file))
    assert res_partial == [{"val": 6}]
    # Lines are labelled "path:line" across files: line 6 of the helper (`return x * 2;`) was NOT hit, line 8 was.
    helper = "com/example/HelperPricing.java"
    assert f"{helper}:6" in total_partial and f"{helper}:6" not in hits_partial
    assert f"{helper}:8" in hits_partial
    # The main class is traced too.
    assert any(str(line).startswith("com/example/MultiMain.java:") for line in hits_partial)

    res_full, total_full, hits_full = adapter.run_batch_with_coverage(
        [{"x": 5}, {"x": 20}], StateHandle(db_file)
    )
    assert res_full == [{"val": 6}, {"val": 40}]
    assert hits_full == total_full
