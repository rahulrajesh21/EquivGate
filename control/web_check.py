"""Judge the web server and the web page of a finished folder: do they answer and look like the old ones?

A project with a ``web`` section gets this next to the cases of ``folder_check``. There is no AI in it. In four parts,
each with a fresh pair of servers, the old and the new one on their own copy of the starting database:

* requests: the same HTTP requests go to both. The status, content type, redirect address and body must match, and so
  must the database after every request. Of a page file only the first two: how a page is written does not matter,
  what it shows and sends does. So of a page that the server writes for each request its words, links and forms must
  match (``control.shown``). ``as`` names who asks: each has a browser's cookies of their own, so one can sign in;
* the page: one browser uses both. A click is found on the old page and goes to the same spot of both; after
  every step the text, the pixels, the address, message boxes, errors and what it sent must match, and at the end the database
  (see engine/node_runner/page_compare.js);
* both once as the project gives them, and once with random ones from a new seed, of which only counts are reported.

Recorded real use (``control.recordings``) is replayed like the requests, from the database it started with. An id the
old server made up while recording is not the one either server makes up now, so each side gets its own put in.

The new server is told its port and database in the environment variables that the old one reads. It runs in the
sandbox, and the old one without a network (engine/offline.py); the browser can open nothing but the two apps. With ``today`` in the web section the clocks of both servers
always say that moment, and the clock of the browser starts at it, so a check gives the same result on any day.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin

from control.candidates import module_name
from control.recordings import PASSWORD_FIELD, Recording, keep_cookie, unpack
from control.shown import shown
from control.tested import GIVEN, HIDDEN, RECORDED, Seen
from control.what_ran import address, what_ran
from engine.browser import find_browser
from engine.offline import offline
from engine.plugins import StateHandle, _find_node, import_object
from engine.project import Project, ProjectConfigError
from engine.sandbox_server import Gateway, SandboxDown, SandboxedServer, ServerFailed, free_port

PAGE_COMPARE = Path(__file__).resolve().parent.parent / "engine" / "node_runner" / "page_compare.js"
OLD_SERVER = PAGE_COMPARE.with_name("old_server.js")
PAGE_SECONDS = 300
SETTLE_MS, SETTLE_TIMEOUT_MS = 150, 8000
MAX_DETAILS = 3
MAX_LOOKS = 40  # addresses opened in the browser when the project has no steps of its own
MAX_UNANSWERED = 3  # then the rest of the requests is not sent: each one costs the whole time limit


class NoServer(ValueError):
    """Which file starts the new server is not clear; the message says what was looked for."""


class CannotCompare(RuntimeError):
    """The old app, the project's steps or this computer is the reason, not the new code."""


def fixed_now(project: Project, cfg: Mapping[str, Any]) -> float | None:
    """The moment both apps are told it is, in seconds, or None: the real one."""
    today = cfg.get("today")
    if today is None:
        return None
    try:
        moment = today if isinstance(today, datetime) else datetime.fromisoformat(str(today))
    except ValueError as exc:
        raise ProjectConfigError(f"{project.id}: web.today must be a moment like 2026-01-31T09:00:00Z, not {today!r}") from exc
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp()


@dataclass(frozen=True)
class WebSpec:
    server: Path
    port_env: str
    db_env: str
    requests: list[dict[str, Any]]
    generate: Callable[[int, Path], list[dict[str, Any]]]
    generated_ids: list[str]
    steps: list[dict[str, Any]]
    random_steps: int
    words: list[str]
    first_steps: list[dict[str, Any]] = field(default_factory=list)  # what the random session does first, for example to sign in
    leave_out: list[str] = field(default_factory=list)  # CSS selectors of what it never clicks
    now: float | None = None

    @classmethod
    def of(cls, project: Project) -> "WebSpec | None":
        cfg = project.config.get("web")
        if not cfg:
            return None
        if project.rules:  # an approved rule may change an answer, and nothing here could tell that from a bug
            raise ProjectConfigError(f"{project.id}: a project with rules cannot have a web section yet")
        try:
            page = cfg.get("page") or {"steps": [], "random_steps": 0, "words": []}
            return cls(server=project.resolve(cfg["server"]), port_env=cfg["port_env"], db_env=cfg["db_env"],
                       requests=json.loads(project.resolve(cfg["requests"]).read_text(encoding="utf-8")) if cfg.get("requests") else [],
                       generate=import_object(cfg["request_generator"]) if cfg.get("request_generator") else lambda seed, database: [], generated_ids=list(cfg.get("generated_ids") or []),
                       steps=list(page["steps"]), random_steps=int(page["random_steps"]), words=list(page["words"]),
                       first_steps=list(page.get("first_steps") or []), leave_out=list(page.get("leave_out") or []),
                       now=fixed_now(project, cfg))
        except KeyError as exc:
            raise ProjectConfigError(f"{project.id}: the web section has no {exc}") from exc


