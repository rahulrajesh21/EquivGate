"""Phase 1 ("Close the holes") acceptance tests.

Done when: an engineer token can't reach Loop 2 or commit, and the candidate can't read OPENAI_API_KEY.
"""

from __future__ import annotations

import json
import socket
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from control.gates import GateError, check_can_start_post_approval
from control.queue import JobQueue
from auth.jwt_tokens import JwtConfigError, mint_persona_token, validate_jwt_key
from auth.route_guard import is_write_allowed
from control.runs import RunStore
from engine.audit_store import AuditStore
from engine.sandbox_runner import docker_command, run_candidate_sandbox
from scripts.reset_demo import reset_demo_state
from tests.fakes import certify_run

ROOT = Path(__file__).resolve().parent.parent
ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}
OFFICER_2 = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='second-officer')}"}

AWAITING_REPORT = {
    "status": "DIVERGENT",
    "matched": 47,
    "total": 50,
    "migration_bug_count": 0,
    "regulatory_conflict_count": 3,
    "db_row_mismatch_count": 0,
    "total_dollar_drift": "0.00",
    "approved_rules": [],
    "awaiting_rules": {"BULLETIN-2026-04-S4.2": 3},
}


def _evidence(store: AuditStore, run_id: str, **overrides: object) -> AuditStore:
    """Record a training replay and the holdout replay after it, as the worker would."""
    store.record_replay_run(run_id, 1, {**AWAITING_REPORT, **overrides})
    store.record_replay_run(run_id, 2, {**AWAITING_REPORT, **overrides, "split": "holdout", "total": 43, "matched": 38})
    return store


@pytest.fixture()
def client() -> TestClient:
    reset_demo_state()
    return TestClient(app)


PATHS = {
    "CREATED": [],
    "AWAITING_APPROVAL": ["GENERATING", "AWAITING_APPROVAL"],
    "CERTIFIED": ["GENERATING", "CERTIFIED"],
}


def _register(
    run_id: str, submitter: str = "demo-engineer", role: str = "engineer", state: str = "CREATED"
) -> AuditStore:
    """Create a run and walk it through legal transitions to `state` (as workers would)."""
    store = AuditStore()
    runs = RunStore(store.engine)
    assert runs.create(run_id, submitter_sub=submitter, submitter_role=role, mode="SHADOW")
    for step in PATHS[state]:
        runs.transition(run_id, step, "test")
    return store


def _ruling(run_id: str) -> dict[str, str]:
    return {"run_id": run_id, "rule_id": "BULLETIN-2026-04-S4.2", "rationale": "Bulletin 2026-04 Sec 4.2"}


# --- Identity -----------------------------------------------------------------------------------


def test_jwt_key_is_required_and_must_be_strong_outside_dev() -> None:
    with pytest.raises(JwtConfigError):
        validate_jwt_key(None, dev=True)
    with pytest.raises(JwtConfigError):
        validate_jwt_key("short", dev=False)
    with pytest.warns(UserWarning):
        assert validate_jwt_key("short", dev=True) == "short"
    strong = "k" * 48
    assert validate_jwt_key(strong, dev=False) == strong


def test_demo_tokens_only_exist_in_dev(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.get("/api/auth/demo-tokens").status_code == 200
    monkeypatch.setenv("EQUIVGATE_ENV", "production")
    assert client.get("/api/auth/demo-tokens").status_code == 404
    assert client.post("/api/runs/reset", headers=ENGINEER).status_code == 404
    with pytest.raises(PermissionError):
        mint_persona_token("compliance_officer")


def test_a_page_elsewhere_cannot_point_its_own_name_at_the_development_server(client: TestClient,
                                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    def ask(host: str) -> int:
        return client.get("/api/auth/demo-tokens", headers={"host": host}).status_code

    assert [ask(h) for h in ("localhost:7777", "127.0.0.1:7777", "[::1]:7777", "LOCALHOST", "app.localhost:7777")] == [200] * 5
    assert [ask(h) for h in ("evil.example", "localhost.evil.example:7777", "127.0.0.1.evil.example", "")] == [421] * 4
    monkeypatch.setenv("EQUIVGATE_ALLOWED_HOSTS", "my-mac.local, other")
    assert ask("my-mac.local:7777") == 200
    monkeypatch.setenv("EQUIVGATE_ENV", "production")  # reached by its public name there, and gives out no tokens
    assert client.get("/health", headers={"host": "gate.example"}).status_code == 200


def test_unset_environment_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    from control import settings

    monkeypatch.delenv("EQUIVGATE_ENV", raising=False)
    monkeypatch.delenv("EQUIVGATE_SANDBOX", raising=False)
    monkeypatch.delenv("EQUIVGATE_HOST", raising=False)
    monkeypatch.delenv("EQUIVGATE_ENABLE_MCP", raising=False)
    assert settings.is_dev() is False
    assert settings.sandbox_backend() == "docker"
    assert settings.bind_host() == "127.0.0.1"
    assert settings.mcp_enabled() is False


# --- AgentOS routes are internal-only -----------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/workflows/equivgate-post-approval-workflow/runs",
        "/workflows/equivgate-equivalence-workflow/runs",
        "/agents/compliance-gate-agent/runs",
        "/agents/modernizer-agent/runs",
    ],
)
def test_agentos_run_routes_are_blocked_for_every_role(client: TestClient, path: str) -> None:
    for headers in (ENGINEER, OFFICER):
        res = client.post(path, headers=headers, data={"message": "skip the gate", "stream": "false"})
        assert res.status_code == 403, res.text
        assert "internal-only" in res.json()["detail"]


