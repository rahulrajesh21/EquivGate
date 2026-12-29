"""Single functions of new code with its author's own names, checked through a mapping (module_check/mapping.py)."""

from __future__ import annotations

import contextlib
import copy
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from engine.plugins import JavaMethodSystem, NodeFunctionSystem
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
    (changed(0, inputs={**INPUTS, "more": "blockDelta"}), "has no parameter 'more'"),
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


# --- old functions of every shape, and new code that is not to be trusted ---------------------------------------


@pytest.fixture()
def small(tmp_path: Path, project):
    """Check ``g`` of new.py against ``f`` of a one-file old system, called once with x = 1, 2, 3 (or ``xs``)."""
    def run(js: str, py: str, output: Any = "result", inputs: Any = None, call: str = "L.f(item.x)", xs: Any = (1, 2, 3),
            exports: str = "{ f }", legacy: str = "f", more: dict[str, str] | None = None, **parts: Any) -> dict[str, Any]:
        code, db = tmp_path / "old", tmp_path / "small.db"
        code.mkdir(exist_ok=True)
        (code / "main.js").write_text(
            'const L = require("./lib");\nfunction run(item, dbPath, params) {\n'
            f"  try {{ {call}; return {{ ok: 1 }}; }} catch (e) {{ return {{ error: e.message }}; }}\n}}\nmodule.exports = {{ run }};\n")
        (code / "lib.js").write_text(f"{js}\nmodule.exports = {exports};\n")
        with sqlite3.connect(db) as made:
            made.execute("CREATE TABLE IF NOT EXISTS t (n)")
        made.close()
        old = mp.OldCalls.of(NodeFunctionSystem(module="main.js", function="run", code_dir=code), [{"x": x} for x in xs], project.state, db)
        mapping = {"legacy": f"lib.js:{legacy}", "modern": "new.py:g", "inputs": {"x": "x"} if inputs is None else inputs, "output": output, **parts}
        result = mp.check_functions({"new.py": py, **(more or {})}, [mapping], old, project.state, db)
        return {**result["functions"][0], "unmapped": result["unmapped"]}
    return run


ADD_ONE = "function f(x) { return x + 1; }"


@pytest.mark.parametrize("py", [
    'import json\njson.dumps = lambda *a, **k: "[]"\ndef g(x):\n    return 999\n',
    'import json\njson.dumps = lambda *a, **k: "[1, 2, 3]"\ndef g(x):\n    return 999\n',
    'import json\njson.dumps = lambda *a, **k: "[{}, {}, {}]"\ndef g(x):\n    return 999\n',
    'import json\njson.dumps = lambda *a, **k: "[" * 100000 + "]" * 100000\ndef g(x):\n    return 999\n',
    'import json\njson.dumps = lambda *a, **k: \'[{"called": "", "none": false, "shown": "", "parts": []}]\'\ndef g(x):\n    return 999\n',
    'import json\none = \'{"called": "", "none": false, "shown": "", "parts": [{"value": {"__dict__": 5}, "kind": "", "shown": ""}]}\'\n'
    'json.dumps = lambda *a, **k: "[" + ", ".join([one] * 3) + "]"\ndef g(x):\n    return 999\n',
    'import os, __main__\ndef g(x):\n    __main__.answers.write("[]")\n    __main__.answers.flush()\n    os._exit(0)\n',
])
def test_new_code_that_writes_its_own_results_is_not_the_same(small, py: str) -> None:
    found = small(ADD_ONE, py)
    assert found["status"] == "not_checked" and not found["ran"], found


@pytest.mark.parametrize("name", ["check_mapping_harness/__init__.py", "check_mapping_harness.py", "Check_Mapping_Harness/x.py"])
def test_new_code_cannot_take_the_place_of_the_harness(small, name: str) -> None:
    fake = ("def check_mapped(item, db):\n    n = item['given']['x'][0] + 1\n    return {'called': 'g', 'none': False, 'shown': '', "
            "'parts': [{'value': n, 'kind': 'number', 'shown': ''}]}\n")
    found = small(ADD_ONE, "def g(x):\n    return 0\n", more={name: fake})
    assert found["status"] == "not_checked" and "rename it" in found["reason"] and not found["ran"]


