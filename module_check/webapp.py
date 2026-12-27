"""The legacy web app: its server and its browser frontend move into the modern workspace too.

A plug-in whose legacy system is a web app names it in ``project.yaml`` under ``app``: the legacy
server (a Node.js module exporting ``createServer(dbPath)``), the folder of frontend files it serves,
the modern server module to write, and a script of HTTP requests a browser would send.

- The frontend files are carried into the candidate unchanged (under ``static``, next to the modern
  server), so the run's workspace holds the whole app: engine modules, server and frontend.
- One task ports the server to Python. Its contract is ``handle_request(method, path, body,
  db_path, web_dir) -> (status, content_type, body)`` plus ``serve(...)``, a standard-library HTTP
  server around it.
- The legacy server is run once on the request script (see engine/node_runner/http_recorder.js):
  each response, the database after each request and every call the server makes into the engine
  are recorded. The modern server is verified on the same script in the sandbox with the engine
  stubbed by those recorded calls, so it is checked on its own, like every other module task.
- The engine calls the server made (with the options it passes, such as a retention period picked in
  the browser) are also replayed against the modern engine entry point (see ModuleVerifier).

Ids the server makes up from the clock (``generated_ids``) are compared by order of appearance.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from control.candidates import ASSET_SUFFIXES
from engine.offline import offline
from engine.plugins import _find_node
from module_check import polyglot as pg

APP_MODULE = "check_app_harness"
NODE_RECORDER = Path(__file__).resolve().parents[1] / "engine" / "node_runner" / "http_recorder.js"


@dataclass(frozen=True)
class AppSpec:
    server: Path  # the legacy server source
    web_dir: Path  # the legacy frontend files
    modern: str  # the modern server module, e.g. modern_app.py
    static: str  # where the frontend files go in the candidate, e.g. web
    requests: list[dict[str, Any]]
    generated_ids: list[str]
    port: int
    port_env: str  # the environment variables that tell both servers their port and database
    db_env: str

    @property
    def legacy_key(self) -> str:
        return self.server.name

    @classmethod
    def from_project(cls, project: Any) -> "AppSpec | None":
        cfg = project.config.get("app")
        if not cfg:
            return None
        requests = json.loads(project.resolve(cfg["requests"]).read_text(encoding="utf-8"))
        return cls(server=project.resolve(cfg["server"]), web_dir=project.resolve(cfg["web_dir"]),
                   modern=str(cfg["modern"]), static=str(cfg.get("static", "web")).strip("/"),
                   requests=list(requests), generated_ids=list(cfg.get("generated_ids") or []),
                   port=int(cfg.get("port", 8080)), port_env=str(cfg["port_env"]), db_env=str(cfg["db_env"]))

    def assets(self) -> dict[str, str]:
        """The frontend files as candidate files: {static/rel: text}."""
        out = {}
        for path in sorted(self.web_dir.rglob("*")):
            if path.is_file() and path.suffix in ASSET_SUFFIXES:
                out[f"{self.static}/{path.relative_to(self.web_dir).as_posix()}"] = path.read_text(encoding="utf-8")
        return out


# --- the contract the server task gets -----------------------------------------------------------------


def task_contract(spec: AppSpec, entry_module: str, entrypoint: str, entry_signature: str,
                  legacy_entry: str) -> dict[str, Any]:
    routes = []
    for r in spec.requests:
        route = f"{r['method']} {r['path'].split('?')[0]}"
        if route not in routes:
            routes.append(route)
    return {
        "app": {
            "handler": "handle_request(method, path, body, db_path, web_dir) -> (status, content_type, body)",
            "serve": f"serve(port={spec.port}, db_path=None, web_dir=None)",
            "static": spec.static,
            "assets": sorted(spec.assets()),
            "routes_checked": routes,
            "engine": f"{entry_module}.{entrypoint}",
            "engine_signature": entry_signature,
            "legacy_engine": legacy_entry,
            "port": spec.port,
        },
        "required_names": ["handle_request", "serve"],
        "functions": [],
        "constants": [],
        "imported_by": {},
        "allowed_packages": [entry_module.split(".")[0]],
        "note": (
            f"Port the legacy web server to Python with the standard library only (http.server, json, sqlite3, "
            f"pathlib, mimetypes, ...). The browser frontend is copied unchanged into `{spec.static}/` next to your "
            f"module (files: {', '.join(sorted(spec.assets()))}); serve it from there and keep every API route, "
            f"status code, Content-Type header and JSON body exactly as the legacy server sends them, so the same "
            f"frontend works against the Python backend. Call the engine through `{entry_module}.{entrypoint}` "
            f"({entry_signature}) wherever the legacy server calls {legacy_entry}, with the same event dict (same "
            f"keys; a missing field is None) and the options as keyword arguments. Define "
            f"handle_request(method: str, path: str, body: bytes, db_path: str, web_dir: str) -> tuple[int, str, "
            f"bytes] for one request (path includes any query string; content type '' means no Content-Type "
            f"header), and serve(port={spec.port}, db_path=None, web_dir=None) that runs a ThreadingHTTPServer on "
            f"127.0.0.1 around it, with web_dir defaulting to the `{spec.static}` folder beside the module and "
            f"db_path to the legacy server's default (same environment variables). Add `if __name__ == "
            f"\"__main__\": serve()`. JSON bodies must serialise like JavaScript's JSON.stringify (no spaces: "
            f"separators=(',', ':'), ensure_ascii=False). For a server error answer 500 with {{\"error\": message}}."
        ),
    }


# --- recording the legacy server ---------------------------------------------------------------------


APP_CODEC = r'''
import re as _re


def _patterns(sources):
    return [_re.compile("^(?:" + s + ")$") for s in sources]


class IdMap:
    """Generated ids -> placeholders, numbered by first appearance."""

    def __init__(self, patterns):
        self.patterns = patterns
        self.forward = {}
        self.back = {}

    def canon(self, value, unordered=False):
        """With ``unordered``, a list of JSON objects holding a made-up id is compared as a set: where such an id
        sits in a sorted list depends on its digits."""
        if isinstance(value, str):
            if any(p.match(value) for p in self.patterns):
                if value not in self.forward:
                    mark = "<generated id #" + str(len(self.forward) + 1) + ">"
                    self.forward[value] = mark
                    self.back[mark] = value
                return self.forward[value]
            return value
        if isinstance(value, list):
            items = [self.canon(v, unordered) for v in value]
            if unordered and items and all(isinstance(v, dict) for v in items):
                keyed = [_json.dumps(v, sort_keys=True, default=str) for v in items]
                if any("<generated id #" in k for k in keyed):
                    return [v for _, v in sorted(zip(keyed, items), key=lambda pair: pair[0])]
            return items
        if isinstance(value, dict):
            return {k: self.canon(value[k], unordered) for k in sorted(value)}
        return value

    def rows(self, dump):
        """A dump_rows() result with made-up ids replaced, rows re-sorted."""
        if dump is None:
            return None
        return {t: {"columns": d["columns"],
                    "rows": sorted((self.canon(r) for r in d["rows"]), key=lambda r: _json.dumps(r, default=str))}
                for t, d in dump.items()}

    def uncanon(self, value):
        if isinstance(value, str):
            return self.back.get(value, value)
        if isinstance(value, list):
            return [self.uncanon(v) for v in value]
        if isinstance(value, dict):
            return {k: self.uncanon(v) for k, v in value.items()}
        return value


def substitute(value, responses):
    """"$<n>.<field>" -> that field of request n's JSON response (as sent by this server)."""
    if isinstance(value, str):
        def repl(m):
            body = responses[int(m.group(1))] if int(m.group(1)) < len(responses) else None
            return str(body[m.group(2)]) if isinstance(body, dict) and m.group(2) in body else m.group(0)
        return _re.sub(r"\$(\d+)\.(\w+)", repl, value)
    if isinstance(value, list):
        return [substitute(v, responses) for v in value]
    if isinstance(value, dict):
        return {k: substitute(v, responses) for k, v in value.items()}
    return value


