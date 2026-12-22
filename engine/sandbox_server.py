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

_HARNESS = """
import base64, http.client, json, os, runpy, sys, threading, time, traceback

root, db_path = sys.argv[1:3]
setup = json.loads(sys.stdin.readline())
wire = os.fdopen(os.dup(1), "w", encoding="utf-8")  # what the server prints must not mix with the answers
os.dup2(2, 1)
lock = threading.Lock()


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
        threading.Thread(target=forward, args=(json.loads(line),), daemon=True).start()
    os._exit(0)


threading.Thread(target=requests, daemon=True).start()
os.environ.update({setup["port_env"]: str(setup["port"]), setup["db_env"]: db_path})
sys.path[:0] = [root]
sys.path.append(os.path.dirname(os.path.join(root, setup["file"])))
sys.argv = [os.path.join(root, setup["file"])]
os.chdir(root)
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
    path in the environment variables the legacy server reads."""

    def __init__(self, files: Mapping[str, str], file: str, module: str, baseline: Path, port_env: str, db_env: str) -> None:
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
                target.write_text(text, encoding="utf-8", newline="")
            shutil.copyfile(baseline, self.db_path)
            port = self._launch()
            self._send({"port": port, "timeout": REQUEST_SECONDS, "port_env": port_env, "db_env": db_env, "file": file,
                        "module": module})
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
        key, waiting = uuid.uuid4().hex, Future()
        self._waiting[key] = waiting
        try:
            self._send({"id": key, "method": method, "path": path, "headers": headers,
                        "body": base64.b64encode(body).decode()})
            if self._process and self._process.poll() is not None:
                return {"error": "the server stopped"}
            got = waiting.result(REQUEST_SECONDS + 5)
        except (OSError, ValueError):
            return {"error": "the server stopped"}
        except FutureTimeout:
            return {"error": f"no answer within {REQUEST_SECONDS} seconds"}
        finally:
            self._waiting.pop(key, None)
        return {**got, "body": base64.b64decode(got["body"])} if "body" in got else got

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

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._http.server_address[1]}"
        threading.Thread(target=self._http.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def __enter__(self) -> "Gateway":
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()

    def stop(self) -> None:
        self._http.shutdown()
        self._http.server_close()
