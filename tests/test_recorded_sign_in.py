"""Recordings of an app with a login: nobody's password or cookie is kept, and a replay still signs people in.

The app is a notebook for several people. Its cookies, a number on its page and one in its database are made at random,
as in a real app, so the old app does not even do the same as itself.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlencode

import pytest

from control import checks, web_check
from control import folder_check as fc
from control import recordings as rec
from engine.plugins import _find_node
from engine.project import load_project
from scripts import check_folder

pytestmark = pytest.mark.skipif(_find_node() is None, reason="node is needed for the old server")

OLD = r"""
const http = require("node:http"), crypto = require("node:crypto"); const { DatabaseSync } = require("node:sqlite");
const hash = (text) => crypto.createHash("md5").update(text + "pepper").digest("hex"); const inside = {};
module.exports = { createServer: (path) => http.createServer((req, res) => {
  let text = ""; req.on("data", (d) => (text += d)); req.on("end", () => {
    const db = new DatabaseSync(path), sent = new URLSearchParams(text), sid = /sid=(\w+)/.exec(req.headers.cookie || "")?.[1], who = inside[sid];
    const go = (to, cookie) => { if (cookie) res.setHeader("Set-Cookie", cookie); res.writeHead(302, { Location: to }); res.end(); };
    try {
      if (req.url === "/login" && req.method === "POST") {
        const found = db.prepare("SELECT name FROM people WHERE name = ? AND password = ?").get(sent.get("name"), hash(sent.get("password")));
        if (!found) return go("/login?wrong");
        const made = crypto.randomBytes(12).toString("hex"); inside[made] = found.name; return go("/", `sid=${made}; Path=/; HttpOnly`);
      }
      if (req.url.startsWith("/login")) { res.setHeader("Content-Type", "text/html"); return res.end("<p>Who are you?</p>"); }
      if (!who) return go("/login");
      if (req.url === "/logout") { delete inside[sid]; return go("/login", "sid=; Path=/; Max-Age=0"); }
      if (req.url === "/password") { db.prepare("UPDATE people SET password = ? WHERE name = ?").run(hash(sent.get("new_password")), who); return go("/"); }
      if (req.method === "POST") { db.prepare("INSERT INTO notes (who, text, luck) VALUES (?, ?, ?)").run(who, sent.get("text"), Math.random()); return go("/"); }
      const mine = db.prepare("SELECT text FROM notes WHERE who = ? ORDER BY id").all(who).map((n) => `<li>${n.text}</li>`).join("");
      res.setHeader("Content-Type", "text/html"); res.end(`<p>Hello ${who}, your lucky number is ${Math.random()} today</p><ul>${mine}</ul>`);
    } finally { db.close(); }
  }); }) };
