"""The check-only path: EquivGate judges a finished folder and tells its author nothing beforehand.

Done when:
  * any layout and any entry name is accepted; only the entry file and function must be known;
  * a real behaviour change is a failure, a registered rule's conflict is not, and code that did not run never passes;
  * code that only calls the legacy engine cannot pass, whether it imports a copy or the original;
  * the report shows training differences but only counts for the hidden cases.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from control import folder_check as fc
from engine.plugins import SystemRunError
from engine.project import ROOT_DIR, load_project
from scripts import check_folder as cli
from scripts.reset_demo import reset_demo_state
from swarm.brains import ReferencePortBrain, WorkOrder
from swarm.planner import plan_migration
from swarm.runner import _legacy_sources
from tests.polyglot_ports import LOAN_PORT

LEGACY = ROOT_DIR / "plugins/insurance_claims/legacy"
SEED = 7


@pytest.fixture()
def port(tmp_path: Path) -> Path:
    """A correct port in a layout and with names EquivGate never planned: new_engine/app/run.py:decide."""
    reset_demo_state()
    project = load_project()
    sources = _legacy_sources(project)
    folder = tmp_path / "work"
    for task in plan_migration(project, 4).tasks:
        order = WorkOrder("any author", task, {rel: sources[rel] for rel in task.legacy_files}, 1, 3)
        for rel, code in ReferencePortBrain().implement(order).items():
            code = code.replace("adjudicate_modern_claim", "decide").replace("modern_claims_engine", "run")
            code = code.replace("modern_claims", "app")
            target = folder / rel.replace("modern_claims_engine", "run").replace("modern_claims/", "app/")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(code, encoding="utf-8")
    return folder


def add_rounding_bug(folder: Path) -> None:
    money = folder / "app/money.py"
    code = money.read_text(encoding="utf-8")
    assert "rounding=ROUND_DOWN)" in code
    money.write_text(code.replace("rounding=ROUND_DOWN)", 'rounding="ROUND_HALF_UP")'), encoding="utf-8")


def test_a_correct_port_in_any_layout_has_no_bugs_only_the_rule_conflict(port: Path) -> None:
    result = fc.check_folder(port, "run.py:decide", seed=SEED)

    assert result["verdict"] == fc.NEEDS_APPROVAL
    for name in ("training", "hidden"):
        counts = result[name]
        assert counts["bugs"] == counts["database_row_differences"] == 0
        assert counts["matched"] + counts["held_for_rules"] == counts["cases"] > 0
        assert counts["held_same_as_legacy"] == counts["held_for_rules"] > 0
    assert result["rules_to_approve"] and result["differences"] == []
    # helpers that needed no change are part of a real port: judged with it, and listed
    assert "app/money.py" in result["unchanged_legacy_files"]


def test_a_behaviour_change_fails_and_hidden_cases_are_reported_as_counts_only(port: Path) -> None:
    add_rounding_bug(port)
    result = fc.check_folder(port, "run.py:decide", seed=SEED)

    assert result["verdict"] == fc.BUGS
    assert result["training"]["bugs"] > 0 and result["hidden"]["bugs"] > 0
    assert 0 < len(result["differences"]) <= fc.MAX_DETAILS
    project = load_project()
    hidden = project.inputs.cases("holdout", seed=SEED, baseline=project.baseline_path,
                                  required_boundary_cases=project.required_boundary_cases())
    training_ids = {c["claim_id"] for c in project.inputs.cases("train")}
    text = json.dumps(result, default=str)
    assert not [c["claim_id"] for c in hidden if c["claim_id"] not in training_ids and c["claim_id"] in text]


def return_a_record(folder: Path) -> None:
    """The same port, but its entry returns a typed record, as an author who was told nothing may choose to."""
    (folder / "typed.py").write_text("""
from dataclasses import make_dataclass
from run import decide as _decide

def decide_typed(claim, db_path):
    out = _decide(claim, db_path)
    return make_dataclass("Outcome", list(out), frozen=True, slots=True)(**out)
