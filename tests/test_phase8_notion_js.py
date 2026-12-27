"""Phase 8 (Node.js/HTML/SQLite legacy -> multi-module Python candidate) tests for plugins/notion_workspace."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import time
import urllib.request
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
from engine.plugins import NodeFunctionSystem, StateHandle, SystemRunError
from engine.project import ProjectConfigError, ROOT_DIR, load_project
from scripts.reset_demo import reset_demo_state
from module_check.planner import plan_migration
from module_check.webapp import AppSpec
from tests.fakes import generator, latest_replay
from tests.polyglot_ports import NOTION_PORT

NOTION_PROJECT = "plugins/notion_workspace/project.yaml"
RULE_ID = "POLICY-2026-11-S3"
ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}
SECOND = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='release-approver')}"}

_MOD_STORAGE = """
from decimal import Decimal, ROUND_HALF_EVEN, ROUND_HALF_UP

CENT = Decimal("0.01")
KIB_DIV = Decimal("1000")
__ROUND_CONST__ = __ROUND_MODE__


def round_kb(content_bytes: int) -> Decimal:
    safe = max(0, int(content_bytes))
    return (Decimal(safe) / KIB_DIV).quantize(CENT, rounding=__ROUND_CONST__)


def format_kb(val: Decimal) -> str:
    return f"{val:.2f}"


def add_kb(existing_str: str, delta: Decimal) -> str:
    return format_kb(Decimal(str(existing_str or "0.00")) + delta)
"""

_MOD_PERMISSIONS = """
ROLE_RANK = {
    "NONE": 0,
    "VIEWER": 1,
    "COMMENTER": 2,
    "EDITOR": 3,
    "OWNER": 4,
}


def normalize_role(role) -> str | None:
    key = str(role or "NONE").upper()
    return key if key in ROLE_RANK else None


def effective_role(actor_role: str, explicit_permission) -> str:
    base = normalize_role(actor_role) or "NONE"
    explicit = normalize_role(explicit_permission["role"]) or "NONE" if explicit_permission else "NONE"
    return explicit if ROLE_RANK[explicit] > ROLE_RANK[base] else base


def authorize_action(action: str, actor_role: str, explicit_permission, is_locked: int) -> tuple[bool, str, str | None]:
    role = effective_role(actor_role, explicit_permission)
    rank = ROLE_RANK[role]
    if action == "SHARE_PAGE":
        return (True, role, None) if rank >= ROLE_RANK["OWNER"] else (False, role, "PERMISSION_DENIED")
    if action in ("TRASH_PAGE", "RESTORE_PAGE"):
        return (True, role, None) if rank >= ROLE_RANK["EDITOR"] else (False, role, "PERMISSION_DENIED")
    if rank < ROLE_RANK["EDITOR"]:
        return (False, role, "PERMISSION_DENIED")
    if int(is_locked) == 1 and rank < ROLE_RANK["OWNER"]:
        return (False, role, "PAGE_LOCKED")
    return (True, role, None)
"""

_MOD_RETENTION = """
def evaluate_trash(page) -> tuple[bool, str | None]:
    if int(page["is_trashed"]) == 1:
        return (False, "ALREADY_IN_TRASH")
    return (True, None)


def evaluate_restore(page, retention_days: int) -> tuple[bool, str | None]:
    if int(page["is_trashed"]) != 1:
        return (False, "NOT_IN_TRASH")
    if int(page["days_in_trash"]) > int(retention_days):
        return (False, f"TRASH_EXPIRED_{int(retention_days)}D")
    return (True, None)
"""

_MOD_QUOTA = """
FREE_BLOCK_LIMIT = 1000
FREE_GUEST_LIMIT = 5


def check_block_quota(workspace, block_delta: int) -> tuple[bool, str | None]:
    if workspace["plan_tier"] == "FREE" and int(workspace["block_count"]) + int(block_delta) > FREE_BLOCK_LIMIT:
        return (False, "FREE_BLOCK_LIMIT")
    return (True, None)


