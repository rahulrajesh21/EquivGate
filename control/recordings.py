"""Real use of the old app, recorded once and replayed on the old and the new app in every check.

A recording is a folder in ``data/recordings/PROJECT``: ``start.db``, the database as it was before the first action,
``actions.jsonl``, what was sent and what the old app answered, and ``recording.json``. There are two kinds:

* requests: HTTP requests to the old web server, taken by ``Recorder``, which stands between the users and the server;
* cases: the project's own actions, taken from what a program reads (``run_program``) or from a file (``add_actions``).

Recordings hold real data. They stay on this computer, only its user can read them, and a check reports counts and the
names of fields that differ, never a value (``control.folder_check``). Cookies and sign-in headers are not kept.
"""

from __future__ import annotations

import base64
import contextlib
import fcntl
import http.client
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlsplit

from engine.project import ROOT_DIR, Project

REQUESTS, CASES = "requests", "cases"
MAX_ACTIONS = 2000  # a check replays them all, twice
MAX_BODY_BYTES = 1_000_000
ANSWER_SECONDS = 60
# How a page is written may differ, so its files are not compared and need no recording.
PAGE_PARTS = re.compile(r"(text/css|(text|application)/(x-)?javascript|image/|font/|audio/|video/)", re.I)
HOP_BY_HOP = {"connection", "keep-alive", "proxy-connection", "transfer-encoding", "te", "trailer", "upgrade", "content-length"}
# Without these the old server sends every answer whole and readable. Users see no difference.
NOT_ASKED = {"accept-encoding", "if-none-match", "if-modified-since"}


class RecordingError(ValueError):
    """It cannot be recorded, or a recording cannot be read; the message says why."""


def recordings_dir() -> Path:
    return Path(os.getenv("EQUIVGATE_RECORDINGS_DIR") or ROOT_DIR / "data" / "recordings")


@dataclass(frozen=True)
class Recording:
    folder: Path
    kind: str
    recorded_at: str

    @property
    def name(self) -> str:
        return self.folder.name

    @property
    def start(self) -> Path:
        return self.folder / "start.db"

    def actions(self) -> list[dict[str, Any]]:
        with open(self.folder / "actions.jsonl", encoding="utf-8") as lines:
            return [json.loads(line) for line in lines if line.endswith("\n")]  # not half a line of a recorder that stopped


def _read(folder: Path) -> Recording:
    try:
        about = json.loads((folder / "recording.json").read_text(encoding="utf-8"))
        return Recording(folder, about["kind"], about["recorded_at"])
    except (OSError, ValueError, KeyError) as exc:
        raise RecordingError(f"The recording {folder} is damaged ({type(exc).__name__}); remove the folder") from exc


def recordings(project: Project) -> list[Recording]:
    """The project's recordings, by name."""
    home = recordings_dir() / project.id
    return [_read(f) for f in sorted(home.iterdir()) if f.is_dir() and not f.name.startswith(".")] if home.is_dir() else []


def recording(project: Project, name: str) -> Recording:
    found = next((r for r in recordings(project) if r.name == name), None)
    if found is None:
        raise RecordingError(f"There is no recording {name} of {project.id}")
    return found


def remove(project: Project, name: str) -> None:
    shutil.rmtree(recording(project, name).folder)


def create(project: Project, database: Path, kind: str, name: str | None = None) -> Recording:
    """A new, empty recording that starts with a copy of ``database`` as it is now."""
    now = datetime.now(timezone.utc)
    name = name or datetime.now().strftime("%Y-%m-%d-%H%M%S")
    if not re.fullmatch(r"\w[\w.-]{0,80}", name):
        raise RecordingError(f"A recording's name has only letters, digits, '.', '_' and '-', not {name!r}")
    if not database.is_file():
        raise RecordingError(f"There is no database {database}")
    folder = recordings_dir() / project.id / name
    if folder.exists():
        raise RecordingError(f"There is already a recording {name} of {project.id}")
    folder.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(recordings_dir(), 0o700)
    unfinished = folder.with_name(f".{name}.{os.getpid()}")
    unfinished.mkdir(mode=0o700)
    try:
        _copy_database(project, database, unfinished / "start.db")
        (unfinished / "actions.jsonl").touch(0o600)
        about = {"project": project.id, "kind": kind, "recorded_at": now.isoformat(timespec="seconds")}
        (unfinished / "recording.json").write_text(json.dumps(about) + "\n", encoding="utf-8")
        unfinished.rename(folder)
    finally:
        shutil.rmtree(unfinished, ignore_errors=True)
    return _read(folder)


def _copy_database(project: Project, database: Path, into: Path) -> None:
    """A whole copy, also while the old app writes to it."""
    from engine.plugins import StateHandle

    try:
        source, copy = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True), sqlite3.connect(into)
        try:
            source.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")  # one file, whatever the app uses
        finally:
            source.close()
            copy.close()
        project.state.snapshot(StateHandle(into))
    except sqlite3.Error as exc:
        raise RecordingError(f"{database} is not a database of {project.id}: {exc}") from exc


