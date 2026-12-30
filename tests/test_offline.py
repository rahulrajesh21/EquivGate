"""The old app has no network while it is checked: neither itself nor a program that it starts."""

from __future__ import annotations

import socket
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from control import web_check
from engine.offline import offline
from engine.plugins import NodeFunctionSystem, StateHandle, _find_node

needs_node = pytest.mark.skipif(_find_node() is None, reason="node is needed for the old code")
on_macos = pytest.mark.skipif(sys.platform != "darwin", reason="only macOS holds back other programs too")

TRY = """
const net = require("net"), http = require("http"), dgram = require("dgram"), { execFile } = require("child_process");
const PORT = %d;
const ways = {
  http: (done) => http.get({ host: "127.0.0.1", port: PORT }, () => done("REACHED")).on("error", (e) => done(e.code)),
  net: (done) => net.connect(PORT, "127.0.0.1", () => done("REACHED")).on("error", (e) => done(e.code)),
  fetch: (done) => fetch(`http://127.0.0.1:${PORT}/`).then(() => done("REACHED"), (e) => done(e.cause.code)),
  tls: (done) => require("tls").connect({ host: "mail.example.com", port: 465 }).on("error", (e) => done(e.code)),
  udp: (done) => dgram.createSocket("udp4").on("error", (e) => done(e.code)).send("x", PORT, "127.0.0.1", (e) => done(e ? e.code : "REACHED")),
  curl: (done) => execFile("/usr/bin/curl", ["-s", "-m", "3", `http://127.0.0.1:${PORT}/`], (e) => done(e ? "refused" : "REACHED")),
  sendmail: (done) => { try { execFile("/usr/sbin/sendmail", ["-V"], () => done("REACHED")); } catch (e) { done(e.code); } },
};
"""
SERVER = TRY + """
exports.createServer = () => http.createServer((req, res) => {
  const way = req.url.slice(1);
  if (way === "itself") return http.get({ host: "127.0.0.1", port: req.socket.localPort, path: "/" }, (r) => res.end("got " + r.statusCode));
  if (!ways[way]) return res.end("here");
  ways[way]((said) => res.end(said));
});
"""


@pytest.fixture()
def outside():
    """Something else on this computer, such as a mail server. It notes who comes."""
    came: list[bytes] = []
    with socket.create_server(("127.0.0.1", 0)) as server, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        port = server.getsockname()[1]
        udp.bind(("127.0.0.1", port))
        udp.settimeout(0.2)

        def listen() -> None:
            while True:
                try:
                    visitor, _ = server.accept()
                except OSError:
                    return
                came.append(b"tcp")
                visitor.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                visitor.close()

        threading.Thread(target=listen, daemon=True).start()

        def visits() -> list[bytes]:
            try:
                came.append(udp.recv(10))
            except TimeoutError:
                pass
            return came

        yield SimpleNamespace(port=port, visits=visits)


def _database(at: Path) -> Path:
    with sqlite3.connect(at) as db:
        db.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    return at


@needs_node
def test_the_old_server_reaches_nothing_but_itself(tmp_path: Path, outside) -> None:
    (tmp_path / "server.js").write_text(SERVER % outside.port)
    ways = ["http", "net", "fetch", "tls", "udp", *(["curl", "sendmail"] if sys.platform == "darwin" else [])]
    with web_check.OldServer(SimpleNamespace(server=tmp_path / "server.js"), _database(tmp_path / "x.db")) as old:
        said = {way: old.request("GET", f"/{way}", [], b"")["body"].decode() for way in ["", "itself", *ways]}
    assert said == {"": "here", "itself": "got 200", **{way: "refused" if way == "curl" else "EPERM" for way in ways}}
    assert outside.visits() == []


@needs_node
@on_macos
def test_macos_refuses_also_without_the_guard_in_node(tmp_path: Path, outside) -> None:
    (tmp_path / "try.js").write_text(TRY % outside.port + "ways[process.argv[2]]((said) => { console.log(said); process.exit(); });")
    node = _find_node()

    def run(way: str, *wrap: bool) -> str:
        command = [node, str(tmp_path / "try.js"), way]
        return subprocess.run(offline(command) if wrap else command, capture_output=True, text=True, timeout=20).stdout.strip()

    assert run("http") == run("curl") == "REACHED"  # the test itself can tell
    assert len(outside.visits()) == 2
    assert {way: run(way, True) for way in ("http", "net", "fetch", "udp", "curl")} == {
        "http": "EPERM", "net": "EPERM", "fetch": "EPERM", "udp": "EPERM", "curl": "refused"}
    assert len(outside.visits()) == 2


@needs_node
def test_old_functions_have_no_network_either(tmp_path: Path, outside) -> None:
    code = tmp_path / "code"
    code.mkdir()
    (code / "main.js").write_text("""
const { spawnSync } = require("child_process");
exports.run = (one) => { try { require("net").connect(one.port, "127.0.0.1").on("error", () => {}); } catch {}
  if (process.platform !== "darwin") return 7;  // only macOS holds back other programs too
  return spawnSync("/usr/bin/curl", ["-s", "-m", "3", `http://127.0.0.1:${one.port}/`]).status; };""")
    got = NodeFunctionSystem("main.js", "run", code).run_batch([{"port": outside.port}], StateHandle(_database(tmp_path / "x.db")))
    assert got == [7]  # curl's word for: could not connect
    assert outside.visits() == []
