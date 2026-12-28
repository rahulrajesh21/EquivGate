"""Single functions of new code with its author's own names, checked through a mapping (module_check/mapping.py)."""

from __future__ import annotations

import copy
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from engine.plugins import NodeFunctionSystem
from engine.project import load_project
from module_check import mapping as mp
from tests.redesigned_port import MAPPINGS, REDESIGNED

PROJECT = "plugins/notion_workspace/project.yaml"
LIMITS, TRASH, ACCESS, SIZES = (f"workspace/{n}.py" for n in ("limits", "trash", "access", "sizes"))


@pytest.fixture(scope="module")
def project():
    return load_project(PROJECT)


@pytest.fixture(scope="module")
def old(project) -> mp.OldCalls:
    return mp.OldCalls.record(project, project.baseline_path)


@pytest.fixture()
def check(project, old):
    def run(files: dict[str, str], mappings: list[Any]) -> list[dict[str, Any]]:
        return mp.check_functions(files, mappings, old, project.state, project.baseline_path)["functions"]
    return run


def changed(at: int, **parts: Any) -> dict[str, Any]:
    return {**copy.deepcopy(MAPPINGS[at]), **parts}


def test_functions_with_other_names_inputs_and_types_are_the_same(project, old) -> None:
    result = mp.check_functions(REDESIGNED, MAPPINGS, old, project.state, project.baseline_path)
    assert [f["status"] for f in result["functions"]] == ["same"] * 8 + ["not_checked"]
    assert [f["calls"] for f in result["functions"]] == [6, 5, 13, 2, 21, 8, 8, 8, 0]
    assert result["functions"][0]["not_compared"] == ["reason"]
    assert result["functions"][4]["converted"] == ["enum_value"]
    # Nothing is forgotten in silence, and the main function is left to the check of the whole app.
    assert "page_store.js:recordLedger" in result["unmapped"] and "permissions.js:effectiveRole" in result["unmapped"]
    assert not any(name.startswith("entrypoint.js") for name in result["unmapped"])


@pytest.mark.parametrize("path, right, wrong, function", [
    (LIMITS, "used + extra <=", "used <=", "can_add_blocks"),
    (LIMITS, "guests >= MAX", "guests > MAX", "guest_problem"),
    (TRASH, "age > keep_days", "age >= keep_days", "may_restore"),
    (TRASH, "age > keep_days", "age > 30", "may_restore"),
    (TRASH, "TRASH_EXPIRED_{keep_days}D", "EXPIRED_{keep_days}D", "may_restore"),
    (ACCESS, "if granted else", "if False else", "decide"),
    (ACCESS, "if locked and", "if False and", "decide"),
    (SIZES, 'Decimal("0.01"), ROUND_HALF_EVEN', 'Decimal("0.01"), "ROUND_DOWN"', "size_kb"),
    (SIZES, 'Decimal("0.01")', 'Decimal("0.001")', "size_kb"),  # a converter never rounds a wrong answer right
])
def test_a_bug_is_found_in_its_function(check, path: str, right: str, wrong: str, function: str) -> None:
    assert REDESIGNED[path].count(right) == 1
    found = check({**REDESIGNED, path: REDESIGNED[path].replace(right, wrong)}, MAPPINGS)
    [bad] = [f for f in found if f["status"] == "different"]
    assert bad["modern"] == f"{path}:{function}" and bad["different"] and bad["differences"][0]["fields"]


def test_a_difference_shows_the_input_and_both_answers(check) -> None:
    files = {**REDESIGNED, LIMITS: REDESIGNED[LIMITS].replace("used + extra <=", "used <=")}
    [found] = check(files, [MAPPINGS[0]])
    [diff] = found["differences"]
    assert diff["old_call"].startswith("quota.checkBlockQuota({'block_count': 967") and diff["old_call"].endswith(", 50)")
    assert diff["new_call"] == "workspace.limits.can_add_blocks(plan='FREE', used=967, extra=50)"
    assert diff["fields"] == {"allowed": {"old": "False", "new": "True"}}


INPUTS = MAPPINGS[0]["inputs"]