class _Writer:
    """Adds actions to a recording, up to MAX_ACTIONS."""

    def __init__(self, to: Recording) -> None:
        self.kept = len(to.actions())
        self.full = self.kept >= MAX_ACTIONS
        self._file = open(to.folder / "actions.jsonl", "a", encoding="utf-8")

    def add(self, action: dict[str, Any]) -> None:
        if self.kept >= MAX_ACTIONS:
            self.full = True
            return
        self._file.write(json.dumps(action, ensure_ascii=False) + "\n")
        self._file.flush()
        self.kept += 1

    def close(self) -> None:
        self._file.close()


# --- a web server -----------------------------------------------------------------------------------------


def pack(body: bytes) -> dict[str, str]:
    try:
        return {"text": body.decode("utf-8")}
    except UnicodeDecodeError:
        return {"base64": base64.b64encode(body).decode()}


def unpack(body: dict[str, str]) -> bytes:
    return base64.b64decode(body["base64"]) if "base64" in body else body["text"].encode("utf-8")


class Recorder:
    """An address that passes every request on to the old web server and writes down both sides.

    One request at a time, so that the recording has them in the order in which the old server did them. Users always
    get the old server's answer, also when it cannot be written down."""

    def __init__(self, project: Project, server: str, database: Path, port: int = 0, name: str | None = None) -> None:
        if not project.config.get("web"):
            raise RecordingError(f"{project.id} has no web section, so a recording of its web server could not be replayed")
        to = urlsplit(server if "//" in server else f"http://{server}")
        if to.scheme != "http" or not to.hostname:
            raise RecordingError(f"The old server's address must look like http://localhost:4200, not {server}")
        self._to = (to.hostname, to.port or 80)
        try:
            http.client.HTTPConnection(*self._to, timeout=5).connect()
        except OSError as exc:
            raise RecordingError(f"The old web server does not answer at {server}: {exc}") from exc
        self.signed_in = 0  # requests that carried a cookie or a sign-in: these are not kept, so a replay may be refused
        self.lost = 0  # requests that could not be written down
        self._turn = threading.Lock()
        recorder = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_: Any) -> None:
                pass

            def _pass_on(self) -> None:
                if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                    self.send_error(411)
                    self.close_connection = True
                    return
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                headers = [(k, v) for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP | NOT_ASKED]
                got = recorder._ask(self.command, self.path, headers, body)
                if got is None:
                    self.send_error(502, "The old web server did not answer")
                    return
                status, answered, data = got
                self.send_response_only(status)
                for key, value in answered:
                    if key.lower() not in HOP_BY_HOP:
                        self.send_header(key, value)
                if status >= 200 and status not in (204, 304):
                    length = next((v for k, v in answered if k.lower() == "content-length"), None)
                    self.send_header("Content-Length", length if self.command == "HEAD" and length else str(len(data)))
                with contextlib.suppress(ConnectionError):  # the browser no longer wants the answer
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _pass_on

        try:
            self._http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        except OSError as exc:
            raise RecordingError(f"Port {port} is taken: {exc}") from exc
        self._http.daemon_threads = True
        self.url = f"http://localhost:{self._http.server_address[1]}"
        try:
            self.recording = create(project, database, REQUESTS, name)
        except BaseException:
            self._http.server_close()
            raise
        self._writer = _Writer(self.recording)
        threading.Thread(target=self._http.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def _ask(self, method: str, path: str, headers: list[tuple[str, str]],
             body: bytes) -> tuple[int, list[tuple[str, str]], bytes] | None:
        with self._turn:
            conn = http.client.HTTPConnection(*self._to, timeout=ANSWER_SECONDS)
            try:
                conn.putrequest(method, path, skip_host=any(k.lower() == "host" for k, _ in headers), skip_accept_encoding=True)
                for key, value in headers:
                    conn.putheader(key, value)
                if body:
                    conn.putheader("Content-Length", str(len(body)))
                elif method in {"POST", "PUT", "PATCH"}:
                    conn.putheader("Content-Length", "0")
                conn.endheaders(body or None)
                answer = conn.getresponse()
                got = answer.status, answer.getheaders(), answer.read()
            except (OSError, http.client.HTTPException, ValueError):
                self.lost += 1
                return None
            finally:
                conn.close()
            try:
                self._keep(method, path, headers, body, *got)
            except Exception:  # the user's request matters more than the recording of it
                self.lost += 1
            return got

    def _keep(self, method: str, path: str, headers: list[tuple[str, str]], body: bytes,
              status: int, answered: list[tuple[str, str]], data: bytes) -> None:
        sent = {k.lower(): v for k, v in headers}
        back = {k.lower(): v for k, v in answered}
        kind = back.get("content-type", "")
        if method in {"GET", "HEAD"} and (PAGE_PARTS.match(kind) or path.partition("?")[0].endswith("/favicon.ico")):
            return
        if len(body) > MAX_BODY_BYTES or len(data) > MAX_BODY_BYTES or back.get("content-encoding"):
            self.lost += 1
            return
        self.signed_in += bool({"cookie", "authorization"} & sent.keys())
        self._writer.add({"method": method, "path": path, "type": sent.get("content-type"), "body": pack(body),
                          "answer": {"status": status, "type": kind, "location": back.get("location"), "body": pack(data)}})

    @property
    def kept(self) -> int:
        return self._writer.kept

    @property
    def full(self) -> bool:
        return self._writer.full

    def stop(self) -> None:
        self._http.shutdown()
        self._http.server_close()
        with self._turn:
            self._writer.close()

    def __enter__(self) -> "Recorder":
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()


# --- a program ----------------------------------------------------------------------------------------------


@contextlib.contextmanager
def _alone(project: Project) -> Iterator[None]:
    """A program can run many times at once; its runs add to a recording one after the other."""
    home = recordings_dir() / project.id
    home.mkdir(parents=True, exist_ok=True)
    os.chmod(recordings_dir(), 0o700)
    with open(home / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _pump(source: IO[bytes], to: IO[bytes], seen: bytearray, close: bool) -> None:
    try:
        while data := source.read1(65536):  # type: ignore[attr-defined]
            seen += data
            to.write(data)
            to.flush()
    except (OSError, ValueError):  # the other side has ended
        pass
    finally:
        if close:
            with contextlib.suppress(OSError):
                to.close()


def run_program(project: Project, database: Path, command: Sequence[str], name: str,
                stdin: IO[bytes] | None = None, stdout: IO[bytes] | None = None) -> tuple[int, str]:
    """Run the old program as always and add the actions it read to the recording ``name``: its exit status, and what
    became of the recording. The program runs whether or not it can be recorded."""
    said, to = "", None
    try:
        with _alone(project):
            to = next((r for r in recordings(project) if r.name == name), None) or create(project, database, CASES, name)
        if to.kind != CASES:
            said, to = f"{name} is a recording of a web server", None
    except (OSError, RecordingError) as exc:
        said = str(exc)
    given, answered = bytearray(), bytearray()
    process = subprocess.Popen(list(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert process.stdin and process.stdout
    threading.Thread(target=_pump, args=(stdin or sys.stdin.buffer, process.stdin, given, True), daemon=True).start()
    _pump(process.stdout, stdout or sys.stdout.buffer, answered, False)
    status = process.wait()
    if to is None:
        return status, f"Not recorded: {said}"
    try:
        lines = [line for line in bytes(given).split(b"\n") if line.strip()]
        answers = [line for line in bytes(answered).split(b"\n") if line.strip()]
        with _alone(project):
            writer, before = _Writer(to), len(to.actions())
            try:
                for line, answer in zip(lines, answers):  # one it did not answer, because it stopped, has no result to compare
                    writer.add({"line": line.decode("utf-8", "surrogateescape").encode("utf-8", "replace").decode(),
                                "answer": answer.decode("utf-8", "replace")})
            finally:
                writer.close()
        return status, (f"Recorded {writer.kept - before} of {len(lines)} actions in {to.name}, which now has {writer.kept}"
                        + (f"; it is full ({MAX_ACTIONS})" if writer.full else ""))
    except (OSError, RecordingError, ValueError) as exc:
        return status, f"Not recorded: {exc}"


def add_actions(project: Project, database: Path, actions: Path, name: str | None = None) -> tuple[Recording, int]:
    """A recording from a file with one JSON action per line, such as a log the old app already writes."""
    lines = [line for line in actions.read_text(encoding="utf-8").splitlines() if line.strip()]
    for number, line in enumerate(lines, 1):
        try:
            if not isinstance(json.loads(line), dict):
                raise ValueError("not an object")
        except ValueError as exc:
            raise RecordingError(f"Line {number} of {actions} is not a JSON object") from exc
    if not lines:
        raise RecordingError(f"{actions} has no actions")
    made = create(project, database, CASES, name)
    writer = _Writer(made)
    try:
        for line in lines:
            writer.add({"line": line})
    finally:
        writer.close()
    return made, writer.kept


def cases_of(project: Project, recorded: Recording) -> tuple[list[dict[str, Any]], list[int], list[Any]]:
    """The actions as cases of the project, the number of each in the recording, and the old answers (None: unknown).

    An action without the project's case id gets one. One whose id came before is left out: results are told apart by it."""
    cases, numbers, answers, seen = [], [], [], set()
    for number, action in enumerate(recorded.actions(), 1):
        try:
            case = json.loads(action["line"])
        except ValueError:
            continue
        if not isinstance(case, dict):
            continue
        case = {k: v for k, v in case.items() if not k.startswith("_")}  # as every case is given to the systems
        case.setdefault(project.case_id_field, f"R-{number}")
        if str(case[project.case_id_field]) in seen:
            continue
        seen.add(str(case[project.case_id_field]))
        try:
            answer = json.loads(action["answer"]) if "answer" in action else None
        except ValueError:
            answer = None
        cases.append(case)
        numbers.append(number)
        answers.append(answer)
    return cases, numbers, answers
