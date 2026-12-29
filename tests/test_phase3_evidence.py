"""Phase 3 ("Make evidence trustworthy") acceptance tests.

Done when: changing the code after verification invalidates the certificate.
"""

from __future__ import annotations

import base64
import json
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi.testclient import TestClient
from sqlalchemy import insert
from sqlalchemy.exc import DBAPIError

from app import app
from auth.jwt_tokens import mint_persona_token
from control import db
from control import gates
from control import runs as rs
from control.candidates import CandidateRegistry, CandidateRejected
from control.release import verify_run_certificate
from control.runs import RunStore
from control.worker import Worker
from engine import ledger, signing
from engine.artifacts import ArtifactStore
from engine.audit_store import AuditStore
from scripts.export_ledger import export_ledger
from scripts.reset_demo import reset_demo_state
from tests.fakes import ENGINE_30D, certify_run, generator

ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}


@pytest.fixture()
def client() -> TestClient:
    reset_demo_state()
    return TestClient(app)


@pytest.fixture()
def certified(client: TestClient) -> str:
    return certify_run(client, submitter=ENGINEER, approver=OFFICER)


def _shadow(client: TestClient, run_id: str):
    return client.post(
        "/api/cutover/commit", json={"run_id": run_id, "mode": "SHADOW", "certificate_summary": "x"}, headers=OFFICER
    )


def _as_superuser(sql: str, table: str) -> None:
    """Simulate someone with direct database access bypassing the append-only triggers."""
    engine = db.get_engine()
    with engine.begin() as conn:
        if engine.dialect.name == "sqlite":
            conn.exec_driver_sql(f"DROP TRIGGER IF EXISTS {table}_no_update")
            conn.exec_driver_sql(f"DROP TRIGGER IF EXISTS {table}_no_delete")
            conn.exec_driver_sql(sql)
        else:
            conn.exec_driver_sql(f"ALTER TABLE {table} DISABLE TRIGGER {table}_append_only")
            conn.exec_driver_sql(sql)
            conn.exec_driver_sql(f"ALTER TABLE {table} ENABLE TRIGGER {table}_append_only")


# --- The certificate is signed and verifiable ---------------------------------------------------------


def test_certified_run_has_a_signed_certificate_anyone_can_verify(client: TestClient, certified: str) -> None:
    doc = client.get(f"/api/certificate/{certified}", headers=ENGINEER).json()
    assert doc["verification"]["ok"] is True, doc["verification"]
    sig = doc["json"].pop("signature")
    key = client.get("/api/certificates/public-key").json()  # public, no token needed
    assert key["key_id"] == sig["key_id"]
    body_bytes = ledger.canonical_json(doc["json"])
    assert ledger.sha256_hex(body_bytes) == sig["certificate_sha256"]
    Ed25519PublicKey.from_public_bytes(base64.b64decode(key["public_key_b64"])).verify(
        base64.b64decode(sig["signature"]), body_bytes
    )  # raises if invalid
    body = doc["json"]
    assert {"train_sha256", "holdout_sha256", "baseline_db_sha256", "legacy_code_sha256"} <= set(body["inputs"])
    assert len(body["modern_artifact"]["sha256"]) == 64
    assert body["evidence"]["ledger_entries"] and body["evidence"]["ledger_head"]["entry_id"] > 0
    assert all(r["ledger_entry_id"] for r in body["replay_iterations"])
    assert _shadow(client, certified).status_code == 200


# --- Changing the code after verification invalidates the certificate --------------------------------


def test_editing_the_certified_artifact_blocks_release(client: TestClient, certified: str) -> None:
    sha = CandidateRegistry().latest(certified)["sha256"]
    path = ArtifactStore().path(sha)
    os.chmod(path, 0o644)
    path.write_text(path.read_text() + "\n# hotfix after certification\n")
    res = _shadow(client, certified)
    assert res.status_code == 409
    assert "artifact is missing or altered" in res.json()["detail"]
    assert AuditStore().get_virtual_writes(certified) == []  # nothing was written