@pytest.mark.parametrize("mapping, says", [
    (changed(0, inputs={**INPUTS, "used": "workspace.block_count - 1"}), "is not a name"),
    (changed(0, inputs={**INPUTS, "extra": "0"}), "is not a name"),
    (changed(0, inputs={**INPUTS, "extra": 0}), "must be a name"),
    (changed(0, inputs={**INPUTS, "used": "workspace.blocks"}), "no recorded call has a value"),
    (changed(0, inputs={**INPUTS, "used": "event.used"}), "the old function has no input"),
    (changed(0, inputs={"plan": "workspace.plan_tier"}), "nothing is given for used, extra"),
    (changed(0, inputs={**INPUTS, "more": "blockDelta"}), "has no parameter more"),
    (changed(0, code="lambda x: x"), "an object with only"),
    (changed(0, not_compared=[]), "says nothing about reason"),
    (changed(0, output={}, not_compared=["allowed", "reason"]), "at least one"),
    (changed(0, modern=f"{LIMITS}:nope"), "defines no function nope"),
    (changed(0, modern="../limits.py:can_add_blocks"), "has no Python file"),
    (changed(0, legacy="quota.js:nope"), "The old system has no function"),
    (changed(0, legacy=["quota.js:checkBlockQuota"]), "The old system has no function"),
    (changed(2, output={"allowed": "result.__class__", "reason": "result.why"}), "is not a name"),
    (changed(5, output={"from": "result", "convert": "round"}), "there is no converter"),
    (changed(7, inputs={**MAPPINGS[7]["inputs"], "stored": {"from": "existingStr", "convert": "cents_decimal"}}), "needs a whole number"),
    (changed(4, output={**MAPPINGS[4]["output"], "role": {"from": "result.1", "convert": "enum_value"}}), "enum_value needs enum"),
    ("not an object", "A mapping is an object"),
])
def test_a_mapping_that_calculates_guesses_or_hides_is_refused(check, mapping: Any, says: str) -> None:
    [found] = check(REDESIGNED, [mapping])
    assert found["status"] == "refused" and says in found["reason"]


@pytest.mark.parametrize("mapping, says", [
    (changed(5, output="result"), "always Decimal, but the old answer is number"),
    (changed(2, output={"allowed": "result.allowed", "reason": "result.why"}), "has no result.allowed"),
    (changed(2, output={"allowed": "result.why", "reason": "result.why"}), "always text, but allowed is true or false"),
    (changed(7, output={"from": "result", "convert": "cents_decimal"}), "is never what cents_decimal is for"),
    ({"legacy": "quota.js:checkBlockQuota", "modern": None, "reason": "Split into three"}, "No match: Split into three"),
    ({"legacy": "page_store.js:recordLedger", "modern": f"{LIMITS}:can_add_blocks"}, "uses the database"),
    ({"legacy": "storage_math.js:parseKb", "modern": f"{SIZES}:size_kb", "inputs": {"byte_count": "value"}, "output": "result"},
     "No training case"),
])
def test_what_does_not_fit_is_not_held_against_the_code(check, mapping: Any, says: str) -> None:
    [found] = check(REDESIGNED, [mapping])
    assert found["status"] == "not_checked" and says in found["reason"]


def test_an_old_function_has_one_mapping(check) -> None:
    assert [f["status"] for f in check(REDESIGNED, [MAPPINGS[0], MAPPINGS[0]])] == ["same", "refused"]


def test_code_that_does_not_run_is_not_checked(check) -> None:
    [found] = check({**REDESIGNED, LIMITS: "import no_such_module\n" + REDESIGNED[LIMITS]}, [MAPPINGS[0]])
    assert found["status"] == "not_checked" and "no_such_module" in found["reason"]


# --- money, dates and enums, with a small old system of its own -------------------------------------------------

INVOICE_JS = {
    "main.js": '''const { bill } = require("./bill");
function run(item, dbPath, params) {
  try { return bill(item.cents, item.day, item.status); } catch (e) { return { error: e.message }; }
}
module.exports = { run };
''',
    "bill.js": '''function bill(cents, day, status) {
  if (cents < 0) throw new Error("negative");
  return { cents: status === "PAID" ? 0 : cents + 50, day, status: status === "NEW" ? "OPEN" : status };
}
module.exports = { bill };
''',
}
CASES = [{"cents": 1500, "day": "2026-12-15", "status": "NEW"}, {"cents": 7, "day": "2024-02-29", "status": "PAID"},
         {"cents": 10 ** 15 + 1, "day": "2026-01-01", "status": "OPEN"}, {"cents": -1, "day": "2026-01-01", "status": "NEW"}]
