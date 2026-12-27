"""The web server and page of a finished folder, compared with the old ones.

The "new" app is a small Python server written here around the old page, so each test plants its difference in it. Its
engine is a stand-in as well: it passes on nothing, so these tests are about the server and the page only.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from control import checks, web_check
from control import folder_check as fc
from control.settings import sandbox_backend
from engine.browser import find_browser
from engine.plugins import _find_node
from engine.project import ROOT_DIR, ProjectConfigError, load_project
from engine.sandbox_server import SandboxedServer, ServerFailed
from scripts import check_folder

NOTES = ROOT_DIR / "plugins" / "quick_notes"
needs_node = pytest.mark.skipif(_find_node() is None, reason="node is needed for the old server")
needs_browser = pytest.mark.skipif(_find_node() is None or find_browser() is None, reason="node and a browser are needed")

# Reads and the smallest engine that the steps below need: pin, archive and create.
SERVER = '''
import json, os, sqlite3, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

DB = os.environ.get("NOTES_DB_PATH", "")
WEB = Path(__file__).parent / "web"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8"}


def state():
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    try:
        return {"notebooks": [dict(r) for r in db.execute("SELECT * FROM notebooks ORDER BY notebook_id")],
                "notes": [dict(r) for r in db.execute("SELECT * FROM notes ORDER BY is_pinned DESC, changed_seq DESC, note_id")]}
    finally:
        db.close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        print("a server may print", *args)

    def send(self, status, kind, body):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body)

    def json(self, status, data):
        self.send(status, "application/json; charset=utf-8", json.dumps(data).encode())

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/api/state":
            return self.json(200, state())
        if url.path == "/api/search":
            words = parse_qs(url.query).get("q", [""])[0].lower().split()
            return self.json(200, {"note_ids": [n["note_id"] for n in state()["notes"] if words and not n["is_archived"]
                                                and all(w in (n["title"] + "\\n" + n["body"] + "\\n" + n["tags"]).lower() for w in words)]})
        file = WEB / (url.path.lstrip("/") or "index.html")
        if file.is_file():
            return self.send(200, TYPES[file.suffix], file.read_bytes())
        self.json(404, {"error": "Not found"})


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(os.environ["NOTES_PORT"])), Handler).serve_forever()
'''
ENGINE = "def execute_note_action(event, db_path):\n    return {}\n"
READS = [{"method": "GET", "path": path} for path in ("/", "/api/state", "/api/search?q=work", "/api/search?q=phone", "/none")]
STEPS = [{"click": ".book", "text": "Work"}, {"click": ".note", "text": "Desk plants"}, {"click": "#search"}, {"type": "tests"}]


@pytest.fixture()
def project():
    project = load_project(NOTES / "project.yaml")
    if not project.baseline_path.is_file():
        project.seed()
    return project


@pytest.fixture()
def files() -> dict[str, str]:
    web = {f"web/{p.name}": p.read_text(encoding="utf-8") for p in (NOTES / "legacy" / "web").iterdir()}
    return {"app.py": SERVER, "engine.py": ENGINE, **web}


def run(project, files: dict[str, str], **changes) -> dict:
    """Only what the small server can do: reads, and steps that write nothing."""
    spec = replace(web_check.WebSpec.of(project), **{"requests": READS, "generate": lambda seed, db: READS[1:3], "steps": STEPS,
                                                     "random_steps": 0, **changes})
    return web_check.check_web(project, spec, files, web_check.find_server(files, spec), seed=1)


@needs_browser
def test_the_same_app_written_differently_passes(project, files) -> None:
    files["web/index.html"] = files["web/index.html"].replace('<aside class="books">', '<div class="books">').replace("</aside>", "</div>") \
        .replace('id="note-list"', 'id="shown"')
    files["web/app.js"] = files["web/app.js"].replace('$("note-list")', '$("shown")')
    files["web/styles.css"] = files["web/styles.css"].replace("#note-list", "#shown")
    web = run(project, files)
    assert (web["error"], web_check.different(web), web["differences"]) == (None, 0, [])
    assert web["requests"]["training"]["same"] == len(READS) and web["page"]["training"]["same"] == len(STEPS) + 1


@needs_browser
@pytest.mark.parametrize("file, old, new, where, what", [
    ("app.py", 'not n["is_archived"]', "True", "request 4", "answer"),
    ("app.py", "self.json(404", "self.json(400", "request 5", "status"),
    ("web/app.js", "words`;", "Words`;", "open the page", "text on the page"),
    ("web/styles.css", "--accent: #a4480b", "--accent: #a5500b", "open the page", "look of the page"),
    ("web/app.js", "function open(where) {", "function open(where) { nothing.here;", "step 1", "problem in the page"),
    ("web/app.js", "function open(where) {", "function open(where) { fetch('/api/state', {method: 'POST', body: '{}'});", "step 1",
     "problem in the page"),
    ("web/app.js", "function open(where) {", "function open(where) { fetch('https://example.com/');", "step 1", "problem in the page"),
])
def test_a_difference_is_found_and_named(project, files, file, old, new, where, what) -> None:
    changed = files[file].replace(old, new) if old in files[file] else files[file].replace("words`", "Words`")
    assert changed != files[file]
    web = run(project, {**files, file: changed})
    first = web["differences"][0]
    assert web_check.different(web) and first["where"].startswith(where) and first["what"].startswith(what)


@needs_browser
def test_the_new_page_reaches_nothing_else_on_this_computer(project, files) -> None:
    """Otherwise a page an agent wrote could call EquivGate's own address, or the internet, while it is being judged."""
    asked = []

    class Other(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            self.send_response(200)
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Other) as other:
        threading.Thread(target=other.serve_forever, daemon=True).start()
        for host in ("127.0.0.1", "localhost"):
            files["web/app.js"] += f"\nfetch('http://{host}:{other.server_port}/secret', {{ mode: 'no-cors' }}).catch(() => {{}});"
        web = run(project, files)
        other.shutdown()
    assert asked == [] and web["differences"][0]["what"] == "problem in the page"