""", encoding="utf-8")


def test_a_typed_record_is_compared_field_by_field(port: Path) -> None:
    return_a_record(port)
    plain, typed = (fc.check_folder(port, entry, seed=SEED) for entry in ("run.py:decide", "typed.py:decide_typed"))
    assert typed["verdict"] == plain["verdict"] == fc.NEEDS_APPROVAL
    assert (typed["training"], typed["hidden"]) == (plain["training"], plain["hidden"])
    assert typed["entry"] == "typed.py:decide_typed" and fc.CALLER not in typed["files"]

    add_rounding_bug(port)
    assert fc.check_folder(port, "typed.py:decide_typed", seed=SEED)["verdict"] == fc.BUGS


def test_a_result_that_is_not_data_still_cannot_run(port: Path) -> None:
    (port / "odd.py").write_text("def decide_odd(claim, db_path):\n    return object()\n", encoding="utf-8")
    result = fc.check_folder(port, "odd.py:decide_odd", seed=SEED)
    assert result["verdict"] == fc.CANNOT_RUN and "not JSON serializable" in result["error"]


def test_a_port_of_a_java_program_is_judged_the_same_way(tmp_path: Path) -> None:
    project = load_project(ROOT_DIR / "plugins/loan_origination/project.yaml")
    project.seed()
    for rel, code in LOAN_PORT.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(code, encoding="utf-8")
    good = fc.check_folder(tmp_path, project=project, seed=SEED)  # the entry is found by the project's name for it
    pricing = tmp_path / "modern_loans/pricing.py"
    pricing.write_text(pricing.read_text(encoding="utf-8").replace("ROUND_HALF_EVEN", "ROUND_HALF_UP"), encoding="utf-8")
    bad = fc.check_folder(tmp_path, project=project, seed=SEED)

    assert good["verdict"] in {fc.PASS, fc.NEEDS_APPROVAL} and good["training"]["bugs"] == good["hidden"]["bugs"] == 0
    assert bad["verdict"] == fc.BUGS


def test_each_check_draws_new_hidden_cases(port: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seeds: list[int] = []
    source = load_project().inputs
    real = type(source).cases

    def spy(self, split, **kw):
        if split == "holdout":
            seeds.append(kw["seed"])
        return real(self, split, **kw)

    monkeypatch.setattr(type(source), "cases", spy)
    fc.check_folder(port, "run.py:decide")
    fc.check_folder(port, "run.py:decide")
    assert len(set(seeds)) == 2


def test_the_original_legacy_code_and_code_that_only_calls_it_cannot_pass(tmp_path: Path) -> None:
    reset_demo_state()
    folder = tmp_path / "work"
    (folder / "old").mkdir(parents=True)
    for path in LEGACY.glob("*.py"):
        (folder / "old" / path.name).write_bytes(path.read_bytes())
    with pytest.raises(fc.FolderError):
        fc.check_folder(folder, "old/entrypoint.py:adjudicate_legacy_claim")

    for module in ("old", "plugins.insurance_claims.legacy"):
        (folder / "wrapper.py").write_text(
            f"from {module}.entrypoint import adjudicate_legacy_claim\n\n"
            "def decide(claim, db_path):\n    return adjudicate_legacy_claim(claim, db_path)\n", encoding="utf-8")
        result = fc.check_folder(folder, "wrapper.py:decide", seed=SEED)
        assert result["verdict"] == fc.CANNOT_RUN, result
        assert "old/entrypoint.py" in result["left_out"]["legacy_program"]


def test_links_tests_and_dependencies_are_left_out_of_the_code(port: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret.py"
    secret.write_text("TOKEN = 'do not copy'\n", encoding="utf-8")
    (port / "linked.py").symlink_to(secret)
    (port / "tests").mkdir()
    (port / "tests/test_it.py").write_text("import pytest\n", encoding="utf-8")
    (port / "node_modules/x").mkdir(parents=True)
    (port / "node_modules/x/y.py").write_text("x = 1\n", encoding="utf-8")
    files, left_out = fc.read_folder(port, load_project())

    assert not {"linked.py", "tests/test_it.py", "node_modules/x/y.py"} & set(files)
    assert left_out == {"links": ["linked.py"], "tests": ["tests/test_it.py"]}


def test_a_wrapper_that_only_passes_the_call_on_is_not_a_second_entry() -> None:
    project = load_project()
    name = project.candidate.entrypoint
    real = f"def {name}(claim, db_path, params=None):\n    return {{'status': 'PAID'}}\n"
    head = f"def {name}(claim, db_path, params=None):\n"
    passes_on = (
        'import importlib\n' + head + '    """Delegate."""\n    module = importlib.import_module("app.engine")\n'
        f"    return module.{name}(claim, db_path, params)\n",
        "from app import engine\n" + head + f"    return engine.{name}(claim, db_path, params)\n",
        head + f"    from app import engine\n    return engine.{name}(claim, db_path, params)\n",
    )
    for wrapper in passes_on:
        assert fc.find_entry({"server.py": wrapper, "app/engine.py": real}, project) == ("app/engine.py", name)

    does_more = (
        real,
        head + f"    return engine.{name}(claim, db_path, None)\n",
        head + f"    claim = dict(claim)\n    return engine.{name}(claim, db_path, params)\n",
        head + f"    return dict(engine.{name}(claim, db_path, params))\n",
        head + "    return engine.other(claim, db_path, params)\n",
        "@fix\n" + head + f"    return engine.{name}(claim, db_path, params)\n",
    )
    for second in does_more:
        with pytest.raises(fc.FolderError, match="say which"):
            fc.find_entry({"server.py": second, "app/engine.py": real}, project)
    with pytest.raises(fc.FolderError, match="say which"):  # nothing but wrappers: still not ours to guess
        fc.find_entry({"a.py": passes_on[1], "b.py": passes_on[1]}, project)


def test_the_entry_is_found_by_name_or_must_be_given() -> None:
    project = load_project()
    files = {"run.py": "def decide(claim, db_path):\n    return {}\n"}
    assert fc.find_entry(files, project, "run.py:decide") == ("run.py", "decide")
    with pytest.raises(fc.FolderError, match="--entry"):
        fc.find_entry(files, project)
    for wrong in ("run.py", "missing.py:decide"):
        with pytest.raises(fc.FolderError):
            fc.find_entry(files, project, wrong)
    legacy_name = {"a/b.py": "def adjudicate_legacy_claim(claim, db_path):\n    return {}\n"}
    assert fc.find_entry(legacy_name, project) == ("a/b.py", "adjudicate_legacy_claim")
    with pytest.raises(fc.FolderError, match="say which"):
        fc.find_entry({**legacy_name, "c.py": legacy_name["a/b.py"]}, project)


def test_the_entry_of_a_rewritten_javascript_program_is_found() -> None:
    project = load_project(ROOT_DIR / "plugins/notion_workspace/project.yaml")
    run = "def {}(event, db_path, *, days=15):\n    return {{}}\n"
    assert fc.find_entry({"app/engine.py": run.format("execute_notion_action")}, project) == (
        "app/engine.py", "execute_notion_action")
    other = {"app/entrypoint.py": run.format("execute") + "\ndef helper(x):\n    return x\n", "app/x.py": run.format("other")}
    assert fc.find_entry(other, project) == ("app/entrypoint.py", "execute")
    with pytest.raises(fc.FolderError, match="execute_notion_action") as missing:
        fc.find_entry({"app/x.py": run.format("other")}, project)
    names = str(missing.value).removeprefix("No function named ").split(" at the top level")[0].split(" or ")
    assert len(names) == len(set(names)) and all(names)


@pytest.mark.skipif(os.geteuid() == 0, reason="root may read everything")
@pytest.mark.parametrize("closed", ["app/money.py", "app"])
def test_what_cannot_be_read_is_named_and_never_left_out_quietly(port: Path, closed: str) -> None:
    path, mode = port / closed, (port / closed).stat().st_mode
    path.chmod(0)
    try:
        with pytest.raises(fc.FolderError, match=f"no permission to read {closed}, so") as error:
            fc.check_folder(port, "run.py:decide", seed=SEED)
        assert not isinstance(error.value, fc.NotReady) and "Errno" not in str(error.value)
    finally:
        path.chmod(mode)


def test_a_broken_sandbox_is_not_blamed_on_the_code(port: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIVGATE_SANDBOX", "docker")
    monkeypatch.setenv("PATH", "/nonexistent")  # no docker command
    with pytest.raises(fc.FolderError, match="sandbox is not working"):
        fc.check_folder(port, "run.py:decide")


def test_the_command_reports_the_verdict_in_its_exit_status(port: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = str(load_project().path)
    args = [str(port), "--project", config, "--entry", "run.py:decide"]
    assert cli.main(args) == 3
    assert "NO BUGS" in capsys.readouterr().out
    add_rounding_bug(port)
    assert cli.main([*args, "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["verdict"] == fc.BUGS
    (port / "run.py").write_text("def decide(claim, db_path):\n    raise RuntimeError('boom')\n", encoding="utf-8")
    assert cli.main(args) == 2
    assert "boom" in capsys.readouterr().out
    assert cli.main([str(port / "nowhere"), "--project", config]) == 2
    done = subprocess.run([sys.executable, str(ROOT_DIR / "scripts/check_folder.py"), "--help"], capture_output=True)
    assert done.returncode == 0


def test_legacy_code_that_cannot_run_here_is_not_blamed_on_the_new_code(port: Path, monkeypatch: pytest.MonkeyPatch,
                                                                       capsys: pytest.CaptureFixture[str]) -> None:
    def no_runtime(*_args: object, **_kwargs: object) -> None:
        raise SystemRunError("Node legacy system failed: No such built-in module: node:sqlite")

    monkeypatch.setattr(fc, "run_replay", no_runtime)
    assert cli.main([str(port), "--entry", "run.py:decide"]) == 2
    assert "legacy code did not run on this machine, so the new code was not judged" in capsys.readouterr().err


def test_a_difference_only_hidden_cases_show_is_explained_without_showing_them(port: Path) -> None:
    result = fc.check_folder(port, "run.py:decide", seed=SEED)
    result.update(verdict=fc.BUGS, hidden={**result["hidden"], "bugs": 2})
    assert "Only hidden cases showed the difference" in cli.render(result)
    result["differences"] = [{"case_id": "C1", "expected": {"a": 1}, "actual": {"a": 2}}]
    assert "Only hidden cases" not in cli.render(result)
