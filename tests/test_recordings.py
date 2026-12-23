"""Real use of the old app, recorded (control/recordings.py) and replayed on both apps in every check.

The web app here is a guest list of a few lines, once as the old Node.js server and once as the new Python one, because
its ids come from the clock: a replay that sent the recorded ids would change nothing on either side and pass.
"""

from __future__ import annotations

import http.client
import io
import json
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from control import checks, web_check
from control import folder_check as fc
from control import recordings as rec
from engine import program as pg
from engine.plugins import _find_node
from engine.project import ROOT_DIR, load_project
from scripts import check_folder, record_use

STOCK = ROOT_DIR / "plugins/stock_ledger/project.yaml"
PORT = Path(__file__).parent / "stock_port"
SECRET = "Anna Müller, 0171 555"


def has(*tools: str) -> bool:
    try:
        return all(pg._tool(tool) for tool in tools)
    except pg.ProgramNotReady:
        return False


needs_node = pytest.mark.skipif(_find_node() is None, reason="node is needed for the old server")
needs_stock = pytest.mark.skipif(not has("c++", "node"), reason="a C++ compiler and Node.js are needed")


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("EQUIVGATE_RECORDINGS_DIR", str(tmp_path / "recordings"))
    return tmp_path / "recordings"


# --- a web server -------------------------------------------------------------------------------------------

OLD = """
const http = require("node:http"); const { DatabaseSync } = require("node:sqlite");
module.exports = { createServer: (path) => http.createServer((req, res) => {
  let text = ""; req.on("data", (d) => (text += d)); req.on("end", () => {
    const db = new DatabaseSync(path); const url = new URL(req.url, "http://x"); let out = null;
    try {
      if (req.url.endsWith(".css")) { res.setHeader("Content-Type", "text/css"); return res.end("a{}"); }
      if (req.method === "POST") {
        const { id, name } = JSON.parse(text);
        if (id) db.prepare("UPDATE guests SET name = ? WHERE id = ?").run(name, id);
        else db.prepare("INSERT INTO guests VALUES (?, ?)").run(`G-${Date.now()}`, name);
      }
      if (req.method === "DELETE") db.prepare("DELETE FROM guests WHERE id = ?").run(url.pathname.slice(1));
      out = db.prepare("SELECT * FROM guests ORDER BY id").all();
    } finally { db.close(); }
    res.setHeader("Content-Type", "application/json"); res.setHeader("Set-Cookie", "seen=1"); res.end(JSON.stringify(out));
  }); }) };
"""
NEW = """
import json, os, sqlite3, time
from http.server import BaseHTTPRequestHandler, HTTPServer
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do(self):
        sent = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        db = sqlite3.connect(os.environ["GUESTS_DB"])
        if self.command == "POST":
            body = json.loads(sent)
            if body.get("id"):
                db.execute("UPDATE guests SET name = ? WHERE id = ?", (body["name"], body["id"]))
            else:
                db.execute("INSERT INTO guests VALUES (?, ?)", (f"G-{time.time_ns() // 1000000}", body["name"]))
        if self.command == "DELETE":
            db.execute("DELETE FROM guests WHERE id = ?", (self.path[1:],))
        db.commit()
        rows = [{"name": n, "id": i} for i, n in db.execute("SELECT id, name FROM guests ORDER BY id")]
        db.close()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(json.dumps(rows).encode())
    do_GET = do_POST = do_DELETE = do
if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(os.environ["GUESTS_PORT"])), Handler).serve_forever()
"""


@pytest.fixture()
def guests(tmp_path: Path) -> SimpleNamespace:
    """The old app, running on its own database, and what a check needs to know about it."""
    (tmp_path / "old.js").write_text(OLD)
    live = tmp_path / "live.db"
    db = sqlite3.connect(live)
    db.executescript("CREATE TABLE guests (id TEXT PRIMARY KEY, name TEXT); INSERT INTO guests VALUES ('G-1000000000000', 'First');")
    db.close()
    notes = load_project(ROOT_DIR / "plugins/quick_notes/project.yaml")
    project = replace(notes, state=replace(notes.state, tables={"guests": {"key": "id", "columns": ["id", "name"]}}))
    spec = web_check.WebSpec(server=tmp_path / "old.js", port_env="GUESTS_PORT", db_env="GUESTS_DB", requests=[], steps=[], words=[],
                             generate=lambda seed, db: [], generated_ids=["G-\\d{13}"], random_steps=0)
    return SimpleNamespace(project=project, spec=spec, live=live)