def check_guest_quota(workspace, is_guest: int, existing_permission) -> tuple[bool, str | None]:
    if (
        int(is_guest) == 1
        and existing_permission is None
        and workspace["plan_tier"] == "FREE"
        and int(workspace["guest_count"]) >= FREE_GUEST_LIMIT
    ):
        return (False, "FREE_GUEST_LIMIT")
    return (True, None)
"""

_MOD_STORE = """
import sqlite3


def open_store(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def load_page_context(conn: sqlite3.Connection, page_id: str, principal: str):
    page = conn.execute(
        "SELECT page_id, workspace_id, parent_page_id, title, is_trashed, days_in_trash, "
        "is_locked, public_access, block_count, revision FROM pages WHERE page_id = ?",
        (page_id,),
    ).fetchone()
    if page is None:
        raise ValueError(f"Unknown page_id: {page_id}")
    workspace = conn.execute(
        "SELECT workspace_id, plan_tier, block_count, guest_count, storage_kb, last_event_id "
        "FROM workspaces WHERE workspace_id = ?",
        (page["workspace_id"],),
    ).fetchone()
    perm_id = f"{page_id}:{principal}"
    permission = conn.execute(
        "SELECT permission_id, page_id, principal, role, is_guest, status "
        "FROM page_permissions WHERE permission_id = ?",
        (perm_id,),
    ).fetchone()
    return page, workspace, permission


def record_ledger(conn: sqlite3.Connection, event: dict, outcome: dict) -> None:
    conn.execute(
        "INSERT INTO activity_ledger (event_id, workspace_id, page_id, action, actor_role, status, "
        "reason_code, resulting_role, block_delta, storage_kb_delta) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            outcome["event_id"],
            outcome["workspace_id"],
            outcome["page_id"],
            str(event["action"]),
            str(event["actor_role"]),
            outcome["status"],
            outcome["reason_code"],
            outcome["resulting_role"],
            outcome["block_delta"],
            outcome["storage_kb_delta"],
        ),
    )


def update_workspace_totals(
    conn: sqlite3.Connection,
    workspace_id: str,
    block_count: int,
    guest_count: int,
    storage_kb: str,
    last_event_id: str,
) -> None:
    conn.execute(
        "UPDATE workspaces SET block_count = ?, guest_count = ?, storage_kb = ?, last_event_id = ? "
        "WHERE workspace_id = ?",
        (block_count, guest_count, storage_kb, last_event_id, workspace_id),
    )


def update_page_state(
    conn: sqlite3.Connection,
    page_id: str,
    is_trashed: int,
    days_in_trash: int,
    is_locked: int,
    public_access: int,
    block_count: int,
    revision: int,
) -> None:
    conn.execute(
        "UPDATE pages SET is_trashed = ?, days_in_trash = ?, is_locked = ?, public_access = ?, "
        "block_count = ?, revision = ? WHERE page_id = ?",
        (is_trashed, days_in_trash, is_locked, public_access, block_count, revision, page_id),
    )


def upsert_permission(
    conn: sqlite3.Connection,
    perm_id: str,
    page_id: str,
    principal: str,
    role: str,
    is_guest: int,
    existing,
) -> None:
    if existing is not None:
        conn.execute(
            "UPDATE page_permissions SET role = ?, is_guest = ?, status = ? WHERE permission_id = ?",
            (role, is_guest, "ACTIVE", perm_id),
        )
    else:
        conn.execute(
            "INSERT INTO page_permissions (permission_id, page_id, principal, role, is_guest, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (perm_id, page_id, principal, role, is_guest, "ACTIVE"),
        )
