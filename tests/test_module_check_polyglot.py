"""Java and Node.js -> modular Python: the module checks, and whole runs from River Pilot's code to a release."""

from __future__ import annotations

import json
import urllib.request
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

import pytest
from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import mint_persona_token
from control import external as ext
from control import runs as rs
from control.candidates import CandidateRegistry
from control.runs import RunStore
from engine.project import load_project
from scripts.reset_demo import reset_demo_state
from module_check import polyglot as pg
from module_check.planner import plan_migration
from module_check.verifier import ModuleVerifier
from tests.polyglot_ports import NOTION_PORT
from tests.reference_port import merged, planted, reference_port
from tests.river import ENGINEER, OFFICER, approve, generator_headers, start, submit, wait_for, work_in_background

SECOND = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='release-approver')}"}


def by_modern_file(tasks: dict[str, Any]) -> dict[str, str]:
    return {t["owned_files"][0]: t["id"] for t in tasks["tasks"]}


def check_modules(client: TestClient, run_id: str, gen: dict[str, str], files: dict[str, str]) -> dict[str, dict[str, Any]]:
    """What River Pilot's workers do before the lead submits: every module through the module check."""
    out = {}
    for path, task in by_modern_file(client.get(f"/api/runs/{run_id}/tasks", headers=gen).json()).items():
        res = client.post(f"/api/runs/{run_id}/check-module", json={"task": task, "files": {path: files[path]}}, headers=gen)
        assert res.status_code == 200, res.text
        out[path] = res.json()
    return out


def failed(verdicts: dict[str, dict[str, Any]]) -> list[str]:
    return [path for path, verdict in verdicts.items() if not verdict["ok"]]


def whole_run(client: TestClient, port: dict[str, str], bug: dict[str, tuple[str, str]], bad_name: str, rule_id: str,
              rule_edit: dict[str, tuple[str, str]], after_loop1: Callable[[str], None] = lambda run_id: None) -> str:
    """Loop 1 with a bug that the module check catches, the approval, Loop 2 and both releases."""
    ext.reset_caches()
    run_id = start(client)
    gen = generator_headers(client, run_id)
    job = work_in_background()
    wait_for(run_id, rs.GENERATING)
    verdicts = check_modules(client, run_id, gen, planted(port, bug))
    assert failed(verdicts) == list(bug) and verdicts[next(iter(bug))]["critique"]["function"] == bad_name
    assert not failed(check_modules(client, run_id, gen, port))
    assert client.post(f"/api/runs/{run_id}/candidates", json={"files": port}, headers=gen).status_code == 200
    job.join(timeout=120)
    assert RunStore().get(run_id)["state"] == rs.AWAITING_APPROVAL, RunStore().get(run_id)["error"]
    after_loop1(run_id)

    approve(client, run_id, rule_id)
    job = work_in_background()
    wait_for(run_id, rs.VERIFYING)
    assert failed(check_modules(client, run_id, gen, port)) == list(rule_edit)  # the rule changes this module only
    changed = planted(port, rule_edit)
    assert not failed(check_modules(client, run_id, gen, changed))
    assert client.post(f"/api/runs/{run_id}/candidates", json={"files": changed}, headers=gen).status_code == 200
    job.join(timeout=120)
    assert RunStore().get(run_id)["state"] == rs.CERTIFIED, RunStore().get(run_id)["error"]

    assert client.get(f"/api/certificate/{run_id}", headers=ENGINEER).json()["verification"]["ok"] is True
    commit = {"run_id": run_id, "certificate_summary": "release"}
    shadow = client.post("/api/cutover/commit", json={**commit, "mode": "SHADOW"}, headers=OFFICER)
    assert shadow.status_code == 200 and shadow.json()["intercepted"] is True
    assert client.post(f"/api/releases/{run_id}/approve", headers=SECOND).status_code == 200
    live = client.post("/api/cutover/commit", json={**commit, "mode": "PRODUCTION"}, headers=OFFICER)
    assert live.status_code == 200 and live.json()["committed"] is True
    assert RunStore().get(run_id)["state"] == rs.RELEASED
    return run_id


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


# --- Java: the small shop in tests/samples --------------------------------------------------------------

SHOP_JAVA = "tests/samples/shop/java.yaml"


def shop_port() -> dict[str, str]:
    return merged(reference_port(load_project("tests/samples/shop/python.yaml")))  # the same program, already in Python


