"""An app that is only a web app: signing in, forms, pages the server writes, a fixed date, and files that are not text.

The old app is a guest book in Node.js, the new one the same in Python with other HTML.
"""

from __future__ import annotations

import json
import sqlite3
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from control import folder_check as fc
from control import web_check
from control.checks import _judged, _table
from control.shown import shown
from engine.browser import find_browser
from engine.plugins import _find_node
from engine.project import ProjectConfigError, load_project
from engine.sandbox_server import Gateway

pytestmark = pytest.mark.skipif(_find_node() is None or find_browser() is None, reason="node and a browser are needed")
ICON = bytes(range(256))

OLD = r'''
const http = require("http"), { DatabaseSync } = require("node:sqlite"), { readFileSync } = require("fs");
exports.createServer = (path) => {
  const db = new DatabaseSync(path);
  return http.createServer((req, res) => {
    let body = "";
    req.on("data", (c) => (body += c)).on("end", () => {
      const form = new URLSearchParams(body), who = /who=(\w+)/.exec(req.headers.cookie || "")?.[1];
      const go = (to, cookie) => { res.writeHead(302, { location: to, ...(cookie && { "set-cookie": cookie }) }); res.end("Found"); };
      if (req.url === "/icon.png") { res.setHeader("content-type", "image/png"); return res.end(readFileSync(__dirname + "/icon.png")); }
      if (req.url === "/login") return go("/", `who=${form.get("name")}; Path=/; HttpOnly`);
      if (req.url === "/logout") return go("./", "who=; Path=/; Expires=Thu, 01 Jan 1970 00:00:00 GMT");
      if (req.url === "/say" && who) {
        db.prepare("INSERT INTO said (who, text, at) VALUES (?, ?, ?)").run(who, form.get("text"), new Date().toISOString().slice(0, 19));
        return go("/");
      }
      res.setHeader("content-type", "text/html; charset=utf-8");
      const rows = db.prepare("SELECT who, text FROM said ORDER BY id").all().map((r) => `<li>${r.who}: ${r.text}</li>`).join("");
      res.end(`<!doctype html><title>Guests</title><body style="margin:20px;font:16px sans-serif"><p id=day>${new Date().toDateString()}, ${who || "nobody"}</p>
        <form method=post action=${who ? "/say" : "/login"}><input name=${who ? "text" : "name"} style="width:200px"><button>Go</button></form><ul>${rows}</ul>
        <p>Your number: ${require("crypto").randomUUID()}</p><input name=again value="${require("crypto").randomUUID()}" style="width:300px">
        <p id=now></p><script>now.textContent = new Date().toISOString().slice(0, 16)</script>`);
    });
  });
};
'''
NEW = r'''
import os, re, sqlite3, time
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs
from uuid import uuid4

STARTED = datetime.now()


class Clock:
    now, read = time.time, time.localtime


class Guests(BaseHTTPRequestHandler):
    def go(self, to, cookie=None):
        self.send_response(302)
        self.send_header("Location", to)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def do_POST(self):
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode(), keep_blank_values=True)
        who = re.search(r"who=(\w+)", self.headers.get("Cookie", ""))
        if self.path == "/login":
            return self.go("/", f"who={form['name'][0]}; Path=/")
        if who:
            assert isinstance(STARTED, datetime) and isinstance(STARTED, date) and Clock().now() == STARTED.timestamp()
            assert (Clock().read().tm_year, Clock().read(0).tm_year) == (2031, 1970)
            with sqlite3.connect(os.environ["GUESTS_DB"]) as db:
                db.execute("INSERT INTO said (who, text, at) VALUES (?, ?, ?)", (who[1], form["text"][0], datetime.now().isoformat()))
            return self.go("/")
        self.do_GET()

    def do_GET(self):
        if self.path == "/logout":
            return self.go("/", "who=; Path=/; Max-Age=0")
        icon = self.path == "/icon.png"
        self.send_response(200)
        self.send_header("Content-Type", "image/png" if icon else "text/html; charset=utf-8")
        self.end_headers()
        if icon:
            return self.wfile.write((Path(__file__).parent / "static" / "icon.png").read_bytes())
        who = re.search(r"who=(\w+)", self.headers.get("Cookie", ""))
        with sqlite3.connect(os.environ["GUESTS_DB"]) as db:
            rows = "\n".join(f"<li>{who}: {text}</li>" for who, text in db.execute("SELECT who, text FROM said ORDER BY id"))
        self.wfile.write(f"""<!doctype html><html><head><title>Guests</title></head>
<body style="margin: 20px; font: 16px sans-serif">
<p id="day">{date.today():%a %b %d %Y}, {who[1] if who else "nobody"}</p>
<form action="{"/say" if who else "/login"}" method="POST"><input name="{"text" if who else "name"}" style="width: 200px"><button>Go</button></form>
<ul>{rows}</ul>
<p>Your number: {uuid4()}</p><input name="again" value="{uuid4()}" style="width: 300px">
<p id="now"></p><script>document.getElementById("now").textContent = new Date().toISOString().slice(0, 16)</script></body></html>""".encode())


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(os.environ["GUESTS_PORT"])), Guests).serve_forever()
'''
REQUESTS: list[dict[str, Any]] = [
    {"method": "GET", "path": "/"}, {"method": "GET", "path": "/icon.png"},
    {"as": "Ann", "method": "POST", "path": "/login", "form": {"name": "Ann"}},
    {"as": "Ben", "method": "POST", "path": "/login", "form": {"name": "Ben"}},
    {"as": "Ann", "method": "POST", "path": "/say", "form": {"text": "Café & more"}}, {"as": "Ben", "method": "GET", "path": "/"},
    {"as": "Ann", "method": "GET", "path": "/logout"}, {"as": "Ann", "method": "GET", "path": "/"},
]


