"""Multi-module candidates: a legacy system of many files can become a modern package of many modules.

A candidate is a bundle of files behind one manifest hash. Done when: a multi-module candidate is
verified and certified end to end, its modules import each other inside the sandbox, editing any
one module after certification blocks release, and unsafe bundles are rejected.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import mint_persona_token
from control.candidates import (
    CandidateDrafts,
    CandidateRegistry,
    CandidateRejected,
    check_bundle, MAX_BUNDLE_FILES,
    module_name,
    normalize_path,
    run_workspace,
)
from engine.project import ROOT_DIR
from control.release import verify_run_certificate
from control.worker import Worker
from control import db
from engine.artifacts import ArtifactStore
from engine.audit_store import AuditStore
from engine.sandbox_runner import run_candidate_sandbox
from scripts.reset_demo import reset_demo_state
from tests.fakes import ENGINE_15D, ENGINE_30D, RULE_ID, generator

ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}

ENTRY = "modern_claims_engine.py"
MONEY = "modern_claims/money.py"
FILES = sorted([ENTRY, MONEY])  # manifests list files in path order
MONEY_SRC = '''from decimal import Decimal, ROUND_DOWN

CENT = Decimal("0.01")


def _q(val: Decimal) -> Decimal:
    return val.quantize(CENT, rounding=ROUND_DOWN)
'''
_HELPERS = '''from decimal import Decimal, ROUND_DOWN

CENT = Decimal("0.01")

def _q(val: Decimal) -> Decimal:
    return val.quantize(CENT, rounding=ROUND_DOWN)
'''


def split(engine_src: str) -> dict[str, str]:
    """The fake engine as two modules: rounding helpers in a package, the entry point importing them."""
    assert _HELPERS in engine_src
    entry = engine_src.replace(_HELPERS, "from decimal import Decimal\n\nfrom modern_claims.money import _q\n")
    return {ENTRY: entry, MONEY: MONEY_SRC}


@pytest.fixture()
def client() -> TestClient:
    reset_demo_state()
    return TestClient(app)


def certify_bundle(client: TestClient) -> str:
    res = client.post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER)
    assert res.status_code == 200, res.text
    run_id = res.json()["run_id"]
    worker = Worker(generator(split(ENGINE_15D), split(ENGINE_30D)))  # type: ignore[arg-type]
    assert worker.run_once()
    res = client.post("/api/compliance/ruling", json={"run_id": run_id, "rule_id": RULE_ID, "rationale": "x"},
                      headers=OFFICER)
    assert res.status_code == 200, res.text
    assert worker.run_once()
    state = client.get(f"/api/runs/{run_id}/status", headers=ENGINEER).json()["meta"]["state"]
    assert state == "CERTIFIED", state
    return run_id


def _shadow(client: TestClient, run_id: str):
    return client.post(
        "/api/cutover/commit", json={"run_id": run_id, "mode": "SHADOW", "certificate_summary": "x"}, headers=OFFICER
    )


def _new_run() -> str:
    """A fresh run with pinned inputs (its generator job is queued but never run here)."""
    reset_demo_state()
    res = TestClient(app).post("/api/runs/start", json={"mode": "SHADOW"}, headers=ENGINEER)
    assert res.status_code == 200, res.text
    return res.json()["run_id"]


# --- End to end --------------------------------------------------------------------------------------


def test_multi_module_candidate_is_certified_and_released(client: TestClient) -> None:
    run_id = certify_bundle(client)
    doc = client.get(f"/api/certificate/{run_id}", headers=ENGINEER).json()
    assert doc["verification"]["ok"] is True, doc["verification"]
    art = doc["json"]["modern_artifact"]
    assert [f["path"] for f in art["files"]] == FILES
    assert art["entry"] == {"path": ENTRY, "module": "modern_claims_engine", "function": "adjudicate_modern_claim"}
    assert art["line_count"] == sum(f["lines"] for f in art["files"])
    assert "modern_claims/money.py" in doc["markdown"]

    code = client.get(f"/api/workspace/modern-code?run_id={run_id}", headers=ENGINEER).json()
    assert code["entry"] == ENTRY and [f["path"] for f in code["files"]] == FILES
    assert code["code"] == split(ENGINE_30D)[ENTRY]
    # The readable workspace copy is the package tree, with no file left over from earlier candidates.
    workspace = run_workspace(run_id)
    assert sorted(str(p.relative_to(workspace)) for p in workspace.rglob("*.py")) == FILES
    assert (workspace / MONEY).read_text() == MONEY_SRC

    assert _shadow(client, run_id).status_code == 200


def test_editing_one_module_after_certification_blocks_release(client: TestClient) -> None:
    run_id = certify_bundle(client)
    manifest = CandidateRegistry().manifest(CandidateRegistry().latest(run_id)["sha256"])
    path = ArtifactStore().path(manifest["files"][MONEY])  # not the entry module
    os.chmod(path, 0o644)
    path.write_text(MONEY_SRC.replace("ROUND_DOWN)", "ROUND_HALF_UP)"))
    result = verify_run_certificate(db.get_engine(), run_id)
    assert not result["ok"]
    assert any("artifact is missing or altered" in p for p in result["problems"])
    assert _shadow(client, run_id).status_code == 409
    assert AuditStore().get_virtual_writes(run_id) == []


def test_a_broken_helper_module_is_a_migration_failure_not_a_pass() -> None:
    run_id = _new_run()
    bundle = split(ENGINE_15D)
    # A rounding bug hidden in a non-entry module.
    bundle[MONEY] = MONEY_SRC.replace("ROUND_DOWN\n", "ROUND_DOWN, ROUND_UP\n").replace("ROUND_DOWN)", "ROUND_UP)")
    registry = CandidateRegistry()
    registry.submit(run_id, bundle, source="test")
    from control.verification import replay_latest_candidate

    report = replay_latest_candidate(run_id, apply_approved_rules=False)
    assert report["status"] != "EQUIVALENT"
    assert report["migration_bug_count"] > 0


# --- Identity ----------------------------------------------------------------------------------------


def test_candidate_identity_covers_every_module() -> None:
    run_id = _new_run()
    registry = CandidateRegistry()
    first = registry.submit(run_id, split(ENGINE_15D), source="test")
    same = registry.submit(run_id, split(ENGINE_15D), source="test")
    changed = registry.submit(run_id, {**split(ENGINE_15D), MONEY: MONEY_SRC + "\n# tweak\n"}, source="test")
    assert first["sha256"] == same["sha256"]
    assert changed["sha256"] != first["sha256"]
    assert first["file_count"] == 2 and first["files"] == FILES
    assert [r["file_count"] for r in registry.history(run_id)] == [2, 2, 2]


def test_single_file_candidates_still_work_as_one_module_bundles() -> None:
    run_id = _new_run()
    registry = CandidateRegistry()
    info = registry.submit(run_id, ENGINE_15D, source="test")
    assert info["files"] == [ENTRY] and info["file_count"] == 1
    assert registry.code(info["sha256"]) == ENGINE_15D
    assert registry.files(info["sha256"]) == {ENTRY: ENGINE_15D}


# --- Validation --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["../escape.py", "/abs/mod.py", "pkg/../x.py", "./mod.py", "pkg\\mod.py", "notes.txt", "my-mod.py",
     "pkg//mod.py", "json.py", "sqlite3/helpers.py", "1st.py", ""],
)
def test_unsafe_or_unimportable_paths_are_rejected(path: str) -> None:
    with pytest.raises(CandidateRejected):
        check_bundle({ENTRY: ENGINE_15D, path: "X = 1\n"})


def test_bundle_rules() -> None:
    with pytest.raises(CandidateRejected, match="entry module"):
        check_bundle({MONEY: MONEY_SRC})
    with pytest.raises(CandidateRejected, match="does not parse"):
        check_bundle({ENTRY: ENGINE_15D, MONEY: "def broken(:\n"})
    with pytest.raises(CandidateRejected, match="same module"):
        check_bundle({ENTRY: ENGINE_15D, "pkg/__init__.py": "", "pkg.py": ""})
    with pytest.raises(CandidateRejected, match="at most"):
        check_bundle({ENTRY: ENGINE_15D, **{f"m{i}.py": "" for i in range(MAX_BUNDLE_FILES)}})
    with pytest.raises(CandidateRejected):
        check_bundle({})
    assert module_name("modern_loans/engine.py") == "modern_loans.engine"
    assert module_name("pkg/__init__.py") == "pkg"


# --- The sandbox runs a package ----------------------------------------------------------------------


def test_sandbox_imports_across_modules_and_copies_only_python(tmp_path) -> None:
    code = tmp_path / "code"
    (code / "pkg").mkdir(parents=True)
    (code / "pkg" / "util.py").write_text("def double(x):\n    return 2 * x\n")
    (code / "entry.py").write_text(
        "import os\nfrom pkg.util import double\n\n"
        "def run(case, db):\n    return {'v': double(case['x']), 'files': sorted(os.listdir(os.path.dirname(__file__)))}\n"
    )
    (code / "secret.env").write_text("TOKEN=1\n")
    state = tmp_path / "s.db"
    state.write_bytes(b"")
    out = run_candidate_sandbox([{"x": 21}], state, code, "run", backend="local", entry_module="entry")
    assert out["ok"], out
    assert out["results"][0]["v"] == 42
    assert "secret.env" not in out["results"][0]["files"]

    missing = run_candidate_sandbox([{"x": 1}], state, code, "run", backend="local")
    assert not missing["ok"] and "entry module" in missing["error"]


# --- Generator drafts --------------------------------------------------------------------------------


def test_drafts_stage_modules_and_keep_the_rest(tmp_path) -> None:
    run_id = _new_run()
    registry = CandidateRegistry()
    drafts = CandidateDrafts(registry, root=tmp_path / "drafts")
    registry.submit(run_id, split(ENGINE_15D), source="test")

    # Patching one module starts from the latest candidate, so the other module is kept.
    drafts.write(run_id, MONEY, MONEY_SRC + "\n# patched\n")
    files, origin = drafts.current(run_id)
    assert origin == "draft" and set(files) == {ENTRY, MONEY}
    info = drafts.submit(run_id, source="test")
    assert info["files"] == FILES and info["seq"] == 2
    assert drafts.get(run_id) is None
    assert registry.files(info["sha256"])[MONEY].endswith("# patched\n")

    # A rejected draft is kept, so the generator can fix it.
    drafts.delete(run_id, ENTRY)
    with pytest.raises(CandidateRejected, match="entry module"):
        drafts.submit(run_id, source="test")
    assert drafts.get(run_id) == {MONEY: MONEY_SRC + "\n# patched\n"}
    with pytest.raises(CandidateRejected):
        drafts.write(run_id, "../evil.py", "X = 1\n")
    drafts.discard(run_id)


# --- Every plug-in's legacy system is several files --------------------------------------------------

from engine.project import load_project  # noqa: E402

# Programs in any other language are only checked as finished folders: tests/test_any_language.py.
PROJECTS = sorted(str(p.relative_to(ROOT_DIR)) for p in (ROOT_DIR / "plugins").glob("*/project.yaml") if not load_project(p).folder_only)


@pytest.mark.parametrize("project_file", PROJECTS)
def test_legacy_systems_span_several_files_and_are_traced_across_all(project_file: str, monkeypatch, tmp_path) -> None:
    import json as _json

    from agno_core.tools import read_legacy_files
    from engine.coverage import coverage_report
    from engine.project import load_project

    monkeypatch.setenv("EQUIVGATE_PROJECT", project_file)
    project = load_project()
    project.seed()
    code_dir = project.legacy.code_dir
    sources = [p.relative_to(code_dir).as_posix() for p in project.legacy.source_files()]
    logic = [s for s in sources if not s.endswith("__init__.py")]
    assert len(logic) >= 5, logic

    # The generator reads every legacy file by default.
    assert set(_json.loads(read_legacy_files.entrypoint())) == set(sources)

    # Coverage is traced in every legacy file, not just the entry point's.
    cases = project.inputs.cases("holdout", seed=7, baseline=project.baseline_path,
                                 required_boundary_cases=project.required_boundary_cases())
    clean = [{k: v for k, v in c.items() if not k.startswith("_")} for c in cases]
    state = project.state.fork(project.baseline_path, tmp_path / "state.db")
    results, total, hits = project.legacy.run_batch_with_coverage(clean, state)
    traced = {str(t).rpartition(":")[0] for t in total}  # files with function lines (not constants-only)
    assert traced <= set(logic) and len(traced) >= 4, traced
    assert {str(h).rpartition(":")[0] for h in hits & total} == traced
    report = coverage_report(cases, results, total, hits, {}, project.coverage)
    assert report["legacy_lines"]["percent"] >= 95.0
    assert all(":" in str(u) for u in report["legacy_lines"]["uncovered"])

    # The suggested layout names real legacy files and valid modern module paths, entry module included.
    layout = project.candidate.layout
    assert {item["legacy"].rpartition("/")[2] for item in layout} == {s.rpartition("/")[2] for s in logic}
    modern = [normalize_path(item["modern"]) for item in layout]
    assert project.candidate.filename in modern and len(set(modern)) == len(modern)
