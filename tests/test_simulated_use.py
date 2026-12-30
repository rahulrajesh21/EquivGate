"""Simulated people use an old web app through the recorder, and a check replays what they did (control/simulated_use.py)."""

from __future__ import annotations

import hashlib
import json
import random
import sqlite3
import time
from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from control import folder_check as fc
from control import recordings as rec
from control import simulated_use as sim
from control import web_check
from engine.plugins import _find_node
from engine.project import load_project
from scripts import record_use

PASSWORD = "what-somebody-really-chose"
OLD = r"""
const http = require("node:http"), crypto = require("node:crypto"); const { DatabaseSync } = require("node:sqlite");
const hash = (text) => crypto.createHash("md5").update(text).digest("hex"), inside = {};
module.exports = { createServer: (path) => http.createServer((req, res) => {
  let text = ""; req.on("data", (d) => (text += d)); req.on("end", () => {
    const db = new DatabaseSync(path), sent = new URLSearchParams(text), url = new URL(req.url, "http://x");
    const sid = /sid=(\w+)/.exec(req.headers.cookie || "")?.[1], who = inside[sid];
    const go = (to, cookie) => { if (cookie) res.setHeader("Set-Cookie", cookie); res.writeHead(302, { Location: to }); res.end(); };
    const page = (html) => { res.setHeader("Content-Type", "text/html"); res.end(html); };
    try {
      if (req.url === "/login" && req.method === "POST") {
        if (!db.prepare("SELECT 1 FROM people WHERE email = ? AND password = ?").get(sent.get("email"), hash(sent.get("password")))) return go("/login?wrong");
        const made = crypto.randomBytes(12).toString("hex"); inside[made] = sent.get("email"); return go("/", `sid=${made}; Path=/`);
      }
      if (url.pathname === "/login") return page('<form method="post" action="/login"><input name="email"><input type="password" name="password"><button>In</button></form>');
      if (!who) return go("/login");
      if (url.pathname === "/logout") { delete inside[sid]; return go("/login", "sid=; Path=/; Max-Age=0"); }
      if (url.pathname === "/crash") process.exit(1);
      if (url.pathname === "/count") return res.end(JSON.stringify(db.prepare("SELECT count(*) AS n FROM trips").get()));
      if (url.pathname === "/wipe") { db.exec("DELETE FROM trips"); return go("/"); }
      if (req.method === "POST") {
        db.prepare("INSERT INTO trips (who, day, kind, note) VALUES (?, ?, ?, ?)").run(who, sent.get("day"), sent.get("kind"), sent.get("note")); return go("/");
      }
      const rows = db.prepare("SELECT day, kind, note FROM trips ORDER BY kind, id").all().map((t) => `<li>${t.day} ${t.kind}</li>`).join("");
      page(`<a href="/logout">Out</a> <a href="/?by=kind of trip">Sort</a> <a href="https://example.com/">Elsewhere</a> <a href="#">Top</a> <b data-n="1"></b> ${process.env.CRASHES || ""}
        <ul>${rows}</ul><form method="post" action="/add"><input name="day" data-date-format="yyyy-mm-dd" value="${new Date().toISOString().slice(0, 10)}">
        <select name="kind"><option>bus</option><option selected>train</option><option value="plane">by plane</option></select>
        <textarea name="note"></textarea><button type="submit">Add</button></form><form method="post" action="/wipe"><button>Wipe</button></form>`);
    } finally { db.close(); }
  }); }) };
"""


def set_passwords(database: Path, password: str) -> None:
    with sqlite3.connect(database) as db:
        db.execute("UPDATE people SET password = ?", (hashlib.md5(password.encode()).hexdigest(),))