def test_new_candidate_after_certification_is_refused_or_detected(client: TestClient, certified: str) -> None:
    # Through the registry: a certified run's code is frozen.
    with pytest.raises(CandidateRejected):
        CandidateRegistry().submit(certified, {**ENGINE_30D, "extra.py": "# v2\n"}, source="late_generator")
    # Around the registry, straight into the database and ledger: the release controller notices.
    digest = ArtifactStore().put(b"def execute_modern_notion_action(c, d):\n    return {}\n")
    engine = db.get_engine()
    with ledger.transaction(engine) as conn:
        conn.execute(insert(db.candidates).values(
            run_id=certified, seq=99, sha256=digest, source="attacker", line_count=2, created_at="now"))
        ledger.append(conn, certified, "CANDIDATE_SUBMITTED", "attacker", {"seq": 99, "sha256": digest})
    result = verify_run_certificate(engine, certified)
    assert not result["ok"]
    assert any("different candidate" in p for p in result["problems"])
    assert _shadow(client, certified).status_code == 409


def test_forged_certificate_is_rejected(client: TestClient, certified: str) -> None:
    engine = db.get_engine()
    record = verify_run_certificate(engine, certified)
    assert record["ok"]
    forged_sha = "f" * 64
    _as_superuser(
        f"UPDATE certificates SET body_json = REPLACE(body_json, '{record['candidate_sha256']}', '{forged_sha}') "
        f"WHERE run_id = '{certified}'",
        "certificates",
    )
    result = verify_run_certificate(engine, certified)
    assert not result["ok"]
    assert any("signature is invalid" in p for p in result["problems"])
    assert _shadow(client, certified).status_code == 409


def test_editing_a_ledger_entry_breaks_the_chain_and_blocks_release(client: TestClient, certified: str) -> None:
    replay_entry = next(e for e in ledger.entries(db.get_engine(), run_id=certified) if e["kind"] == "REPLAY_RECORDED")
    _as_superuser(
        f"UPDATE ledger_entries SET payload_json = REPLACE(payload_json, '\"matched\":34', '\"matched\":40') "
        f"WHERE id = {replay_entry['id']}",
        "ledger_entries",
    )
    check = client.get("/api/ledger/verify", headers=ENGINEER).json()
    assert check["ok"] is False and check["broken_entry_id"] == replay_entry["id"]
    assert check["problem"] == "payload was modified"
    res = _shadow(client, certified)
    assert res.status_code == 409 and "ledger is broken" in res.json()["detail"]


def test_deleting_ledger_entries_is_detected(client: TestClient, certified: str) -> None:
    last = ledger.head(db.get_engine())["seq"]
    _as_superuser(f"DELETE FROM ledger_entries WHERE id = {last}", "ledger_entries")
    check = ledger.verify_chain(db.get_engine())
    assert check["ok"] is False and "head" in check["problem"]


