"""After a difference: which functions of the old and the new app ran for that request (control/what_ran.py).

The app updates a profile. Its functions have other names in the new code, and the new code is wrong about the age.
"""

from __future__ import annotations

import http.client
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from control import checks, web_check, what_ran
from control import folder_check as fc
from control import recordings as rec
from engine.plugins import _find_node
from engine.project import load_project
from scripts import check_folder

pytestmark = pytest.mark.skipif(_find_node() is None, reason="node is needed for the old server")

OLD = r"""
const http = require("node:http"), { DatabaseSync } = require("node:sqlite");
const { update_profile } = require("./lib/profile"), page = (text) => `<p>${text}</p>`;
module.exports = { createServer: (path) => http.createServer((req, res) => {
  let text = ""; req.on("data", (d) => (text += d)); req.on("end", async () => {
    const db = new DatabaseSync(path); res.setHeader("Content-Type", "text/html");
    try { res.end(page(req.method === "POST" ? await update_profile(db, new URLSearchParams(text)) : "Hello")); } finally { db.close(); }
  }); }) };
"""
OLD_PROFILE = r"""
const get_n = (sent) => sent.get("name"), get_add = (sent) => sent.get("address");
function get_a(sent) { return Number(sent.get("age")); }
function never() { return get_n(); }
exports.update_profile = function (db, sent) {
  return Promise.resolve(get_n(sent)).then(function (name) {
    db.prepare("INSERT OR REPLACE INTO people VALUES (?, ?, ?)").run(name, get_a(sent), get_add(sent));
    return `Saved ${name}`;
  });
};
"""
NEW = r'''
import os, sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs

from profile_parts import update_profile


class App(BaseHTTPRequestHandler):
    def page(self, text):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(f"<p>{text}</p>".encode())

    def do_GET(self):
        self.page("Hello")

    def do_POST(self):
        sent = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
        with sqlite3.connect(os.environ["APP_DB"]) as db:
            self.page(update_profile(db, sent))


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(os.environ["APP_PORT"])), App).serve_forever()
'''
NEW_PROFILE = '''
def get_name(sent):
    return sent["name"]


def get_age(sent):
    return int(sent["age"]) + 1


def get_address(sent):
    return sent["address"]


def update_profile(db, sent):
    row = [get(sent) for get in (get_name, get_age, get_address)]
    db.execute("INSERT OR REPLACE INTO people VALUES (?, ?, ?)", row)
    return f"Saved {row[0]}"
'''
SECRET = "Zoe-Private"
GET, POST = {"method": "GET", "path": "/"}, {"method": "POST", "path": f"/profile/update/{SECRET}?by={SECRET}",
                                             "form": {"name": SECRET, "age": "30", "address": "Long Road 1"}}


def generate(seed: int, baseline: Path) -> list[dict]:
    return [GET]


@pytest.fixture()
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    monkeypatch.setenv("EQUIVGATE_RECORDINGS_DIR", str(tmp_path / "recordings"))
    files = {"legacy/server.js": OLD + "// form action=/profile/update/", "legacy/lib/profile.js": OLD_PROFILE,
             "new/app.py": NEW, "new/profile_parts.py": NEW_PROFILE}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    with sqlite3.connect(tmp_path / "live.db") as db:
        db.execute("CREATE TABLE people (name TEXT PRIMARY KEY, age INTEGER, address TEXT)")

    def load(requests: list[dict]):
        (tmp_path / "requests.json").write_text(json.dumps(requests))
        (tmp_path / "project.yaml").write_text(json.dumps({
            "id": "profiles", "systems": {"legacy": {"type": "web_app"}},
            "state": {"type": "sqlite_file", "baseline": str(tmp_path / "live.db"),
                      "tables": {"people": {"key": "name", "columns": ["name", "age", "address"]}}},
            "web": {"server": str(tmp_path / "legacy/server.js"), "port_env": "APP_PORT", "db_env": "APP_DB",
                    "requests": str(tmp_path / "requests.json"), "request_generator": f"{__name__}:generate",
                    "page": {"steps": [{"open": "/"}], "random_steps": 0, "words": []}}}))
        return load_project(tmp_path / "project.yaml")

    return SimpleNamespace(load=load, new=tmp_path / "new", live=tmp_path / "live.db")


def record(app: SimpleNamespace, project) -> None:
    with web_check.OldServer(web_check.WebSpec.of(project), app.live) as old, rec.Recorder(project, old.url, old.db_path, name="monday") as recorder:
        for asked in (GET, POST):
            conn = http.client.HTTPConnection(recorder.url.split("//")[1])
            conn.request(asked["method"], asked["path"], urlencode(asked["form"]) if "form" in asked else None)
            conn.getresponse().read()
            conn.close()


NEW_LINES = [{"function": "update_profile", "file": "profile_parts.py", "calls": ["get_name", "get_age", "get_address"], "more": 0}]
OLD_LINES = [{"function": "update_profile", "file": "lib/profile.js", "calls": ["get_n", "get_a", "get_add"], "more": 0}]


