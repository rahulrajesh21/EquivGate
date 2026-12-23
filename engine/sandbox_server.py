"""A candidate's web server, running in the usual sandbox (see ``sandbox_runner``).

The sandbox has no network, so requests go in over stdin and responses come out over stdout: a few lines of ours in the
sandbox send each one to the server on the sandbox's own loopback address. ``Gateway`` makes the server look like an
ordinary local one to a browser.
"""

from __future__ import annotations

import contextlib
import base64
import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Mapping
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from engine import sandbox_runner as sandbox

START_SECONDS = 20
REQUEST_SECONDS = 10
CPU_SECONDS = 120
CONTAINER_PORT = 8000

_HARNESS = sandbox.LINES_THAT_RAN + """
import base64, http.client, json, os, runpy, sys, threading, time, traceback

root, db_path = sys.argv[1:3]
setup = json.loads(sys.stdin.readline())


def stop_the_clock(at):
    # Every clock that Python code reads for the date says `at`, in UTC. SQLite has its own clock, which goes on.
    import datetime, functools, sqlite3
    real_date, real = datetime.date, datetime.datetime
    os.environ["TZ"] = "UTC"
    time.tzset()

    def stands_for(original):
        class Kind(type):
            def __instancecheck__(cls, value):
                return isinstance(value, original)

            def __subclasscheck__(cls, other):
                return issubclass(other, original)
        return Kind

    class date(real_date, metaclass=stands_for(real_date)):
        @classmethod
        def today(cls):
            return cls.fromtimestamp(at)

    class moment(real, metaclass=stands_for(real)):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(at, tz)

        @classmethod
        def today(cls):
            return cls.fromtimestamp(at)

        @classmethod
        def utcnow(cls):
            return cls.fromtimestamp(at)

    moment.__name__ = moment.__qualname__ = "datetime"
    datetime.date, datetime.datetime = date, moment
    for kind in (real_date, date):
        sqlite3.register_adapter(kind, lambda value: value.isoformat())
    for kind in (real, moment):
        sqlite3.register_adapter(kind, lambda value: value.isoformat(" "))
    time.time, time.time_ns = lambda: at, lambda: int(at * 1000) * 1000000
    for name in ("gmtime", "localtime", "ctime"):
        def read(seconds=None, _real=getattr(time, name)):
            return _real(at if seconds is None else seconds)
        setattr(time, name, read)
    show = time.strftime
    time.strftime = lambda form, when=None: show(form, time.localtime() if when is None else when)
    for name in ("time", "time_ns", "gmtime", "localtime", "ctime", "strftime"):
        setattr(time, name, functools.partial(getattr(time, name)))  # like the real ones, no method when a class holds it, as logging does


wire = os.fdopen(os.dup(1), "w", encoding="utf-8")  # what the server prints must not mix with the answers
os.dup2(2, 1)
lock = threading.Lock()
functions = {}  # what ran since we were asked last: (file, name) -> the functions it called, in order


def follow():
    watch, inside = sys.monitoring, os.path.join(os.path.realpath(root), "")

    def named(code):
        return code.co_filename.startswith(inside) and not code.co_name.startswith("<")

    def began(code, offset):
        if not named(code):
            return watch.DISABLE if not code.co_filename.startswith(inside) else None
        key = (code.co_filename[len(inside):], code.co_name)
        if key not in functions and len(functions) >= 5000:
            return
        functions.setdefault(key, {})
        caller = sys._getframe(1).f_back
        while caller and not named(caller.f_code):
            caller = caller.f_back
        if caller:
            functions.setdefault((caller.f_code.co_filename[len(inside):], caller.f_code.co_name), {})[key] = True

    watch.use_tool_id(watch.PROFILER_ID, "equivgate")
    watch.register_callback(watch.PROFILER_ID, watch.events.PY_START, began)
    watch.set_events(watch.PROFILER_ID, watch.events.PY_START)


def tell(asked):
    if setup["follow"] == "lines":
        return say({"id": asked["id"], "ran": told_lines()})
    found = dict(functions)
    functions.clear()
    at = {key: i for i, key in enumerate(found)}
    say({"id": asked["id"], "ran": [[*key, [at[to] for to in list(calls) if to in at]] for key, calls in found.items()]})


def say(message):
    with lock:
        wire.write(json.dumps(message) + "\\n")
        wire.flush()


def forward(asked):
    try:
        conn = http.client.HTTPConnection("127.0.0.1", setup["port"], timeout=setup["timeout"])
        try:
            conn.putrequest(asked["method"], asked["path"], skip_accept_encoding=True)
            for name, value in asked["headers"]:
                if name.lower() not in ("host", "accept-encoding", "connection", "content-length"):
                    conn.putheader(name, value)
            body = base64.b64decode(asked["body"])
            if body or asked["method"] in ("POST", "PUT", "PATCH"):
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body or None)
            got = conn.getresponse()
            data = got.read()
            say({"id": asked["id"], "status": got.status, "headers": got.getheaders(),
                 "body": base64.b64encode(data).decode()})
        finally:
            conn.close()
    except Exception as exc:
        say({"id": asked["id"], "error": type(exc).__name__ + ": " + str(exc)})


def requests():
    import socket
    while True:
        try:
            socket.create_connection(("127.0.0.1", setup["port"]), 0.5).close()
            break
        except OSError:
            time.sleep(0.05)
    say({"ready": True})
    for line in sys.stdin:
        asked = json.loads(line)
        if "method" in asked:
            threading.Thread(target=forward, args=(asked,), daemon=True).start()
        else:
            tell(asked)
    os._exit(0)


threading.Thread(target=requests, daemon=True).start()
os.environ.update({setup["port_env"]: str(setup["port"]), setup["db_env"]: db_path})
if setup["now"] is not None:
    stop_the_clock(setup["now"])
sys.path[:0] = [root]
sys.path.append(os.path.dirname(os.path.join(root, setup["file"])))
sys.argv = [os.path.join(root, setup["file"])]
os.chdir(root)
if setup["follow"] == "lines":
    follow_lines(root)
elif setup["follow"]:
    follow()
try:
    runpy.run_module(setup["module"], run_name="__main__", alter_sys=True)
except BaseException:
    traceback.print_exc()
sys.stdout.flush()
sys.stderr.flush()
say({"ended": True})
os._exit(1)
"""