"""
NEW = r'''
import hashlib, os, random, re, secrets, sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs

INSIDE = {}


def stored(text):
    return hashlib.md5((text + "pepper").encode()).hexdigest()


class Notes(BaseHTTPRequestHandler):
    def go(self, to, cookie=None):
        self.send_response(302)
        self.send_header("Location", to)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def page(self, text):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(text.encode())

    def do(self):
        sent = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()).items()}
        sid = re.search(r"sid=(\w+)", self.headers.get("Cookie") or "")
        who = INSIDE.get(sid and sid[1])
        with sqlite3.connect(os.environ["NOTES_DB"]) as db:
            if self.path == "/login" and self.command == "POST":
                found = db.execute("SELECT name FROM people WHERE name = ? AND password = ?", (sent["name"], stored(sent["password"]))).fetchone()
                if not found:
                    return self.go("/login?wrong")
                made = secrets.token_hex(12)
                INSIDE[made] = found[0]
                return self.go("/", f"sid={made}; Path=/; HttpOnly")
            if self.path.startswith("/login"):
                return self.page("<p>Who are you?</p>")
            if not who:
                return self.go("/login")
            if self.path == "/logout":
                del INSIDE[sid[1]]
                return self.go("/login", "sid=; Path=/; Max-Age=0")
            if self.path == "/password":
                db.execute("UPDATE people SET password = ? WHERE name = ?", (stored(sent["new_password"]), who))
                return self.go("/")
            if self.command == "POST":
                db.execute("INSERT INTO notes (who, text, luck) VALUES (?, ?, ?)", (who, sent["text"], random.random()))
                return self.go("/")
            mine = "".join(f"<li>{text}</li>" for text, in db.execute("SELECT text FROM notes WHERE who = ? ORDER BY id", (who,)))
            self.page(f"<p>Hello {who}, your lucky number is {random.random()} today</p><ul>{mine}</ul>")

    do_GET = do_POST = do


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(os.environ["NOTES_PORT"])), Notes).serve_forever()
'''
REAL = {"Ann": "Ann's own words 1", "Ben": "b3n&secret=words"}
CHANGED = "something quite new 7"


def stored(password: str) -> str:
    return hashlib.md5((password + "pepper").encode()).hexdigest()


def set_passwords(database: Path, password: str) -> None:
    with sqlite3.connect(database) as db:
        db.execute("UPDATE people SET password = ?", (stored(password),))


@pytest.fixture()
def notes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    monkeypatch.setenv("EQUIVGATE_RECORDINGS_DIR", str(tmp_path / "recordings"))
    (tmp_path / "legacy").mkdir()
    (tmp_path / "legacy" / "server.js").write_text(OLD)
    (tmp_path / "new").mkdir()
    (tmp_path / "new" / "app.py").write_text(NEW)
    with sqlite3.connect(tmp_path / "live.db") as db:
        db.execute("CREATE TABLE people (name TEXT PRIMARY KEY, password TEXT)")
        db.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, who TEXT, text TEXT, luck REAL)")
        db.executemany("INSERT INTO people VALUES (?, ?)", [(name, stored(password)) for name, password in REAL.items()])
    (tmp_path / "requests.json").write_text("[]")
    config: dict[str, Any] = {
        "id": "notebook", "systems": {"legacy": {"type": "web_app"}},
        "state": {"type": "sqlite_file", "baseline": str(tmp_path / "live.db"),
                  "tables": {"people": {"key": "name", "columns": ["name", "password"]},
                             "notes": {"key": "id", "columns": ["id", "who", "text", "luck"]}}},
        "web": {"server": str(tmp_path / "legacy" / "server.js"), "port_env": "NOTES_PORT", "db_env": "NOTES_DB",
                "sign_in": {"path": "/login", "refused": r"302 /login\?wrong", "set_passwords": f"{__name__}:set_passwords"},
                "requests": str(tmp_path / "requests.json"), "request_generator": "tests.test_web_only:generate",
                "page": {"steps": [], "random_steps": 0, "words": []}},
    }

    def load(**web: Any):
        (tmp_path / "project.yaml").write_text(json.dumps({**config, "web": {k: v for k, v in {**config["web"], **web}.items() if v}}))
        return load_project(tmp_path / "project.yaml")

    # the project's own requests and pages are checked elsewhere
    nothing = {"cases": 0, "same": 0, "different": 0}
    monkeypatch.setattr(web_check, "check_web", lambda *_: {
        "server": "app.py", "requests": {"training": nothing, "hidden": nothing}, "page": {"training": nothing, "hidden": nothing},
        "differences": [], "error": None})
    return SimpleNamespace(load=load, live=tmp_path / "live.db", new=tmp_path / "new")


class Browser:
    def __init__(self, url: str) -> None:
        self.to, self.cookies = url.split("//")[1], {}

    def __call__(self, path: str, **form: str) -> str:
        conn = http.client.HTTPConnection(self.to, timeout=10)
        headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items())} if self.cookies else {}
        if form:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn.request("POST" if form else "GET", path, urlencode(form) or None, headers)
        got = conn.getresponse()
        for cookie in got.headers.get_all("Set-Cookie") or []:
            rec.keep_cookie(self.cookies, cookie)
        said = got.headers["Location"] or got.read().decode()
        conn.close()
        return said


def record(notes: SimpleNamespace, project: Any) -> tuple[rec.Recorder, list[str]]:
    """Ann and Ben use the app at the same time. Ben mistypes his password, and later chooses a new one."""
    spec = web_check.WebSpec.of(project)
    with web_check.OldServer(spec, notes.live) as old, rec.Recorder(project, old.url, old.db_path, name="monday") as recorder:
        ann, ben = Browser(recorder.url), Browser(recorder.url)
        assert ann("/login", name="Ann", password=REAL["Ann"]) == "/"
        assert ben("/login", name="Ben", password="mistyped") == "/login?wrong"
        assert ben("/login", name="Ben", password=REAL["Ben"]) == "/"
        sessions = [ann.cookies["sid"], ben.cookies["sid"]]
        ann("/note", text="Milk")
        ben("/note", text="Bread")
        assert "Milk" in ann("/") and "Milk" not in ben("/")
        ben("/password", new_password=CHANGED)
        assert ben("/logout") == "/login"
        assert ben("/login", name="Ben", password=CHANGED) == "/"
        assert "Bread" in ben("/")
        assert ben("/login?wrong") and recorder.lost == 0
    return recorder, [*sessions, ben.cookies["sid"]]


def test_people_sign_in_again_in_a_replay_and_no_secret_is_kept(notes) -> None:
    project = notes.load()
    recorder, sessions = record(notes, project)
    recorded = recorder.recording
    assert (recorder.kept, recorder.people.strangers, recorder.passwords.replaced) == (12, 0, 5)
    kept = b"".join(path.read_bytes() for path in recorded.folder.rglob("*") if path.is_file())
    for secret in (*REAL.values(), CHANGED, "mistyped", *sessions, *(urlencode({"": p})[1:] for p in REAL.values()),
                   *(stored(p) for p in REAL.values())):
        assert secret.encode() not in kept
    assert [a["as"] for a in recorded.actions()][:7] == [1, None, 2, 1, 2, 1, 2]
    result = fc.check_folder(notes.new, project=project)
    used = result["recorded"][0]
    assert (result["verdict"], used["same"], used["unlike"], used["unsteady"]) == (fc.PASS, 12, 0, 4), used
    assert "not compared" in checks._real_use(result) and "not compared" in check_folder.render(result)


@pytest.mark.parametrize(("old", "new", "action"), [
    ('WHERE who = ? ORDER BY id", (who,)', 'WHERE who <> ? ORDER BY id", (who,)', 6),  # one sees what the other wrote
    ('"UPDATE people SET password = ? WHERE name = ?", (stored(sent["new_password"]), who)', '"SELECT ?, ?", (1, 2)', 8),
    ('(who, sent["text"], random', '(who, sent["text"] + str(random.random()), random', 4),  # random where the old app is not
])
def test_a_bug_that_only_signed_in_people_meet(notes, old: str, new: str, action: int) -> None:
    project = notes.load()
    record(notes, project)
    assert NEW.count(old) == 1
    (notes.new / "app.py").write_text(NEW.replace(old, new))
    result = fc.check_folder(notes.new, project=project)
    assert result["verdict"] == fc.BUGS and result["recorded"][0]["first"][0]["action"] == action


def test_a_replay_in_which_nobody_gets_in_is_no_pass(notes) -> None:
    project = notes.load(sign_in=None)
    recorder, _ = record(notes, project)
    assert not recorder.passwords.can_sign_in
    with pytest.raises(fc.NotReady, match="monday cannot be replayed.*sign_in"):
        fc.check_folder(notes.new, project=project)


def test_a_wrong_setting_is_said_before_anyone_uses_the_recorder(notes) -> None:
    for wrong in ({"path": "/login"}, {"path": "/login", "refused": "(", "set_passwords": f"{__name__}:set_passwords"},
                  {"path": "/login", "refused": "401", "set_passwords": "tests.nowhere:it"},
                  {"path": "/login", "refused": "401", "set_passwords": f"{__name__}:load_project"}):
        project = notes.load(sign_in=wrong)
        with web_check.OldServer(web_check.WebSpec.of(project), notes.live) as old:
            with pytest.raises(rec.RecordingError, match="sign_in|could not be replaced"):
                rec.Recorder(project, old.url, notes.live)
        assert not rec.recordings(project)


def test_passwords_are_found_in_every_kind_of_request(notes) -> None:
    swap = rec._Passwords(notes.load())
    line = "form-part"
    parts = "".join(f'--{line}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n' for n, v in (("name", "Ann"), ("password", "real one")))
    for path, kind, body in (("/x", "application/json", json.dumps({"user": {"name": "Ann", "passwd": "real one"}})),
                             ("/x", "text/plain", json.dumps([{"password": "real one"}])),
                             ("/x", f"multipart/form-data; boundary={line}", f"{parts}--{line}--\r\n"),
                             ("/x?a=1&pwd=real+one", "", "")):
        path, sent = swap.without(path, kind, body.encode(), "200")
        assert b"real" not in sent and "real" not in path and b"Chosen-password-1" in sent + path.encode()
        assert not body or b"Ann" in sent or b"[" in sent
    assert swap.without("/x?a=%20b&c", "application/json", b'{"a":  1}', "200") == ("/x?a=%20b&c", b'{"a":  1}')
    with pytest.raises(ValueError):  # not recorded at all, rather than with a password that nobody can find
        swap.without("/x", "application/json", b'{"password": "real one", ', "200")


def test_the_cookies_tell_people_apart() -> None:
    people = rec._People()
    first = people.answered(people.who(""), ["sid=a; Path=/"])
    second = people.answered(people.who(""), ["sid=b; Path=/"])
    assert (first, second, people.who("")) == (1, 2, None)
    assert people.answered(people.who("sid=a; theme=dark"), ["sid=c"]) == 1  # a new session for the same person
    assert (people.who("sid=c"), people.who("sid=a"), people.who("theme=dark; sid=b")) == (1, 1, 2)
    assert people.strangers == 0
    assert people.who("sid=from-before") == people.who("sid=from-before") == 3 and people.strangers == 1


def test_only_what_the_old_app_does_the_same_twice_is_compared() -> None:
    mark = web_check._UNSTEADY
    steady = web_check._steady
    assert steady({"a": 1, "n": 5}, {"a": 1, "n": 6}, {"a": 2, "n": 7}) == ({"a": 1, "n": mark}, {"a": 2, "n": mark})
    assert steady("made at 10:01 by Ann", "made at 10:02 by Ann", "made at 10:03 by Ben") == (f"made at {mark} by Ann", f"made at {mark} by Ben")
    old, new = steady([1, 2], [1, 3], [1])
    assert old != new
    old, new = steady({"n": 1}, {"n": 2}, {})
    assert old != new