def of(lines: list[dict], name: str) -> list[dict]:
    return [line for line in lines if line["function"] == name]


def test_a_difference_comes_with_what_ran_in_both_apps(app) -> None:
    project = app.load([GET, POST])
    record(app, project)
    result = fc.check_folder(app.new, project=project)
    assert result["verdict"] == fc.BUGS
    found = result["recorded"][0]["first"][0]
    assert found["action"] == 2 and found["asked"] == "POST /profile/update/…?…"
    for ran in (found["ran"], result["web"]["differences"][0]["ran"]):
        assert of(ran["new"], "update_profile") == NEW_LINES
        assert of(ran["old"], "update_profile") == OLD_LINES
        assert "never" not in json.dumps(ran) and "node_modules" not in json.dumps(ran)
    card = checks.decision({"status": checks.DONE, "result": result})["context"]
    real = card[card.index("Replay of real use"):]
    assert "Different: action 2, POST /profile/update/…?…" in real and "New code ran:" in real and "→ get_name, get_age, get_address" in real
    assert SECRET not in json.dumps(result["recorded"]) and SECRET not in real
    assert "Old app gave:  30\nNew app gave:  31\n" in real and "Long Road" not in real
    assert "update_profile (profile_parts.py) → get_name" in check_folder.render(result)


def test_the_hint_is_never_needed_and_costs_nothing_without_a_difference(app, monkeypatch: pytest.MonkeyPatch) -> None:
    project = app.load([GET, POST])

    def broken(*_: object, **__: object):
        raise RuntimeError("no list")

    monkeypatch.setattr(web_check.OldServer, "ran", broken)
    monkeypatch.setattr(web_check.SandboxedServer, "ran", broken)
    result = fc.check_folder(app.new, project=project)
    assert result["verdict"] == fc.BUGS and result["web"]["differences"][0]["ran"] == {"old": [], "new": []}
    (app.new / "profile_parts.py").write_text(NEW_PROFILE.replace(" + 1", ""))
    monkeypatch.setattr(what_ran, "what_ran", broken)
    assert fc.check_folder(app.new, project=project)["verdict"] == fc.PASS


def test_only_functions_in_the_files_are_believed() -> None:
    known = what_ran._written({"a.py": "def real(): pass\nclass A:\n    async def also(self): pass", "b.py": "not python (", "c.txt": "def no(): pass"})
    assert known == {("a.py", "real"), ("a.py", "also")}
    told = [["a.py", "real", [1, 2, 9, "x"]], ["a.py", "Anna Müller 0171", [0]], ["a.py", "also", [2]]]
    assert what_ran._read(told, known) == {("a.py", "real"): [("a.py", "also")], ("a.py", "also"): []}


def test_what_every_request_runs_is_left_out() -> None:
    wrapper, handler, helper, part = [("a.py", name) for name in ("wrapper", "handler", "helper", "part")]
    usual = {wrapper: [helper], helper: []}
    lines = what_ran._lines({1: usual, 2: usual, 3: {wrapper: [handler], handler: [helper, part], helper: [], part: []}}, 3, [3])
    assert lines == [{"function": "handler", "file": "a.py", "calls": ["part", "helper"], "more": 0}]
    # one that calls nothing is named with its caller
    assert what_ran._lines({1: usual, 2: {wrapper: [part], part: []}}, 2, [2])[0] == {"function": "wrapper", "file": "a.py", "calls": ["part"], "more": 0}
    assert what_ran._lines({}, 1, [1]) == []


@pytest.mark.parametrize(("old", "new", "told"), [
    (30, 31, [["30", "31"]]), (0.5, 3.5, [["0.5", "3.5"]]), ("40", "41", [["40", "41"]]),
    ("types Holiday: 0.5 Sick Leave: 0", "types Holiday: 3.5 Sick Leave: 0", [["0.5", "3.5"]]),
    ("Total 1,234.50€ for Ann", "Total 1,934.50€ for Ben", [["1,234.50", "1,934.50"]]),  # and nothing about the names
    ("Ann Miller", "Ben Miller", []), ("Ann 5", "missing", []), (True, 1, []), (None, 4, []),
    ("call 0171 555 12", "call 0171 556 12", []), ("0171555", "0171556", []), (491715551234, 491715551235, []),
    ("born 1990-04-12", "born 1990-04-13", []), ("born 12/04/1990", "born 13/04/1990", []), ("code A17", "code A18", []),
    ("x" * 195 + " 1234", "y" * 195 + " 1235", []),  # cut off by the comparison: the number may go on
    ({"name": "Ann", "days": 3}, {"name": "Ann", "days": 4}, [["3", "4"]]), ({"name": "Ann"}, {"name": "Ben"}, []), ([1], [2], []),
])
def test_only_plain_numbers_of_a_recording_are_told(old: object, new: object, told: list) -> None:
    assert fc._numbers(old, new) == told
