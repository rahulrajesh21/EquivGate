"""Folder checks started from the console.

Done when:
  * a check is queued, finishes by itself, and can be reopened from the history;
  * its result never holds a hidden case, only counts;
  * a check that a restart cut off, or that EquivGate could not finish, says so instead of looking like a pass or a wait;
  * it is dev only and needs the right scopes, since it reads a folder the caller names.
"""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

from app import app
from auth.jwt_tokens import mint_generator_token, mint_persona_token
from control import ask_person, checks, db
from control import folder_check as fc
from engine import ledger
from tests.test_folder_check import add_rounding_bug, port  # noqa: F401  (a fixture)

ENGINEER = {"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"}
PROJECT = "insurance-claims"


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def finished(client: TestClient, body: dict[str, str]) -> dict:
    started = client.post("/api/checks", json=body, headers=ENGINEER)
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "RUNNING" and started.json()["result"] is None
    for _ in range(240):
        check = client.get(f"/api/checks/{started.json()['check_id']}", headers=ENGINEER).json()
        if check["status"] != "RUNNING":
            return check
        time.sleep(0.25)
    raise AssertionError("the check never finished")


def test_a_check_finishes_and_can_be_reopened(client: TestClient, port: Path) -> None:  # noqa: F811
    listed = client.get("/api/check-projects", headers=ENGINEER).json()["projects"]
    assert next(p for p in listed if p["id"] == PROJECT)["rules"]
    good = finished(client, {"folder": str(port), "project": PROJECT, "entry": "run.py:decide"})
    assert (good["status"], good["verdict"]) == ("DONE", "NEEDS_APPROVAL") and good["finished_at"]
    assert good["result"]["hidden"]["bugs"] == 0 < good["result"]["hidden"]["cases"]

    add_rounding_bug(port)
    bad = finished(client, {"folder": str(port), "project": PROJECT, "entry": "run.py:decide"})
    assert bad["verdict"] == "BUGS" and bad["result"]["differences"]
    assert set(bad["result"]["hidden"]) == {"cases", "matched", "bugs", "database_row_differences", "held_for_rules",
                                            "held_same_as_legacy"}
    assert all(isinstance(count, int) for count in bad["result"]["hidden"].values())

    history = client.get("/api/checks", headers=ENGINEER).json()["checks"]
    assert [c["check_id"] for c in history] == [bad["check_id"], good["check_id"]]
    assert all("result" not in c for c in history)