@pytest.fixture()
def trips(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    monkeypatch.setenv("EQUIVGATE_RECORDINGS_DIR", str(tmp_path / "recordings"))
    (tmp_path / "server.js").write_text(OLD)
    (tmp_path / "requests.json").write_text("[]")
    with sqlite3.connect(tmp_path / "start.db") as db:
        db.execute("CREATE TABLE people (email TEXT PRIMARY KEY, password TEXT)")
        db.execute("CREATE TABLE trips (id INTEGER PRIMARY KEY, who TEXT, day TEXT, kind TEXT, note TEXT)")
        db.executemany("INSERT INTO people VALUES (?, ?)", [("ann@example.com", ""), ("ben@example.com", "")])
    set_passwords(tmp_path / "start.db", PASSWORD)
    use = {"people": ["ann@example.com", "ben@example.com"], "days": ["2026-03-02T09:00:00Z", "2026-03-09T09:00:00Z"],
           "asks": [{"find": 'data-n="(\\d)"', "ask": "/count?n={}"}], "never": ["POST /wipe"]}

    def load(**changed: Any):
        web = {"server": str(tmp_path / "server.js"), "port_env": "TRIPS_PORT", "db_env": "TRIPS_DB", "today": "2026-03-02T09:00:00Z",
               "sign_in": {"path": "/login", "refused": r"302 /login\?wrong", "set_passwords": f"{__name__}:set_passwords"},
               "use": {**use, **changed}, "requests": str(tmp_path / "requests.json"), "request_generator": "tests.test_web_only:generate",
               "page": {"steps": [], "random_steps": 0, "words": []}}
        state = {"type": "sqlite_file", "baseline": str(tmp_path / "start.db"), "tables": {
            "people": {"key": "email", "columns": ["email", "password"]}, "trips": {"key": "id", "columns": ["id", "who", "day", "kind", "note"]}}}
        (tmp_path / "project.yaml").write_text(json.dumps({"id": "trips", "systems": {"legacy": {"type": "web_app"}}, "state": state, "web": web}))
        return load_project(tmp_path / "project.yaml")

    return SimpleNamespace(load=load, file=tmp_path / "project.yaml", start=tmp_path / "start.db")


def did(recording: rec.Recording) -> list[tuple[Any, ...]]:
    return [(a["as"], a["method"], a["path"], a["body"], a["answer"]["status"]) for a in recording.actions()]


needs_node = pytest.mark.skipif(_find_node() is None, reason="node is needed for the old server")


@needs_node
def test_simulated_people_leave_a_log_that_can_be_replayed(trips) -> None:
    project = trips.load()
    start = trips.start.read_bytes()
    done = sim.simulate(project, 80, seed=4)
    first, second = done.recordings
    assert [r.name for r in done.recordings] == ["simulated-1", "simulated-2"] and all(r.simulated for r in rec.recordings(project))
    assert first.recorded_at.startswith("2026-03-02") and second.recorded_at.startswith("2026-03-09")
    assert done.actions >= 80 and not done.lost and not done.crashes
    everything = did(first) + did(second)
    used = {(method, path.partition("?")[0]) for _, method, path, _, _ in everything}
    assert {("POST", "/login"), ("POST", "/add"), ("GET", "/count"), ("GET", "/")} <= used
    assert not any("wipe" in path or "example.com" in path for _, path in used)  # never, and another site
    assert any(path == "/?by=kind%20of%20trip" for _, _, path, _, _ in everything)  # as a browser sends it
    assert any(a["body"]["text"].endswith(sim.PASSWORD) for a in first.actions() if a["path"] == "/login")  # it is nobody's: nothing to hide
    # the second day goes on from the first
    with sqlite3.connect(second.start) as db:
        added = sum(1 for _, method, path, _, _ in did(first) if (method, path) == ("POST", "/add"))
        assert added and db.execute("SELECT count(*) FROM trips").fetchone()[0] == added
    assert trips.start.read_bytes() == start
    # the old app does the same again
    spec = web_check.WebSpec.of(project)
    with web_check.OldServer(web_check.replace(spec, now=sim.datetime.fromisoformat(second.recorded_at).timestamp()), second.start) as old:
        side = web_check._Replayer(old, web_check._Reader(project, spec))
        assert [side.do(a, web_check._recorded_answer(a))["status"] for a in second.actions()] == [status for *_, status in did(second)]


@needs_node
def test_the_same_seed_gives_the_same_people(trips) -> None:
    project = trips.load(days=["2026-03-02T09:00:00Z"])
    one, again, other = (sim.simulate(project, 40, seed, name).recordings[0] for seed, name in ((1, "one"), (1, "again"), (2, "other")))
    assert did(one) == did(again) != did(other)


@needs_node
def test_a_crash_of_the_old_app_is_told_and_the_day_goes_on(trips, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CRASHES", '<a href="/crash">Report</a>')
    done = sim.simulate(trips.load(days=["2026-03-02T09:00:00Z"]), 60, seed=1)
    assert done.crashes and set(done.crashes) == {"GET /crash"}
    assert len(done.recordings) > 1 and not any("crash" in a["path"] for r in done.recordings for a in r.actions())


@needs_node
def test_what_cannot_be_simulated_is_said_and_leaves_nothing(trips) -> None:
    project = trips.load(people=["nobody@example.com"])
    with pytest.raises(rec.RecordingError, match="nobody could sign in"):
        sim.simulate(project, 40, seed=1)
    assert rec.recordings(project) == []
    with pytest.raises(rec.RecordingError, match="web.use in the project file is not right"):
        sim.simulate(trips.load(never=["("]), 40, seed=1)
    project = trips.load(days=["2026-03-02T09:00:00Z"])
    sim.simulate(project, 5, seed=1)
    with pytest.raises(rec.RecordingError, match="already recordings simulated-1"):
        sim.simulate(project, 5, seed=1)


@needs_node
def test_the_command_records_and_shows_who_did_what(trips, capsys: pytest.CaptureFixture) -> None:
    trips.load(days=["2026-03-02T09:00:00Z"])
    on = ["--project", str(trips.file)]
    assert record_use.main(["simulate", *on, "--actions", "20"]) == 0
    assert "actions of simulated people" in capsys.readouterr().out
    assert record_use.main(["list", *on]) == 0 and capsys.readouterr().out.strip().endswith("simulated")
    assert record_use.main(["show", *on, "simulated-1"]) == 0
    shown = capsys.readouterr().out
    assert "POST  /login  [email=" in shown and "password=***" in shown and "-> 302 /" in shown


def test_a_page_is_read_like_a_browser_does() -> None:
    page = sim.Page("/a/b", """<a href="c?x=1&amp;y=2">c</a><form id="f" action="/go" method="post"><input type="hidden" name="h" value="7">
      <input type="checkbox" name="on" checked><input name="off" value="1" disabled><select name="s"><option value="">none</option><option selected>two  words</option></select>
      <textarea name="t">as it &amp; was</textarea><input type="file" name="upload"><button type="button" name="x">No</button><button name="do" value="save">Save</button></form>
      <input form="f" name="late" value="here"><input name="nowhere">""")
    assert [sim._inside(link, page.address) for link in page.links] == ["/a/c?x=1&y=2"]
    form, = page.forms
    assert (form.method, form.action, form.buttons) == ("POST", "/go", [("do", "save")])
    assert [(f.name, f.kind, f.value) for f in form.fields] == [
        ("h", "hidden", "7"), ("on", "checkbox", "on"), ("s", "select", ""), ("t", "textarea", "as it & was"), ("upload", "file", ""), ("late", "text", "here")]
    assert form.fields[2].options == [("", False), ("two words", True)]
    use = sim.Use([], [], ["hello"], {}, [], [], [])
    assert sim._Filler(random.Random(1), use, date(2026, 3, 2)).fill(form) is None  # nobody has that file
    use.files["upload"] = [{"name": "a.csv", "type": "text/csv", "text": "a"}]
    fields, files = sim._Filler(random.Random(1), use, date(2026, 3, 2)).fill(form) or ([], {})
    assert ("h", "7") in fields and files["upload"]["name"] == "a.csv"
    assert sim._inside("https://example.com/", "/") is None and sim._inside("#top", "/") is None and sim._inside("mailto:a@b", "/") is None


def test_one_early_difference_does_not_hide_the_others() -> None:
    """A row that stays different counts for the action that made it so, not for all that follow."""
    seen = web_check._RowDifferences()
    a, b = {"trips": [{"id": 1, "day": "Mon"}, {"id": 2, "day": "Tue"}]}, {"trips": [{"id": 1, "day": "Mon"}, {"id": 2, "day": "Wed"}]}
    assert seen.new(a, a) is None
    assert seen.new(a, b) == ("trips › 2 › day", "Tue", "Wed")
    assert seen.new(a, b) is None
    worse = {"trips": [{"id": 1, "day": "Sun"}, {"id": 2, "day": "Wed"}]}
    assert seen.new(a, worse) == ("trips › 1 › day", "Mon", "Sun")
    more = {"trips": [*a["trips"], {"id": 3, "day": "Fri"}]}
    assert seen.new(more, worse) == ("trips › 1 › day", "Mon", "Sun")  # the lengths differ now
    assert seen.new(more, worse) is None and seen.new(a, a) is None
    assert seen.new(a, b)  # it was right again in between
    assert seen.new(a, "the database cannot be read") and seen.new(a, "the database cannot be read") is None


def test_rows_are_read_again_only_when_the_database_changed(trips, monkeypatch: pytest.MonkeyPatch) -> None:
    project = trips.load()
    reader = web_check._Reader(project, web_check.WebSpec.of(project))
    time.sleep(2 * web_check.CLOCK_STEP / 1e9)
    first = reader.rows(trips.start)
    assert reader.rows(trips.start) is first
    # As on Linux, where the time of a change is kept in steps.
    stat, step = web_check._stat, web_check.CLOCK_STEP // 2
    monkeypatch.setattr(web_check, "_stat", lambda path: (at := stat(path)) and SimpleNamespace(
        st_ino=at.st_ino, st_size=at.st_size, st_mtime_ns=at.st_mtime_ns // step * step, st_ctime_ns=at.st_ctime_ns // step * step))
    for number in range(20):  # each change is seen, however soon it comes after the last
        with sqlite3.connect(trips.start) as db:
            db.execute("INSERT INTO trips (day) VALUES (?)", (str(number),))
        assert len(reader.rows(trips.start)["trips"]) == number + 1


@needs_node
def test_the_log_is_enough_for_a_project_without_tests_of_its_own(trips) -> None:
    project = trips.load(days=["2026-03-02T09:00:00Z"])
    config = json.loads(trips.file.read_text())
    for key in ("requests", "request_generator", "page"):
        del config["web"][key]
    trips.file.write_text(json.dumps(config))
    project = load_project(trips.file)
    spec = web_check.WebSpec.of(project)
    assert (spec.requests, spec.steps, spec.random_steps, spec.generate(1, trips.start)) == ([], [], 0, [])
    folder = trips.file.parent / "new"
    folder.mkdir()
    (folder / "app.py").write_text('import os\nos.environ["TRIPS_PORT"], os.environ["TRIPS_DB"]\nif __name__ == "__main__":\n    pass\n')
    with pytest.raises(fc.NotReady, match="There is nothing to compare for trips yet"):  # never a pass for nothing
        fc.check_folder(folder, project=project)
    assert web_check.look_steps(project, rec.recordings(project)) is None
    sim.simulate(project, 60, seed=2)
    first, steps = web_check.look_steps(project, rec.recordings(project)) or (None, [])
    assert first and first.name == "simulated-1"
    assert steps[0] == {"open": "/login"} and steps[-1].keys() == {"open"}
    typed = [step["type"] for step in steps if "type" in step]
    assert typed[0].endswith("@example.com") and typed[1] == sim.PASSWORD
    assert {"open": "/"} in steps and len({json.dumps(s) for s in steps if "open" in s}) == sum("open" in s for s in steps)


def test_a_visitor_opens_the_link_in_a_message(tmp_path: Path) -> None:
    with sqlite3.connect(tmp_path / "x.db") as db:
        db.execute("CREATE TABLE sent (id INTEGER PRIMARY KEY, address TEXT, html TEXT)")
        db.execute("INSERT INTO sent (address, html) VALUES ('old@example.com', 'http://my.app/set?t=0')")
    use = sim.Use([], [], [], {}, [], [], [], mail={"table": "sent", "to": "address", "text": "html", "site": "my.app"})
    office = sim._Office("http://localhost:1", use, "/login", random.Random(1), date(2026, 3, 2), Counter(), Counter())
    office.open_messages(tmp_path / "x.db")
    assert office._post == []  # it was there before anybody came
    with sqlite3.connect(tmp_path / "x.db") as db:
        db.executemany("INSERT INTO sent (address, html) VALUES (?, ?)", [
            ("ann@example.com", '<a href="http://my.app/set?t=1&amp;u=2">Set</a>'), ("ben@example.com", "http://elsewhere.example/set?t=2")])
    office.open_messages(tmp_path / "x.db")
    office.open_messages(tmp_path / "x.db")
    assert office._post == [("/set?t=1&u=2", "ann@example.com")]


def test_what_nobody_chose_yet_is_chosen_soon_and_some_fields_never() -> None:
    use = sim.Use([], [], ["x"], {}, [], [], [], keep=["danger"])
    filler = sim._Filler(random.Random(5), use, date(2026, 3, 2))
    ways = [(str(n), n == 0) for n in range(6)]
    form = sim.Form("POST", "/", fields=[sim.Field("way", "select", options=ways), sim.Field("danger", "checkbox", "on")])
    assert filler.untried(form) == 1
    sent = [dict((filler.fill(form) or ([], {}))[0]) for _ in range(40)]
    assert {one["way"] for one in sent} == {value for value, _ in ways} and filler.untried(form) == 0
    assert not any("danger" in one for one in sent)


@needs_node
def test_only_simulated_people_keep_their_sign_in_header(trips) -> None:
    project = trips.load()
    spec = web_check.WebSpec.of(project)
    for simulated in (True, False):
        with web_check.OldServer(spec, trips.start) as old, \
                rec.Recorder(project, old.url, old.db_path, name=f"with-{simulated}", simulated=simulated) as recorder:
            sim._Session(recorder.url, None, 1).go("GET", "/login", more={"Authorization": "Bearer made-up"})
        action, = recorder.recording.actions()
        assert ("authorization" in action["headers"]) is simulated and recorder.signed_in == (not simulated)


def test_the_end_of_something_is_mostly_after_its_start() -> None:
    form = sim.Form("POST", "/", fields=[sim.Field("from", "text", "03/02/26", date_format="mm/dd/yy"), sim.Field("to", "text", "03/02/26", date_format="mm/dd/yy")])
    filler = sim._Filler(random.Random(3), sim.Use([], [], ["x"], {}, [], [], []), date(2026, 3, 2))
    order: Counter[bool] = Counter()
    for _ in range(300):
        start, end = (sim._read_date(value, "%m/%d/%y") for _, value in (filler.fill(form) or ([], {}))[0])
        order[start <= end] += 1
    assert order[True] > 250 and order[False]  # some people do get it wrong
