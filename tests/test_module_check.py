"""Module checks: each ported module is compared with the legacy one on its own, without a model.

Done when:
  * the legacy code splits into non-overlapping tasks, one per module, whatever its language;
  * a correct port of every module passes, and a wrong one gets a structured critique (function, legacy behaviour,
    observed divergence, required fix), also when only the whole system shows the difference;
  * once a rule is approved, modules are compared with the legacy system run with the rule's parameters;
  * the brief for a task says what the generator must keep.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from engine.project import load_project
from module_check.briefs import render_brief
from module_check.planner import PlanError, assert_disjoint, plan_migration
from module_check.verifier import ModuleVerifier, Verdict
from tests.fakes import RULE_ID
from tests.reference_port import Bugs, reference_port

MONEY = "modern_claims/money.py"
STORE = "modern_claims/store.py"
ENTRY = "modern_claims_engine.py"
DEPRECIATION = "modern_claims/depreciation.py"
# Semantic bugs (the code still runs): rounding half up instead of down, and one claim counted twice.
ROUNDING_BUG = {MONEY: ("rounding=ROUND_DOWN)", 'rounding="ROUND_HALF_UP")')}
COUNT_BUG = {STORE: ("            claims_count,\n", "            claims_count + 1,\n")}
# A bug no training case reaches: depreciation is no longer floored at zero (no training item is that old).
FLOOR_BUG = {DEPRECIATION: ('max(Decimal("0.00"), Decimal("1.00") - (dep_rate * age_years))',
                            '(Decimal("1.00") - (dep_rate * age_years))')}


def check(tmp_path: Path, bugs: Bugs | None = None, params: dict[str, Any] | None = None,
          port_params: dict[str, Any] | None = None) -> tuple[ModuleVerifier, dict[str, Verdict]]:
    """Every module's verdict, by its modern file. ``params``: approved rules; ``port_params``: what the port applies."""
    project = load_project()
    if not project.baseline_path.exists():
        project.seed()
    plan = plan_migration(project)
    verifier = ModuleVerifier(project, plan, project.inputs.cases("train"), project.baseline_path, tmp_path / "check",
                              params=params)
    verifier.prepare()
    files = reference_port(project, port_params, bugs)
    return verifier, {t.owned_files[0]: verifier.verify(t, files[t.id], 1) for t in plan.tasks}


def failed(verdicts: dict[str, Verdict]) -> list[str]:
    return [path for path, verdict in verdicts.items() if not verdict.ok]


# --- the plan --------------------------------------------------------------------------------------------


def test_plan_splits_into_one_task_per_module_and_no_shared_file() -> None:
    project = load_project()
    plan = plan_migration(project)
    assert plan.mode == "module" and len(plan.tasks) == 7
    assert_disjoint(plan.tasks)
    assert sorted(f for t in plan.tasks for f in t.owned_files) == sorted(
        [project.candidate.filename] + [e["modern"] for e in project.candidate.layout if e["modern"] != project.candidate.filename])
    entry = [t for t in plan.tasks if t.is_entry]
    assert len(entry) == 1 and entry[0].owned_files == (project.candidate.filename,)
    money = next(t for t in plan.tasks if t.owned_files == (MONEY,))
    assert {"round_down_cents", "to_decimal", "CENT", "ZERO"} <= set(money.contract["required_names"])
    with pytest.raises(PlanError, match="owned by both"):
        assert_disjoint([plan.tasks[0], plan.tasks[0]])


def test_java_and_node_legacy_split_into_bridged_module_tasks() -> None:
    java_plan = plan_migration(load_project("plugins/loan_origination/project.yaml"))
    assert java_plan.mode == "module" and java_plan.language == "java" and len(java_plan.tasks) == 7
    assert_disjoint(java_plan.tasks)
    assert java_plan.tasks[-1].is_entry and java_plan.tasks[-1].owned_files == ("modern_loan_engine.py",)
    loan_money = next(t for t in java_plan.tasks if t.owned_files == ("modern_loans/money.py",))
    assert "ZERO" in loan_money.contract["constants"] and "format" in loan_money.contract["required_names"]

    node_plan = plan_migration(load_project("plugins/notion_workspace/project.yaml"))
    assert node_plan.mode == "module" and node_plan.language == "javascript" and len(node_plan.tasks) == 7
    assert_disjoint(node_plan.tasks)
    assert node_plan.tasks[-2].is_entry and node_plan.tasks[-2].owned_files == ("modern_notion_engine.py",)
    assert node_plan.tasks[-1].owned_files == ("modern_notion_app.py",)  # the web server, serving web/
    perms = next(t for t in node_plan.tasks if t.owned_files == ("modern_notion/permissions.py",))
    assert "ROLE_RANK" in perms.contract["constants"]
    assert {"normalize_role", "effective_role", "authorize_action", "ROLE_RANK"} <= set(perms.contract["required_names"])

    # A legacy system without a code_dir still falls back to a single whole-candidate task.
    project = load_project("plugins/insurance_claims/project.yaml")
    whole_plan = plan_migration(replace(project, legacy=replace(project.legacy, code_dir=None)))
    assert whole_plan.mode == "whole" and len(whole_plan.tasks) == 1