def test_changed_inputs_block_release(client: TestClient, certified: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import control.release as release

    monkeypatch.setattr(release, "legacy_code_sha256", lambda: "0" * 64)
    res = _shadow(client, certified)
    assert res.status_code == 409 and "Legacy code changed" in res.json()["detail"]


# --- The database refuses to change evidence ----------------------------------------------------------


@pytest.mark.parametrize("table", ["ledger_entries", "replay_runs", "compliance_rulings", "certificates", "candidates"])
def test_evidence_tables_are_append_only(client: TestClient, certified: str, table: str) -> None:
    engine = db.get_engine()
    with pytest.raises(DBAPIError, match="append-only"):
        with engine.begin() as conn:
            conn.exec_driver_sql(f"UPDATE {table} SET run_id = 'x'")
    with pytest.raises(DBAPIError, match="append-only"):
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DELETE FROM {table}")


def test_concurrent_appends_keep_one_unbroken_chain(client: TestClient) -> None:
    engine = db.get_engine()
    start = ledger.head(engine)["seq"]
    barrier = threading.Barrier(8)

    def writer(i: int) -> None:
        barrier.wait()
        for j in range(10):
            with ledger.transaction(engine) as conn:
                ledger.append(conn, None, "TEST", f"writer-{i}", {"j": j})

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check = ledger.verify_chain(engine)
    assert check["ok"], check
    assert ledger.head(engine)["seq"] == start + 80


def test_every_step_lands_in_the_ledger(client: TestClient, certified: str) -> None:
    kinds = [e["kind"] for e in ledger.entries(db.get_engine(), run_id=certified)]
    for kind in ("RUN_CREATED", "RUN_TRANSITION", "CANDIDATE_SUBMITTED", "REPLAY_RECORDED", "RULING_RECORDED",
                 "CERTIFICATE_ISSUED"):
        assert kind in kinds, kind
    assert kinds.index("CERTIFICATE_ISSUED") < len(kinds) - 1  # followed by the CERTIFIED transition


# --- Signing key handling -----------------------------------------------------------------------------


def test_signing_key_is_required_outside_dev(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(signing, "_SIGNER", None)
    monkeypatch.setenv("EQUIVGATE_ENV", "production")
    monkeypatch.delenv("EQUIVGATE_SIGNING_KEY", raising=False)
    monkeypatch.delenv("EQUIVGATE_SIGNING_KEY_FILE", raising=False)
    with pytest.raises(signing.SigningConfigError):
        signing.get_signer()
    monkeypatch.setenv("EQUIVGATE_SIGNING_KEY", base64.b64encode(b"k" * 32).decode())
    signer = signing.get_signer()
    assert signer.key_id.startswith("ed25519:")
    assert signing.verify(b"data", signer.sign(b"data"), signer.key_id)
    assert not signing.verify(b"other", signer.sign(b"data"), signer.key_id)
    monkeypatch.setattr(signing, "_SIGNER", None)  # restore the dev key for later tests


def test_run_is_not_certified_without_a_signature(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_key() -> None:
        raise signing.SigningConfigError("KMS unavailable")

    res = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER)
    run_id = res.json()["run_id"]
    worker = Worker(generator())
    worker.run_once()
    ruling = {"run_id": run_id, "rule_id": "POLICY-2026-11-S3", "rationale": "ok"}
    assert client.post("/api/compliance/ruling", json=ruling, headers=OFFICER).status_code == 200
    monkeypatch.setattr(signing, "get_signer", no_key)
    worker.run_once()
    run = RunStore().get(run_id)
    assert run["state"] == rs.FAILED and "KMS unavailable" in run["error"]


def test_ledger_export_for_worm_storage(client: TestClient, certified: str, tmp_path: Path) -> None:
    summary = export_ledger(tmp_path)
    assert summary["exported"] == ledger.head(db.get_engine())["seq"]
    lines = (tmp_path / summary["file"]).read_text().splitlines()
    assert json.loads(lines[-1])["entry_hash"] == summary["last_entry_hash"]
    manifest = json.loads((tmp_path / f"{Path(summary['file']).stem}.manifest.json").read_text())
    assert manifest["prev_hash_of_first"] == db.GENESIS_HASH


# --- Two people at the same moment ------------------------------------------------------------------------


def test_a_production_release_is_recorded_once(client: TestClient) -> None:
    run_id = certify_run(client, ENGINEER, OFFICER)
    store = AuditStore()
    gates.record_release(store, run_id, "SHADOW", "a")
    gates.record_release(store, run_id, "SHADOW", "a")  # allowed, and changes nothing
    gates.record_release(store, run_id, "PRODUCTION", "a")
    with pytest.raises(gates.GateError):  # it passed the checks at the same moment as the first
        gates.record_release(store, run_id, "PRODUCTION", "b")


def test_two_rules_approved_at_the_same_moment_queue_loop_2_once(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER).json()["run_id"]
    RunStore().transition(run_id, rs.GENERATING, "test")
    RunStore().transition(run_id, rs.AWAITING_APPROVAL, "test")
    store, rules = AuditStore(), {"A": SimpleNamespace(sha256="a"), "B": SimpleNamespace(sha256="b")}
    monkeypatch.setattr(gates, "load_project", lambda: SimpleNamespace(rules=rules))
    monkeypatch.setattr(gates, "check_can_approve", lambda *_: None)
    monkeypatch.setattr(gates, "pending_rule_ids", lambda *_: {"A", "B"})  # what each saw before the other's approval
    with store.engine.begin() as conn:
        conn.execute(db.jobs.update().values(status="succeeded"))
    assert gates.apply_approval(store, run_id, "A", "x", "ok")["pending_rules"] == ["B"]
    with pytest.raises(gates.GateError):
        gates.apply_approval(store, run_id, "A", "y", "ok")
    done = gates.apply_approval(store, run_id, "B", "y", "ok")
    assert done["pending_rules"] == [] and done["job_id"] and RunStore().get(run_id)["state"] == rs.APPROVED