def ask(url: str, method: str, path: str, body: object = None, **headers: str) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection(url.split("//")[1], timeout=10)
    conn.request(method, path, None if body is None else json.dumps(body), headers)
    got = conn.getresponse()
    out = got.status, dict(got.getheaders()), got.read()
    conn.close()
    return out


def record(guests: SimpleNamespace, name: str = "monday") -> rec.Recording:
    """A person adds two guests, renames the first of them, and takes one off the list."""
    class Live(web_check.OldServer):
        pass

    with Live(guests.spec, guests.live) as old, rec.Recorder(guests.project, old.url, old.db_path, name=name) as recorder:
        ask(recorder.url, "GET", "/style.css")
        added = json.loads(ask(recorder.url, "POST", "/", {"name": SECRET})[2])
        time.sleep(0.005)
        ask(recorder.url, "POST", "/", {"name": "Bo"})
        ask(recorder.url, "POST", "/", {"id": added[-1]["id"], "name": "Anna"})
        left = json.loads(ask(recorder.url, "DELETE", f"/{added[-1]['id']}")[2])
        assert [g["name"] for g in left] == ["First", "Bo"]
        assert (recorder.kept, recorder.lost, recorder.signed_in) == (4, 0, 0)
    return recorder.recording


@needs_node
def test_real_use_is_replayed_with_each_sides_own_ids(guests) -> None:
    recorded = record(guests)
    good = web_check.compare_recorded(guests.project, guests.spec, {"app.py": NEW}, "app.py", recorded)
    assert good == {"actions": 4, "same": 4, "different": 0, "as_recorded": 4, "unlike": 0, "unsteady": 0,
                    "differences": [], "error": None}
    # Both of these show only when the id that the server made up while recording is put right.
    for old, new, action in (('"UPDATE guests SET name = ? WHERE id = ?"', '"UPDATE guests SET name = lower(?) WHERE id = ?"', 3),
                             ('"DELETE FROM guests WHERE id = ?"', '"DELETE FROM guests WHERE id > ?"', 4)):
        assert NEW.count(old) == 1
        bad = web_check.compare_recorded(guests.project, guests.spec, {"app.py": NEW.replace(old, new)}, "app.py", recorded)
        assert bad["different"] and bad["differences"][0]["action"] == action
    # the replay leaves the recording as it was
    assert web_check.compare_recorded(guests.project, guests.spec, {"app.py": NEW}, "app.py", recorded) == good


@needs_node
def test_a_replay_that_is_not_what_happened_is_noticed(guests) -> None:
    recorded = record(guests)
    db = sqlite3.connect(recorded.start)
    db.execute("UPDATE guests SET name = 'Someone else'")
    db.commit()
    db.close()
    found = web_check.compare_recorded(guests.project, guests.spec, {"app.py": NEW}, "app.py", recorded)
    assert (found["same"], found["as_recorded"]) == (4, 0)


@needs_node
def test_a_new_server_that_stops_in_the_replay(guests) -> None:
    recorded = record(guests)
    found = web_check.compare_recorded(guests.project, guests.spec, {"app.py": NEW.replace("body = json.loads(sent)", "os._exit(1)")},
                                       "app.py", recorded)
    assert found["different"] == 4 and found["differences"][0]["action"] == 1
    assert web_check.compare_recorded(guests.project, guests.spec, {"app.py": "raise SystemExit('no')"}, "app.py", recorded)["error"]