def test_java_verifier_catches_constant_row_and_entry_bugs_and_passes_a_clean_port(tmp_path: Path) -> None:
    project, port = load_project(SHOP_JAVA), shop_port()
    project.seed()
    plan = plan_migration(project)
    mv = ModuleVerifier(project, plan, project.inputs.cases("train"), project.baseline_path, tmp_path / "mv")
    ref = mv.prepare()
    assert ref["language"] == "java" and ref["cases"] == ref["entry_cases"] == 20
    assert ref["probes"] > 90 and ref["stateful_probes"] > 50

    def check(path: str, old: str = "", new: str = "") -> Any:
        assert not old or port[path].count(old) == 1
        return mv.verify(next(t for t in plan.tasks if t.owned_files == (path,)), {path: port[path].replace(old, new) if old else port[path]}, 1)

    for path in port:
        assert check(path).ok, f"{path} failed: {check(path).critique}"

    # 1. Constant scale bug (ZERO = Decimal("0") instead of Decimal("0.00")) is caught.
    constant = check("shop_parts/money.py", 'Decimal("0.00")', 'Decimal("0")')
    assert not constant.ok and constant.critique.function == "ZERO" and constant.critique.check == "probe"

    # 2. A wrong database row is caught with table and row evidence.
    rows = check("shop_parts/store.py", "(stock, orders, sku)", "(stock, orders + 1, sku)")
    assert not rows.ok and rows.critique.check == "probe" and rows.critique.function == "take_stock"
    assert rows.critique.evidence.get("table") == "items"

    # 3. Entry-point divergence (stub_miss) is caught without any other module present.
    entry = check("new_shop.py", 'total_price(Decimal(item["price"]), quantity)', 'total_price(Decimal(item["price"]), quantity + 1)')
    assert not entry.ok and entry.critique.check == "replay" and "total_price" in entry.critique.observed_divergence

    # 4. No known order reaches the largest discount, so a wrong one passes here.
    assert check("shop_parts/pricing.py", 'Decimal("0.50")', 'Decimal("0.60")').ok


def test_java_run_certifies_and_releases_through_loop1_and_loop2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", SHOP_JAVA)
    reset_demo_state()
    whole_run(TestClient(app), shop_port(), {"shop_parts/money.py": ('Decimal("0.00")', 'Decimal("0")')}, "ZERO",
              "SHOP-LIMIT-20", {"new_shop.py": ("'max_quantity': 10", "'max_quantity': 20")})


# --- Node.js notion_workspace ---------------------------------------------------------------------------


def test_notion_node_verifier_catches_constant_row_and_entry_bugs_and_passes_clean_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/notion_workspace/project.yaml")
    project = load_project()
    plan = plan_migration(project)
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


def test_notion_node_run_certifies_and_releases_through_loop1_and_loop2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/notion_workspace/project.yaml")
    reset_demo_state()
    client = TestClient(app)

    def the_migrated_app_runs_next_to_the_old_one(run_id: str) -> None:
        assert CandidateRegistry().latest(run_id)["file_count"] == 10  # 7 modules and the frontend
        workspace = CandidateRegistry().workspace_root / run_id
        assert (workspace / "modern_notion_app.py").is_file()
        assert (workspace / "web" / "index.html").read_text(encoding="utf-8") == (
            Path("plugins/notion_workspace/legacy/web/index.html").read_text(encoding="utf-8"))
        app_info = client.get(f"/api/workspace/{run_id}/app", headers=ENGINEER).json()
        assert app_info["available"] is True and app_info["running"] is None
        running = client.post(f"/api/workspace/{run_id}/app/start", headers=ENGINEER).json()["running"]
        try:
            for side in ("modernized", "legacy"):
                with urllib.request.urlopen(running[side] + "/api/workspace", timeout=10) as res:
                    assert json.loads(res.read())["pages"]
            assert client.get(f"/api/workspace/{run_id}/app", headers=ENGINEER).json()["running"] == running
        finally:
            assert client.post(f"/api/workspace/{run_id}/app/stop", headers=ENGINEER).json() == {"stopped": True}

    whole_run(client, NOTION_PORT, {"modern_notion/quota.py": ("FREE_BLOCK_LIMIT = 1000", "FREE_BLOCK_LIMIT = 999")},
              "FREE_BLOCK_LIMIT", "POLICY-2026-11-S3",
              {"modern_notion_engine.py": ("TRASH_RETENTION_DAYS = 15", "TRASH_RETENTION_DAYS = 30")},
              the_migrated_app_runs_next_to_the_old_one)


