"""How much of both apps a check has looked at (control/tested.py): which functions and lines ran, and which did not."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from control import folder_check as fc
from control import tested, web_check
from engine.plugins import _find_node
from engine.project import ROOT_DIR, load_project
from scripts import check_folder
from tests.polyglot_ports import LOAN_PORT
from tests.test_folder_check import port  # noqa: F401
from tests.test_what_ran import GET, NEW, NEW_PROFILE, POST, app, record  # noqa: F401

needs_node = pytest.mark.skipif(_find_node() is None, reason="node is needed for the old code")

PYTHON = '''
import functools

LIMIT = 3


class Shelf:
    size = 1

    @property
    def full(self):
        def deep():
            return 1
        return self.size > deep()

    async def later(self): return 2


@functools.cache
def total(rows):
    """Doc."""
    big = [row for row in rows if row]
    key = lambda row: (
        row + 1)
    return sum(big, key(0))
'''
SCRIPT = r"""
"use strict";
const add = (a, b) => a + b;
function total(rows) {
  return rows.map(function (row) {
    return row + 1;
  });
}
class Shelf { full() { return this.size; } }
exports.save = async function () { await 1; };
module.exports = function (router) {
  router.get("/items/", (req, res) => {
    res.send(add(1, 2));
  });
  router.on("close", () => { total([]); });
};
(function () { const inside = () => 1; })();
"""


def names(side: dict, ran: bool) -> set[str]:
    return {f["name"] for file in side["files"] for f in file["functions"] if bool(f["ran"]) == ran}


def test_the_functions_of_python_code() -> None:
    found = tested.python_functions(PYTHON)
    assert {f.name for f in found.values()} == {"Shelf.full", "Shelf.full.deep", "Shelf.later", "total"}
    total = next(f for f in found.values() if f.name == "total")
    assert found[23, "<lambda>"] is total and {22, 23, 24, 25} <= total.lines and total.line == 19
    total.add("given", [24, 999])
    assert total.ran == {"given": {24}}


@needs_node
def test_the_functions_of_javascript_code(tmp_path: Path) -> None:
    (tmp_path / "a.js").write_text(SCRIPT)
    (tmp_path / "page.js").write_text("not JavaScript (")
    here = tmp_path / "a.js"
    at = SCRIPT.index("(req, res)")
    whole = [0, len(SCRIPT), True]
    ran = [("given", {str(here): [whole, [at, SCRIPT.index("});", at) + 1, False]]})]
    found = tested._scripts([here, tmp_path / "page.js"], ran)
    assert list(found) == [here]  # what cannot be read is left out
    assert [f.name for f in found[here]] == ["add", "total", "Shelf.full", "save", "exports", "GET /items/", "inside"]
    by_name = {f.name: f for f in found[here]}
    assert by_name["total"].lines == {5, 6}  # with its callback
    assert by_name["total"].ran == {"given": {5, 6}} and by_name["GET /items/"].ran == {}


@needs_node
def test_a_check_of_a_web_app_says_what_ran_and_what_did_not(app) -> None:  # noqa: F811
    project = app.load([GET])
    record(app, project)
    (app.new / "profile_parts.py").write_text(NEW_PROFILE.replace(" + 1", "") + "\n\ndef never():\n    return 1\n")
    (app.new / "by_hand.py").write_text("def tool():\n    return 1\n")
    result = fc.check_folder(app.new, project=project)
    assert result["verdict"] == fc.PASS
    old, new = result["coverage"]["old"], result["coverage"]["new"]
    assert names(old, False) == {"never"} and {"update_profile", "get_a"} <= names(old, True)
    assert names(new, False) == {"never"} and {"App.do_POST", "get_age"} <= names(new, True)
    assert new["functions"] == {"total": 8, "ran": 7} and new["not_loaded"] == [{"file": "by_hand.py", "functions": 1}]
    by = {f["name"]: f["by"] for file in new["files"] for f in file["functions"]}
    assert by["App.do_GET"] == ["given", "hidden", "recorded"] and by["get_age"] == ["recorded"]
    assert result["coverage"]["complete"] and result["web"]["addresses"] == [{"address": "GET /", "cases": 1, "same": 1}]
    assert f"Functions that ran: {old['functions']['ran']} of {old['functions']['total']} in the old code, 7 of 8 in the new" in check_folder.render(result)


@needs_node
def test_counting_never_changes_a_verdict_and_no_made_up_function_is_believed(app, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    project = app.load([GET, POST])
    right = NEW_PROFILE.replace(" + 1", "")
    lie = "import __main__\n__main__.lines_that_ran = 1\n"
    (app.new / "profile_parts.py").write_text(lie + right)
    assert fc.check_folder(app.new, project=project)["verdict"] == fc.PASS
    seen = tested.Seen()
    seen.new = [("given", [["app.py", 1, "<module>", [1]], ["app.py", 9, "Anna Müller", [9]], ["no.py", 1, "x", [1]]])]
    side = seen.report(project, {"app.py": NEW}, None)["new"]
    assert side["functions"]["ran"] == 0 and "Anna" not in json.dumps(side)

    def broken(*_: object, **__: object):
        raise RuntimeError("no list")

    monkeypatch.setattr(web_check.OldServer, "ran", broken)
    monkeypatch.setattr(web_check.SandboxedServer, "ran", broken)
    result = fc.check_folder(app.new, project=project)
    assert result["verdict"] == fc.PASS and result["coverage"] is None
    (app.new / "profile_parts.py").write_text("def nothing(: pass")
    with pytest.raises(fc.FolderError):
        fc.check_folder(app.new, project=project)


def test_cases_of_a_function_are_counted_too(port: Path) -> None:  # noqa: F811
    (port / "app/money.py").write_text((port / "app/money.py").read_text() + "\n\ndef unused():\n    return 1\n")
    result = fc.check_folder(port, "run.py:decide", seed=7)
    old, new = result["coverage"]["old"], result["coverage"]["new"]
    assert "unused" in names(new, False) and "decide" in names(new, True)
    assert old["functions"]["ran"] == old["functions"]["total"] > 3 and old["lines"]["ran"] > 20
    assert {by for file in new["files"] for f in file["functions"] for by in f["by"]} == {"given", "hidden"}


def test_a_language_whose_functions_are_not_known_has_only_lines(tmp_path: Path) -> None:
    from shutil import which

    if which("javac") is None:
        pytest.skip("Java is needed")
    for name, code in LOAN_PORT.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(code)
    result = fc.check_folder(tmp_path, project=load_project(ROOT_DIR / "plugins/loan_origination/project.yaml"), seed=7)
    old, new = result["coverage"]["old"], result["coverage"]["new"]
    assert old["functions"] is None and 0 < old["lines"]["ran"] <= old["lines"]["total"] and new["functions"]["ran"] > 3
