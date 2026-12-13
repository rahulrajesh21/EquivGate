"""End-to-end smoke test through the API, the durable queue and a worker (fake generator, no LLM):

start -> Loop 1 -> AWAITING_APPROVAL -> RBAC 403/200 -> Loop 2 -> CERTIFIED -> SHADOW -> PRODUCTION.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import mint_persona_token
from control.worker import Worker
from scripts.reset_demo import reset_demo_state
from tests.fakes import generator, latest_replay


def test_end_to_end_smoke() -> None:
    reset_summary = reset_demo_state()
    assert reset_summary["ok"] is True
    assert reset_summary["train_cases"] == 50
    assert reset_summary["baseline_rows"]["policy_accumulators"] == 15

    client = TestClient(app)
    tokens = client.get("/api/auth/demo-tokens").json()
    eng_headers = {"Authorization": f"Bearer {tokens['engineer']['token']}"}
    co_headers = {"Authorization": f"Bearer {tokens['compliance_officer']['token']}"}
    worker = Worker(generator())

    def meta(run_id: str) -> dict:
        return client.get(f"/api/runs/{run_id}/status", headers=eng_headers).json()["meta"]

    # 1. The engineer submits a run; it is queued, not executed inside the request.
    start = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=eng_headers)
    assert start.status_code == 200, start.text
    run_id = start.json()["run_id"]
    assert meta(run_id)["state"] == "CREATED"

    # 2. A worker runs Loop 1: migration bugs cleared, 3 regulatory conflicts remain (47/50).
    assert worker.run_once() is True
    m = meta(run_id)
    assert m["state"] == "AWAITING_APPROVAL" and m["status"] == "AWAITING_COMPLIANCE_APPROVAL"
    replays = client.get(f"/api/runs/{run_id}/status", headers=eng_headers).json()["replay_runs"]
    loop1 = latest_replay(replays, "train")
    holdout1 = latest_replay(replays, "holdout")
    assert (holdout1["migration_bug_count"], holdout1["db_row_mismatch_count"]) == (0, 0)
    assert holdout1["regulatory_conflict_count"] > 0  # the 16 and 30 day boundary cases at least
    assert (loop1["matched"], loop1["migration_bug_count"], loop1["regulatory_conflict_count"]) == (47, 0, 3)
    assert loop1["db_row_mismatch_count"] == 0
    assert len(loop1["candidate_sha256"]) == 64

    # 3. Compliance gate: engineer 403, compliance officer 200; approval queues Loop 2 server-side.
    ruling = {"run_id": run_id, "rule_id": "BULLETIN-2026-04-S4.2", "rationale": "Approve Bulletin 2026-04 Sec 4.2."}
    assert client.post("/api/compliance/ruling", json=ruling, headers=eng_headers).status_code == 403
    approved = client.post("/api/compliance/ruling", json=ruling, headers=co_headers)
    assert approved.status_code == 200, approved.text
    assert meta(run_id)["state"] == "APPROVED"
    # 4. Loop 2: 50/50 parity, $0.00 drift, 0 DB row diffs -> CERTIFIED.
    assert worker.run_once() is True
    status = client.get(f"/api/runs/{run_id}/status", headers=eng_headers).json()
    assert status["meta"]["state"] == "CERTIFIED"
    loop2 = latest_replay(status["replay_runs"], "train")
    assert (loop2["status"], loop2["matched"], loop2["total"]) == ("EQUIVALENT", 50, 50)
    holdout2 = latest_replay(status["replay_runs"], "holdout")
    assert holdout2["status"] == "EQUIVALENT" and holdout2["matched"] == holdout2["total"] > 40
    assert loop2["total_dollar_drift"] == "0.00" and loop2["db_row_mismatch_count"] == 0
    assert loop2["candidate_sha256"] != loop1["candidate_sha256"]
    assert [j["status"] for j in status["jobs"]] == ["succeeded", "succeeded"]

    # 5. Production before shadow is refused; SHADOW is intercepted and logged.
    commit = {"run_id": run_id, "certificate_summary": "Smoke test cutover"}
    assert client.post("/api/cutover/commit", json={**commit, "mode": "PRODUCTION"}, headers=co_headers).status_code == 409
    shadow = client.post("/api/cutover/commit", json={**commit, "mode": "SHADOW"}, headers=co_headers)
    assert shadow.status_code == 200
    assert shadow.json()["status"] == "INTERCEPTED_SHADOW"
    assert meta(run_id)["state"] == "SHADOW_RELEASED"

    # 6. Certificate describes the exact candidate the final replay ran.
    cert = client.get(f"/api/certificate/{run_id}", headers=eng_headers).json()
    assert cert["json"]["cutover_ready"] is True
    assert [r["split"] for r in cert["json"]["replay_iterations"]] == ["train", "holdout", "train", "holdout"]
    assert cert["json"]["coverage"]["holdout"]["boundary_cases_complete"] is True
    [rule] = cert["json"]["rules"]
    assert rule["id"] == "BULLETIN-2026-04-S4.2" and rule["applied"] and rule["approval"]["officer_sub"] == "demo-compliance_officer"
    assert cert["release_log"][0]["status"] == "INTERCEPTED_SHADOW"
    assert cert["json"]["modern_artifact"]["sha256"] == loop2["candidate_sha256"]
    assert cert["json"]["signature"]["algorithm"] == "Ed25519"
    assert cert["verification"]["ok"] is True, cert["verification"]
    assert "50/50" in cert["markdown"]

    # 7. Production release: a second person approves this exact certificate, then a non-submitter commits.
    second = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='release-approver')}"}
    assert client.post("/api/cutover/commit", json={**commit, "mode": "PRODUCTION"}, headers=co_headers).status_code == 403
    assert client.post(f"/api/releases/{run_id}/approve", headers=second).status_code == 200
    prod = client.post("/api/cutover/commit", json={**commit, "mode": "PRODUCTION"}, headers=co_headers)
    assert prod.status_code == 200, prod.text
    assert meta(run_id)["state"] == "RELEASED"
    ledger = client.get(f"/api/audit/ledger?run_id={run_id}", headers=eng_headers).json()
    verify = client.get("/api/ledger/verify", headers=eng_headers).json()
    assert verify["ok"] is True and verify["entries_checked"] == verify["head"]["seq"]
    assert [t["to_state"] for t in ledger["transitions"]] == [
        "CREATED", "GENERATING", "AWAITING_APPROVAL", "APPROVED", "VERIFYING", "CERTIFIED", "SHADOW_RELEASED", "RELEASED",
    ]