def find_server(files: Mapping[str, str], spec: Any, server: str | None = None) -> str:
    """The file that starts the new server: the one that runs as a program and names the old server's variables."""
    if server:
        if server not in files:
            raise NoServer(f"The server file {server} is not among the folder's code: {sorted(files)[:20]}")
        return server
    programs = [path for path, code in files.items() if path.endswith(".py")
                and (path.rsplit("/", 1)[-1] == "__main__.py" or re.search(r"__name__\s*==\s*['\"]__main__['\"]", code))]
    named = [path for path in programs if spec.port_env in files[path] and spec.db_env in files[path]]
    top = min((path.count("/") for path in named), default=0)
    for found in (named, [path for path in named if path.count("/") == top], programs):  # a script that tries the server out is deeper
        if len(found) == 1:
            return found[0]
    raise NoServer(f"The old app has a web server and a page, so the new one needs them too. {'Several files' if programs else 'No file'} "
                   f"can be started as a program that reads {spec.port_env} and {spec.db_env}"
                   + (f": {named or programs}" if programs else ""))


# --- the two servers ----------------------------------------------------------------------------------


class OldServer:
    """The legacy server on a free port. ``spec`` is anything that names its file in ``server``.

    ``follow``: for ``ran`` it keeps a list of the functions that run ("calls"), or of the parts of its files ("lines")."""

    def __init__(self, spec: Any, baseline: Path, follow: str = "") -> None:
        node = _find_node()
        if node is None:
            raise CannotCompare("Node.js (node) is needed to run the old web server")
        self._root = Path(tempfile.mkdtemp(prefix="equivgate-oldweb-"))
        self.db_path = self._root / "state.db"
        shutil.copyfile(baseline, self.db_path)
        self._port = free_port()
        self.url = f"http://127.0.0.1:{self._port}"
        now = getattr(spec, "now", None)
        clock, env = ([], None) if now is None else ([str(round(now * 1000))], {**os.environ, "TZ": "UTC"})
        self._followed = None
        if follow:
            (self._root / "ran").touch()
            self._followed = open(self._root / "ran", encoding="utf-8")
            env = {**(env or os.environ), "EQUIVGATE_FOLLOW": str(self._root / "ran"),
                   **({"EQUIVGATE_FOLLOW_LINES": "1"} if follow == "lines" else {})}
        with open(self._root / "log", "wb") as log:
            self._process = subprocess.Popen(offline([node, str(OLD_SERVER), str(spec.server), str(self.db_path), str(self._port), *clock], self._port),
                                             stdin=subprocess.PIPE, stdout=log, stderr=log, env=env)
        until = time.monotonic() + 15
        while self.request("GET", "/", [], b"").get("error"):
            if self._process.poll() is not None or time.monotonic() > until:
                said = (self._root / "log").read_text(errors="replace")[-1500:]
                self.stop()
                raise CannotCompare(f"The old web server did not start: {said}")
            time.sleep(0.05)

    def request(self, method: str, path: str, headers: list[tuple[str, str]], body: bytes) -> dict[str, Any]:
        conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=15)
        try:
            conn.request(method, path, body or None, dict(headers))
            got = conn.getresponse()
            return {"status": got.status, "headers": got.getheaders(), "body": got.read()}
        except (OSError, http.client.HTTPException) as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}
        finally:
            conn.close()

    def ran(self) -> Any:
        """[[file, name, [positions of the functions it called]], ...] since the last call, or None.
        Of lines: {file: [[start, end, whether it ran], ...]} since the start; it can be asked once."""
        assert self._followed and self._process.stdin
        self._process.stdin.write(b"\n")
        self._process.stdin.flush()
        said, until = "", time.monotonic() + 5
        while not said.endswith("\n"):
            if not self.running or time.monotonic() > until:
                return None
            said += self._followed.readline()
            time.sleep(0.001)
        return json.loads(said)

    @property
    def running(self) -> bool:
        return self._process.poll() is None

    def stop(self) -> None:
        self._process.kill()
        self._process.wait()
        if self._process.stdin:
            self._process.stdin.close()
        if self._followed:
            self._followed.close()
        shutil.rmtree(self._root, ignore_errors=True)

    def __enter__(self) -> "OldServer":
        return self

    def __exit__(self, failed: Any, *_: Any) -> None:
        said = None if self.running else (self._root / "log").read_text(errors="replace")[-500:]
        self.stop()
        if said is not None and not failed:  # it crashed, or something else on this computer stopped it: no fault of the new app
            raise CannotCompare(f"The old web server stopped during the check: {said}")


