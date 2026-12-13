import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agno.agent import Agent
from agno.run.base import RunStatus

from agno_core import agents
from agno_core.agents import get_tokenharbor_model, model_slot


def _completion(text: str) -> bytes:
    return json.dumps({
        "id": "chatcmpl-test", "object": "chat.completion", "created": 0, "model": "test-model",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }).encode()


def _provider(rate_limited_calls: int):
    """A local OpenAI-compatible endpoint that answers 429 for the first calls, then a reply."""
    seen = {"calls": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            seen["calls"] += 1
            limited = seen["calls"] <= rate_limited_calls
            body = json.dumps({"error": {"message": "Too many requests"}}).encode() if limited else _completion("ok")
            self.send_response(429 if limited else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


def _model_against(server, monkeypatch, retries: str):
    monkeypatch.delenv("TOKENHARBOR_BASE_URL", raising=False)
    monkeypatch.delenv("TOKENHARBOR_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("MODEL_ID", "test-model")
    monkeypatch.setenv("EQUIVGATE_MODEL_RETRIES", retries)
    monkeypatch.setenv("EQUIVGATE_MODEL_RETRY_DELAY", "1")
    model = get_tokenharbor_model()
    model.max_retries = 0  # leave the retrying to EquivGate's own setting, so the call count is exact
    return model


def test_a_rate_limited_call_is_retried_until_it_succeeds(monkeypatch):
    server, seen = _provider(rate_limited_calls=2)
    try:
        run = Agent(model=_model_against(server, monkeypatch, "3"), telemetry=False).run("hello")
    finally:
        server.shutdown()
    assert run.status == RunStatus.completed
    assert run.content == "ok"
    assert seen["calls"] == 3


def test_without_retries_a_rate_limit_fails_the_run(monkeypatch):
    server, seen = _provider(rate_limited_calls=1)
    try:
        run = Agent(model=_model_against(server, monkeypatch, "0"), telemetry=False).run("hello")
    finally:
        server.shutdown()
    assert run.status == RunStatus.error
    assert seen["calls"] == 1


def test_model_slot_caps_calls_in_flight(monkeypatch):
    monkeypatch.setenv("EQUIVGATE_MODEL_CONCURRENCY", "2")
    monkeypatch.setattr(agents, "_SLOTS", None)
    lock, state = threading.Lock(), {"now": 0, "peak": 0}

    def call():
        with model_slot():
            with lock:
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
            time.sleep(0.05)
            with lock:
                state["now"] -= 1

    threads = [threading.Thread(target=call) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert state["peak"] == 2


def test_model_slot_is_unlimited_when_unset(monkeypatch):
    monkeypatch.delenv("EQUIVGATE_MODEL_CONCURRENCY", raising=False)
    with model_slot(), model_slot(), model_slot():
        pass