def browsers() -> set[str]:
    return set(subprocess.run(["pgrep", "-f", "user-data-dir=.*equivgate-smoke-"], capture_output=True, text=True).stdout.split())


@needs_browser
@pytest.mark.parametrize("does, says", [
    ("for (;;) {}", "it does not respond any more"),
    ("setInterval(() => alert('again'), 20)", "alert: again"),
])
def test_a_new_page_that_freezes_is_a_difference(project, files, does, says) -> None:
    files["web/app.js"] = files["web/app.js"].replace("function open(where) {", f"function open(where) {{ {does};")
    first = run(project, files)["differences"][0]
    assert first["where"].startswith("step 1") and says in first["new"]


@needs_browser
def test_a_page_that_never_stops_loading_is_still_compared(project, files) -> None:
    files["web/app.js"] += "\n(async () => { for (;;) await fetch('/api/state'); })();"
    web = run(project, files, steps=STEPS[:1])
    assert web_check.different(web) == 0 and web["page"]["training"]["same"] == 2


@needs_browser
def test_a_comparison_that_takes_too_long_leaves_no_browser_behind(project, files, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_check, "PAGE_SECONDS", 3)
    files["web/app.js"] += "\nsetTimeout(() => { for (;;) {} }, 50);"
    before = browsers()
    with pytest.raises(web_check.CannotCompare, match="longer than 3 seconds"):
        run(project, files)
    for _ in range(30):  # the browser's helpers end a moment after it
        if not browsers() - before:
            return
        time.sleep(0.1)
    raise AssertionError("a browser still runs")


