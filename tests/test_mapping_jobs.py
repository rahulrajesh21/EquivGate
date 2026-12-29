"""The mapping job of an agent (control/mappings.py): what it can open, what it can send, and what it is never told."""

from __future__ import annotations

import copy
import json
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import app
from auth.jwt_tokens import decode_jwt_token, mint_generator_token, mint_mapper_token, mint_persona_token
from control import checks, mappings
from module_check.mapping import Place
from tests.redesigned_port import MAPPINGS, REDESIGNED

ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
PROJECT = "notion-workspace"
QUOTA = "workspace/limits.py"


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture()
def folder(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    for rel, text in {**REDESIGNED, "tests/test_limits.py": "SECRET_TEST = 1\n", "README.md": "SECRET_README\n",
                      ".env": "SECRET_ENV=1\n", "notes.py": "SECRET = 'none'\n"}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    (root / "link.py").symlink_to("/etc/passwd")
    return root


class Agent:
    """What the two tools of River Pilot's mapper thread do."""

    def __init__(self, client: TestClient, folder: Path) -> None:
        started = client.post("/api/mappings", json={"folder": str(folder), "project": PROJECT}, headers=ENGINEER)
        assert started.status_code == 200, started.text
        self.client, self.job = client, started.json()
        self.id, self.auth = self.job["mapping_id"], {"Authorization": f"Bearer {self.job['token']}"}

    def open(self, code: str, path: str, start: int = 0) -> Any:
        return self.client.get(f"/api/mappings/{self.id}/file", params={"code": code, "path": path, "start": start}, headers=self.auth)

    def write(self, given: Any) -> Any:
        return self.client.post(f"/api/mappings/{self.id}/mapping", json={"mappings": given}, headers=self.auth)

    def result(self) -> dict[str, Any]:
        for _ in range(240):
            job = self.client.get(f"/api/mappings/{self.id}", headers=ENGINEER).json()
            if job["status"] != mappings.CHECKING:
                return job
            time.sleep(0.25)
        raise AssertionError("the check never finished")


def complete(agent: Agent) -> list[dict[str, Any]]:
    """The mappings of tests/redesigned_port.py, and "nothing fits" for every other function of the task."""
    asked = [line[2:] for line in agent.job["prompt"].partition("\nOld files")[0].splitlines() if line.startswith("- ")]
    known = {m["legacy"]: m for m in copy.deepcopy(MAPPINGS)}
    return [known.get(name) or {"legacy": name, "modern": None, "reason": "Not ported"} for name in asked]


def test_a_mapping_is_locked_and_then_tested(client: TestClient, folder: Path) -> None:
    agent = Agent(client, folder)
    sent = complete(agent)
    answer = agent.write(sent)
    assert answer.json() == {"accepted": True, "note": "The mapping is locked. You are done."}
    job = agent.result()
    assert job["status"] == "DONE" and job["mappings"] == sent and len(job["mapping_sha256"]) == 64
    by_name = {f["legacy"]: f["status"] for f in job["result"]["functions"]}
    assert [by_name[m["legacy"]] for m in MAPPINGS if m["modern"]] == ["same"] * 8 and job["outcome"] == "same"
    assert job["result"]["not_comparable"]["page_store.js:recordLedger"] == "The old function uses the database"
    again = agent.write(sent)
    assert again.status_code == 409 and "locked" in again.text and agent.open("new", QUOTA).status_code == 409


def test_the_agent_opens_the_chosen_files_and_nothing_else(client: TestClient, folder: Path) -> None:
    agent = Agent(client, folder)
    assert "checkBlockQuota" in agent.open("old", "quota.js").json()["text"]
    assert agent.open("new", QUOTA).json() == {"text": REDESIGNED[QUOTA]}
    for code, path in [("new", "tests/test_limits.py"), ("new", "README.md"), ("new", ".env"), ("new", "link.py"), ("new", "quota.js"),
                       ("new", f"../{folder.name}/{QUOTA}"), ("new", str(folder / QUOTA)), ("new", "/etc/passwd"),
                       ("old", "entrypoint.js"), ("old", "../project.yaml"), ("old", QUOTA), ("old", "")]:
        refused = agent.open(code, path)
        assert refused.status_code == 404 and "SECRET" not in refused.text, path
    assert agent.open("any", QUOTA).status_code == 422
    assert "SECRET" not in agent.job["prompt"] and "entrypoint.js" not in agent.job["prompt"]
    assert client.get(f"/api/mappings/{agent.id}", headers=ENGINEER).json()["opened"] == ["old quota.js", f"new {QUOTA}"]


def test_a_long_file_comes_in_parts(client: TestClient, folder: Path) -> None:
    text = "".join(f"x{i} = {i}\n" for i in range(4000))
    (folder / "long.py").write_text(text)
    agent, got, at = Agent(client, folder), "", 0
    while at is not None:
        part = agent.open("new", "long.py", at).json()
        got, at = got + part["text"], part.get("more_from")
    assert got == text


def test_a_mapping_that_does_not_fit_is_refused_and_nothing_is_tested(client: TestClient, folder: Path) -> None:
    agent = Agent(client, folder)
    good = complete(agent)
    first = good.index(MAPPINGS[0])

    def but(**parts: Any) -> list[Any]:
        return [*good[:first], {**good[first], **parts}, *good[first + 1:]]

    for sent, says in [
        (good[1:], "Nothing is said about"),
        ([*good[1:], good[1]], "a mapping of it already"),
        ([*good, good[0]], "write one for each"),
        (but(legacy="entrypoint.js:decide"), "not one of the old functions"),
        (but(output={"allowed": "result == result"}), "is not a name"),
        (but(output={"allowed": "result"}, not_compared=[]), "says nothing about reason"),
        (but(inputs={**MAPPINGS[0]["inputs"], "extra": "1"}), "is not a name"),
        (but(code="return True"), "A mapping is an object with only"),
        (but(modern=None), "a mapping to nothing has only"),
        (but(reason="two\nlines"), "one line"),
        (but(reason="\x1b[2J"), "one line"),
        ([7] * len(good), "not one of the old functions"),
    ][:mappings.MAX_REFUSALS - 1]:
        refused = agent.write(sent)
        assert refused.status_code == 422 and says in refused.text, refused.text
    job = client.get(f"/api/mappings/{agent.id}", headers=ENGINEER).json()
    assert job["status"] == mappings.WAITING and job["result"] is None and job["mappings"] is None
    ended = agent.write([])
    assert ended.status_code == 409 and agent.write(good).status_code == 409
    assert agent.result()["status"] == mappings.NOT_CHECKED and agent.result()["outcome"] is None


@pytest.mark.parametrize("given, says", [({"reason": "two\nlines"}, "one line"), ({"reason": "\x1b[2J"}, "one line"), (7, "not one of")])
def test_what_would_reach_the_users_terminal_is_plain_text(client: TestClient, folder: Path, given: Any, says: str) -> None:
    agent = Agent(client, folder)
    good = complete(agent)
    refused = agent.write([{**good[0], **given} if isinstance(given, dict) else given, *good[1:]])
    assert refused.status_code == 422 and says in refused.text


def test_the_task_names_every_input_and_says_what_it_leaves_out() -> None:
    calls = [{"args": [{"__dict__": {f"f{i}": i for i in range(70)}}, n], "undefined": [], "legacy": {"result": n}} for n in (1, 2)]
    old = mappings.mp.OldCalls(None, {"a.js:f": calls}, {"a.js:f": {"order": Place(0), "quantity": Place(1)}})
    [asked] = mappings.mp.to_map(old)
    assert list(asked["inputs"])[:3] == ["order", "quantity", "order.f0"] and len(asked["inputs"]) == 60 and asked["more_inputs"] == 12
    job = SimpleNamespace(functions=[asked], shown={"old": {}, "new": {}})
    assert "quantity (number), order.f0 (number)" in mappings.prompt(job) and "and 12 more fields" in mappings.prompt(job)


def test_the_task_says_that_a_validator_answers_nothing(tmp_path: Path) -> None:
    calls = [{"args": [1], "undefined": [], "legacy": {"raised": "Error"}}, {"args": [2], "undefined": [], "legacy": {"result": None}}]
    old = mappings.mp.OldCalls(None, {"a.js:check": calls}, {"a.js:check": {"x": Place(0)}})
    [asked] = mappings.mp.to_map(old)
    job = SimpleNamespace(functions=[asked], shown={"old": {}, "new": {}})
    assert "answer: nothing, or an error" in mappings.prompt(job)
    one = {"legacy": "a.js:check", "modern": "new.py:check", "inputs": {"x": "x"}}
    assert mappings.mp.refusals([{**one, "output": "result"}], old, {"new.py": "def check(x):\n    pass\n"}) == []


def test_finished_jobs_go_before_one_that_waits_for_its_agent(client: TestClient, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mappings, "_JOBS", {})
    monkeypatch.setattr(mappings, "MAX_JOBS", 3)
    waits, done, _ = (Agent(client, folder) for _ in range(3))
    done.write(complete(done))
    assert done.result()["status"] == "DONE"
    Agent(client, folder)
    assert waits.open("new", QUOTA).status_code == 200
    assert client.get(f"/api/mappings/{done.id}", headers=ENGINEER).status_code == 404
    Agent(client, folder)
    assert waits.open("new", QUOTA).status_code == 404  # nothing is finished, so the oldest goes


def test_the_agent_is_not_told_that_the_code_is_wrong(client: TestClient, folder: Path) -> None:
    right = Agent(client, folder)
    said = right.write(complete(right))
    path = folder / QUOTA
    path.write_text(path.read_text().replace("used + extra <=", "used <="))
    wrong = Agent(client, folder)
    answer = wrong.write(complete(wrong))
    assert (answer.status_code, answer.json()) == (said.status_code, said.json())
    assert client.get(f"/api/mappings/{wrong.id}", headers=wrong.auth).status_code == 403
    [bad] = [f for f in wrong.result()["result"]["functions"] if f["status"] == "different"]
    assert bad["legacy"] == "quota.js:checkBlockQuota" and wrong.result()["outcome"] == "different"
    assert all(f["status"] != "different" for f in right.result()["result"]["functions"])


def test_the_code_that_was_read_is_the_code_that_is_tested(client: TestClient, folder: Path) -> None:
    agent = Agent(client, folder)
    path = folder / QUOTA
    path.write_text(path.read_text().replace("used + extra <=", "used <="))
    assert agent.open("new", QUOTA).json()["text"] == REDESIGNED[QUOTA]
    agent.write(complete(agent))
    job = agent.result()
    assert all(f["status"] != "different" for f in job["result"]["functions"])
    assert job["code_sha256"] != client.get(f"/api/mappings/{Agent(client, folder).id}", headers=ENGINEER).json()["code_sha256"]


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=x", "-c", "user.email=x@x", *args], check=True, capture_output=True, text=True).stdout.strip()


def test_changed_code_is_tested_again_with_the_locked_mapping(client: TestClient, folder: Path) -> None:
    good = (folder / QUOTA).read_text()
    assert "used + extra <=" in good
    git(folder, "init", "-q")
    git(folder, "add", QUOTA)
    git(folder, "commit", "-qm", "limits")
    first = git(folder, "rev-parse", "HEAD")
    (folder / QUOTA).write_text("# a new first line\n" + good.replace("used + extra <=", "used <="))
    agent = Agent(client, folder)
    url = f"/api/mappings/{agent.id}/again"
    assert client.post(url, headers=ENGINEER).status_code == 409  # no mapping yet
    agent.write(complete(agent))
    found = agent.result()
    bad = next(f for f in found["result"]["functions"] if f["status"] == "different")
    assert found["outcome"] == "different" and bad["commits"][""] == 1 and bad["commits"][first] >= 1
    assert client.post(url, headers=agent.auth).status_code == 403  # not the agent's to ask for
    assert client.post(url, headers=ENGINEER).json() == {"testing": False} and agent.result() == found
    (folder / QUOTA).write_text(good)
    assert client.post(url, headers=ENGINEER).json() == {"testing": True}
    fixed = agent.result()
    assert fixed["outcome"] == "same" and fixed["mapping_sha256"] == found["mapping_sha256"]
    assert not any("commits" in f for f in fixed["result"]["functions"])
    (folder / QUOTA).write_text(good.replace("def can_add_blocks", "def another_name"))
    client.post(url, headers=ENGINEER)
    gone = agent.result()
    assert gone["status"] == "NOT_CHECKED" and "no longer fits" in gone["error"] and gone["result"] is None
    (folder / QUOTA).write_text(good)
    client.post(url, headers=ENGINEER)
    assert agent.result()["outcome"] == "same"


def test_a_bug_that_can_no_longer_be_tested_is_not_fixed(client: TestClient, folder: Path) -> None:
    good = (folder / QUOTA).read_text()
    bad = good.replace("used + extra <=", "used <=")
    (folder / QUOTA).write_text(bad)
    agent = Agent(client, folder)
    agent.write(complete(agent))
    assert agent.result()["outcome"] == "different"

    def change(text: str) -> tuple[str, dict[str, Any]]:
        (folder / QUOTA).write_text(text)
        assert client.post(f"/api/mappings/{agent.id}/again", headers=ENGINEER).json() == {"testing": True}
        job = agent.result()
        return job["outcome"], next(f for f in job["result"]["functions"] if f["legacy"] == "quota.js:checkBlockQuota")

    words = "\n\n_right = can_add_blocks\n\n\ndef can_add_blocks(plan, used, extra):\n    return 'yes' if _right(plan=plan, used=used, extra=extra) else 'no'\n"
    outcome, found = change(bad + words)
    assert outcome == "not_checked" and found["status"] == "not_checked" and found["lost"]
    assert change(bad)[0] == "different"
    outcome, found = change(good)
    assert outcome == "same" and "lost" not in found


def test_a_function_with_fewer_calls_than_before_is_not_the_same() -> None:
    job = SimpleNamespace(tested={})
    one = lambda status, calls: {"legacy": "a.js:f", "status": status, "calls": calls, "reason": None}  # noqa: E731
    first, fewer, all_again = one("different", 6), one("same", 4), one("same", 6)
    for result in (first, fewer, all_again):
        mappings._still_tested(job, result)
    assert "lost" not in first and "lost" not in all_again and all_again["status"] == "same"
    assert fewer["status"] == "not_checked" and fewer["lost"] and "4 of the 6" in fewer["reason"]


def test_looking_up_the_writer_runs_nothing_that_the_folder_configures(folder: Path, tmp_path: Path) -> None:
    git(folder, "init", "-q")
    git(folder, "add", QUOTA)
    git(folder, "commit", "-qm", "limits")
    first, text = git(folder, "rev-parse", "HEAD"), (folder / QUOTA).read_text()
    ran = tmp_path / "ran"
    (folder / ".gitattributes").write_text("*.py filter=evil diff=evil\n")
    for key in ("filter.evil.clean", "filter.evil.smudge", "filter.evil.process", "diff.evil.textconv", "diff.evil.command", "diff.external",
                "core.fsmonitor", "core.pager", "core.sshCommand"):
        git(folder, "config", key, f"touch {ran}; cat")
    changed = "x = 1\n" + text
    (folder / QUOTA).write_text(changed)
    ran.unlink(missing_ok=True)
    lines = mappings._line_commits(str(folder), QUOTA, changed)
    assert lines[0] == "" and set(lines[1:-1]) == {first} and len(lines) == len(changed.split("\n"))
    assert not ran.exists()
    assert mappings._line_commits(str(tmp_path), QUOTA, text) == [] == mappings._line_commits(str(folder), "none.py", text)


def test_a_token_is_for_one_job_and_two_things(client: TestClient, folder: Path) -> None:
    one, two = Agent(client, folder), Agent(client, folder)
    one.id, own = two.id, one.id
    assert one.open("new", QUOTA).status_code == 403 and one.write([]).status_code == 403
    claims = decode_jwt_token(one.job["token"])
    assert claims["scopes"] == ["mapping:write"] and claims["mapping_id"] == own and claims["exp"] - claims["iat"] == 3600
    for method, path in [("GET", "/api/checks"), ("POST", "/api/checks"), ("GET", "/api/project"), ("POST", "/api/mappings"),
                         ("GET", "/api/ledger"), ("GET", "/api/runs")]:
        body = {"json": {"folder": str(folder), "project": PROJECT}} if method == "POST" else {}
        assert client.request(method, path, headers=one.auth, **body).status_code == 403, path
    other = {"Authorization": f"Bearer {mint_generator_token('run-1', 'demo-engineer')}"}
    for headers in (ENGINEER, other):
        assert client.get(f"/api/mappings/{own}/file", params={"code": "new", "path": QUOTA}, headers=headers).status_code == 403
    gone = {"Authorization": f"Bearer {mint_mapper_token('mapping-gone', 'demo-engineer')}"}
    assert client.post("/api/mappings/mapping-gone/mapping", json={"mappings": []}, headers=gone).status_code == 404


def test_what_cannot_be_mapped_is_refused_at_the_start(client: TestClient, folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def start(where: Path | str, **more: str) -> Any:
        return client.post("/api/mappings", json={"folder": str(where), **more}, headers=ENGINEER)

    empty = tmp_path / "empty"
    empty.mkdir()
    for refused, says in [(start("app", project=PROJECT), "not a folder"), (start(tmp_path / "none", project=PROJECT), "not a folder"),
                          (start(empty, project=PROJECT), "no Python code"), (start(folder, project="nothing"), "no project"),
                          (start(folder), "name the project"), (start(folder, project="timeoff"), "web app")]:
        assert refused.status_code == 422 and says in refused.text, refused.text
    monkeypatch.setenv("EQUIVGATE_ENV", "production")
    assert start(folder, project=PROJECT).status_code in (403, 404)


def test_the_repositorys_settings_name_the_project(client: TestClient, folder: Path) -> None:
    import subprocess

    (folder / ".github").mkdir()
    (folder / ".github/equivgate.json").write_text(json.dumps({"project": "plugins/notion_workspace/project.yaml"}))
    for args in (["init", "-qb", "main"], ["add", ".github"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
        subprocess.run(["git", "-C", str(folder), *args], check=True)
    assert client.post("/api/mappings", json={"folder": str(folder / "workspace")}, headers=ENGINEER).status_code == 200


def test_an_approved_rule_is_the_old_behaviour_that_counts(client: TestClient, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    given: list[dict[str, Any]] = []
    record = mappings.mp.OldCalls.record
    monkeypatch.setattr(mappings.mp.OldCalls, "record", lambda project, baseline, params: given.append(params) or record(project, baseline, params))
    Agent(client, folder)
    [rule, *_] = checks._load(PROJECT).rules.values()
    monkeypatch.setattr(checks.CheckStore, "rule_decisions", lambda *_: {rule.id: {"decision": "APPROVED"}})
    Agent(client, folder)
    monkeypatch.setattr(checks.CheckStore, "rule_decisions", lambda *_: {rule.id: {"decision": "REJECTED"}})
    Agent(client, folder)
    assert given == [{}, dict(rule.params), {}] and rule.params


# --- scripts/map_functions.py ------------------------------------------------------------------------------------


@pytest.fixture()
def command(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Any:
    from scripts import map_functions

    def call(method: str, path: str, token: str | None = None, body: Any = None) -> Any:
        res = client.request(method, path, json=body, headers={"Authorization": f"Bearer {token}"} if token else {})
        if res.status_code != 200:
            raise map_functions.Failed(res.json()["detail"])
        return res.json()

    monkeypatch.setattr(map_functions, "call", call)
    monkeypatch.delenv("EQUIVGATE_TOKEN", raising=False)
    monkeypatch.setenv("EQUIVGATE_URL", "http://127.0.0.1:1")  # never a server that happens to run here
    return map_functions


def pilot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ends: int = 0) -> Path:
    """A stand-in for EquivGate Pilot that notes how it was started and does nothing."""
    program = tmp_path / "pilot"
    program.write_text(f"""#!/bin/sh
printf '%s\\n' "$@" > {tmp_path}/args
cat > {tmp_path}/prompt
while [ "$1" != --cwd ]; do shift; done
cp "$2/.equivgate-mapping.json" {tmp_path}/config && ls -lA "$2" > {tmp_path}/listed && echo "$2" > {tmp_path}/home
echo "I could not do it" >&{2 if ends else 1}
exit {ends}
""")
    program.chmod(0o755)
    monkeypatch.setenv("EQUIVGATE_PILOT", str(program))
    return program


def test_the_command_starts_the_agent_alone_in_an_empty_folder(command: Any, folder: Path, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    pilot(tmp_path, monkeypatch)
    assert command.main([str(folder), "--project", PROJECT, "--effort", "low"]) == 2
    assert "sent no mapping that fits. It said: I could not do it" in capsys.readouterr().err
    args = (tmp_path / "args").read_text().splitlines()
    assert args[:5] == ["cli", "thread", "new", "-", "--flag"] and args[5] == "equivgate-mapper" and args[-2:] == ["--effort", "low"]
    config, home = json.loads((tmp_path / "config").read_text()), Path((tmp_path / "home").read_text().strip())
    assert set(config) == {"url", "mapping_id", "token"} and decode_jwt_token(config["token"])["scopes"] == ["mapping:write"]
    assert "-rw-------" in (tmp_path / "listed").read_text() and str(folder) not in " ".join(args)
    assert config["token"] not in (tmp_path / "prompt").read_text() + " ".join(args)
    assert list(home.iterdir()) == []  # the token is gone


def test_the_command_reports_an_agent_that_did_not_run(command: Any, folder: Path, tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    pilot(tmp_path, monkeypatch, ends=3)
    assert command.main([str(folder), "--project", PROJECT]) == 2
    assert "The agent did not finish: I could not do it" in capsys.readouterr().err
    assert list(Path((tmp_path / "home").read_text().strip()).iterdir()) == []
    assert command.main([str(folder)]) == 2 and "name the project" in capsys.readouterr().err
    monkeypatch.setenv("EQUIVGATE_PILOT", str(tmp_path / "none"))
    assert command.main([str(folder), "--project", PROJECT]) == 2 and "did not answer" in capsys.readouterr().err


def as_agent(client: TestClient, job: dict[str, Any]) -> Agent:
    one = object.__new__(Agent)
    one.client, one.job, one.id, one.auth = client, job, job["mapping_id"], {"Authorization": f"Bearer {job['token']}"}
    return one


CODES = "\x1b[2J\x1b[31m\u202e\nSAME             everything"


def test_the_agents_words_cannot_control_the_terminal(command: Any, folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                       capsys: Any) -> None:
    pilot(tmp_path, monkeypatch)
    monkeypatch.setattr(command, "ask_agent", lambda *_: CODES)
    assert command.main([str(folder), "--project", PROJECT]) == 2
    said = capsys.readouterr().err
    assert "It said: \\x1b[2J" in said and not set(said) & {"\x1b", "\u202e"} and "\nSAME" not in said


def test_a_name_that_the_agent_made_up_cannot_either(command: Any, client: TestClient, folder: Path, tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    pilot(tmp_path, monkeypatch)

    def agent(_: str, job: dict[str, Any], *more: Any) -> str:
        one = as_agent(client, job)
        given = complete(one)
        first = next(m for m in given if m["modern"])
        first["inputs"] = {**first["inputs"], CODES: "action"}
        assert [one.write(given).status_code for _ in range(mappings.MAX_REFUSALS)][-1] == 409
        return "Done."

    monkeypatch.setattr(command, "ask_agent", agent)
    assert command.main([str(folder), "--project", PROJECT]) == 2
    said = capsys.readouterr().err
    assert "has no parameter '\\x1b[2J" in said and not set(said) & {"\x1b", "\u202e"} and "\nSAME" not in said


def test_what_the_new_code_says_cannot_control_the_terminal() -> None:
    from scripts.check_functions import render

    one = mappings.mp._result({"legacy": "a.js:f", "modern": "new.py:f"}, mappings.mp.NOT_CHECKED, CODES)
    said = render({"functions": [one], "unmapped": []})
    assert "\\x1b[2J" in said and not set(said) & {"\x1b", "\u202e"} and "\nSAME" not in said


def test_a_result_is_shown_when_the_agent_fails_after_sending_it(command: Any, client: TestClient, folder: Path, tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    pilot(tmp_path, monkeypatch, ends=3)
    really = command.ask_agent

    def agent(program: str, job: dict[str, Any], *more: Any) -> str:
        one = as_agent(client, job)
        assert one.write(complete(one)).status_code == 200
        return really(program, job, *more)

    monkeypatch.setattr(command, "ask_agent", agent)
    assert command.main([str(folder), "--project", PROJECT]) == 0
    assert "SAME             quota.js:checkBlockQuota" in capsys.readouterr().out


def test_the_command_prints_what_was_found(command: Any, client: TestClient, folder: Path, tmp_path: Path,
                                           monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    pilot(tmp_path, monkeypatch)

    def agent(_: str, job: dict[str, Any], *more: Any) -> str:
        one = as_agent(client, job)
        assert one.write(complete(one)).status_code == 200
        return "Done."

    monkeypatch.setattr(command, "ask_agent", agent)
    assert command.main([str(folder), "--project", PROJECT]) == 0
    said = capsys.readouterr().out
    assert "SAME             quota.js:checkBlockQuota" in said and "page_store.js:recordLedger: The old function uses the database" in said
    path = folder / QUOTA
    path.write_text(path.read_text().replace("used + extra <=", "used <="))
    assert command.main([str(folder), "--project", PROJECT]) == 1
    assert "DIFFERENT        quota.js:checkBlockQuota" in capsys.readouterr().out