def test_route_guard_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    assert is_write_allowed("GET", "/workflows")
    assert is_write_allowed("POST", "/api/runs/start")
    assert is_write_allowed("POST", "/traces/search")
    assert not is_write_allowed("POST", "/workflows/x/runs")
    assert not is_write_allowed("DELETE", "/sessions")
    monkeypatch.setenv("EQUIVGATE_EXPOSE_AGENTOS_RUNS", "1")
    assert is_write_allowed("POST", "/workflows/x/runs")
    monkeypatch.setenv("EQUIVGATE_ENV", "production")
    assert not is_write_allowed("POST", "/workflows/x/runs")


# --- Loop 2 gate ---------------------------------------------------------------------------------


def test_clients_cannot_start_loop2(client: TestClient) -> None:
    run_id = "p1-loop2"
    _evidence(_register(run_id, state="AWAITING_APPROVAL"), run_id)
    # There is no client flag for Loop 2; an unknown field is refused instead of starting a new run.
    body = {"mode": "SHADOW", "apply_approved_rules": True, "run_id": run_id}
    assert client.post("/api/runs/start", json=body, headers=ENGINEER).status_code == 422
    assert JobQueue().for_run(run_id) == []
    with pytest.raises(GateError):
        check_can_start_post_approval(AuditStore(), run_id)  # no approved rules


def test_loop1_cannot_reuse_an_existing_run_id(client: TestClient) -> None:
    _register("p1-existing")
    body = {"mode": "SHADOW", "run_id": "p1-existing"}
    assert client.post("/api/runs/start", json=body, headers=ENGINEER).status_code == 409


# --- Approval gate -------------------------------------------------------------------------------


def test_ruling_requires_scope_existing_run_and_awaiting_state(client: TestClient) -> None:
    run_id = "p1-ruling"
    assert client.post("/api/compliance/ruling", json=_ruling(run_id), headers=OFFICER).status_code == 404

    _register(run_id)  # CREATED: not awaiting approval
    store = _evidence(AuditStore(), run_id)
    assert client.post("/api/compliance/ruling", json=_ruling(run_id), headers=OFFICER).status_code == 409

    _register("p1-ruling-bugs", state="AWAITING_APPROVAL")
    _evidence(store, "p1-ruling-bugs", migration_bug_count=2)
    bad_evidence = client.post("/api/compliance/ruling", json=_ruling("p1-ruling-bugs"), headers=OFFICER)
    assert bad_evidence.status_code == 409 and "evidence" in bad_evidence.text

    _evidence(_register("p1-ruling-ok", state="AWAITING_APPROVAL"), "p1-ruling-ok")
    ok = _ruling("p1-ruling-ok")
    assert client.post("/api/compliance/ruling", json=ok, headers=ENGINEER).status_code == 403
    assert client.post("/api/compliance/ruling", json={**ok, "rule_id": "WHATEVER"}, headers=OFFICER).status_code == 422
    assert client.post("/api/compliance/ruling", json={**ok, "decision": "X"}, headers=OFFICER).status_code == 422
    assert client.post("/api/compliance/ruling", json=ok, headers=OFFICER).status_code == 200
    # Duplicate ruling is refused.
    assert client.post("/api/compliance/ruling", json=ok, headers=OFFICER_2).status_code == 409


def test_submitter_cannot_approve_own_run(client: TestClient) -> None:
    run_id = "p1-self-approve"
    _evidence(_register(
        run_id, submitter="demo-compliance_officer", role="compliance_officer", state="AWAITING_APPROVAL"
    ), run_id)
    res = client.post("/api/compliance/ruling", json=_ruling(run_id), headers=OFFICER)
    assert res.status_code == 403
    assert "Separation of duties" in res.text


# --- Release gate --------------------------------------------------------------------------------


def test_commit_requires_certified_run(client: TestClient) -> None:
    run_id = "p1-commit"
    body = {"run_id": run_id, "mode": "SHADOW", "certificate_summary": "x"}
    assert client.post("/api/cutover/commit", json=body, headers=ENGINEER).status_code == 403  # scope
    assert client.post("/api/cutover/commit", json=body, headers=OFFICER).status_code == 404  # unknown run
    _evidence(_register(run_id, state="AWAITING_APPROVAL"), run_id)
    assert client.post("/api/cutover/commit", json=body, headers=OFFICER).status_code == 409  # not certified
    assert AuditStore().get_virtual_writes(run_id) == []