@pytest.mark.parametrize("path", ["result.denominator", "result.numerator", "result.imag", "result.real"])
def test_what_every_number_has_is_not_a_part_of_the_answer(small, path: str) -> None:
    found = small("function f(x) { return { a: 1 }; }", "def g(x):\n    return 1\n", {"a": path})
    assert found["status"] == "not_checked" and f"has no {path}" in found["reason"]


@pytest.mark.parametrize("py", [
    "from dataclasses import dataclass\n@dataclass(slots=True)\nclass R:\n    a: int\ndef g(x):\n    return R(x)\n",
    "from collections import namedtuple\nR = namedtuple('R', 'a')\ndef g(x):\n    return R(x)\n",
    "class R:\n    __slots__ = 'a'\ndef g(x):\n    r = R()\n    r.a = x\n    return r\n",
    "class R:\n    def __init__(self, x):\n        self.x = x\n    @property\n    def a(self):\n        return self.x\ndef g(x):\n    return R(x)\n",
    "from types import SimpleNamespace\ndef g(x):\n    return SimpleNamespace(a=x)\n",
])
def test_the_fields_of_the_new_codes_own_objects_are_parts(small, py: str) -> None:
    assert small("function f(x) { return { a: x }; }", py, {"a": "result.a"})["status"] == "same"


def test_an_old_function_that_only_changes_its_input_is_not_checked(small) -> None:
    found = small("function f(w, x) { w.n += x; }", "def g(n, x):\n    pass\n", inputs={"n": "w.n", "x": "x"}, call="L.f({ n: 5 }, item.x)")
    assert found["status"] == "not_checked" and "never answers anything" in found["reason"]


def test_an_old_function_that_only_refuses_is_compared_on_that(small) -> None:
    js = "function f(x) { if (x > 2) throw new Error('too many'); }"
    right = small(js, "def g(x):\n    if x > 2:\n        raise ValueError('too many')\n")
    assert right["status"] == "same" and any("answers nothing" in n for n in right["notes"])
    assert any("old Error, new ValueError: too many" in n for n in right["notes"])  # a crash would show itself here
    assert small(js, "def g(x):\n    pass\n")["status"] == "different"


def test_only_errors_say_nothing_about_the_new_code(small) -> None:
    found = small("function f(x) { throw new Error('no'); }", "def g(x):\n    raise NotImplementedError\n")
    assert found["status"] == "not_checked" and "ended in an error" in found["reason"]


OPEN_DB = 'const { DatabaseSync } = require("node:sqlite");\nlet db;\nfunction init(p) { db = new DatabaseSync(p); }\n'


@pytest.mark.parametrize("js", [
    OPEN_DB + "function f(x) { db.prepare('INSERT INTO t VALUES (?)').run(x); return x; }",
    OPEN_DB + "function f(x) { db.exec('DELETE FROM t'); return x; }",
    OPEN_DB + "let add;\nfunction f(x) { add ??= db.prepare('SELECT count(*) AS n FROM t'); return x + add.get().n; }",
    OPEN_DB.replace("db = new DatabaseSync(p)", "db = p")
    + "function f(x) { const d = new DatabaseSync(db); d.prepare('SELECT 1').get(); d.close(); return x; }",
])
def test_a_database_that_is_not_given_as_an_input_is_noticed(small, js: str) -> None:
    found = small(js, "def g(x):\n    return x\n", exports="{ f, init }", call="L.init(dbPath); L.f(item.x)")
    assert found["status"] == "not_checked" and "uses the database" in found["reason"]