@needs_browser
def test_what_the_browser_leaves_running_does_not_hold_up_the_result(project, files, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """After about a minute Chrome starts its updater, which goes on after the browser is gone."""
    browser = tmp_path / "browser"
    browser.write_text(f'#!/bin/sh\nsleep 30 &\nexec "{find_browser()}" "$@"\n', encoding="utf-8")
    browser.chmod(0o755)
    monkeypatch.setattr(web_check, "find_browser", lambda: str(browser))
    began = time.monotonic()
    assert web_check.different(run(project, files)) == 0
    assert time.monotonic() - began < 25


@needs_browser
def test_the_server_may_read_its_files_from_the_folder_it_starts_in(project, files) -> None:
    files["app.py"] = files["app.py"].replace('Path(__file__).parent / "web"', 'Path("web")')
    assert web_check.different(run(project, files)) == 0


@needs_browser
def test_random_clicks_report_counts_only(project, files) -> None:
    files["web/styles.css"] = files["web/styles.css"].replace("--accent: #a4480b", "--accent: #a5500b")
    hidden = run(project, files)["page"]["hidden"]
    assert hidden == {"cases": 1, "same": 0, "different": 1}


@needs_browser
def test_a_server_that_does_not_start_did_not_run_and_says_why(project, files, tmp_path: Path) -> None:
    files["app.py"] = "import not_there\n" + files["app.py"]
    web = run(project, files)
    assert "No module named 'not_there'" in web["error"] and web_check.different(web) == 0


@needs_node
def test_a_server_that_stops_answering_ends_the_comparison(project, files, monkeypatch: pytest.MonkeyPatch) -> None:
    files["app.py"] = files["app.py"].replace('if url.path == "/api/state":', 'if url.path == "/api/state":\n            os._exit(3)')
    spec = web_check.WebSpec.of(project)
    part = web_check._compare_requests(project, spec, lambda: SandboxedServer(
        files, "app.py", "app", project.baseline_path, spec.port_env, spec.db_env), READS * 4)
    assert (part["cases"], part["same"], part["different"]) == (20, 1, 3)
    assert part["differences"][0]["new"].startswith("no answer")


def test_the_sandboxed_server_reaches_neither_the_network_nor_the_project(project) -> None:
    code = ("import os, socket, sys\n"
            "def tried(what):\n    try:\n        what(); return 'yes'\n    except OSError:\n        return 'no'\n"
            "print('network', tried(lambda: socket.create_connection(('127.0.0.1', 7777), 1)), tried(lambda: socket.create_connection(('1.1.1.1', 80), 1)))\n"
            f"print('project', tried(lambda: open({str(ROOT_DIR / 'README.md')!r}).read()))\n"
            "print('secrets', sorted(k for k in os.environ if k not in ('NOTES_PORT', 'NOTES_DB_PATH', 'LC_CTYPE', '__CF_USER_TEXT_ENCODING')))\n")
    with pytest.raises(ServerFailed) as failed:
        SandboxedServer({"app.py": code}, "app.py", "app", project.baseline_path, "NOTES_PORT", "NOTES_DB_PATH")
    assert "network no no" in str(failed.value) and "project no" in str(failed.value)
    if sandbox_backend() == "local":  # a container has a few variables of its own
        assert "secrets []" in str(failed.value)


def test_the_server_is_found_by_the_old_servers_variables(project) -> None:
    spec = web_check.WebSpec.of(project)
    main = "\nif __name__ == '__main__':\n    pass\n"
    files = {"tool.py": main, "app/server.py": "NOTES_PORT NOTES_DB_PATH" + main, "app/settings.py": "NOTES_PORT NOTES_DB_PATH"}
    assert web_check.find_server(files, spec) == "app/server.py"
    assert web_check.find_server({"app/__main__.py": ""}, spec) == "app/__main__.py"
    assert web_check.find_server(files, spec, "tool.py") == "tool.py"
    assert web_check.find_server({**files, "app/checks/compare.py": files["app/server.py"]}, spec) == "app/server.py"
    for wrong, said in (({"engine.py": ""}, "No file"), ({"a.py": main, "b.py": main}, "Several files")):
        with pytest.raises(web_check.NoServer, match=said):
            web_check.find_server(wrong, spec)


def test_numbers_and_made_up_ids_do_not_count_but_true_is_not_one(project) -> None:
    spec = web_check.WebSpec.of(project)

    def read(data: object, status: int = 200) -> dict:
        body = json.dumps(data).encode()
        return web_check._Reader(project, spec).answer({"status": status, "headers": [("Content-Type", "application/json")], "body": body})

    assert web_check._same(read({"a": 1, "id": "NT-1797949112694"}), read({"id": "NT-1797949112701", "a": 1.0}))
    assert not web_check._same(read({"a": 1}), read({"a": True}))
    assert not web_check._same(read({"id": "NT-101"}), read({"id": "NT-102"}))
    assert web_check._same(read({"error": "x is undefined"}, 500), read({"error": "KeyError"}, 500))


def test_rows_in_any_order_lose_only_a_key_the_database_counts_up(project, tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("CREATE TABLE people (id INTEGER PRIMARY KEY); CREATE TABLE mail (id INTEGER PRIMARY KEY, to_whom TEXT);"
                           "CREATE TABLE supervisors (department INTEGER, person INTEGER REFERENCES people (id), PRIMARY KEY (department, person));")

    def rows(name: str, *inserts: str):
        side = tmp_path / name
        side.write_bytes(path.read_bytes())
        with sqlite3.connect(side) as conn:
            for insert in inserts:
                conn.execute(insert)
        return web_check._Reader(judged, web_check.WebSpec.of(project)).rows(side)

    tables = {"mail": {"key": "id", "columns": ["id", "to_whom"], "any_order": True},
              "supervisors": {"key": "person", "columns": ["department", "person"], "any_order": True}}
    judged = replace(project, state=replace(project.state, tables=tables), baseline_path=path)
    first, second = "INSERT INTO supervisors VALUES (1, 1)", "INSERT INTO supervisors VALUES (1, 2)"
    assert rows("a", first) != rows("b", second)  # another supervisor
    assert rows("c", first, second) == rows("d", second, first)
    ann, bob = "INSERT INTO mail (to_whom) VALUES ('ann')", "INSERT INTO mail (to_whom) VALUES ('bob')"
    assert rows("e", ann, bob) == rows("f", bob, ann) != rows("g", ann, ann)


def test_what_cannot_be_compared_here_is_never_a_pass(project, files, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    monkeypatch.setattr(web_check, "find_browser", lambda: None)
    with pytest.raises(fc.NotReady, match="browser"):
        fc.check_folder(tmp_path, project=project)
    (tmp_path / "app.py").unlink()
    with pytest.raises(fc.FolderError, match="The old app has a web server"):
        fc.check_folder(tmp_path, project=project)
    with pytest.raises(ProjectConfigError, match="rules"):
        web_check.WebSpec.of(replace(project, rules={"R1": None}))


def test_the_report_and_the_card_name_the_web_app(project) -> None:
    good, bad = {"cases": 5, "same": 5, "different": 0}, {"cases": 5, "same": 2, "different": 1}
    counts = {"cases": 3, "matched": 3, "bugs": 0, "database_row_differences": 0, "held_for_rules": 0, "held_same_as_legacy": 0}
    found = {"part": "page", "where": 'step 2: {"click":"#pin"}', "sent": None, "what": "text on the page", "old": "Pinned", "new": "Pin"}

    def result(verdict: str, page: dict, differences: list, error: str | None = None) -> dict:
        web = {"server": "app.py", "requests": {"training": good, "hidden": good}, "page": {"training": page, "hidden": good},
               "differences": differences, "error": error}
        return {"verdict": verdict, "entry": "engine.py:f", "files": [], "left_out": {}, "unchanged_legacy_files": [], "web": web,
                "training": {**counts, "legacy_code_run_percent": 100.0}, "hidden": counts, "differences": [], "approved_rules": [],
                "rejected_rules": [], "rules_to_approve": [], "error": error, "code_sha256": "a"}

    passed, failed = result(fc.PASS, good, []), result(fc.BUGS, bad, [found])
    assert "server and page" in checks._judged(passed)["question"]
    card = checks._judged(failed)["context"]
    assert "The cases are the same." in card and "old Pinned, new Pin" in card
    table = checks.decision({"status": "DONE", "result": failed})["context"]
    assert "| Server answers the same | 5 of 5 | 5 of 5 |" in table and "| Page steps the same | 2 of 5 | 5 of 5 |" in table
    text = check_folder.render(failed)
    assert "Steps on the page: 2/5 the same" in text and "expected \"Pinned\"" in text and "Only hidden" not in text
    stopped = checks._judged(result(fc.CANNOT_RUN, good, [], "ImportError: x"))["context"]
    assert "started the new web server `app.py`" in stopped