def test_users_get_exactly_the_old_answer(guests) -> None:
    seen = []

    class Old(BaseHTTPRequestHandler):
        def log_message(self, *_: object) -> None:
            pass

        def do_GET(self) -> None:
            seen.append({k.lower(): v for k, v in self.headers.items()})
            self.send_response(302 if self.path == "/go" else 404 if self.path == "/none" else 200)
            for cookie in ("a=1", "b=2"):
                self.send_header("Set-Cookie", cookie)
            self.send_header("Location", "/there")
            body = b"" if self.path == "/go" else b"\xff\x00picture"
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        do_HEAD = do_POST = do_GET

    with ThreadingHTTPServer(("127.0.0.1", 0), Old) as old:
        threading.Thread(target=old.serve_forever, daemon=True).start()
        with rec.Recorder(guests.project, f"localhost:{old.server_port}", guests.live) as recorder:
            for method, path, status in (("GET", "/go", 302), ("GET", "/none", 404), ("POST", "/a?b=%20c", 200), ("HEAD", "/", 200)):
                conn = http.client.HTTPConnection(recorder.url.split("//")[1])
                conn.request(method, path, headers={"Cookie": "session=xyz", "Accept-Encoding": "gzip", "X-Own": "1"})
                got = conn.getresponse()
                assert (got.status, got.headers.get_all("Set-Cookie"), got.headers["Location"]) == (status, ["a=1", "b=2"], "/there")
                assert got.read() == (b"" if method == "HEAD" or path == "/go" else b"\xff\x00picture")
                conn.close()
            assert seen[-1]["cookie"] == "session=xyz" and seen[-1]["x-own"] == "1" and "accept-encoding" not in seen[-1]
            assert (recorder.signed_in, recorder.people.strangers, recorder.kept) == (0, 1, 4)
            with ThreadPoolExecutor(8) as many:
                assert {s for s, *_ in many.map(lambda i: ask(recorder.url, "GET", f"/{i}"), range(40))} == {200}
            old.shutdown()
            old.server_close()
            assert ask(recorder.url, "GET", "/")[0] == 502 and recorder.lost == 1
        actions = recorder.recording.actions()
        assert len(actions) == 44 and "xyz" not in json.dumps(actions)
        assert rec.unpack(actions[1]["answer"]["body"]) == b"\xff\x00picture"


@needs_node
def test_a_problem_with_the_recording_never_reaches_the_user(guests, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rec, "MAX_ACTIONS", 1)
    with web_check.OldServer(guests.spec, guests.live) as old, rec.Recorder(guests.project, old.url, old.db_path) as recorder:
        for _ in range(3):
            assert ask(recorder.url, "GET", "/")[0] == 200
        assert (recorder.kept, recorder.full) == (1, True)
        recorder._writer.close()
        monkeypatch.setattr(rec, "MAX_ACTIONS", 9)
        assert ask(recorder.url, "GET", "/")[0] == 200 and recorder.lost == 1


def test_what_cannot_be_recorded_is_said_before_anyone_uses_it(guests, tmp_path: Path, home: Path) -> None:
    stock = load_project(STOCK)
    for project, server, database, says in ((stock, "http://localhost:1", guests.live, "no web section"),
                                            (guests.project, "https://localhost:1", guests.live, "must look like"),
                                            (guests.project, "http://localhost:1", guests.live, "does not answer")):
        with pytest.raises(rec.RecordingError, match=says):
            rec.Recorder(project, server, database)
    (tmp_path / "x.db").write_text("no database at all, but some text")
    for database, name, says in ((tmp_path / "none.db", "a", "no database"), (tmp_path / "x.db", "a", "not a database of"),
                                 (guests.live, "../a", "name has only")):
        with pytest.raises(rec.RecordingError, match=says):
            rec.create(guests.project, database, rec.CASES, name)
    assert not rec.recordings(guests.project) and not list(home.glob("*/*"))
    made = rec.create(guests.project, guests.live, rec.CASES, "a")
    assert home.stat().st_mode & 0o077 == 0 and made.folder.stat().st_mode & 0o077 == 0
    with pytest.raises(rec.RecordingError, match="already"):
        rec.create(guests.project, guests.live, rec.CASES, "a")


# --- a program, and the whole check --------------------------------------------------------------------------


@pytest.fixture()
def stock(tmp_path: Path):
    project = load_project(STOCK)
    if not project.baseline_path.is_file():
        project.seed()
    db = sqlite3.connect(project.baseline_path)
    into = sqlite3.connect(tmp_path / "shop.db")
    db.backup(into)
    into.execute("INSERT INTO items VALUES ('CARD-9', 'Card', 70, 40, 199, 5, 0)")  # not in the project's own database
    into.commit()
    db.close()
    into.close()
    return SimpleNamespace(project=project, database=tmp_path / "shop.db")


@pytest.fixture()
def port(tmp_path: Path) -> Path:
    return Path(shutil.copytree(PORT, tmp_path / "new"))


MOVES = [{"move_id": "A1", "action": "SHIP", "sku": "CARD-9", "quantity": 3},
         {"move_id": "A2", "action": "ADJUST", "sku": "card-9", "delta": -7, "note": SECRET},
         {"move_id": "A2", "action": "ADJUST", "sku": "CARD-9", "delta": -7, "note": SECRET}]


def lines(moves: list[dict]) -> bytes:
    return "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in moves).encode()


