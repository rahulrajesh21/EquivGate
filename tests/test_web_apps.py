"""The legacy and the modernized web app of a checked folder, opened by a person."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control import checks, web_apps
from engine.plugins import _find_node
from engine.project import ROOT_DIR, Project, load_project
from tests.fakes import ENGINE_15D
from tests.test_checks_api import ENGINEER, client, finished, judged  # noqa: F401

needs_node = pytest.mark.skipif(_find_node() is None, reason="node is needed for the old server")
SERVER = "modern_notion_app.py"


@pytest.fixture()
def project() -> Project:
    found = load_project(ROOT_DIR / "plugins/notion_workspace/project.yaml")
    if not found.baseline_path.is_file():
        found.seed()
    return found


def read(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=10) as got:
        return got.read()


@pytest.fixture(autouse=True)
def nothing_left_running():
    yield
    web_apps.stop_all()


def test_each_project_with_a_web_app_can_be_opened() -> None:
    for name, port in (("timeoff", "TIMEOFF_PORT"), ("notion_workspace", "NOTION_PORT")):
        spec = web_apps.AppSpec.of(load_project(ROOT_DIR / "plugins" / name / "project.yaml"))
        assert spec and spec.port_env == port and spec.server.is_file()


@needs_node
def test_both_apps_run_until_they_are_stopped(client: TestClient, project: Project, tmp_path: Path,  # noqa: F811
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    for rel, text in ENGINE_15D.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    monkeypatch.setattr(checks.fc, "check_folder", lambda *_, **__: judged("PASS", entry="modern_notion_engine.py:execute_modern_notion_action")["result"])
    path = f"/api/checks/{finished(client, {'folder': str(tmp_path), 'project': project.id})['check_id']}/apps"

    def ask(to: str = path) -> dict:
        response = client.post(to, headers=ENGINEER)
        assert response.status_code == 200, response.text
        return response.json()["running"]

    assert client.post(path).status_code == 401
    assert client.get(path, headers=ENGINEER).json() == {"available": True, "running": None}
    first = ask()
    states = [json.loads(read(f"{first[side]}/api/workspace")) for side in ("legacy", "modernized")]
    assert states[0]["pages"] and len(states[0]["pages"]) == len(states[1]["pages"])
    assert b"Acme Workspace" in read(first["legacy"]) and b"Acme Workspace" in read(first["modernized"])
    assert ask() == first == client.get(path, headers=ENGINEER).json()["running"]

    (tmp_path / "web" / "index.html").write_text("<title>newer</title>", encoding="utf-8")
    second = ask()
    assert second["code_sha256"] != first["code_sha256"] and b"newer" in read(second["modernized"])
    for gone in (first, second):
        if gone is second:
            assert ask(f"{path}/stop") is None
        for side in ("legacy", "modernized"):
            with pytest.raises(OSError):
                read(gone[side])

    (tmp_path / SERVER).write_text("import not_there\n" + ENGINE_15D[SERVER], encoding="utf-8")
    refused = client.post(path, headers=ENGINEER)
    assert refused.status_code == 409 and "not_there" in refused.json()["detail"]
    assert client.get(path, headers=ENGINEER).json()["running"] is None


@needs_node
def test_only_a_few_pairs_run_at_once(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web_apps, "MAX_PAIRS", 1)
    spec = web_apps.AppSpec.of(project)
    for folder in ("/a", "/b"):
        web_apps.start(folder, project, spec, ENGINE_15D, SERVER, "same")
    assert web_apps.links("/a") is None and web_apps.links("/b")