"""

_MOD_ENTRY = """
from modern_notion.page_store import (
    load_page_context,
    open_store,
    record_ledger,
    update_page_state,
    update_workspace_totals,
    upsert_permission,
)
from modern_notion.permissions import authorize_action, normalize_role
from modern_notion.quota import check_block_quota, check_guest_quota
from modern_notion.retention import evaluate_restore, evaluate_trash
from modern_notion.storage_math import add_kb, format_kb, round_kb

TRASH_RETENTION_DAYS = __RETENTION_DAYS__
VALID_ACTIONS = {"CREATE_BLOCK", "UPDATE_PAGE", "SHARE_PAGE", "TRASH_PAGE", "RESTORE_PAGE"}


def _reject(conn, event: dict, workspace_id: str, page_id: str, role: str, reason_code: str) -> dict:
    outcome = {
        "event_id": str(event["event_id"]),
        "workspace_id": workspace_id,
        "page_id": page_id,
        "status": "REJECTED",
        "reason_code": reason_code,
        "resulting_role": role,
        "block_delta": 0,
        "storage_kb_delta": "0.00",
    }
    record_ledger(conn, event, outcome)
    conn.commit()
    return outcome


def execute_modern_notion_action(event: dict, db_path: str) -> dict:
    event_id = str(event["event_id"])
    page_id = str(event["page_id"])
    action = str(event["action"])
    actor_role = str(event.get("actor_role") or "VIEWER")
    principal = str(event.get("principal") or "member@acme.io")

    conn = open_store(db_path)
    try:
        page, workspace, permission = load_page_context(conn, page_id, principal)
        workspace_id = workspace["workspace_id"]

        if action not in VALID_ACTIONS:
            return _reject(conn, event, workspace_id, page_id, actor_role, "INVALID_ACTION")

        allowed, eff_role, auth_reason = authorize_action(action, actor_role, permission, page["is_locked"])
        if not allowed:
            return _reject(conn, event, workspace_id, page_id, eff_role, auth_reason)

        if action == "TRASH_PAGE":
            ok, reason = evaluate_trash(page)
            if not ok:
                return _reject(conn, event, workspace_id, page_id, eff_role, reason)
            update_page_state(
                conn, page_id, 1, 0, page["is_locked"], page["public_access"],
                page["block_count"], int(page["revision"]) + 1,
            )
            outcome = {
                "event_id": event_id, "workspace_id": workspace_id, "page_id": page_id,
                "status": "APPLIED", "reason_code": "MOVED_TO_TRASH",
                "resulting_role": eff_role, "block_delta": 0, "storage_kb_delta": "0.00",
            }
            record_ledger(conn, event, outcome)
            conn.commit()
            return outcome

        if action == "RESTORE_PAGE":
            ok, reason = evaluate_restore(page, TRASH_RETENTION_DAYS)
            if not ok:
                return _reject(conn, event, workspace_id, page_id, eff_role, reason)
            update_page_state(
                conn, page_id, 0, 0, page["is_locked"], page["public_access"],
                page["block_count"], int(page["revision"]) + 1,
            )
            outcome = {
                "event_id": event_id, "workspace_id": workspace_id, "page_id": page_id,
                "status": "APPLIED", "reason_code": "RESTORED",
                "resulting_role": eff_role, "block_delta": 0, "storage_kb_delta": "0.00",
            }
            record_ledger(conn, event, outcome)
            conn.commit()
            return outcome

        if int(page["is_trashed"]) == 1:
            return _reject(conn, event, workspace_id, page_id, eff_role, "PAGE_IN_TRASH")

        if action == "SHARE_PAGE":
            target_role = normalize_role(event.get("target_role"))
            target_principal = str(event.get("target_principal") or "").strip()
            if not target_role or target_role == "NONE" or not target_principal:
                return _reject(conn, event, workspace_id, page_id, eff_role, "INVALID_EVENT")
            is_guest = 1 if event.get("is_guest") else 0
            perm_id = f"{page_id}:{target_principal}"
            existing = conn.execute(
                "SELECT permission_id, is_guest FROM page_permissions WHERE permission_id = ?",
                (perm_id,),
            ).fetchone()
            ok, reason = check_guest_quota(workspace, is_guest, existing)
            if not ok:
                return _reject(conn, event, workspace_id, page_id, eff_role, reason)
            upsert_permission(conn, perm_id, page_id, target_principal, target_role, is_guest, existing)
            new_guests = int(workspace["guest_count"]) + (1 if existing is None and is_guest == 1 else 0)
            next_public = (
                (1 if event["public_access"] else 0)
                if "public_access" in event and event["public_access"] is not None
                else page["public_access"]
            )
            update_page_state(
                conn, page_id, page["is_trashed"], page["days_in_trash"], page["is_locked"],
                next_public, page["block_count"], int(page["revision"]) + 1,
            )
            update_workspace_totals(
                conn, workspace_id, workspace["block_count"], new_guests, workspace["storage_kb"], event_id,
            )
            outcome = {
                "event_id": event_id, "workspace_id": workspace_id, "page_id": page_id,
                "status": "APPLIED", "reason_code": "SHARE_UPDATED",
                "resulting_role": eff_role, "block_delta": 0, "storage_kb_delta": "0.00",
            }
            record_ledger(conn, event, outcome)
            conn.commit()
            return outcome

        block_delta = int(event.get("block_delta") or 0)
        content_bytes = int(event.get("content_bytes") or 0)
        if action == "CREATE_BLOCK":
            if block_delta <= 0 or content_bytes < 0:
                return _reject(conn, event, workspace_id, page_id, eff_role, "INVALID_EVENT")
            ok, reason = check_block_quota(workspace, block_delta)
            if not ok:
                return _reject(conn, event, workspace_id, page_id, eff_role, reason)
            kb_delta = round_kb(content_bytes)
            kb_str = format_kb(kb_delta)
            update_page_state(
                conn, page_id, page["is_trashed"], page["days_in_trash"], page["is_locked"],
                page["public_access"], int(page["block_count"]) + block_delta, int(page["revision"]) + 1,
            )
            update_workspace_totals(
                conn, workspace_id, int(workspace["block_count"]) + block_delta,
                workspace["guest_count"], add_kb(workspace["storage_kb"], kb_delta), event_id,
            )
            outcome = {
                "event_id": event_id, "workspace_id": workspace_id, "page_id": page_id,
                "status": "APPLIED", "reason_code": "BLOCK_CREATED",
                "resulting_role": eff_role, "block_delta": block_delta, "storage_kb_delta": kb_str,
            }
            record_ledger(conn, event, outcome)
            conn.commit()
            return outcome

        # UPDATE_PAGE
        if content_bytes < 0:
            return _reject(conn, event, workspace_id, page_id, eff_role, "INVALID_EVENT")
        kb_delta = round_kb(content_bytes)
        kb_str = format_kb(kb_delta)
        next_locked = (
            (1 if event["lock_page"] else 0)
            if "lock_page" in event and event["lock_page"] is not None
            else page["is_locked"]
        )
        update_page_state(
            conn, page_id, page["is_trashed"], page["days_in_trash"], next_locked,
            page["public_access"], page["block_count"], int(page["revision"]) + 1,
        )
        update_workspace_totals(
            conn, workspace_id, workspace["block_count"], workspace["guest_count"],
            add_kb(workspace["storage_kb"], kb_delta), event_id,
        )
        outcome = {
            "event_id": event_id, "workspace_id": workspace_id, "page_id": page_id,
            "status": "APPLIED", "reason_code": "PAGE_UPDATED",
            "resulting_role": eff_role, "block_delta": 0, "storage_kb_delta": kb_str,
        }
        record_ledger(conn, event, outcome)
        conn.commit()
        return outcome
    finally:
        conn.close()