def view(status, content_type, body):
    """What is compared of one response."""
    import hashlib as _hashlib
    out = {"status": int(status), "content_type": content_type or ""}
    parsed = None
    if (content_type or "").startswith("application/json"):
        try:
            parsed = _json.loads(body.decode("utf-8"))
        except Exception:
            parsed = None
    if status >= 500:
        out["body"] = {"has_error_message": isinstance(parsed, dict) and "error" in parsed}
    elif parsed is not None:
        out["body"] = {"json": parsed}
    else:
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        out["body"] = {"sha256": _hashlib.sha256(body).hexdigest(), "length": len(body),
                       "text": text if text is not None and len(text) <= 200 else None}
    return out, parsed
'''

APP_HARNESS = pg.BRIDGE_CODEC + APP_CODEC + r'''
import importlib as _importlib
import os as _os
import tempfile as _tempfile
import traceback as _traceback


class StubMiss(BaseException):
    """The modern server called the engine in a way the legacy server did not (not an Exception, so the
    code under test cannot swallow it)."""


_APP = {}


def engine_call(event, db_path, kwargs):
    """The stubbed engine entry point: answers as the legacy engine did, leaving the rows it left."""
    ids = _APP["ids"]
    expected = _APP["expected"].get(_APP["request"], [])
    n = _APP["made"]
    got = {"event": ids.canon(tag(event)), "kwargs": ids.canon(tag(dict(kwargs)))}
    if n >= len(expected) or canon(got["event"]) != canon(expected[n]["event"]) \
            or canon(got["kwargs"]) != canon(expected[n]["kwargs"]):
        _APP["miss"] = {"call": n, "got": got, "expected": expected[n] if n < len(expected) else None}
        raise StubMiss()
    _APP["made"] = n + 1
    call = expected[n]
    if call.get("rows_after") is not None:
        load_rows(db_path, ids.uncanon(call["rows_after"]))
    if "raised" in call["outcome"]:
        raise RuntimeError(call["outcome"].get("message") or call["outcome"]["raised"])
    return wire(ids.uncanon(call["outcome"].get("result")))