INVOICE_PY = '''
from datetime import date
from decimal import Decimal
from enum import Enum


class State(Enum):
    NEW = "NEW"
    OPEN = "OPEN"
    PAID = "PAID"


def invoice(amount: Decimal, due: date, state: State):
    if amount < 0:
        raise ValueError("negative")
    fee = Decimal("0.50")
    return {"total": Decimal("0") if state is State.PAID else amount + fee, "due": due,
            "state": State.OPEN if state is State.NEW else state}
'''
STATE = {"convert": "enum_value", "enum": "billing.py:State"}
INVOICE = {"legacy": "bill.js:bill", "modern": "billing.py:invoice",
           "inputs": {"amount": {"from": "cents", "convert": "cents_decimal"}, "due": {"from": "day", "convert": "iso_date"},
                      "state": {"from": "status", **STATE}},
           "output": {"cents": {"from": "result.total", "convert": "cents_decimal"},
                      "day": {"from": "result.due", "convert": "iso_date"}, "status": {"from": "result.state", **STATE}}}


@pytest.fixture()
def bill(tmp_path: Path, project):
    def run(code: str = INVOICE_PY, mapping: dict[str, Any] = INVOICE, cases: list[dict[str, Any]] = CASES) -> dict[str, Any]:
        old_dir, db = tmp_path / "old", tmp_path / "empty.db"
        old_dir.mkdir(exist_ok=True)
        for name, text in INVOICE_JS.items():
            (old_dir / name).write_text(text, encoding="utf-8")
        sqlite3.connect(db).close()
        recorded = mp.OldCalls.of(NodeFunctionSystem(module="main.js", function="run", code_dir=old_dir), cases, project.state, db)
        return mp.check_function({"billing.py": code}, mapping, recorded, project.state, db)
    return run


def test_money_dates_enums_and_errors_are_compared_in_the_old_form(bill) -> None:
    found = bill(cases=CASES[:3])
    assert (found["status"], found["calls"]) == ("same", 3), found
    assert found["converted"] == ["cents_decimal", "enum_value", "iso_date"]


@pytest.mark.parametrize("right, wrong, field, new", [
    ('Decimal("0.50")', 'Decimal("0.505")', "cents", "fraction of a cent"),
    ('Decimal("0.50")', 'Decimal("50")', "cents", "6500"),
    ('"due": due', '"due": due.replace(day=1)', "day", "2026-12-01"),
    ("state is State.NEW", "False", "status", "NEW"),
])
def test_a_converter_does_not_hide_a_wrong_answer(bill, right: str, wrong: str, field: str, new: str) -> None:
    assert INVOICE_PY.count(right) == 1
    found = bill(INVOICE_PY.replace(right, wrong), cases=CASES[:3])
    assert found["status"] == "different" and new in found["differences"][0]["fields"][field]["new"]


@pytest.mark.parametrize("case, says", [
    ({"cents": 1.5}, "needs a whole number"),
    ({"day": "15/12/2026"}, "needs a date like"),
    ({"day": "2026-12-15T10:00:00"}, "needs a date like"),
    ({"day": "2026-02-30"}, "iso_date"),
])
def test_an_input_that_a_converter_is_not_for_refuses_the_mapping(bill, case: dict[str, Any], says: str) -> None:
    found = bill(cases=[CASES[0], {**CASES[0], **case}])
    assert found["status"] == "refused" and says in found["reason"]


def test_an_enum_without_the_old_value_is_not_checked(bill) -> None:
    found = bill(cases=[CASES[0], {**CASES[0], "status": "VOID"}])
    assert found["status"] == "not_checked" and "State has no value 'VOID'" in found["reason"]


def test_an_error_must_stay_an_error(bill) -> None:
    calls = {name: bill(code, cases=CASES) for name, code in
             (("raises", INVOICE_PY), ("returns", INVOICE_PY.replace("if amount < 0", "if False")))}
    assert calls["raises"]["status"] == "same", calls["raises"]
    assert calls["returns"]["status"] == "different" and "error" in calls["returns"]["differences"][0]["fields"]


def test_the_command_prints_what_was_found(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from scripts.check_functions import main

    app, mapping = tmp_path / "app", tmp_path / "mapping.json"
    for rel, text in REDESIGNED.items():
        (app / rel).parent.mkdir(parents=True, exist_ok=True)
        (app / rel).write_text(text, encoding="utf-8")
    mapping.write_text(json.dumps(MAPPINGS), encoding="utf-8")
    assert main([str(app), str(mapping), "--project", PROJECT]) == 0
    out = capsys.readouterr().out
    assert "6 of 6 recorded calls the same" in out and "Not compared: reason" in out and "hint, not a verdict" in out
    (app / TRASH).write_text(REDESIGNED[TRASH].replace("age > keep_days", "age > 30"), encoding="utf-8")
    assert main([str(app), str(mapping), "--project", PROJECT]) == 1
    assert "allowed: True, expected False" in capsys.readouterr().out
    mapping.write_text("{}", encoding="utf-8")
    assert main([str(app), str(mapping), "--project", PROJECT]) == 2