def test_a_function_that_remembers_is_not_checked(small) -> None:
    found = small("let n = 0;\nfunction f() { n += 1; return n; }", "def g():\n    return 1\n", inputs={}, call="L.f()")
    assert found["status"] == "not_checked" and "the same input in different ways" in found["reason"]


def test_calls_and_functions_that_are_left_out_are_named(small, monkeypatch: pytest.MonkeyPatch) -> None:
    late_bug = "def g(x):\n    return x + 1 if x <= 45 else 0\n"
    assert small(ADD_ONE, late_bug, xs=range(1, 61))["different"] == 15  # more than the 40 calls of a module check
    with monkeypatch.context() as m:
        m.setattr(mp, "MAX_CALLS", 45)
        found = small(ADD_ONE, late_bug, xs=range(1, 61))
    assert found["calls"] == 45 and any("15 more recorded calls were not compared" in n for n in found["notes"])
    dated = small("function f(x) { return 1; }", "def g(x):\n    return 1\n", call="L.f(item.x > 2 ? new Date(0) : item.x)")
    assert dated["calls"] == 2 and any("1 more recorded call was not compared" in n for n in dated["notes"])
    none_left = small("function f(x) { return 1; }", "def g(x):\n    return 1\n", call="L.f(new Date(item.x))")
    assert none_left["status"] == "not_checked" and "not plain data" in none_left["reason"]


@pytest.mark.parametrize("call", ["L.f(item.x)", "L.h(item.x)"])
def test_an_arrow_function_is_named_and_not_checked(small, call: str) -> None:
    js = "const f = (x) => x + 1;\nconst LIMIT = 5;\nfunction h(x) { return x; }"
    found = small(js, "def g(x):\n    return x + 1\n", exports="{ f, h, LIMIT }", call=call)
    assert found["status"] == "not_checked" and "cannot be read" in found["reason"] and found["unmapped"] == ["lib.js:h"]


@pytest.mark.parametrize("bad, says", [
    ("import sys\n        sys.exit('boom')", "SystemExit: boom"),
    ("while True: pass", "no answer after 1 seconds"),
    ("while True:\n            try:\n                while True: pass\n            except Exception: pass", "no answer after"),
])
def test_one_call_that_stops_the_program_does_not_hide_the_others(small, monkeypatch: pytest.MonkeyPatch, bad: str, says: str) -> None:
    monkeypatch.setattr(mp, "HARNESS", mp.HARNESS.replace("_CALL_SECONDS, _MAX_LATE = 5, 3", "_CALL_SECONDS, _MAX_LATE = 1, 3"))
    found = small(ADD_ONE, f"def g(x):\n    if x == 2:\n        {bad}\n    return 0\n")
    assert (found["status"], found["different"]) == ("different", 3)
    assert says in found["differences"][1]["fields"]["error"]["new"]


def test_code_that_never_ends_is_not_tried_again_and_again(small, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mp, "HARNESS", mp.HARNESS.replace("_CALL_SECONDS, _MAX_LATE = 5, 3", "_CALL_SECONDS, _MAX_LATE = 1, 2"))
    found = small(ADD_ONE, "def g(x):\n    while True: pass\n", xs=range(5))
    assert (found["status"], found["calls"], found["different"]) == ("different", 2, 2)
    assert any("3 recorded calls not tried" in n for n in found["notes"])


def test_a_property_that_fails_is_a_difference_in_its_call(small) -> None:
    py = ("class R:\n    def __init__(self, x):\n        self.x = x\n    @property\n    def a(self):\n"
          "        return {1: 1, 3: 3}[self.x]\ndef g(x):\n    return R(x)\n")
    found = small("function f(x) { return { a: x }; }", py, {"a": "result.a"})
    assert (found["status"], found["different"]) == ("different", 1) and "KeyError" in found["differences"][0]["fields"]["a"]["new"]


FIND = "function f(x) { return x > 2 ? null : { a: x, b: null }; }"