def generate(seed: int, baseline: Path) -> list[dict[str, Any]]:
    return REQUESTS[2:6]


@pytest.fixture()
def project(tmp_path: Path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "server.js").write_text(OLD, encoding="utf-8")
    (legacy / "icon.png").write_bytes(ICON)
    with sqlite3.connect(tmp_path / "guests.db") as db:
        db.execute("CREATE TABLE said (id INTEGER PRIMARY KEY, who TEXT, text TEXT, at TEXT)")
    (tmp_path / "requests.json").write_text(json.dumps(REQUESTS), encoding="utf-8")
    config = {
        "id": "guests", "systems": {"legacy": {"type": "web_app"}},
        "state": {"type": "sqlite_file", "baseline": str(tmp_path / "guests.db"),
                  "tables": {"said": {"key": "id", "columns": ["id", "who", "text", "at"]}}},
        "web": {"server": str(legacy / "server.js"), "port_env": "GUESTS_PORT", "db_env": "GUESTS_DB", "today": "2031-05-06T23:30:00Z",
                "generated_ids": ["[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"],
                "requests": str(tmp_path / "requests.json"), "request_generator": "tests.test_web_only:generate",
                "page": {"steps": [{"click": "input"}, {"type": "Cat"}, {"click": "button"}, {"click": "input"}, {"type": "Hi"}, {"press": "Enter"},
                                   {"open": "/logout"}],
                         "first_steps": [{"click": "input"}, {"type": "Dan"}, {"press": "Enter"}], "random_steps": 4, "words": ["a", "b c"],
                         "leave_out": ["input"]}},
    }
    (tmp_path / "project.yaml").write_text(json.dumps(config), encoding="utf-8")  # JSON is YAML
    return load_project(tmp_path / "project.yaml")


@pytest.fixture()
def port(tmp_path: Path) -> Path:
    folder = tmp_path / "new"
    (folder / "guests" / "static").mkdir(parents=True)
    (folder / "guests" / "app.py").write_text(NEW, encoding="utf-8")
    (folder / "guests" / "static" / "icon.png").write_bytes(ICON)
    return folder