# --- the checks ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("project_file", ["plugins/insurance_claims/project.yaml", "plugins/payroll_tax/project.yaml"])
def test_a_correct_port_of_every_module_passes(project_file: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIVGATE_PROJECT", project_file)
    _, verdicts = check(tmp_path)
    assert len(verdicts) >= 5 and not failed(verdicts), {p: v.critique for p, v in verdicts.items() if not v.ok}


def test_a_divergent_module_gets_a_structured_critique(tmp_path: Path) -> None:
    _, verdicts = check(tmp_path, ROUNDING_BUG)
    assert failed(verdicts) == [MONEY]
    c = verdicts[MONEY].critique
    assert c.function == "round_down_cents" and c.check == "probe"
    assert "legacy round_down_cents(Decimal(" in c.legacy_behavior and "returns Decimal(" in c.legacy_behavior
    assert "returns Decimal(" in c.observed_divergence and c.required_fix
    assert "ROUND_DOWN" in c.evidence["legacy_source"]


def test_divergence_in_functions_that_cannot_be_probed_is_found_by_the_swap_in_replay(tmp_path: Path) -> None:
    _, verdicts = check(tmp_path, COUNT_BUG)
    assert failed(verdicts) == [STORE]
    c = verdicts[STORE].critique
    assert c.check == "replay" and "update_accumulators" in c.function
    assert "policy_accumulators" in c.legacy_behavior and c.evidence["row_diffs"]


def test_a_bug_no_training_case_reaches_passes_but_its_legacy_line_is_listed_as_untested(tmp_path: Path) -> None:
    """The limit of a module check: the hidden cases and the reader of ``untested_legacy_lines`` cover this."""
    from control.external import _untested

    verifier, verdicts = check(tmp_path, FLOOR_BUG)
    assert not failed(verdicts)
    listed = [line for t in verifier.plan.tasks for line in _untested(verifier, t)]
    assert listed and all(":" in line for line in listed)


def test_approved_rules_change_what_a_module_is_compared_with(tmp_path: Path) -> None:
    rule = {"filing_window_days": 30}
    _, ignoring = check(tmp_path / "ignoring", params=rule)
    assert failed(ignoring) == [ENTRY]  # only the entry point changes for this rule
    c = ignoring[ENTRY].critique
    assert c.check == "replay" and "approved rule parameters (filing_window_days=30)" in c.legacy_behavior
    _, applying = check(tmp_path / "applying", params=rule, port_params=rule)
    assert not failed(applying)


# --- the brief -------------------------------------------------------------------------------------------


def test_the_brief_shows_an_approved_rule_only_when_there_is_one() -> None:
    entry = next(t for t in plan_migration(load_project()).tasks if t.owned_files == (ENTRY,))
    rule = {"id": RULE_ID, "title": "Thirty days", "hint": "Default the window to 30.", "params": {"filing_window_days": 30}}
    text = render_brief(entry, {}, [rule])
    assert "## Approved rule change" in text and '{"filing_window_days": 30}' in text and ENTRY in text
    assert "## Approved rule change" not in render_brief(entry, {}, [])


def test_the_brief_says_how_to_translate_java() -> None:
    plan = plan_migration(load_project("plugins/loan_origination/project.yaml"))
    task = next(t for t in plan.tasks if not t.is_entry and t.contract["functions"])
    brief = render_brief(task, {task.legacy_files[0]: "final class Legacy {}"}, [])
    assert "The legacy code is java" in brief and "decimal.Decimal" in brief
    assert "```java" in brief and "(legacy: " in brief