def test_the_old_program_runs_as_always_while_it_is_recorded(stock) -> None:
    echo = [sys.executable, "-c", "import sys\nfor l in sys.stdin: print(l.strip(), flush=True)\nsys.exit(3)"]
    for moves in (MOVES[:1], MOVES[1:]):
        out = io.BytesIO()
        status, said = rec.run_program(stock.project, stock.database, echo, "shop", io.BytesIO(lines(moves)), out)
        assert (status, out.getvalue()) == (3, lines(moves)) and said.startswith("Recorded")
    assert [json.loads(a["line"]) for a in rec.recording(stock.project, "shop").actions()] == MOVES
    # one that stops in the middle: only what it answered can be replayed
    first = [sys.executable, "-c", "print(input())"]
    assert rec.run_program(stock.project, stock.database, first, "cut", io.BytesIO(lines(MOVES)), io.BytesIO())[1] \
        .startswith("Recorded 1 of 3")
    # without a recording the program still does its work
    out = io.BytesIO()
    status, said = rec.run_program(stock.project, Path("/none.db"), echo, "other", io.BytesIO(lines(MOVES)), out)
    assert (status, out.getvalue()) == (3, lines(MOVES)) and said.startswith("Not recorded")


def test_runs_at_the_same_time_all_get_into_the_recording(stock) -> None:
    echo = [sys.executable, "-c", "import sys\nfor l in sys.stdin: print(l.strip())"]
    with ThreadPoolExecutor(6) as many:
        done = list(many.map(lambda i: rec.run_program(stock.project, stock.database, echo, "shop",
                                                       io.BytesIO(lines([{"n": i, "k": k} for k in range(5)])), io.BytesIO()), range(12)))
    assert all(status == 0 for status, _ in done)
    kept = [json.loads(a["line"]) for a in rec.recording(stock.project, "shop").actions()]
    assert len(kept) == 60 and all(kept[i]["n"] == kept[i - i % 5]["n"] for i in range(60))  # each run in one piece


def write(stock, moves: list[dict], name: str = "shop") -> None:
    file = stock.database.with_suffix(".jsonl")
    file.write_bytes(lines(moves))
    rec.add_actions(stock.project, stock.database, file, name)


@needs_stock
def test_a_check_replays_real_use_from_its_own_database(stock, port: Path) -> None:
    write(stock, MOVES)
    result = fc.check_folder(port, project=stock.project, seed=1)
    assert result["verdict"] == fc.PASS
    used = result["recorded"][0]
    assert (used["name"], used["actions"], used["same"], used["as_recorded"]) == ("shop", 3, 3, None)
    card = checks._judged(result)
    assert "ready to ship" in card["question"] and "3 of 3 recorded actions did the same" in checks._real_use(result)


@needs_stock
def test_a_bug_that_only_real_use_shows_is_found_and_no_real_value_is_told(stock, port: Path, capsys: pytest.CaptureFixture) -> None:
    ledger = port / "src/ledger.js"
    text = ledger.read_text(encoding="utf-8")
    ledger.write_text(text.replace("move.note = shortened(note);", "move.note = shortened(note).replace(/\\d{4}/, '');")
                      .replace("const before = item?.on_hand ?? 0;",
                               "const before = item?.on_hand ?? 0;\n  if (item?.sku === 'CARD-9') item.average_cost_cents += 1;"))
    assert fc.check_folder(port, project=stock.project, seed=1)["verdict"] == fc.PASS  # the project's own cases miss it
    write(stock, MOVES)
    result = fc.check_folder(port, project=stock.project, seed=1)
    assert result["verdict"] == fc.BUGS and not result["differences"]
    used = result["recorded"][0]
    assert used["different"] == 3 and used["database_row_differences"] >= 2
    assert {"action": 1, "part": "result", "what": "average_cost_cents", "numbers": [["40", "41"]]} in used["first"]
    card = checks.decision({"status": checks.DONE, "result": result})
    told = json.dumps([result, card], ensure_ascii=False)
    for secret in ("Anna", "0171", "CARD-9"):
        assert secret not in told
    assert "Only recorded real use showed it" in card["context"] and "action 1, result (average_cost_cents)" in card["context"]

    asked = [str(port), "--project", str(STOCK)]
    assert check_folder.main(asked) == 1
    said = capsys.readouterr().out
    assert "0/3 recorded actions the same" in said and "Anna" not in said and "--show-recorded" in said
    assert check_folder.main([*asked, "--show-recorded"]) == 1
    assert "average_cost_cents is 41, expected 40" in capsys.readouterr().out