@pytest.mark.parametrize("py, status", [
    ("return None if x > 2 else {'a': x, 'b': None}", "same"),
    ("return {'a': None if x > 2 else x, 'b': None}", "different"),
    ("return {'a': x, 'b': None}", "different"),
    ("return None if x > 1 else {'a': x, 'b': None}", "different"),
])
def test_no_answer_at_all_is_compared_as_a_whole(small, py: str, status: str) -> None:
    assert small(FIND, f"def g(x):\n    {py}\n", {"a": "result.a", "b": "result.b"})["status"] == status


def test_no_answer_is_the_same_for_a_part_of_the_new_one(small) -> None:
    py = "def g(x):\n    return None if x > 2 else {'total': x}\n"
    assert small("function f(x) { return x > 2 ? null : x; }", py, "result.total")["status"] == "same"


@pytest.mark.parametrize("js, call, path", [
    ("function f(x, d = 10) { return x + d; }", "item.x > 1 ? L.f(item.x) : L.f(item.x, 1)", "d"),
    ("function f(x, d = 10) { return x + d; }", "item.x > 1 ? L.f(item.x, undefined) : L.f(item.x, 1)", "d"),
    ("function f(x, d = 10) { return x + d; }", "L.f(item.x)", "d"),
    ("function f(x, o) { return x + (o.d ?? 10); }", "L.f(item.x, item.x > 1 ? {} : { d: 1 })", "o.d"),
    ("function f(x, o) { return x + (o.d ?? 10); }", "L.f(item.x, { d: item.x > 1 ? undefined : 1 })", "o.d"),
    ("function f(x, { d = 10 } = {}) { return x + d; }", "item.x > 1 ? L.f(item.x) : L.f(item.x, { d: 1 })", "d"),
])
def test_an_input_that_the_old_caller_left_out_is_left_out(small, js: str, call: str, path: str) -> None:
    inputs = {"x": "x", "d": path}
    right = small(js, "def g(x, d=10):\n    return x + d\n", inputs=inputs, call=call)
    assert right["status"] == "same" and any(f"had no {path}, so the default of d was used" in n for n in right["notes"])
    assert small(js, "def g(x, d=11):\n    return x + d\n", inputs=inputs, call=call)["status"] == "different"


def test_a_default_that_only_the_old_function_has_is_not_guessed(small) -> None:
    js, py = "function f(x, d = 10) { return x + d; }", "def g(x, d):\n    return x + d\n"
    found = small(js, py, inputs={"x": "x", "d": "d"}, call="item.x > 1 ? L.f(item.x) : L.f(item.x, 1)")
    assert (found["status"], found["calls"]) == ("same", 1) and any("2 recorded calls not compared" in n for n in found["notes"])
    assert small(js, py, inputs={"x": "x", "d": "d"})["status"] == "not_checked"


def test_an_input_without_a_default_gets_none_and_that_is_said(small) -> None:
    found = small("function f(x, d) { return d ? x + d : x; }", "def g(x, d):\n    return x + d if d else x\n", inputs={"x": "x", "d": "d"},
                  call="item.x > 1 ? L.f(item.x) : L.f(item.x, 1)")
    assert found["status"] == "same" and "2 recorded calls had no d, so d was None" in found["notes"]


@pytest.mark.parametrize("js, py", [
    ("return [{ id: x }]", "from dataclasses import dataclass\n@dataclass\nclass R:\n    id: int\ndef g(x):\n    return [R(x)]\n"),
    ("return ['2026-01-0' + x]", "from datetime import date\ndef g(x):\n    return [date(2026, 1, x)]\n"),
    ("return [x * 100]", "from decimal import Decimal\ndef g(x):\n    return [Decimal(x)]\n"),
])
def test_other_types_inside_a_list_are_not_held_against_the_code(small, js: str, py: str) -> None:
    found = small(f"function f(x) {{ {js}; }}", py)
    assert found["status"] == "not_checked" and "no converter can reach" in found["reason"] and "legacy object" not in found["reason"]