def _unpack_assets(assets):
    root = _tempfile.mkdtemp(prefix="check-web-")
    for rel, text in assets.items():
        target = _os.path.join(root, *rel.split("/"))
        _os.makedirs(_os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(text)
    return root


def check_app(item, db_path):
    from check_app_assets import ASSETS
    _APP.update(ids=IdMap(_patterns(item["generated_ids"])), request=0, made=0, miss=None,
                expected={int(k): v for k, v in item["engine_calls"].items()})
    try:
        handler = getattr(_importlib.import_module(item["module"]), "handle_request")
    except Exception as exc:
        return {"import_error": type(exc).__name__ + ": " + str(exc),
                "traceback": _traceback.format_exc()[-1500:]}
    web_dir = _os.path.join(_unpack_assets(ASSETS), *item["static"].split("/"))
    out, sent = [], []
    for i, spec in enumerate(item["requests"]):
        _APP.update(request=i, made=0, miss=None)
        path = substitute(spec["path"], sent)
        if "raw_body" in spec:
            body = spec["raw_body"].encode("utf-8")
        elif "body" in spec:
            body = _json.dumps(substitute(spec["body"], sent)).encode("utf-8")
        else:
            body = b""
        try:
            status, content_type, payload = handler(spec["method"], path, body, db_path, web_dir)
        except StubMiss:
            out.append({"stub_miss": _APP["miss"]})
            break
        except Exception as exc:
            out.append({"raised": type(exc).__name__ + ": " + str(exc)[:300],
                        "traceback": _traceback.format_exc()[-1500:]})
            break
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        shown, parsed = view(status, content_type, bytes(payload or b""))
        sent.append(parsed)
        engine_missing = len(_APP["expected"].get(i, [])) - _APP["made"]
        out.append({"view": _APP["ids"].canon(shown, True), "rows": _APP["ids"].rows(dump_rows(db_path)),
                    "engine_calls_missing": engine_missing})
        if int(status) >= 500:  # not compared, but it says what to fix
            out[-1]["error_message"] = bytes(payload or b"").decode("utf-8", "replace")[:300]
    return {"requests": out}
'''

_codec: dict[str, Any] = {"_json": json}
exec(compile(pg.BRIDGE_CODEC + APP_CODEC, "<check-app-codec>", "exec"), _codec)  # noqa: S102 - our own source
IdMap: Callable[..., Any] = _codec["IdMap"]
view: Callable[..., Any] = _codec["view"]
patterns: Callable[..., Any] = _codec["_patterns"]


@dataclass
class AppRecording:
    """What the legacy server did on the request script, in the canonical form both sides compare."""

    requests: list[dict[str, Any]] = field(default_factory=list)  # the script, as sent
    expected: list[dict[str, Any]] = field(default_factory=list)  # per request: {"view", "rows"}
    engine_calls: dict[int, list[dict[str, Any]]] = field(default_factory=dict)  # per request
    entries: list[dict[str, Any]] = field(default_factory=list)  # engine calls, for the entry task's check

    def item(self, spec: AppSpec, module: str) -> dict[str, Any]:
        return {"module": module, "requests": self.requests, "generated_ids": spec.generated_ids, "static": spec.static,
                "engine_calls": {str(k): v for k, v in self.engine_calls.items()}}


def record(spec: AppSpec, baseline: Path, code_dir: Path, work_dir: Path, codebase: pg.LegacyCodebase,
           module_of: dict[str, str], entry_module: str, entrypoint: str, timeout_seconds: int = 120) -> AppRecording:
    work_dir.mkdir(parents=True, exist_ok=True)
    db_path = work_dir / "app_reference.db"
    shutil.copyfile(baseline, db_path)
    payload = {"server": str(spec.server), "code_dir": str(code_dir), "db_path": str(db_path),
               "requests": spec.requests, "snapshot_dir": str(work_dir / "snapshots"),
               "out": str(work_dir / "app_recording.json")}
    (work_dir / "app_payload.json").write_text(json.dumps(payload), encoding="utf-8")
    proc = subprocess.run(offline([_find_node() or "node", str(NODE_RECORDER), str(work_dir / "app_payload.json")], local=True),
                          capture_output=True, text=True, timeout=timeout_seconds, env={**os.environ})
    if proc.returncode != 0:
        raise RuntimeError(f"Recording the legacy web server failed: {(proc.stderr or proc.stdout)[-1500:]}")
    raw = json.loads((work_dir / "app_recording.json").read_text(encoding="utf-8"))
    return build(raw, spec, codebase, module_of, entry_module, entrypoint)


def build(raw: dict[str, Any], spec: AppSpec, codebase: pg.LegacyCodebase, module_of: dict[str, str],
          entry_module: str, entrypoint: str) -> AppRecording:
    ids = IdMap(patterns(spec.generated_ids))
    rec = AppRecording(requests=spec.requests)
    calls = raw.get("calls") or []
    roots = [c for c in calls if c.get("parent") is None and c["file"] == codebase.entry_rel and "outcome" in c]

    def rows(path: str | None) -> dict[str, Any] | None:
        return pg.dump_rows(path) if path and Path(path).exists() else None

    # The engine calls again, as entry-point checks with their recorded neighbours.
    events = [pg.wire(pg.normalize(c["args"][0])) for c in roots]
    engine = pg.BridgeRecording.build({"calls": calls}, codebase, module_of, events, entry_module, entrypoint)
    for item, root in zip(engine.entries, roots):
        options = pg.normalize(root["args"][2]) if len(root["args"]) > 2 else None
        item["kwargs"] = _kwargs(options)
        item["case_index"] = None
        item["label"] = "a call the web server makes"
        rec.entries.append(item)

    for resp in raw["responses"]:
        i = resp["index"]
        lo, hi = resp["calls"]
        for c in calls[lo:hi]:
            if c in roots:
                outcome = pg.normalize_outcome(c["outcome"])
                options = pg.normalize(c["args"][2]) if len(c["args"]) > 2 else None
                rec.engine_calls.setdefault(i, []).append({
                    "event": ids.canon(pg.normalize(c["args"][0])),
                    "kwargs": ids.canon(pg.tag(pg.wire(_kwargs_tagged(options)))),
                    "outcome": ids.canon(outcome),
                    "rows_after": ids.rows(rows((c.get("state") or {}).get("after"))),
                    "legacy": f"{PurePosixPath(c['file']).stem}.{c['function']}",
                })
        shown, _ = view(resp["status"], resp["content_type"], base64.b64decode(resp["body_b64"]))
        rec.expected.append({"view": ids.canon(shown, True), "rows": ids.rows(rows(resp["rows_path"])),
                             "sent": {"method": resp["method"], "path": resp["path"], "body": resp["sent_body"]}})
    return rec


def _kwargs(options: Any) -> dict[str, Any]:
    """Recorded legacy options (a tagged dict) -> {python keyword: canonical value}."""
    if isinstance(options, dict) and "__dict__" in options:
        return {pg.python_name(k): v for k, v in options["__dict__"]}
    return {}


def _kwargs_tagged(options: Any) -> Any:
    return {"__dict__": sorted(_kwargs(options).items())}


def assets_module(spec: AppSpec) -> str:
    return f"ASSETS = {spec.assets()!r}\n"


def first_json_diff(want: Any, got: Any, where: str = "") -> tuple[str, Any, Any] | None:
    """(path, legacy value, modern value) of the first place two JSON values differ."""
    if isinstance(want, dict) and isinstance(got, dict):
        for k in sorted(set(want) | set(got)):
            if k not in got:
                return f"{where}.{k}", want[k], "<missing>"
            if k not in want:
                return f"{where}.{k}", "<missing>", got[k]
            d = first_json_diff(want[k], got[k], f"{where}.{k}")
            if d:
                return d
        return None
    if isinstance(want, list) and isinstance(got, list):
        for n, (w, g) in enumerate(zip(want, got)):
            d = first_json_diff(w, g, f"{where}[{n}]")
            if d:
                return d
        if len(want) != len(got):
            return f"{where} (length)", len(want), len(got)
        return None
    if want != got or type(want) is not type(got) and not (isinstance(want, (int, float)) and isinstance(got, (int, float))):
        return where or "<body>", want, got
    return None