@needs_stock
def test_new_code_that_stops_on_real_use_did_not_run_and_its_words_are_kept_back(stock, port: Path) -> None:
    ledger = port / "src/ledger.js"
    ledger.write_text(ledger.read_text(encoding="utf-8").replace("move.note = shortened(note);",
                                                               "if (note.includes('0171')) throw new Error(note);\n    move.note = shortened(note);"))
    write(stock, MOVES)
    result = fc.check_folder(port, project=stock.project, seed=1)
    assert result["verdict"] == fc.CANNOT_RUN and "shop" in result["error"] and "Anna" not in json.dumps(result, ensure_ascii=False)
    assert SECRET in fc.check_folder(port, project=stock.project, seed=1, show_recorded=True)["error"]


@needs_stock
def test_a_recording_that_cannot_be_replayed_is_not_the_new_codes_fault(stock, port: Path) -> None:
    write(stock, MOVES)
    db = sqlite3.connect(rec.recording(stock.project, "shop").start)
    db.execute("DROP TABLE moves")
    db.commit()
    db.close()
    with pytest.raises(fc.NotReady, match="The recording shop cannot be replayed") as why:
        fc.check_folder(port, project=stock.project)
    assert "Anna" not in str(why.value)
    (rec.recording(stock.project, "shop").folder / "recording.json").write_text("{")
    with pytest.raises(fc.NotReady, match="is damaged"):
        fc.check_folder(port, project=stock.project)


def test_actions_without_an_id_get_one_and_repeated_ids_are_counted(stock) -> None:
    write(stock, [{"a": 1}, {"case_id": "x"}, {"case_id": "x"}, {"_case": "hint", "a": 2}])
    cases, numbers, _ = rec.cases_of(stock.project, rec.recording(stock.project, "shop"))
    assert (cases, numbers) == ([{"a": 1, "case_id": "R-1"}, {"case_id": "x"}, {"a": 2, "case_id": "R-4"}], [1, 2, 4])


@needs_stock
def test_a_long_recording_is_replayed_in_time(stock, port: Path) -> None:
    write(stock, [{"move_id": f"L{i}", "action": "ADJUST", "sku": "CARD-9", "delta": 1 if i % 2 else -1} for i in range(rec.MAX_ACTIONS)])
    began = time.monotonic()
    result = fc.check_folder(port, project=stock.project, seed=1)
    assert result["verdict"] == fc.PASS and result["recorded"][0]["same"] == rec.MAX_ACTIONS
    assert time.monotonic() - began < 30


# --- the command ----------------------------------------------------------------------------------------------


@needs_node
def test_the_command_records_lists_shows_and_removes(stock, guests, tmp_path: Path, capfd: pytest.CaptureFixture) -> None:
    project = ["--project", str(STOCK)]
    (tmp_path / "log.jsonl").write_bytes(lines(MOVES))
    assert record_use.main(["add", *project, "--database", str(stock.database), "--name", "log", str(tmp_path / "log.jsonl")]) == 0
    assert record_use.main(["list", *project]) == 0 and record_use.main(["show", *project, "log", "2"]) == 0
    said = capfd.readouterr().out
    assert "log  3 cases" in said and "Anna" in said
    assert record_use.main(["show", *project, "log", "4"]) == 2 and record_use.main(["remove", *project, "log"]) == 0
    assert record_use.main(["remove", *project, "log"]) == 2
    script = [sys.executable, str(ROOT_DIR / "scripts/record_use.py")]
    done = subprocess.run([*script, "program", *project, "--database", str(stock.database), "--name", "p", "--",
                           sys.executable, "-c", "import sys; print(input()); sys.exit(7)"], input=lines(MOVES[:1]), capture_output=True)
    assert (done.returncode, done.stdout) == (7, lines(MOVES[:1])) and b"Recorded 1 of 1" in done.stderr

    notes = load_project(ROOT_DIR / "plugins/quick_notes/project.yaml")
    if not notes.baseline_path.is_file():
        notes.seed()
    with web_check.OldServer(web_check.WebSpec.of(notes), notes.baseline_path) as old:
        running = subprocess.Popen([*script, "web", "--project", str(notes.path), "--database", str(old.db_path), "--server", old.url,
                                    "--name", "w"], stdout=subprocess.PIPE, text=True)
        assert running.stdout
        first = running.stdout.readline()
        url = next(word for word in first.split() if word.startswith("http://"))
        assert ask(url, "GET", "/api/state")[0] == 200
        running.terminate()  # as when it runs in the background
        assert "Recorded 1 requests" in running.communicate(timeout=20)[0] and running.returncode == 0