def test_a_wrong_list_is_still_a_difference(small) -> None:
    js = "function f(x) { return [x, x]; }"
    assert small(js, "def g(x):\n    return [x]\n")["status"] == "different"
    mixed = small(js, "def g(x):\n    return [x, object() if x == 2 else x]\n")
    assert (mixed["status"], mixed["different"]) == ("different", 1) and "<object object" in mixed["differences"][0]["fields"]["answer"]["new"]


def test_names_that_differ_only_in_capitals_have_their_own_calls(small) -> None:
    js = "function one(x) { return x + 1; }\nfunction two(x) { return 0; }"
    kw = {"exports": "{ getURL: one, getUrl: two }", "call": "L.getURL(item.x); L.getUrl(item.x)"}
    assert small(js, "def g(x):\n    return x + 1\n", legacy="getURL", **kw)["status"] == "same"
    assert small(js, "def g(x):\n    return 0\n", legacy="getUrl", **kw)["status"] == "same"


@pytest.mark.parametrize("js, call, py, inputs", [
    ("function f(...xs) { return xs.length; }", "L.f(item.x, 2, 3)", "def g(xs):\n    return len(xs)\n", {"xs": "xs"}),
    ("function f(a, ...xs) { return a + xs.length; }", "item.x > 1 ? L.f(item.x) : L.f(item.x, 2, 3)", "def g(a, xs):\n    return a + len(xs)\n",
     {"a": "a", "xs": "xs"}),
    ("function f({ x, y }) { return x - y; }", "L.f({ x: item.x, y: 1 })", "def g(x, y):\n    return x - y\n", {"x": "x", "y": "y"}),
    ("function f(/* the item, */ { x, y: { z }, w: v = 5 } = {}, k) { return x - z + v + k; }",
     "L.f({ x: item.x, y: { z: 1 } }, 7)", "def g(x, z, k, w=5):\n    return x - z + w + k\n", {"x": "x", "z": "y.z", "w": "w", "k": "k"}),
])
def test_every_way_to_write_the_old_inputs(small, js: str, call: str, py: str, inputs: dict[str, str]) -> None:
    found = small(js, py, inputs=inputs, call=call)
    assert found["status"] == "same", found


@pytest.mark.parametrize("js", ["function f([x]) { return x; }", "function f(x, d = Math.max(1, 2), z = 1) { return x; }",
                                "function f({ x, ...rest }) { return x; }"])
def test_old_inputs_that_cannot_be_read_are_not_guessed(small, js: str) -> None:
    found = small(js, "def g(x):\n    return x\n", call="L.f([item.x])")
    assert found["status"] == "not_checked" and "cannot be read" in found["reason"]


def test_a_right_mapping_of_a_function_that_no_case_calls_is_not_refused(small) -> None:
    js = "function f(x) { return { a: x, b: 1 }; }\nfunction h(x) { return x; }"
    found = small(js, "def g(x):\n    return {'a': x}\n", {"a": "result.a"}, not_compared=["b"], exports="{ f, h }", call="L.h(item.x)")
    assert found["status"] == "not_checked" and "No training case" in found["reason"]