APP = "modern_notion_app.py"


@pytest.mark.parametrize("change, says", [
    ({APP: None}, "The code has no modern_notion_app.py"),
    # Each side is right on its own: the known cases never choose another retention than the default.
    ({"modern_notion_engine.py": ("retention_days = int(trash_retention_days)", "retention_days = 15")}, "comes from modern_notion_engine.py"),
    ({"modern_notion/storage_math.py": ("if rem > 5 or (rem == 5 and hundredths % 2 != 0):", "if rem >= 5:")}, "2.05"),
    ({"modern_notion_engine.py": ("db_path, trash_retention_days=TRASH_RETENTION_DAYS):", "db_path):\n    trash_retention_days = 15")},
     "unexpected keyword argument"),
    ({APP: ('".css": "text/css; charset=utf-8"', '".css": "text/css"')}, "text/css"),
    ({APP: ("import json", "import json, no_such_module")}, "no_such_module"),
    ({APP: ('if __name__ == "__main__":', 'if __name__ == "never":')}, "did not start"),
    ({"web/index.html": "<p>another page</p>"}, "web/index.html is changed"),
])
def test_a_run_whose_web_server_is_wrong_is_not_certified(monkeypatch: pytest.MonkeyPatch, change, says: str) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/notion_workspace/project.yaml")
    reset_demo_state()
    ext.reset_caches()
    client = TestClient(app)
    run_id = start(client)
    gen, files = generator_headers(client, run_id), dict(NOTION_PORT)
    for path, new in change.items():
        if isinstance(new, tuple):
            assert files[path].count(new[0]) == 1
        files[path] = files[path].replace(*new) if isinstance(new, tuple) else new
    files = {path: text for path, text in files.items() if text is not None}

    job = work_in_background()
    wait_for(run_id, rs.GENERATING)
    check = client.post(f"/api/runs/{run_id}/check-candidate", json={"files": files}, headers=gen).json()["replay"]
    assert check["migration_bug_count"] == 1 and says in json.dumps(check["web_server"]["problem"])
    assert client.post(f"/api/runs/{run_id}/candidates", json={"files": files}, headers=gen).status_code == 200
    job.join(timeout=120)
    assert RunStore().get(run_id)["state"] == rs.FAILED
    assert "The web server is wrong" in RunStore().get(run_id)["error"]


def test_notion_holdout_catches_a_quota_bug_after_every_module_passes_training(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", "plugins/notion_workspace/project.yaml")
    reset_demo_state()
    ext.reset_caches()
    client = TestClient(app)
    run_id = start(client)
    # Refuses the block that reaches the limit exactly, which no known case or browser request does.
    buggy = planted(NOTION_PORT, {"modern_notion/quota.py": (
        "int(block_delta) > FREE_BLOCK_LIMIT", "int(block_delta) >= FREE_BLOCK_LIMIT")})
    assert submit(client, run_id, generator_headers(client, run_id), buggy, rs.GENERATING) == rs.FAILED
    assert "Holdout replay failed" in RunStore().get(run_id)["error"]


def test_runs_list_shows_earlier_runs_newest_first_with_their_generator() -> None:
    from control import db as dbmod
    from engine.ledger import transaction

    reset_demo_state()
    store = RunStore()
    with transaction(store.engine) as conn:
        for run_id, created, generator in (("run-aaaa0001", "2026-01-01T00:00:00+00:00", "agent"),
                                           ("run-aaaa0002", "2026-01-02T00:00:00+00:00", "external")):
            conn.execute(dbmod.runs.insert().values(
                run_id=run_id, created_at=created, updated_at=created, submitter_sub="demo-engineer",
                submitter_role="engineer", mode="SHADOW", state="CERTIFIED", version=0, stage_history="[]"))
            conn.execute(dbmod.jobs.insert().values(
                run_id=run_id, kind="LOOP1", status="succeeded", attempts=1,
                payload_json=json.dumps({"generator": generator}),
                created_at=created, updated_at=created))
    client = TestClient(app)
    resp = client.get("/api/runs", headers=ENGINEER)
    assert resp.status_code == 200
    runs = resp.json()["runs"]
    assert [r["run_id"] for r in runs] == ["run-aaaa0002", "run-aaaa0001"]
    assert runs[0]["generator"] == "external" and runs[0]["state"] == "CERTIFIED"
    assert runs[1]["generator"] == "agent"  # from before River Pilot wrote every run's code
    assert client.get("/api/runs").status_code in (401, 403)