CLOCK_STEP = 20_000_000  # nanoseconds; Linux notes when a file changed in steps of 1 to 10 milliseconds


def _stat(path: Any) -> os.stat_result | None:
    try:
        return os.stat(path)
    except OSError:
        return None


def _counters(project: Project) -> dict[str, str | None]:
    """For each table whose rows come in any order, the key that only says which row came first: a number the database
    counts up. None if the key says more, as the id of a person does: then it is compared."""
    out: dict[str, str | None] = {}
    with closing(sqlite3.connect(f"{project.baseline_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        for name, table in project.state.tables.items():
            if table.get("any_order"):
                keys = [(column, kind.upper()) for _, column, kind, _, _, pk in conn.execute("SELECT * FROM pragma_table_info(?)", (name,)) if pk]
                points = {row[3] for row in conn.execute("SELECT * FROM pragma_foreign_key_list(?)", (name,))}
                out[name] = table["key"] if keys == [(table["key"], "INTEGER")] and table["key"] not in points else None
    return out


class _Reader:
    """One side's answers and rows, with ids the server made up from the clock numbered by first appearance."""

    def __init__(self, project: Project, spec: WebSpec) -> None:
        self._project = project
        self._ids = re.compile("|".join(f"(?:{p})" for p in spec.generated_ids) or r"(?!)")
        self._seen: dict[str, str] = {}
        self._read: tuple[Any, Any] = None, None  # what the database's files were like when it was last read, and its rows
        self._html = {name: table["html"] for name, table in project.state.tables.items() if table.get("html")}
        self._any_order = _counters(project)
        self._page_files = {path.read_bytes() for path in spec.server.parent.rglob("*.html")
                            if "node_modules" not in path.parts}

    def _masked(self, value: Any) -> Any:
        text = json.dumps(value, sort_keys=True, ensure_ascii=False)
        return json.loads(self._ids.sub(lambda m: self._seen.setdefault(m[0], f"<made-up id {len(self._seen) + 1}>"), text))

    def is_page_file(self, got: dict[str, Any]) -> bool:
        return got.get("body") in self._page_files

    def made_up(self, got: dict[str, Any]) -> list[str]:
        """The made-up ids of an answer, by first appearance; in JSON the order of the keys does not matter."""
        text = got.get("body", b"").decode("utf-8", "replace")
        try:
            text = json.dumps(json.loads(text), sort_keys=True, ensure_ascii=False)
        except ValueError:
            pass
        return list(dict.fromkeys(m[0] for m in self._ids.finditer(text)))

    def with_ids(self, text: str, ids: Mapping[str, str]) -> str:
        return self._ids.sub(lambda m: ids.get(m[0], m[0]), text)

    def answer(self, got: dict[str, Any], page_file: bool = False, path: str = "/") -> dict[str, Any]:
        if "status" not in got:
            return {"status": f"no answer: {got.get('error')}"}
        headers = {k.lower(): v for k, v in got["headers"]}
        kind = re.sub(r"\s*;\s*", "; ", headers.get("content-type", "").strip().lower())
        to = headers.get("location")  # ../ and the whole address of the same page are the same to a browser
        sent_on = bool(to) and 300 <= got["status"] < 400  # then nobody sees the answer itself
        out = {"status": got["status"], "content type": None if sent_on else kind,
               "sent on to": to and _OWN_ADDRESS.sub("", urljoin(path, to))}
        saved = re.match(r"\s*attachment\b(?:.*?filename=\"?([^\";]*))?", headers.get("content-disposition", ""), re.I)
        if saved:
            out["saved as"] = saved[1] or ""
        data, body = got["body"], None
        if "json" in kind:
            try:
                body = _numbers(json.loads(data))
            except ValueError:
                body = None
        if page_file:
            body = "a page"
        elif sent_on:
            body = None
        elif got["status"] >= 500:  # the message of a crash is worded by the language, not by the app
            body = "an error" if isinstance(body, dict) and "error" in body else "no error message"
        elif body is None:
            try:
                body = data.decode("utf-8")
            except UnicodeDecodeError:
                body = base64.b64encode(data).decode()
            else:
                if kind.startswith("text/html") and body.lstrip().startswith("<"):  # some servers call any text HTML
                    body = shown(_OWN_ADDRESS.sub("", body), path)
        masked = self._masked({**out, "answer": body})
        return {part: masked[part] for part in (*out, "answer")}  # the status is the first thing to name

    def rows(self, db_path: Path) -> Any:
        if db_path.is_symlink():  # the new code can write here; a link could lead to any database on this machine
            return "the database file was replaced by a link"
        # Most requests change nothing. When a file changed is kept by the system: unlike its time of writing, a program cannot set it.
        now = time.time_ns()
        files = [(at.st_ino, at.st_size, at.st_mtime_ns, at.st_ctime_ns) if at else None for at in map(_stat, (db_path, f"{db_path}-wal"))]
        if files[0] is None or files != self._read[0]:
            # Linux keeps that time in steps: after a change just now, the next one can look the same, so it is read again.
            settled = all(at is None or now - at[3] > CLOCK_STEP for at in files)
            self._read = files if settled else None, self._rows(db_path)
        return self._read[1]

    def _rows(self, db_path: Path) -> Any:
        try:
            tables = self._project.state.snapshot(StateHandle(db_path))
            for name, columns in self._html.items():
                tables[name] = [{**row, **{c: shown(row[c]) for c in columns if isinstance(row[c], str)}} for row in tables[name]]
            for name, counter in self._any_order.items():
                rows = [{c: v for c, v in row.items() if c != counter} for row in tables[name]]
                tables[name] = sorted(rows, key=lambda row: self._ids.sub("", json.dumps(row, sort_keys=True)))
            return self._masked(tables)
        except Exception as exc:  # the new code left something that is not the database
            return f"the database cannot be read: {exc}"


_OWN_ADDRESS = re.compile(r"(?:https?://)?(?:127\.0\.0\.1|localhost):\d+")


def _numbers(value: Any) -> Any:
    """JavaScript has one kind of number: 1.0 and 1 are the same to a page."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, list):
        return [_numbers(v) for v in value]
    return {k: _numbers(v) for k, v in value.items()} if isinstance(value, dict) else value


def _same(old: Any, new: Any) -> bool:
    return json.dumps(old, sort_keys=True) == json.dumps(new, sort_keys=True)  # in Python 1 == True


def _first_difference(old: Any, new: Any, at: str = "") -> tuple[str, Any, Any]:
    if isinstance(old, dict) and isinstance(new, dict):
        both = [k for k in old if k in new]
        for key in [*both, *(k for k in (*old, *new) if k not in both)]:
            if key not in both or not _same(old[key], new[key]):
                return _first_difference(old.get(key, "missing"), new.get(key, "missing"), f"{at} › {key}" if at else str(key))
    if isinstance(old, list) and isinstance(new, list):
        for i, (a, b) in enumerate(zip(old, new)):
            if not _same(a, b):
                return _first_difference(a, b, f"{at} › {i + 1}")
        return f"{at} › length", len(old), len(new)
    if isinstance(old, str) and isinstance(new, str) and len(old) > 80:
        start = max(0, next((i for i, (a, b) in enumerate(zip(old, new)) if a != b), min(len(old), len(new))) - 30)
        return at, old[start:start + 200], new[start:start + 200]
    return at, old, new


# --- the comparisons ------------------------------------------------------------------------------------


def _with_files(request: dict[str, Any]) -> tuple[str, str]:
    """A form with files as a browser sends it: ``files: {field: {name, type, text}}``."""
    line = "equivgate-form-part"
    parts = [f'name="{name}"\r\n\r\n{value}' for name, value in request.get("form", {}).items()]
    parts += [f'name="{name}"; filename="{file["name"]}"\r\nContent-Type: {file["type"]}\r\n\r\n{file["text"]}'
              for name, file in request["files"].items()]
    return "".join(f"--{line}\r\nContent-Disposition: form-data; {part}\r\n" for part in parts) + f"--{line}--\r\n", f"multipart/form-data; boundary={line}"


class _Visitors:
    """The people who use one server, each with a browser's cookies of their own."""

    def __init__(self, server: Any) -> None:
        self._server = server
        self._cookies: dict[str, dict[str, str]] = {}

    def ask(self, request: dict[str, Any]) -> dict[str, Any]:
        kind = "application/json"
        if "files" in request:
            body, kind = _with_files(request)
        elif "form" in request:
            body, kind = urlencode(request["form"], doseq=True), "application/x-www-form-urlencoded"
        else:
            body = request["raw_body"] if "raw_body" in request else json.dumps(request["body"], ensure_ascii=False) if "body" in request else ""
        cookies = self._cookies.setdefault(request.get("as", ""), {})
        headers = [("Content-Type", kind)] if body else []
        headers += request.get("headers", {}).items()
        if cookies:
            headers.append(("Cookie", "; ".join(f"{name}={value}" for name, value in cookies.items())))
        got = self._server.request(request["method"], request["path"], headers, body.encode())
        for name, value in got.get("headers", []):
            if name.lower() == "set-cookie":
                keep_cookie(cookies, value)
        return got


def _place(request: Mapping[str, Any]) -> str:
    """The address without what is asked for in it: /users/edit/4/ and /users/edit/5/ are one page."""
    path = request["path"].partition("?")[0]
    return f"{request['method']} " + "/".join("…" if part.isdigit() or re.search(r"\d{4}", part) or len(part) > 20 else part for part in path.split("/"))


def _compare_requests(project: Project, spec: WebSpec, start_new: Callable[..., SandboxedServer],
                      requests: Sequence[dict[str, Any]], by: str = GIVEN, seen: Seen | None = None) -> dict[str, Any]:
    differences, same, unanswered = [], 0, 0
    places: dict[str, dict[str, Any]] = {}
    follow = {"follow": "lines"} if seen else {}
    with OldServer(spec, project.baseline_path, **follow) as old, start_new(**follow) as new:
        sides = [(old, _Reader(project, spec)), (new, _Reader(project, spec))]
        visitors = [_Visitors(server) for server, _ in sides]
        for number, request in enumerate(requests, 1):
            got = [people.ask(request) for people in visitors]
            page_file = sides[0][1].is_page_file(got[0])
            answers = [reader.answer(answer, page_file, request["path"]) for answer, (_, reader) in zip(got, sides)]
            rows = [reader.rows(server.db_path) for server, reader in sides]
            pair, part = (answers, "server") if not _same(*answers) else (rows, "database")
            place = places.setdefault(_place(request), {"address": _place(request), "cases": 0, "same": 0})
            place["cases"] += 1
            place["same"] += _same(*pair)
            if not _same(*pair):
                what, was, now = _first_difference(*pair)
                differences.append({"part": part, "where": f"request {number}: {request['method']} {request['path']}"
                                                          + (f", as {request['as']}" if request.get("as") else ""),
                                    "sent": request.get("raw_body", request.get("body", request.get("form", request.get("files")))),
                                    "what": what, "old": was, "new": now, "number": number})
            else:
                same += 1
            unanswered += "status" not in got[1]
            if unanswered == MAX_UNANSWERED:
                break
            time.sleep(0.002)  # an id made from the clock's milliseconds must not come twice
        if seen:
            seen.web(by, old, new)
    return {"cases": len(requests), "same": same, "different": len(differences),
            "differences": differences[:MAX_DETAILS], "addresses": list(places.values())}


_UNSTEADY = "<the old app does this differently each time>"


def _steady(old: Any, again: Any, new: Any) -> tuple[Any, Any]:
    """``old`` and ``new`` without the places where the old app, given the same twice, does not do the same itself."""
    if _same(old, again):
        return old, new
    if isinstance(old, dict) and isinstance(again, dict) and isinstance(new, dict) and old.keys() == again.keys():
        both = {k: _steady(old[k], again[k], new[k]) for k in old if k in new}
        return {k: both[k][0] if k in both else v for k, v in old.items()}, {k: both[k][1] if k in both else v for k, v in new.items()}
    if isinstance(old, list) and isinstance(again, list) and isinstance(new, list) and len(old) == len(again):
        if len(new) != len(old):
            return old, new
        pairs = [_steady(*three) for three in zip(old, again, new)]
        return [a for a, _ in pairs], [b for _, b in pairs]
    if isinstance(old, str) and isinstance(again, str) and isinstance(new, str):
        words = [re.findall(r"\S+|\s+", text) for text in (old, again, new)]
        if len(words[0]) == len(words[1]) > 1:
            if len(words[2]) != len(words[0]):
                return old, new
            kept = [(a, c) if a == b else (_UNSTEADY, _UNSTEADY) for a, b, c in zip(*words)]
            return "".join(a for a, _ in kept), "".join(c for _, c in kept)
    return _UNSTEADY, _UNSTEADY


class _RowDifferences:
    """Which rows an action made different. Those that were so before it do not count again: one early difference would hide the others."""

    def __init__(self) -> None:
        self._known: set[tuple[Any, ...]] = set()

    def new(self, old: Any, new: Any) -> tuple[str, Any, Any] | None:
        found: dict[tuple[Any, ...], tuple[str, Any, Any]] = {}
        if not isinstance(old, dict) or not isinstance(new, dict):  # one of the databases cannot be read
            if not _same(old, new):
                found[json.dumps(old, sort_keys=True), json.dumps(new, sort_keys=True)] = _first_difference(old, new)
        else:
            for table in old:
                if len(old[table]) != len(new[table]):  # the rows after a missing one cannot be paired
                    found[table, len(old[table]) - len(new[table])] = _first_difference({table: old[table]}, {table: new[table]})
                    continue
                for number, (a, b) in enumerate(zip(old[table], new[table]), 1):
                    before, after = json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True)
                    if before != after:
                        found[table, before, after] = _first_difference(a, b, f"{table} › {number}")
        first = next((what for key, what in found.items() if key not in self._known), None)
        self._known = set(found)
        return first


class _Replayer:
    """The recorded people on one server, each with the cookies that this server gave them and the ids it made up."""

    def __init__(self, app: Any, reader: _Reader) -> None:
        self.app, self.reader = app, reader
        self._ids: dict[str, str] = {}
        self._cookies: dict[int, dict[str, str]] = {}

    def do(self, action: dict[str, Any], was: dict[str, Any]) -> dict[str, Any]:
        body = action["body"]
        sent = self.reader.with_ids(body["text"], self._ids).encode() if "text" in body else unpack(body)
        headers = [("Content-Type", action["type"])] if action["type"] else []
        headers += [(name, self.reader.with_ids(value, self._ids)) for name, value in (action.get("headers") or {}).items()]
        person = action.get("as")
        cookies = {} if person is None else self._cookies.setdefault(person, {})
        if cookies:
            headers.append(("Cookie", "; ".join(f"{name}={value}" for name, value in cookies.items())))
        got = self.app.request(action["method"], self.reader.with_ids(action["path"], self._ids), headers, sent)
        for name, value in got.get("headers", []):
            if name.lower() == "set-cookie":
                keep_cookie(cookies, value)
        for before, after in zip(self.reader.made_up(was), self.reader.made_up(got)):
            self._ids.setdefault(before, after)
        return got


def _follow_requests(project: Project, spec: WebSpec, start_new: Callable[..., SandboxedServer], files: Mapping[str, str],
                     requests: Sequence[dict[str, Any]], differences: Sequence[dict[str, Any]]) -> None:
    """Adds to each difference which functions ran for its request, in ``ran``."""
    def person(app: Any) -> Callable[[int], Any]:
        people = _Visitors(app)
        return lambda number: people.ask(requests[number - 1])

    numbers = [d.pop("number") for d in differences]
    if numbers:
        ran = what_ran(lambda: OldServer(spec, project.baseline_path, follow="calls"), lambda: start_new(follow="calls"), files, person,
                       len(requests), numbers)
        for number, difference in zip(numbers, differences):
            difference["ran"] = ran[number]


def _recorded_answer(action: dict[str, Any]) -> dict[str, Any]:
    was = action["answer"]
    return {"status": was["status"], "body": unpack(was["body"]),
            "headers": [("content-type", was["type"] or ""), *([("location", was["location"])] if was["location"] else [])]}


def compare_recorded(project: Project, spec: WebSpec, files: Mapping[str, str], server: str, recorded: Recording,
                     seen: Seen | None = None) -> dict[str, Any]:
    """Counts of a replay of real use, and its first differences with their values: the caller decides who sees those.

    The old app runs twice. What it does not do the same both times cannot be held against the new one (``unsteady``).
    ``unlike`` counts the actions that the old app now refuses or sends elsewhere, unlike when they were recorded."""
    actions = recorded.actions()
    differences, same, as_recorded, unanswered, unlike, unsteady, rows_unsteady = [], 0, 0, 0, 0, 0, False
    try:
        if spec.now is not None:  # it is the day of the recording then
            spec = replace(spec, now=datetime.fromisoformat(recorded.recorded_at).timestamp())
        follow = "lines" if seen else ""
        with OldServer(spec, recorded.start, follow) as old, OldServer(spec, recorded.start) as again, \
                SandboxedServer(files, server, module_name(server), recorded.start, spec.port_env, spec.db_env, spec.now, follow) as new, \
                ThreadPoolExecutor(max_workers=3) as pool:
            sides = [_Replayer(app, _Reader(project, spec)) for app in (old, again, new)]
            then, now, row_differences = _Reader(project, spec), _Reader(project, spec), _RowDifferences()
            for number, action in enumerate(actions, 1):
                was = _recorded_answer(action)
                got = list(pool.map(lambda side: side.do(action, was), sides))
                page_file = then.is_page_file(got[0])
                answers = [side.reader.answer(answer, page_file, action["path"]) for answer, side in zip(got, sides)]
                rows = list(pool.map(lambda side: side.reader.rows(side.app.db_path), sides))
                recorded_answer, answer_now = then.answer(was, page_file, action["path"]), now.answer(got[0], page_file, action["path"])
                as_recorded += _same(recorded_answer, answer_now)
                unlike += any(recorded_answer[part] != answer_now.get(part) for part in ("status", "sent on to"))
                noisy = not _same(*rows[:2])
                unsteady += not _same(*answers[:2]) or (noisy and not rows_unsteady)
                rows_unsteady = noisy
                pair, in_rows = _steady(*answers), row_differences.new(*_steady(*rows))
                if _same(*pair) and in_rows is None:
                    same += 1
                else:
                    part, (what, before, after) = ("database", in_rows) if _same(*pair) and in_rows else ("server", _first_difference(*pair))
                    differences.append({"action": number, "part": part, "what": what, "old": before, "new": after})
                unanswered += "status" not in got[2]
                if unanswered == MAX_UNANSWERED:
                    break
                time.sleep(0.002)  # as in _compare_requests
            if seen:
                seen.web(RECORDED, old, new)
    except ServerFailed as exc:
        return {"error": str(exc)}
    except SandboxDown as exc:
        raise CannotCompare(str(exc)) from exc
    first = differences[:MAX_DETAILS]
    if first:
        def person(app: Any) -> Callable[[int], Any]:
            side = _Replayer(app, _Reader(project, spec))
            return lambda number: side.do(actions[number - 1], _recorded_answer(actions[number - 1]))

        ran = what_ran(lambda: OldServer(spec, recorded.start, follow="calls"),
                       lambda: SandboxedServer(files, server, module_name(server), recorded.start, spec.port_env, spec.db_env, spec.now, "calls"),
                       files, person, len(actions), [d["action"] for d in first])
        for difference in first:
            action = actions[difference["action"] - 1]
            difference.update(asked=address(action["method"], action["path"], spec.server.parent), ran=ran[difference["action"]])
    return {"actions": len(actions), "same": same, "different": len(actions) - same, "as_recorded": as_recorded, "unlike": unlike,
            "unsteady": unsteady, "differences": first, "error": None}


def look_steps(project: Project, used: Sequence[Recording]) -> tuple[Recording, list[dict[str, Any]]] | None:
    """Steps for the browser when the project has none: somebody signs in and opens every kind of page they opened in the
    simulated use, up to MAX_LOOKS. They begin with the database of the first recording. Real use has no passwords to do that."""
    simulated = [one for one in used if one.simulated]
    if not simulated:
        return None
    sign_in = (project.config["web"].get("sign_in") or {}).get("path")
    entered: dict[str, list[dict[str, Any]]] = {}  # who signed in: how they did it the first time
    opened: dict[str, dict[str, str]] = {}  # who: each kind of page, with its first address
    for one in simulated:
        who: dict[Any, str] = {}
        for action in one.actions():
            answer, path = action["answer"], action["path"]
            if sign_in and action["method"] == "POST" and path.partition("?")[0].rstrip("/") == sign_in.rstrip("/"):
                sent = [(name, value) for name, value in parse_qsl(action["body"].get("text", "")) if value]
                account = next((value for name, value in sent if not PASSWORD_FIELD.search(name)), "")
                if re.fullmatch(str(project.config["web"]["sign_in"]["refused"]), f"{answer['status']} {answer['location'] or ''}".strip()):
                    continue
                who[action["as"]] = account
                if one is simulated[0]:
                    entered.setdefault(account, [{"open": sign_in}, *(step for name, value in sent for step in (
                        {"click": f'[name="{name}"]'}, {"type": value})), {"press": "Enter"}])
            elif action["method"] == "GET" and answer["status"] == 200 and (answer["type"] or "").startswith("text/html") \
                    and "x-requested-with" not in (action.get("headers") or {}):
                opened.setdefault(who.get(action["as"], ""), {}).setdefault(_place(action), path)
    able = [person for person in opened if person in entered or not sign_in]
    if not able:
        return None
    most = max(able, key=lambda person: len(opened[person]))
    return simulated[0], [*entered.get(most, []), *({"open": path} for path in list(opened[most].values())[:MAX_LOOKS])]


def _compare_screens(project: Project, spec: WebSpec, start_new: Callable[..., SandboxedServer], browser: str,
                   what_to_do: dict[str, Any], by: str = GIVEN, seen: Seen | None = None, start: Path | None = None) -> dict[str, Any]:
    follow = {"follow": "lines"} if seen else {}
    with OldServer(spec, start or project.baseline_path, **follow) as old, start_new(**follow) as new, Gateway(new) as gateway:
        asked = {"browser": browser, "old": old.url, "new": gateway.url, "generated_ids": spec.generated_ids,
                 "settle_ms": SETTLE_MS, "timeout_ms": SETTLE_TIMEOUT_MS,
                 "now": None if spec.now is None else round(spec.now * 1000), "leave_out": spec.leave_out,
                 "limit_ms": PAGE_SECONDS * 1000, **what_to_do}
        try:
            done = subprocess.run([_find_node() or "node", str(PAGE_COMPARE)], input=json.dumps(asked), capture_output=True,
                                  text=True, timeout=PAGE_SECONDS + 30)
            out = json.loads(done.stdout)
        except subprocess.TimeoutExpired as exc:
            raise CannotCompare("Comparing the old and the new page did not end") from exc
        except ValueError as exc:
            raise CannotCompare(f"The page comparison ended early: {done.stderr[-500:]}") from exc
        if out.get("error"):
            raise CannotCompare(f"The old and the new page could not be compared: {out['error']}")
        differences = []
        if out["difference"]:
            found = out["difference"]
            differences.append({"part": "page", "where": f"step {out['ran']}: {found['step']}" if out["ran"] else found["step"],
                                "sent": None, "what": found["what"], "old": found["old"], "new": found["new"]})
        else:
            rows = [_Reader(project, spec).rows(server.db_path) for server in (old, new)]
            if not _same(*rows):
                what, was, now = _first_difference(*rows)
                differences.append({"part": "database", "where": "after all steps on the page", "sent": None, "what": what,
                                    "old": was, "new": now})
        if seen:
            seen.web(by, old, new)
    return {"cases": out["planned"], "same": out["ran"], "different": len(differences), "differences": differences}


def check_web(project: Project, spec: WebSpec, files: Mapping[str, str], server: str, seed: int,
              seen: Seen | None = None, used: Sequence[Recording] = ()) -> dict[str, Any]:
    """Counts for each part, and the differences found with the project's own requests and steps. ``seen`` learns which code ran.
    A project without steps for the page gets some from the simulated use among ``used``."""
    browser = find_browser()
    if browser is None:
        raise CannotCompare("The page was not compared: no Chromium-family browser was found (set EQUIVGATE_BROWSER)")

    def start_new(follow: str = "", start: Path = project.baseline_path, now: float | None = spec.now) -> SandboxedServer:
        return SandboxedServer(files, server, module_name(server), start, spec.port_env, spec.db_env, now, follow)

    look = None if spec.steps or spec.random_steps else look_steps(project, used)
    at = replace(spec, now=datetime.fromisoformat(look[0].recorded_at).timestamp()) if look and spec.now is not None else spec

    draw = random.Random(seed)
    given, hidden = spec.requests, spec.generate(draw.getrandbits(48), project.baseline_path)
    clicks = {"steps": spec.first_steps, "random": {"seed": draw.getrandbits(32), "steps": spec.random_steps, "words": spec.words}}
    result: dict[str, Any] = {"server": server, "requests": None, "page": None, "addresses": [], "differences": [], "error": None}
    try:
        start_new().stop()  # once alone, so a server that cannot start is reported once
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(_compare_requests, project, spec, start_new, requests, by, seen)
                    for by, requests in ((GIVEN, given), (HIDDEN, hidden))]
            if look:
                begin = partial(start_new, start=look[0].start, now=at.now)
                jobs += [pool.submit(_compare_screens, project, at, begin, browser, {"steps": look[1]}, GIVEN, seen, look[0].start),
                         pool.submit(lambda: {"cases": 0, "same": 0, "different": 0, "differences": []})]
            else:
                jobs += [pool.submit(_compare_screens, project, spec, start_new, browser, what, by, seen)
                         for by, what in ((GIVEN, {"steps": spec.steps}), (HIDDEN, clicks))]
            parts = [job.result() for job in jobs]
    except ServerFailed as exc:
        return {**result, "error": str(exc)}
    except SandboxDown as exc:
        raise CannotCompare(str(exc)) from exc
    for part in parts[1::2]:
        del part["differences"]  # the hidden ones stay hidden
    addresses = [part.pop("addresses") for part in parts[:2]][0]
    _follow_requests(project, spec, start_new, files, given, parts[0]["differences"])
    result["differences"] = [d for part in parts[::2] for d in part.pop("differences")]
    return {**result, "addresses": addresses, "requests": dict(zip(("training", "hidden"), parts[:2])), "page": dict(zip(("training", "hidden"), parts[2:]))}


def different(web: dict[str, Any] | None) -> int:
    """How many answers and page sessions were not the same."""
    return 0 if not web or web["error"] else sum(web[k][split]["different"] for k in ("requests", "page") for split in ("training", "hidden"))