def test_the_same_app_in_python_passes(project, port: Path) -> None:
    result = fc.check_folder(port, project=project)
    assert result["web"]["differences"] == [] and result["web"]["error"] is None
    assert (result["verdict"], result["entry"]) == ("PASS", "guests/app.py")
    assert result["training"]["cases"] == result["hidden"]["cases"] == 0
    assert result["web"]["requests"]["training"]["same"] == len(REQUESTS)
    assert "of 0" not in str(_judged(result)) + _table(result)


def test_a_page_with_other_words_is_a_difference(project, port: Path) -> None:
    app = port / "guests" / "app.py"
    app.write_text(NEW.replace("<li>{who}:", "<li>{who} said:"), encoding="utf-8")
    result = fc.check_folder(port, project=project)
    assert result["verdict"] == "BUGS"
    assert result["web"]["differences"][0]["where"] == "request 6: GET /, as Ben"


def test_a_folder_without_a_server_says_what_is_missing(project, tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    (tmp_path / "empty" / "app.py").write_text("print('hello')\n", encoding="utf-8")
    with pytest.raises(fc.FolderError, match="GUESTS_PORT"):
        fc.check_folder(tmp_path / "empty", project=project)


def test_what_a_page_says_and_sends_counts_and_how_it_is_written_does_not() -> None:
    old = '<h1>Hello</h1><p>You have <b>3</b> days</p><a href="../x">x</a><form method=post action=""><input name=a value=1 checked type=checkbox></form>'
    new = """<div><h1 class='big'>Hello</h1>
      <p>You have <span>3</span> days</p></div><style>b{}</style><a class="l" href='/x'>x</a>
      <form action="/list/" method="POST"><input type="checkbox" checked name="a" value="1"/></form>"""
    assert shown(old, "/list/") == shown(new, "/list/")
    for was, now in (("3", "4"), ("../x", "../y"), ("name=a", "name=b"), (" checked", ""), ("method=post", ""), ("</b> days", "</b>days")):
        assert shown(old, "/list/") != shown(old.replace(was, now), "/list/"), was


def test_an_old_server_that_stops_is_not_a_fault_of_the_new_app(project) -> None:
    with pytest.raises(web_check.CannotCompare, match="stopped during the check"):
        with web_check.OldServer(web_check.WebSpec.of(project), project.baseline_path) as old:
            old._process.kill()
            old._process.wait()


def test_an_old_app_may_use_a_name_that_node_has_since_dropped(project, tmp_path: Path) -> None:
    server = tmp_path / "server.js"
    server.write_text("""exports.createServer = () => require("http").createServer((q, r) => r.end(require("os").tmpDir()));""")
    with web_check.OldServer(SimpleNamespace(server=server), project.baseline_path) as old:
        assert old.request("GET", "/", [], b"")["status"] == 200


def test_a_form_with_a_file_is_sent_as_a_browser_does() -> None:
    from email import message_from_bytes
    body, kind = web_check._with_files({"form": {"a": "1"}, "files": {"list": {"name": "x.csv", "type": "text/csv", "text": "é,2"}}})
    parts = message_from_bytes(f"Content-Type: {kind}\r\n\r\n{body}".encode()).get_payload()
    assert [(p.get_param("name", header="content-disposition"), p.get_filename(), p.get_payload(decode=True)) for p in parts] == [
        ("a", None, b"1"), ("list", "x.csv", "é,2".encode())]


def test_today_must_be_a_moment(project) -> None:
    project.config["web"]["today"] = "soon"
    with pytest.raises(ProjectConfigError, match="web.today"):
        web_check.WebSpec.of(project)


def test_a_page_may_ask_for_many_files_at_once() -> None:
    server = SimpleNamespace(request=lambda *_: {"status": 200, "headers": [], "body": b"file"})
    with Gateway(server) as gateway, ThreadPoolExecutor(60) as pool:
        got = list(pool.map(lambda n: urllib.request.urlopen(f"{gateway.url}/{n}", timeout=10).read(), range(180)))
    assert got == [b"file"] * 180