class ServerFailed(RuntimeError):
    """The candidate's server did not start; the message holds what it printed."""


class SandboxDown(RuntimeError):
    """The sandbox itself cannot be used here, which says nothing about the candidate."""


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class SandboxedServer:
    """``python -m module`` in a sandbox holding only ``files`` and a copy of the database, with its port and database
    path in the environment variables the legacy server reads. ``now``: what its clock always says, in seconds.
    ``follow``: for ``ran`` it keeps a list of the functions that run ("calls"), or of the lines ("lines")."""

    def __init__(self, files: Mapping[str, str], file: str, module: str, baseline: Path, port_env: str, db_env: str,
                 now: float | None = None, follow: str = "") -> None:
        self.backend = sandbox.settings.sandbox_backend().lower()
        problem = sandbox.backend_problem(self.backend)
        if problem:
            raise SandboxDown(problem)
        self.workdir = os.path.realpath(tempfile.mkdtemp(prefix="equivgate-web-"))
        self.db_path = Path(self.workdir) / sandbox.STATE_FILE
        self._name = f"equivgate-web-{uuid.uuid4().hex[:12]}"
        self._waiting: dict[str, Future[dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._ready: Future[bool] = Future()
        self._process: subprocess.Popen[str] | None = None
        self._listener: threading.Thread | None = None
        try:
            for rel, text in files.items():
                target = Path(self.workdir) / sandbox.CANDIDATE_DIR / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(sandbox.file_bytes(text))
            shutil.copyfile(baseline, self.db_path)
            port = self._launch()
            self._send({"port": port, "timeout": REQUEST_SECONDS, "port_env": port_env, "db_env": db_env, "file": file,
                        "module": module, "now": now, "follow": follow})
            self._listener = threading.Thread(target=self._listen, daemon=True)
            self._listener.start()
            try:
                self._ready.result(START_SECONDS)
            except FutureTimeout:
                raise ServerFailed(f"It did not listen on the port in {port_env} within {START_SECONDS} seconds."
                                   f"\n{self.printed()}") from None
        except BaseException:
            self.stop()
            raise

    def _launch(self) -> int:
        if self.backend == "docker":
            port = CONTAINER_PORT
            sandbox.open_to_container(self.workdir)
            os.chmod(self.workdir, 0o777)
            command, options = sandbox.docker_command(self.workdir, self._name, _HARNESS), {"env": sandbox.docker_env()}
        else:
            port = free_port()
            command = sandbox._local_command(self.workdir, _HARNESS, port)
            options = {"env": {}, "cwd": self.workdir, "preexec_fn": lambda: sandbox._limit_resources(CPU_SECONDS)}
        self._log = open(os.path.join(tempfile.gettempdir(), f"{self._name}.log"), "w+b")  # outside what it can read
        os.unlink(self._log.name)
        self._process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log,
                                         text=True, encoding="utf-8", start_new_session=True, **options)
        return port

    def _send(self, message: dict[str, Any]) -> None:
        with self._lock:
            assert self._process and self._process.stdin
            self._process.stdin.write(json.dumps(message) + "\n")
            self._process.stdin.flush()

    def _listen(self) -> None:
        assert self._process and self._process.stdout
        for line in self._process.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if message.get("ready") and not self._ready.done():
                self._ready.set_result(True)
            waiting = self._waiting.pop(message.get("id"), None)
            if waiting:
                waiting.set_result(message)
        self._process.wait()
        if not self._ready.done():
            self._ready.set_exception(ServerFailed(self.printed() or "It ended at once and printed nothing."))
        for waiting in list(self._waiting.values()):
            if not waiting.done():
                waiting.set_result({"error": "the server stopped"})

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def printed(self) -> str:
        size = self._log.seek(0, os.SEEK_END)
        self._log.seek(max(0, size - 3000))
        return self._log.read().decode("utf-8", "replace").strip()

    def request(self, method: str, path: str, headers: list[tuple[str, str]], body: bytes) -> dict[str, Any]:
        """{status, headers, body} or {error}."""
        got = self._ask({"method": method, "path": path, "headers": headers, "body": base64.b64encode(body).decode()})
        return {**got, "body": base64.b64decode(got["body"])} if "body" in got else got

    def ran(self) -> Any:
        """[[file, name, [positions of the functions it called]], ...] since the last call, as the sandbox tells it, or None.
        Of lines: [[file, first line of the function, its name, [line, ...]], ...] since the start."""
        return self._ask({}).get("ran")

    def _ask(self, message: dict[str, Any]) -> dict[str, Any]:
        key, waiting = uuid.uuid4().hex, Future()
        self._waiting[key] = waiting
        try:
            self._send({"id": key, **message})
            if self._process and self._process.poll() is not None:
                return {"error": "the server stopped"}
            got = waiting.result(REQUEST_SECONDS + 5)
        except (OSError, ValueError):
            return {"error": "the server stopped"}
        except FutureTimeout:
            return {"error": f"no answer within {REQUEST_SECONDS} seconds"}
        finally:
            self._waiting.pop(key, None)
        return got

    def stop(self) -> None:
        if self._process:
            if self.backend == "docker":
                subprocess.run(["docker", "kill", self._name], capture_output=True, check=False)
            if self._process.poll() is None:
                try:
                    os.killpg(self._process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    self._process.kill()
            self._process.wait()
            if self._listener:  # it reads the log
                self._listener.join(5)
            for pipe in (self._process.stdin, self._process.stdout):
                try:
                    pipe and pipe.close()
                except (OSError, ValueError):
                    pass
            self._log.close()
        shutil.rmtree(self.workdir, ignore_errors=True)

    def __enter__(self) -> "SandboxedServer":
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()


class _Listener(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128  # a page asks for all its files at once; past the usual 5 they would be turned away


class Gateway:
    """An ordinary HTTP address on this machine for a sandboxed server, for a browser to open."""

    def __init__(self, server: SandboxedServer) -> None:
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                pass

            def _pass_on(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                got = server.request(self.command, self.path, list(self.headers.items()), body)
                if "status" not in got:
                    self.close_connection = True  # what a browser sees when a server breaks off
                    return
                self.send_response_only(got["status"])
                for name, value in got["headers"]:
                    if name.lower() not in {"connection", "transfer-encoding", "content-length"}:
                        self.send_header(name, value)
                self.send_header("Content-Length", str(len(got["body"])))
                with contextlib.suppress(ConnectionError):  # the browser no longer wants the answer
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(got["body"])

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _pass_on

        self._http = _Listener(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._http.server_address[1]}"
        threading.Thread(target=self._http.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def __enter__(self) -> "Gateway":
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()

    def stop(self) -> None:
        self._http.shutdown()
        self._http.server_close()