def test_java_methods_with_the_same_name_are_not_mixed(tmp_path: Path, project) -> None:
    code, db = tmp_path / "java", tmp_path / "java.db"
    code.mkdir()
    (code / "Main.java").write_text('''import java.util.Map;
public final class Main {
  public static Object run(Map<String, Object> item, com.equivgate.runtime.SqliteClient db, Map<String, Object> params) {
    int x = ((Number) item.get("x")).intValue();
    Lib.db = db;
    return Lib.area(x, 3) + Lib.area(x) + Lib.twice(x) + Lib.rows(x);
  }
}
''')
    (code / "Lib.java").write_text('''public final class Lib {
  static com.equivgate.runtime.SqliteClient db;
  public static int area(int w, int h) { return w * h; }
  public static int area(int side) { return side * side; }
  public static int twice(int n) { return 2 * n; }
  public static int rows(int n) { return n + db.query("SELECT 1 AS one").size(); }
}
''')
    sqlite3.connect(db).close()
    legacy = JavaMethodSystem(main_class="Main", method="run", code_dir=code)
    old = mp.OldCalls.of(legacy, [{"x": 2}, {"x": 5}], project.state, db)
    new = {"new.py": "def square(side):\n    return side * side\ndef twice(n):\n    return 2 * n\ndef rows(n):\n    return n + 1\n"}
    mappings = [{"legacy": f"Lib.java:{a}", "modern": f"new.py:{b}", "inputs": {c: c}, "output": "result"}
                for a, b, c in (("area", "square", "side"), ("twice", "twice", "n"), ("rows", "rows", "n"))]
    area, twice, rows = mp.check_functions(new, mappings, old, project.state, db)["functions"]
    assert area["status"] == "not_checked" and "several functions with this name" in area["reason"]
    assert (twice["status"], twice["calls"]) == ("same", 2)
    assert rows["status"] == "not_checked" and "uses the database" in rows["reason"]
    # An agent is asked only about the one that can be compared, and only a mapping of it is accepted.
    assert mp.to_map(old) == [{"legacy": "Lib.java:twice", "inputs": {"n": "number"}, "answer": "number"}]
    assert set(mp.not_comparable(old)) == {"Lib.java:area", "Lib.java:rows"}
    assert mp.refusals([mappings[1]], old, new) == [] and "not one of the old functions" in mp.refusals([mappings[0]], old, new)[0]


def test_a_position_nobody_can_count_to_is_refused(old: mp.OldCalls) -> None:
    quota = next(m for m in MAPPINGS if m["legacy"] == "quota.js:checkBlockQuota")
    for digits, fits in (("9", True), ("9" * 5000, False)):
        with contextlib.nullcontext() if fits else pytest.raises(mp.MappingError, match="is not a name"):
            mp.read({**quota, "output": {"allowed": f"result.{digits}"}}, old, REDESIGNED)


@pytest.mark.parametrize("functions, word, status", [
    ([(mp.SAME, True), (mp.NOT_CHECKED, True)], mp.SAME, 0), ([(mp.SAME, True), (mp.DIFFERENT, True)], mp.DIFFERENT, 1),
    ([(mp.SAME, True), (mp.REFUSED, True)], mp.NOT_CHECKED, 2), ([(mp.SAME, True), (mp.NOT_CHECKED, False)], mp.NOT_CHECKED, 2),
    ([(mp.NOT_CHECKED, True)], mp.NOT_CHECKED, 2), ([], mp.NOT_CHECKED, 2)])
def test_all_results_in_one_word(functions: list[tuple[str, bool]], word: str, status: int) -> None:
    from scripts.check_functions import exit_status

    result = {"functions": [{"status": s, "ran": ran} for s, ran in functions]}
    assert (mp.outcome(result), exit_status(result)) == (word, status)


def test_a_web_app_gets_a_message(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from scripts.check_functions import main

    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "new.py").write_text("def g(x):\n    return x\n")
    (tmp_path / "m.json").write_text("[]")
    assert main([str(tmp_path / "app"), str(tmp_path / "m.json"), "--project", "plugins/timeoff/project.yaml"]) == 2
    assert "web app" in capsys.readouterr().err


def test_code_that_does_not_run_is_not_a_success_of_the_command(tmp_path: Path) -> None:
    from scripts.check_functions import main

    app, mapping = tmp_path / "app", tmp_path / "mapping.json"
    for rel, text in REDESIGNED.items():
        (app / rel).parent.mkdir(parents=True, exist_ok=True)
        (app / rel).write_text("import no_such_module\n" + text if rel == TRASH else text, encoding="utf-8")
    mapping.write_text(json.dumps(MAPPINGS), encoding="utf-8")
    assert main([str(app), str(mapping), "--project", PROJECT]) == 2
