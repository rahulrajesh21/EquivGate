"""Drives a run the way River Pilot does: through the API, while the run's job waits for code."""

from __future__ import annotations

import threading
import time

from fastapi.testclient import TestClient

from auth.jwt_tokens import mint_persona_token
from control.jobs import build_job_handlers
from control.runs import RunStore
from control.worker import Worker

ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}


def start(client: TestClient) -> str:
    res = client.post("/api/runs/start", json={"mode": "SHADOW", "generator": "external"}, headers=ENGINEER)
    assert res.status_code == 200, res.text
    return res.json()["run_id"]


def generator_headers(client: TestClient, run_id: str) -> dict[str, str]:
    res = client.post(f"/api/runs/{run_id}/generator-token", json={}, headers=ENGINEER)
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def work_in_background() -> threading.Thread:
    """One worker with the server's own job handlers takes the next job."""
    thread = threading.Thread(target=Worker(build_job_handlers()).run_once, daemon=True)
    thread.start()
    return thread


def wait_for(run_id: str, state: str, timeout: float = 60) -> None:
    deadline = time.monotonic() + timeout
    while RunStore().get(run_id)["state"] != state:
        assert time.monotonic() < deadline, RunStore().get(run_id)
        time.sleep(0.05)


def submit(client: TestClient, run_id: str, gen: dict[str, str], files: dict[str, str], state: str) -> str:
    """Wait until the run is in ``state`` (GENERATING or VERIFYING), send the final code and return where it ends up."""
    job = work_in_background()
    wait_for(run_id, state)
    res = client.post(f"/api/runs/{run_id}/candidates", json={"files": files}, headers=gen)
    assert res.status_code == 200, res.text
    job.join(timeout=120)
    return RunStore().get(run_id)["state"]


def approve(client: TestClient, run_id: str, rule_id: str) -> None:
    res = client.post("/api/compliance/ruling", json={"run_id": run_id, "rule_id": rule_id, "rationale": "x"}, headers=OFFICER)
    assert res.status_code == 200, res.text