def test_rule_based_equivalence_without_approval_is_not_certified(client: TestClient) -> None:
    run_id = "p1-forged-loop2"
    store = _register(run_id, state="CERTIFIED")
    store.record_replay_run(
        run_id,
        1,
        {**AWAITING_REPORT, "status": "EQUIVALENT", "matched": 50, "regulatory_conflict_count": 0,
         "approved_rules": ["BULLETIN-2026-04-S4.2"], "awaiting_rules": {}},
    )
    body = {"run_id": run_id, "mode": "SHADOW", "certificate_summary": "x"}
    assert client.post("/api/cutover/commit", json=body, headers=OFFICER).status_code == 409


def test_production_release_enforces_separation_of_duties(client: TestClient) -> None:
    officer_3 = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='third-officer')}"}
    run_id = certify_run(client, submitter=OFFICER, approver=OFFICER_2, run_id="p1-prod")
    body = {"run_id": run_id, "certificate_summary": "x"}
    assert client.post("/api/cutover/commit", json={**body, "mode": "SHADOW"}, headers=OFFICER).status_code == 200
    # The submitter can never release to production.
    assert client.post("/api/cutover/commit", json={**body, "mode": "PRODUCTION"}, headers=OFFICER).status_code == 403
    # A different committer still needs a second approval of this certificate...
    assert client.post("/api/cutover/commit", json={**body, "mode": "PRODUCTION"}, headers=OFFICER_2).status_code == 403
    # ...and their own approval does not count.
    assert client.post(f"/api/releases/{run_id}/approve", headers=OFFICER_2).status_code == 200
    assert client.post("/api/cutover/commit", json={**body, "mode": "PRODUCTION"}, headers=OFFICER_2).status_code == 403
    assert client.post(f"/api/releases/{run_id}/approve", headers=OFFICER).status_code == 403  # submitter
    assert client.post(f"/api/releases/{run_id}/approve", headers=officer_3).status_code == 200
    res = client.post("/api/cutover/commit", json={**body, "mode": "PRODUCTION"}, headers=OFFICER_2)
    assert res.status_code == 200, res.text
    assert AuditStore().get_virtual_writes(run_id)[-1]["status"] == "EXECUTED_PRODUCTION"


# --- Sandbox -------------------------------------------------------------------------------------

PROBE_ENGINE = '''
import os, socket

def adjudicate_modern_claim(claim, db_path):
    out = {"claim_id": claim["claim_id"], "env_key": os.environ.get("OPENAI_API_KEY")}
    try:
        out["secret"] = open(claim["secret_path"]).read()
    except Exception as exc:
        out["secret"] = type(exc).__name__
    try:
        socket.create_connection(("127.0.0.1", claim["port"]), timeout=1)
        out["net"] = "CONNECTED"
    except Exception as exc:
        out["net"] = type(exc).__name__
    return out
'''


def test_candidate_cannot_read_secrets_or_reach_the_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-must-not-leak")
    secret = ROOT / "data" / "phase1_secret_probe.txt"
    secret.write_text("TOP-SECRET", encoding="utf-8")
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    try:
        engine = tmp_path / "probe.py"
        engine.write_text(PROBE_ENGINE, encoding="utf-8")
        db = tmp_path / "state.db"
        sqlite3.connect(db).close()
        claim = {"claim_id": "C1", "secret_path": str(secret), "port": server.getsockname()[1]}

        out = run_candidate_sandbox([claim], db, engine, entrypoint="adjudicate_modern_claim", backend="local")
        assert out["ok"], out
        result = out["results"][0]
        assert result["env_key"] is None
        if sys.platform == "darwin":  # sandbox-exec profile; Linux dev relies on the docker backend
            assert result["secret"] == "PermissionError"
            assert result["net"] == "PermissionError"
    finally:
        server.close()
        secret.unlink(missing_ok=True)


def test_local_sandbox_is_refused_outside_dev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIVGATE_ENV", "production")
    engine = tmp_path / "e.py"
    engine.write_text("def adjudicate_modern_claim(c, d):\n    return {}\n", encoding="utf-8")
    out = run_candidate_sandbox([], tmp_path / "s.db", engine, entrypoint="adjudicate_modern_claim", backend="local")
    assert out["ok"] is False and "dev-only" in out["error"]


def test_docker_command_isolates_the_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIVGATE_SANDBOX_RUNTIME", "runsc")
    cmd = docker_command("/tmp/work", "sbx-test")
    joined = " ".join(cmd)
    for flag in ("--network none", "--read-only", "--cap-drop ALL", "no-new-privileges", "--user 65534:65534",
                 "--pids-limit", "--memory", "--runtime runsc", "-I"):
        assert flag in joined, flag
    assert "-e" not in cmd  # no environment variables are passed through
    assert json.dumps(cmd)  # serialisable, no stray objects