"""


def _make_bundle(retention_days: int, rounding_mode: str = "ROUND_HALF_EVEN") -> dict[str, str]:
    storage = (
        _MOD_STORAGE
        .replace("__ROUND_CONST__", "ROUND_MODE")
        .replace("__ROUND_MODE__", rounding_mode)
    )
    entry = _MOD_ENTRY.replace("__RETENTION_DAYS__", str(retention_days))
    return {
        "modern_notion/__init__.py": "",
        "modern_notion/storage_math.py": storage,
        "modern_notion/permissions.py": _MOD_PERMISSIONS,
        "modern_notion/retention.py": _MOD_RETENTION,
        "modern_notion/quota.py": _MOD_QUOTA,
        "modern_notion/page_store.py": _MOD_STORE,
        "modern_notion_engine.py": entry,
    }


WEB_SERVER = {"modern_notion_app.py": NOTION_PORT["modern_notion_app.py"],
              **AppSpec.from_project(load_project(ROOT_DIR / NOTION_PROJECT)).assets()}
BUNDLE_15D = {**_make_bundle(15, "ROUND_HALF_EVEN"), **WEB_SERVER}
BUNDLE_30D = {**_make_bundle(30, "ROUND_HALF_EVEN"), **WEB_SERVER}
BUNDLE_HALF_UP_15D = {**_make_bundle(15, "ROUND_HALF_UP"), **WEB_SERVER}


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("EQUIVGATE_PROJECT", NOTION_PROJECT)
    summary = reset_demo_state()
    assert summary["project"] == "notion-workspace" and summary["train_cases"] == 40
    assert summary["baseline_rows"] == {"workspaces": 3, "pages": 29, "page_permissions": 8, "activity_ledger": 0}
    yield TestClient(app)


def _report(row: dict) -> dict:
    raw = row["report_json"]
    return {**row, **(json.loads(raw) if isinstance(raw, str) else raw)}


def _meta(client: TestClient, run_id: str) -> dict:
    return client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()["meta"]


def test_notion_plugin_passes_end_to_end_node_legacy_to_python_bundle(client: TestClient) -> None:
    project = client.get("/api/project", headers=ENGINEER).json()
    assert project["id"] == "notion-workspace" and project["case"]["noun"] == "event"
    assert [r["id"] for r in project["rules"]] == [RULE_ID]

    worker = Worker(generator(BUNDLE_15D, BUNDLE_30D))
    run_id = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER).json()["run_id"]

    # Loop 1: Node.js legacy (15d trash retention) vs multi-module Python (15d); 6 events in 16-30d await approval.
    assert worker.run_once()
    status = client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()
    assert status["meta"]["state"] == "AWAITING_APPROVAL", status["meta"].get("error")
    train = _report(latest_replay(status["replay_runs"], "train"))
    assert (train["matched"], train["total"], train["migration_bug_count"]) == (34, 40, 0)
    assert train["db_row_mismatch_count"] == 0
    assert train["awaiting_rules"] == {RULE_ID: 6}
    assert {c["case_id"][:2] for c in train["regulatory_conflicts"]} == {"EV"}
    holdout = latest_replay(status["replay_runs"], "holdout")
    assert holdout["migration_bug_count"] == 0 and holdout["regulatory_conflict_count"] > 0

    # RBAC approval gate: engineer 403, wrong rule 422, compliance officer 200 -> Loop 2 queued.
    ruling = {"run_id": run_id, "rule_id": RULE_ID, "rationale": "Workspace Data Retention Policy 2026-11 Sec 3 verified."}
    assert client.post("/api/compliance/ruling", json=ruling, headers=ENGINEER).status_code == 403
    assert client.post("/api/compliance/ruling", json={**ruling, "rule_id": "FCAD-2026-09-S2.1"}, headers=OFFICER).status_code == 422
    approved = client.post("/api/compliance/ruling", json=ruling, headers=OFFICER)
    assert approved.status_code == 200 and approved.json()["pending_rules"] == []
    assert _meta(client, run_id)["state"] == "APPROVED"

    # Loop 2: 30d Python bundle matches Node.js oracle on train and hidden holdout.
    assert worker.run_once()
    status = client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()
    assert status["meta"]["state"] == "CERTIFIED", status["meta"].get("error")
    train2 = _report(latest_replay(status["replay_runs"], "train"))
    holdout2 = latest_replay(status["replay_runs"], "holdout")
    assert (train2["status"], train2["matched"], train2["total"]) == ("EQUIVALENT", 40, 40)
    assert holdout2["status"] == "EQUIVALENT" and holdout2["matched"] == holdout2["total"] > 40
    # 6 restores in 16-30d + 3 TRASH_EXPIRED_15D -> 30D (>30d) + 1 knock-on CREATE_BLOCK on restored PG-106.
    assert train2["expected_change_count"] == 10
    assert train2["total_dollar_drift"] == "0.00" and train2["db_row_mismatch_count"] == 0

    # Signed certificate cites Node legacy hash, all 7 candidate modules, boundary ages, and V8 coverage.
    cert = client.get(f"/api/certificate/{run_id}", headers=ENGINEER).json()
    body = cert["json"]
    assert cert["verification"]["ok"] is True, cert["verification"]
    assert body["cutover_ready"] is True and body["signature"]["algorithm"] == "Ed25519"
    assert body["project"]["id"] == "notion-workspace" and body["project"]["sha256"] == load_project().sha256
    assert body["legacy_code_sha256"] == legacy_code_sha256(load_project())
    submitted_paths = {f["path"] for f in body["modern_artifact"]["files"]}
    assert submitted_paths == set(BUNDLE_30D)
    [rule] = body["rules"]
    assert rule["id"] == RULE_ID and rule["applied"] and rule["approval"]["officer_sub"] == "demo-compliance_officer"
    assert body["coverage"]["holdout"]["boundary_cases_complete"] is True
    assert body["coverage"]["holdout"]["legacy_lines_percent"] >= 95.0
    assert body["coverage"]["holdout"]["outcomes"].keys() >= {
        "BLOCK_CREATED", "PAGE_UPDATED", "SHARE_UPDATED", "RESTORED",
        "TRASH_EXPIRED_30D", "FREE_BLOCK_LIMIT", "FREE_GUEST_LIMIT", "PAGE_LOCKED",
    }
    assert "40/40" in cert["markdown"] and RULE_ID in cert["markdown"]

    # Release controller: SHADOW -> second approver -> PRODUCTION -> ledger verification.
    commit = {"run_id": run_id, "certificate_summary": "Notion workspace JS->Python cutover"}
    assert client.post("/api/cutover/commit", json={**commit, "mode": "SHADOW"}, headers=OFFICER).status_code == 200
    assert client.post(f"/api/releases/{run_id}/approve", headers=SECOND).status_code == 200
    prod = client.post("/api/cutover/commit", json={**commit, "mode": "PRODUCTION"}, headers=OFFICER)
    assert prod.status_code == 200, prod.text
    assert _meta(client, run_id)["state"] == "RELEASED"
    assert client.get("/api/ledger/verify", headers=ENGINEER).json()["ok"] is True


def test_notion_holdout_catches_half_up_storage_rounding_bug_training_missed(client: TestClient) -> None:
    run_id = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER).json()["run_id"]
    assert Worker(generator(BUNDLE_HALF_UP_15D, BUNDLE_30D)).run_once()
    status = client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()
    train = latest_replay(status["replay_runs"], "train")
    assert train["migration_bug_count"] == 0
    assert status["meta"]["state"] == "FAILED"
    assert "Holdout replay failed" in status["meta"]["error"]


def test_node_legacy_code_and_runner_tampering_blocks_release(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    worker = Worker(generator(BUNDLE_15D, BUNDLE_30D))
    run_id = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER).json()["run_id"]
    assert worker.run_once()
    assert client.post(
        "/api/compliance/ruling",
        json={"run_id": run_id, "rule_id": RULE_ID, "rationale": "ok"},
        headers=OFFICER,
    ).status_code == 200
    assert worker.run_once()

    import control.release as release

    monkeypatch.setattr(release, "legacy_code_sha256", lambda: "e" * 64)
    res = client.post(
        "/api/cutover/commit",
        json={"run_id": run_id, "mode": "SHADOW", "certificate_summary": "x"},
        headers=OFFICER,
    )
    assert res.status_code == 409 and "Legacy code changed since certification" in res.json()["detail"]

    # Also verify runner.js is covered by legacy_code_sha256.
    adapter = NodeFunctionSystem(
        module="entrypoint.js",
        function="executeNotionAction",
        code_dir=ROOT_DIR / "plugins" / "notion_workspace" / "legacy" / "engine",
    )
    assert any(label == "runner/runner.js" for label, _ in adapter.hash_entries())


def test_node_runner_hash_and_adapter_errors_and_timeout_kills_process(tmp_path: Path) -> None:
    # Runner modification changes legacy_code_sha256.
    runner_copy = tmp_path / "runner.js"
    shutil.copyfile(ROOT_DIR / "engine" / "node_runner" / "runner.js", runner_copy)
    base_adapter = NodeFunctionSystem(
        module="entrypoint.js",
        function="executeNotionAction",
        code_dir=ROOT_DIR / "plugins" / "notion_workspace" / "legacy" / "engine",
        runner_path=runner_copy,
    )
    before = legacy_code_sha256(SimpleNamespace(legacy=base_adapter))
    runner_copy.write_text(runner_copy.read_text(encoding="utf-8") + "\n// runner touched\n", encoding="utf-8")
    assert legacy_code_sha256(SimpleNamespace(legacy=base_adapter)) != before

    # Missing required Node config key fails cleanly.
    cfg = yaml.safe_load((ROOT_DIR / NOTION_PROJECT).read_text(encoding="utf-8"))
    del cfg["systems"]["legacy"]["module"]
    bad_cfg = tmp_path / "bad_project.yaml"
    bad_cfg.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="module"):
        load_project(bad_cfg)

    # JS syntax error raises SystemRunError.
    bad_dir = tmp_path / "bad_js"
    bad_dir.mkdir()
    (bad_dir / "broken.js").write_text("function oops( {", encoding="utf-8")
    db_file = tmp_path / "empty.db"
    sqlite3.connect(db_file).close()
    bad_adapter = NodeFunctionSystem(module="broken.js", function="oops", code_dir=bad_dir)
    with pytest.raises(SystemRunError, match="Node legacy system failed"):
        bad_adapter.run_batch([{"id": 1}], StateHandle(db_file))

    # Infinite loop JS legacy with trace_coverage=True times out and leaves no process behind.
    tag = uuid.uuid4().hex[:10]
    loop_dir = tmp_path / f"loop_js_{tag}"
    loop_dir.mkdir()
    (loop_dir / "spin.js").write_text(
        "function spin(item, dbPath, params) { while (true) {} }\nmodule.exports = { spin };\n",
        encoding="utf-8",
    )
    spin_adapter = NodeFunctionSystem(module="spin.js", function="spin", code_dir=loop_dir, timeout_seconds=1)
    with pytest.raises(SystemRunError, match="exceeded 1s timeout"):
        spin_adapter.run_batch_with_coverage([{"id": 1}], StateHandle(db_file))
    time.sleep(0.2)
    ps = subprocess.run(["ps", "-ax", "-o", "pid=,command="], capture_output=True, text=True, check=True)
    assert not any(tag in line for line in ps.stdout.splitlines()), "Orphaned Node process remained after timeout"


def test_node_coverage_traces_all_js_modules_and_the_module_plan(tmp_path: Path) -> None:
    js_dir = tmp_path / "multi_js"
    js_dir.mkdir()
    (js_dir / "helper.js").write_text(
        "function compute(x) {\n  if (x > 10) {\n    return x * 2;\n  }\n  return x + 1;\n}\nmodule.exports = { compute };\n",
        encoding="utf-8",
    )
    (js_dir / "entry.js").write_text(
        'const { compute } = require("./helper");\nfunction run(item) { return { val: compute(item.x) }; }\nmodule.exports = { run };\n',
        encoding="utf-8",
    )
    db_file = tmp_path / "multi.db"
    sqlite3.connect(db_file).close()
    adapter = NodeFunctionSystem(module="entry.js", function="run", code_dir=js_dir)
    res_partial, total_partial, hits_partial = adapter.run_batch_with_coverage([{"x": 5}], StateHandle(db_file))
    assert res_partial == [{"val": 6}]
    assert "helper.js:3" in total_partial and "helper.js:3" not in hits_partial
    assert "helper.js:5" in hits_partial
    assert any(str(line).startswith("entry.js:") for line in hits_partial)

    res_full, total_full, hits_full = adapter.run_batch_with_coverage([{"x": 5}, {"x": 20}], StateHandle(db_file))
    assert res_full == [{"val": 6}, {"val": 40}]
    assert hits_full == total_full

    # The planner splits NodeFunctionSystem into one bridged module task per legacy JS file.
    project = load_project(ROOT_DIR / NOTION_PROJECT)
    plan = plan_migration(project)
    # ...plus one task porting the web server that serves the frontend.
    assert plan.mode == "module" and plan.language == "javascript" and len(plan.tasks) == 7
    assert plan.tasks[-1].owned_files == ("modern_notion_app.py",) and plan.tasks[-1].contract["app"]
    entry = plan.tasks[-2]
    assert entry.is_entry and entry.contract["legacy_entrypoint"] == "executeNotionAction"
    assert entry.owned_files == ("modern_notion_engine.py",)


def test_notion_legacy_web_app_serves_ui_and_executes_actions(tmp_path: Path) -> None:
    from engine.plugins import _find_node

    node_bin = _find_node()
    assert node_bin is not None
    db_copy = tmp_path / "notion_ui.db"
    shutil.copyfile(ROOT_DIR / "data" / "notion_master.db", db_copy)

    port_file = tmp_path / "port.txt"
    boot_script = (
        'const fs = require("node:fs");\n'
        f'const {{ createServer }} = require({json.dumps(str(ROOT_DIR / "plugins/notion_workspace/legacy/server.js"))});\n'
        f'const srv = createServer({json.dumps(str(db_copy))});\n'
        'srv.listen(0, "127.0.0.1", () => {\n'
        f'  fs.writeFileSync({json.dumps(str(port_file))}, String(srv.address().port));\n'
        '});\n'
    )
    proc = subprocess.Popen(
        [node_bin, "-e", boot_script],
        cwd=str(ROOT_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        for _ in range(50):
            if port_file.exists():
                break
            time.sleep(0.05)
        assert port_file.exists(), "Notion legacy HTTP server failed to bind"
        base = f"http://127.0.0.1:{port_file.read_text(encoding='utf-8').strip()}"

        with urllib.request.urlopen(base + "/") as resp:
            html = resp.read().decode("utf-8")
            assert resp.status == 200 and "Acme Workspace" in html

        with urllib.request.urlopen(base + "/api/workspace") as resp:
            snap = json.loads(resp.read().decode("utf-8"))
            assert len(snap["workspaces"]) == 3 and len(snap["pages"]) == 29

        req = urllib.request.Request(
            base + "/api/action",
            data=json.dumps({
                "page_id": "PG-105",
                "action": "RESTORE_PAGE",
                "actor_role": "OWNER",
                "trash_retention_days": 15,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            assert res["outcome"]["status"] == "REJECTED"
            assert res["outcome"]["reason_code"] == "TRASH_EXPIRED_15D"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