def test_what_could_not_be_checked_says_why(client: TestClient, port: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    check = finished(client, {"folder": str(port), "project": PROJECT, "entry": "run.py:nothing_here"})
    assert check["status"] == "NOT_CHECKED" and check["verdict"] is None and "nothing_here" in check["error"]

    def crash(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(checks.fc, "check_folder", crash)
    check = finished(client, {"folder": str(port), "project": PROJECT})
    assert check["status"] == "NOT_CHECKED" and "disk full" in check["error"]


def test_a_check_cut_off_by_a_restart_does_not_look_like_it_is_running(client: TestClient, port: Path) -> None:  # noqa: F811
    with db.get_engine().begin() as conn:
        conn.execute(insert(db.folder_checks).values(
            check_id="check-old", created_at="2026-01-01T00:00:00+00:00", requested_by="x", project="p", folder="/x",
            status="RUNNING"))
    for check in (client.get("/api/checks/check-old", headers=ENGINEER).json(),
                  client.get("/api/checks", headers=ENGINEER).json()["checks"][-1]):
        assert check["status"] == "NOT_CHECKED" and "restarted" in check["error"]


def test_unusable_input_is_refused_at_once(client: TestClient, port: Path) -> None:  # noqa: F811
    (port / "out").symlink_to(port.parent)
    for body, reason in (
        ({"folder": "relative/path", "project": PROJECT}, "full path"),
        ({"folder": str(port / "missing"), "project": PROJECT}, "is not a folder"),
        ({"folder": str(port), "project": "../../etc"}, "There is no project"),
        ({"folder": str(port), "project": PROJECT, "legacy": "../"}, "real folder inside"),
        ({"folder": str(port), "project": PROJECT, "legacy": "out"}, "real folder inside"),
    ):
        response = client.post("/api/checks", json=body, headers=ENGINEER)
        assert response.status_code == 422 and reason in json.dumps(response.json()), body
    assert client.get("/api/checks", headers=ENGINEER).json()["checks"] == []
    assert client.get("/api/checks/check-none", headers=ENGINEER).status_code == 404


def test_it_is_dev_only_and_scoped(client: TestClient, port: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    body = {"folder": str(port), "project": PROJECT}
    generator = {"Authorization": f"Bearer {mint_generator_token('run-1', 'demo-engineer')}"}
    assert client.post("/api/checks", json=body).status_code == 401
    assert client.post("/api/checks", json=body, headers=generator).status_code == 403
    assert client.get("/api/checks", headers=generator).status_code == 403
    monkeypatch.setenv("EQUIVGATE_ENV", "production")
    assert client.post("/api/checks", json=body, headers=ENGINEER).status_code == 404


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(repo), *args],
                   check=True, capture_output=True)


def commit_settings(repo: Path, settings: object) -> None:
    (repo / ".github").mkdir(exist_ok=True)
    (repo / fc.SETTINGS).write_text(settings if isinstance(settings, str) else json.dumps(settings))
    if not (repo / ".git").exists():
        git(repo, "init", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "settings")


def test_a_repository_is_checked_by_its_committed_settings_only(client: TestClient, port: Path) -> None:  # noqa: F811
    def start(folder: Path):
        return client.post("/api/checks/repository", json={"folder": str(folder)}, headers=ENGINEER)

    assert start(port).json() == {"check": None}  # not a repository
    good = {"project": "plugins/insurance_claims/project.yaml", "entry": "run.py:decide",
            "approved_rules": ["BULLETIN-2026-04-S4.2"]}
    commit_settings(port, good)
    # What an agent does to the settings, on disk or on its own branch, changes nothing.
    git(port, "checkout", "-b", "agent")
    commit_settings(port, {"project": "plugins/notion_workspace/project.yaml"})
    (port / fc.SETTINGS).unlink()
    (port / "deep").mkdir()

    check = start(port / "deep").json()["check"]
    assert (check["project"], check["entry"], check["folder"]) == (PROJECT, "run.py:decide", str(port.resolve()))
    for _ in range(240):
        if (check := client.get(f"/api/checks/{check['check_id']}", headers=ENGINEER).json())["status"] != "RUNNING":
            break
        time.sleep(0.25)
    assert check["verdict"] == "NEEDS_APPROVAL" and check["result"]["approved_rules"] == []  # approvals are a person's

    listed = lambda folder: client.get("/api/checks", params={"folder": str(folder)}, headers=ENGINEER).json()["checks"]  # noqa: E731
    assert [c["check_id"] for c in listed(port / "deep")] == [check["check_id"]]
    assert listed(port.parent / "elsewhere") == []

    git(port, "checkout", "-f", "main")
    commit_settings(port, "{")
    assert start(port).status_code == 422 and "not valid JSON" in start(port).text
    commit_settings(port, {"project": "../outside.yaml"})
    assert start(port).status_code == 422 and "no project file" in start(port).text
    git(port, "rm", fc.SETTINGS)
    git(port, "commit", "-m", "none")
    assert start(port).json() == {"check": None}


def test_the_checks_of_a_repository_are_found_from_a_folder_next_to_the_checked_one(client: TestClient, tmp_path: Path) -> None:
    for folder in ("repo/new", "repo/docs", "other"):
        (tmp_path / folder).mkdir(parents=True)
    git(tmp_path / "repo", "init")
    with db.get_engine().begin() as conn:
        conn.execute(insert(db.folder_checks), [
            {"check_id": f"check-{name}", "created_at": "2026-01-01T00:00:00+00:00", "requested_by": "x", "project": PROJECT,
             "folder": str((tmp_path / folder).resolve()), "status": "DONE"} for name, folder in (("new", "repo/new"), ("other", "other"))])

    def listed(folder: str) -> list[str]:
        checks_of = client.get("/api/checks", params={"folder": str(tmp_path / folder)}, headers=ENGINEER).json()["checks"]
        return [c["check_id"] for c in checks_of]

    assert listed("repo/docs") == listed("repo") == listed("repo/new") == ["check-new"] and listed("other") == ["check-other"]


def test_a_check_never_looks_interrupted_while_it_starts(port: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    seen = []
    store = checks.CheckStore()

    class Pool:
        def submit(self, *args: object) -> None:  # the row is written and the caller's answer is not out yet
            seen.append(store.recent(1)[0]["status"])

    class Broken:
        def submit(self, *args: object) -> None:
            raise RuntimeError("shutting down")

    monkeypatch.setattr(checks, "_POOL", Pool())
    check = store.start(str(port), PROJECT, "run.py:decide", None, "x")
    assert (check["status"], seen) == ("RUNNING", ["RUNNING"])
    monkeypatch.setattr(checks, "_POOL", Broken())
    with pytest.raises(RuntimeError):
        store.start(str(port), PROJECT, "run.py:decide", None, "x")
    assert store.recent(1)[0]["status"] == "NOT_CHECKED"  # nobody works on it
    checks._ACTIVE.discard(check["check_id"])


def test_values_that_read_the_same_are_shown_as_data() -> None:
    assert checks._both("Pinned", "Pin") == ("Pinned", "Pin") and checks._both(1, True) == ("1", "true")
    assert checks._both(1, "1") == ("1", '"1"') and checks._both(None, "null") == ("null", '"null"')


def judged(verdict: str, **changes: object) -> dict:
    counts = {"cases": 4, "matched": 4, "bugs": 0, "database_row_differences": 0, "held_for_rules": 0,
              "held_same_as_legacy": 0}
    result = {"verdict": verdict, "training": counts, "hidden": counts, "differences": [], "rules_to_approve": [],
              "entry": "run.py:decide", "error": None, "code_sha256": "a1", **changes}
    return {"status": "DONE", "result": result}


def test_a_finished_check_leaves_one_question_for_a_person(client: TestClient, port: Path) -> None:  # noqa: F811
    body = {"folder": str(port), "project": PROJECT, "entry": "run.py:decide"}
    undecided = finished(client, body)["decision"]
    assert undecided["ruling"]["rule_id"] in undecided["question"] and undecided["recommendation"] is None
    assert set(undecided["ruling"]["answers"]) < set(undecided["options"])
    add_rounding_bug(port)
    bad = finished(client, body)
    assert bad["decision"]["recommendation"] == "Fix the differences"
    assert bad["result"]["differences"][0]["case_id"] in bad["decision"]["context"]

    assert checks.decision(judged("PASS"))["recommendation"] == "Ship it"
    hidden_only = checks.decision(judged("BUGS", hidden={**judged("BUGS")["result"]["hidden"], "bugs": 1}))
    assert "Only hidden cases" in hidden_only["context"]
    held = checks.decision(judged("PASS", hidden={**judged("PASS")["result"]["hidden"], "matched": 3, "held_for_rules": 1}))
    assert held["context"].split("\n\n")[-1].splitlines() == [
        "| | Given | Hidden |", "|---|---|---|", "| Engine cases the same | 4 of 4 | 3 of 4 |",
        "| Engine cases held for a rule | 0 | 1 |", "| Database rows that differ | 0 | 0 |"]
    broken = checks.decision(judged("CANNOT_RUN", error="Boom ``` end"))
    assert broken["context"].count("```") == 4 and "Boom" in broken["context"]  # its own quotes cannot end the block
    assert "| Given |" not in broken["context"]  # nothing was counted
    for card in (undecided, bad["decision"], hidden_only, broken, checks.decision(judged("PASS"))):
        assert card["question"].startswith("EquivGate: ") and card["recommendation"] in (None, *card["options"])  # checks.rs


def test_code_that_was_not_checked_leaves_a_question_with_the_reason(
        client: TestClient, port: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    def ask() -> tuple[dict, dict | None]:
        check = client.post("/api/checks/repository", json={"folder": str(port)}, headers=ENGINEER).json()["check"]
        for _ in range(240):
            if (check := client.get(f"/api/checks/{check['check_id']}", headers=ENGINEER).json())["status"] != "RUNNING":
                assert check["status"] == "NOT_CHECKED" and check["result"] is None and check["verdict"] is None
                return check, check["decision"]
            time.sleep(0.25)
        raise AssertionError("the check never finished")

    commit_settings(port, {"project": "plugins/insurance_claims/project.yaml", "entry": "later.py:decide"})
    git(port, "checkout", "-b", "agent")
    planned, card = ask()
    assert "later.py is not among" in planned["error"] and card is None  # only a plan so far: nothing to ask about

    (port / "new.py").write_text("x = 1\n", encoding="utf-8")
    _, written = ask()
    assert written["recommendation"] == "Fix it" and "later.py is not among" in written["context"]
    assert ask()[1]["about"] == written["about"]
    git(port, "add", "-A")
    git(port, "commit", "-m", "new")
    assert ask()[1]["about"] == written["about"]  # committing it changes nothing
    (port / "new.py").write_text("x = 2\n", encoding="utf-8")
    assert ask()[1]["about"] != written["about"]

    def down(*_: object, **__: object) -> None:
        raise fc.NotReady("Start Docker")

    monkeypatch.setattr(fc, "check_folder", down)
    _, ours = ask()
    assert ours["recommendation"] == "Check again" and "Start Docker" in ours["context"]
    assert "nothing to change" in ours["context"]
    for asked in (written, ours, checks.decision({"status": "NOT_CHECKED", "error": checks.INTERRUPTED})):
        assert asked["question"].startswith("EquivGate: ") and asked["recommendation"] in asked["options"]


def test_a_check_that_has_nothing_to_say_asks_nothing() -> None:
    assert checks.decision({"status": "RUNNING", "result": None}) is None
    assert checks.decision(judged("SOMETHING_NEW")) is None


RULE = "BULLETIN-2026-04-S4.2"
OFFICER = {"Authorization": f"Bearer {mint_persona_token('compliance_officer', sub='demo-compliance_officer')}"}


def test_only_the_person_at_the_screen_can_decide_a_rule(
        client: TestClient, port: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    commit_settings(port, {"project": "plugins/insurance_claims/project.yaml", "entry": "run.py:decide"})
    body = {"folder": str(port), "project": PROJECT, "entry": "run.py:decide"}
    held = finished(client, body)
    assert held["result"]["rules_to_approve"] == [RULE] and held["rule_decisions"] == {}
    shown: list[tuple] = []

    def person(answer: object):
        def confirm(*window: str) -> tuple[str, str]:
            shown.append(window)
            if isinstance(answer, Exception):
                raise answer
            return answer  # type: ignore[return-value]
        monkeypatch.setattr(ask_person, "confirm", confirm)

    def decide(decision: str = "APPROVED", who: dict = OFFICER, check: str = held["check_id"], **more: str):
        return client.post(f"/api/checks/{check}/rule", json={"rule_id": RULE, "decision": decision, **more}, headers=who)

    # What a program can send: a token, an answer, a name. None of it decides anything.
    person(ask_person.NoAnswer("Cancelled. Nothing was decided."))
    assert decide(who=ENGINEER).status_code == 403 and decide(by="Rahul").status_code == 422
    assert decide(check="check-none").status_code == 404 and not shown
    assert client.post(f"/api/checks/{held['check_id']}/rule", json={"rule_id": "OTHER", "decision": "APPROVED"},
                       headers=OFFICER).status_code == 409 and not shown
    refused = decide(reason="the agent says so")
    assert refused.status_code == 409 and "Nothing was decided" in refused.text and shown[-1][-1] == "the agent says so"
    assert finished(client, body)["verdict"] == "NEEDS_APPROVAL"

    # Approved: a faithful copy of the old behaviour no longer passes, and the card carries the rule.
    person(("rahul", "Legal agreed"))
    said = decide().json()["rule_decisions"][RULE]
    assert (said["decision"], said["by"], said["reason"]) == ("APPROVED", "rahul", "Legal agreed")
    assert RULE in shown[-1][0] and "Approve" in shown[-1][0] and str(port.resolve()) in shown[-1][0]
    after = finished(client, body)
    assert after["verdict"] == "BUGS" and after["result"]["approved_rules"] == [RULE]
    assert RULE in after["decision"]["question"] and f"Approved rule {RULE}" in after["decision"]["context"]

    # It holds for every worktree of the repository, and for no other folder.
    git(port, "worktree", "add", "-b", "other", str(port.parent / "worktree"))
    assert finished(client, {**body, "folder": str(port.parent / "worktree")})["result"]["approved_rules"] == [RULE]
    subprocess.run(["cp", "-R", str(port), str(port.parent / "copy")], check=True)
    assert finished(client, {**body, "folder": str(port.parent / "copy")})["verdict"] == "NEEDS_APPROVAL"

    # Changed to rejected: the old behaviour is right after all, and nothing is held.
    assert decide("REJECTED").status_code == 200
    kept = finished(client, body)
    assert kept["verdict"] == "PASS" and kept["result"]["rejected_rules"] == [RULE]
    assert kept["result"]["hidden"]["held_for_rules"] == 0 and kept["result"]["hidden"]["cases"] > 0

    entries = ledger.entries(db.get_engine(), kinds={checks.RULE_DECIDED})
    assert [e["payload"]["decision"] for e in entries][-2:] == ["APPROVED", "REJECTED"]
    assert ledger.verify_chain(db.get_engine())["ok"]

    # A decision was about the text the person saw, not about a later one.
    project = checks._load(PROJECT)
    changed = replace(project, rules={RULE: replace(project.rules[RULE], sha256="other")})
    assert checks.CheckStore().rule_decisions(project, port)[RULE]["decision"] == "REJECTED"
    assert checks.CheckStore().rule_decisions(changed, port) == {}


def test_the_window_decides_only_by_its_button(monkeypatch: pytest.MonkeyPatch) -> None:
    def osascript(code: int, out: str = "", err: str = "") -> None:
        monkeypatch.setattr(ask_person.subprocess, "run",
                            lambda *_, **__: subprocess.CompletedProcess([], code, stdout=out, stderr=err))
    monkeypatch.setattr(ask_person.sys, "platform", "darwin")
    osascript(0, "Legal agreed\n")
    assert ask_person.confirm("Approve?", "Approve")[1] == "Legal agreed"
    for code, out, err, why in ((1, "", "execution error: User canceled. (-128)", "Cancelled"),
                                (1, "", "execution error: gave up (1000)", "in time"), (0, "", "", "could not ask"),
                                (1, "yes", "no screen", "no screen")):
        osascript(code, out, err)
        with pytest.raises(ask_person.NoAnswer, match=why):
            ask_person.confirm("Approve?", "Approve")
    with ask_person._ONE_AT_A_TIME, pytest.raises(ask_person.NoAnswer, match="already asking"):
        ask_person.confirm("Approve?", "Approve")
    monkeypatch.setattr(ask_person.sys, "platform", "linux")
    with pytest.raises(ask_person.NoAnswer, match="on a Mac"):
        ask_person.confirm("Approve?", "Approve")
