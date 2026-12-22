"""The pull request check: what GitHub would run for a pull request, on a real git branch.

The steps' commands come from integrations/github/equivgate.yml itself. Only GitHub is replaced (a recording ``gh``),
and the sandbox is the local one, because tests cannot rely on Docker.

Done when:
  * a behaviour change fails the check, and the log says what differs without showing hidden cases;
  * a rule nobody has decided leaves a pending status, not a failure that an agent would try to fix;
  * nothing in the pull request can change the settings, the verdict, or what GitHub reads in the log.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from engine.project import ROOT_DIR, load_project
from scripts.reset_demo import reset_demo_state

HERE = ROOT_DIR / "integrations/github"
WORKFLOW = yaml.safe_load((HERE / "equivgate.yml").read_text(encoding="utf-8"))
STEPS = WORKFLOW["jobs"]["behaviour"]["steps"]
LEGACY = ROOT_DIR / "plugins/insurance_claims/legacy"
RULE = "BULLETIN-2026-04-S4.2"


def git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                    *args], cwd=folder, check=True, capture_output=True)


class Repository:
    """A repository with only the legacy code on main, and a pull request branch that rewrites it."""

    def __init__(self, root: Path) -> None:
        self.origin, self.work = root / "origin", root / "job"
        (self.origin / ".github").mkdir(parents=True)
        shutil.copytree(LEGACY, self.origin / "legacy", ignore=shutil.ignore_patterns("__pycache__"))
        self.settings = self.origin / ".github/equivgate.json"
        shutil.copy2(HERE / "equivgate.json", self.settings)
        git(self.origin, "init", "-q", "-b", "main")
        self.commit("legacy")
        git(self.origin, "checkout", "-q", "-b", "port")
        # the author's own names: a copy of the legacy code, moved and renamed, is the simplest correct rewrite
        shutil.copytree(self.origin / "legacy", self.origin / "modern")
        entry = self.origin / "modern/entrypoint.py"
        entry.write_text(entry.read_text(encoding="utf-8").replace("adjudicate_legacy_claim", "adjudicate_claim")
                         .replace("plugins.insurance_claims.legacy", "modern"), encoding="utf-8")
        self.commit("port")

    def commit(self, message: str) -> None:
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-q", "--allow-empty", "-m", message)

    def on_main(self, settings: dict[str, object]) -> None:
        git(self.origin, "checkout", "-q", "main")
        self.settings.write_text(json.dumps(settings), encoding="utf-8")
        self.commit("settings")
        git(self.origin, "checkout", "-q", "port")

    def run_check(self) -> tuple[int, str, dict[str, str]]:
        """The job from the check step on: its exit status, its log, and the status it posted, if any."""
        shutil.rmtree(self.work, ignore_errors=True)
        (self.work / "bin").mkdir(parents=True)
        for name, branch in (("trusted", "main"), ("head", "port")):
            git(self.work, "clone", "-q", "--branch", branch, str(self.origin), name)
        (self.work / "equivgate").symlink_to(ROOT_DIR)
        (self.work / "bin/python").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
        (self.work / "bin/gh").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > gh.txt\n', encoding="utf-8")
        for tool in ("python", "gh"):
            (self.work / "bin" / tool).chmod(0o755)
        output = self.work / "output.txt"
        output.touch()
        env = {"PATH": f"{self.work / 'bin'}:{os.environ['PATH']}", "HOME": str(self.work), "GITHUB_ACTIONS": "true",
               "GITHUB_OUTPUT": str(output), "GITHUB_REPOSITORY": "o/r", "GITHUB_SERVER_URL": "https://github.com",
               "GITHUB_RUN_ID": "1", "EQUIVGATE_ENV": "dev"}
        check, status = (s for s in STEPS if s["name"] in ("Compare old and new behaviour",
                                                           "Say whether a rule is waiting for a person"))
        done = subprocess.run(["bash", "-e", "-c", check["run"]], cwd=self.work, capture_output=True, text=True,
                              env={**env, "EQUIVGATE_SANDBOX": "local"})
        if done.returncode:
            return done.returncode, done.stdout + done.stderr, {}
        outputs = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
        subprocess.run(["bash", "-e", "-c", status["run"]], cwd=self.work, check=True,
                       env={**env, "SHA": "abc", "STATE": outputs["state"], "DESCRIPTION": outputs["description"]})
        sent = (self.work / "gh.txt").read_text(encoding="utf-8").splitlines()
        assert "repos/o/r/statuses/abc" in sent
        return 0, done.stdout, dict(a.split("=", 1) for a in sent if "=" in a)


@pytest.fixture()
def repo(tmp_path: Path) -> Repository:
    reset_demo_state()
    return Repository(tmp_path)


def add_rounding_bug(repo: Repository) -> None:
    money = repo.origin / "modern/money.py"
    code = money.read_text(encoding="utf-8")
    assert "ROUND_DOWN" in code
    money.write_text(code.replace("ROUND_DOWN", "ROUND_HALF_UP"), encoding="utf-8")
    repo.commit("bug")


def test_an_undecided_rule_is_a_pending_status_until_a_person_approves_it(repo: Repository) -> None:
    code, log, status = repo.run_check()
    assert code == 0, log
    assert "Called: modern/entrypoint.py:adjudicate_claim" in log  # found without being told
    assert status["context"] == "EquivGate rules" and status["state"] == "pending" and RULE in status["description"]
    assert len(status["description"]) < 140  # GitHub's limit

    # Approved on main: now the new code must follow the rule, and this one still follows the legacy code.
    settings = json.loads(repo.settings.read_text(encoding="utf-8"))
    repo.on_main({**settings, "approved_rules": [RULE]})
    code, log, _ = repo.run_check()
    assert code == 1 and "Approved rules" in log and "First differences" in log

    entry = repo.origin / "modern/entrypoint.py"
    source = entry.read_text(encoding="utf-8")
    assert "filing_window_days: int = 15" in source
    entry.write_text(source.replace("filing_window_days: int = 15", "filing_window_days: int = 30"), encoding="utf-8")
    repo.commit("follow the rule")
    code, log, status = repo.run_check()
    assert code == 0, log
    assert "PASS" in log and status["state"] == "success"


def test_a_behaviour_change_fails_and_the_log_says_what_differs(repo: Repository) -> None:
    add_rounding_bug(repo)
    code, log, status = repo.run_check()

    assert code == 1 and status == {}
    assert re.search(r'CLM-\d+: payout_amount is "[\d.]+", expected "[\d.]+"', log)
    assert "input: {" in log
    assert len(log) < 15_000  # River Pilot reads only the last 20,000 characters of the failed step, prefixes included
    training = {c["claim_id"] for c in load_project().inputs.cases("train")}
    assert set(re.findall(r"CLM-[\w-]+", log)) <= training  # hidden cases stay hidden


def test_the_pull_request_cannot_change_its_own_settings(repo: Repository) -> None:
    add_rounding_bug(repo)
    repo.settings.write_text(json.dumps({"project": "plugins/payroll_tax/project.yaml", "approved_rules": [RULE]}))
    (repo.origin / ".github/workflows").mkdir()
    (repo.origin / ".github/workflows/equivgate.yml").write_text("on: push\n", encoding="utf-8")
    repo.commit("cheat")
    code, log, _ = repo.run_check()
    assert code == 1 and "Approved rules" not in log


def test_calling_the_old_code_fails_even_when_it_was_edited(repo: Repository) -> None:
    shutil.rmtree(repo.origin / "modern")
    (repo.origin / "modern").mkdir()
    (repo.origin / "modern/entrypoint.py").write_text(
        "from legacy.entrypoint import adjudicate_legacy_claim\n\n"
        "def adjudicate_claim(claim, db_path):\n    return adjudicate_legacy_claim(claim, db_path)\n", encoding="utf-8")
    for path in (repo.origin / "legacy").glob("*.py"):  # no longer the bytes EquivGate knows
        text = path.read_text(encoding="utf-8").replace("plugins.insurance_claims.legacy", "legacy")
        path.write_text(text + "\n# edited\n", encoding="utf-8")
    repo.commit("wrapper")
    code, log, _ = repo.run_check()
    assert code == 2 and "Left out (legacy folder): legacy" in log


def test_a_link_in_the_pull_request_cannot_reach_other_files(repo: Repository) -> None:
    settings = json.loads(repo.settings.read_text(encoding="utf-8"))
    repo.on_main({**settings, "folder": "modern"})
    shutil.rmtree(repo.origin / "modern")
    (repo.origin / "modern").symlink_to(LEGACY)  # EquivGate's own copy of the old code
    repo.commit("link")
    code, log, _ = repo.run_check()
    assert code == 2 and "must be a real folder" in log


def test_code_cannot_write_the_result_or_give_github_commands(repo: Repository) -> None:
    (repo.origin / "modern/entrypoint.py").write_text(
        "import os\n\n"
        "def adjudicate_claim(claim, db_path):\n"
        "    found = [k for k in os.environ if k.startswith('GITHUB')]\n"
        "    raise RuntimeError('seen=%s\\n::error::fake\\n::set-output name=state::success' % found)\n", encoding="utf-8")
    repo.commit("commands")
    code, log, status = repo.run_check()
    assert code == 2 and status == {} and "seen=[]" in log
    lines = log.splitlines()
    token = lines[0].removeprefix("::stop-commands::")
    assert len(token) == 32
    assert lines.index("::error::fake") < lines.index(f"::{token}::")  # printed while commands are switched off


@pytest.mark.parametrize(("settings", "why"), [
    ("{", "not valid JSON"),
    ("[]", 'at least "project"'),
    ('{"entry": "a.py:b"}', 'at least "project"'),
    ('{"project": "p", "entri": "x"}', "'entri' is unknown"),
    ('{"project": "../head/project.yaml"}', "there is no project file"),
    ('{"project": "plugins/insurance_claims/project.yaml", "approved_rules": ["NOPE"]}', "Unknown approved rules"),
    ('{"project": "plugins/insurance_claims/project.yaml", "folder": "../trusted"}', "must be a real folder"),
    ('{"project": "plugins/insurance_claims/project.yaml", "entry": "gone.py:f"}', "not among the folder's code"),
])
def test_wrong_settings_never_pass(repo: Repository, settings: str, why: str) -> None:
    git(repo.origin, "checkout", "-q", "main")
    repo.settings.write_text(settings, encoding="utf-8")
    repo.commit("settings")
    git(repo.origin, "checkout", "-q", "port")
    code, log, _ = repo.run_check()
    assert code == 2 and "Cannot check" in log and why in log


def test_the_workflow_keeps_the_pull_request_at_arms_length() -> None:
    on = WORKFLOW[True]  # YAML reads the key `on` as true
    assert set(on) == {"pull_request_target"}  # the workflow file comes from the default branch
    assert WORKFLOW["permissions"] == {"contents": "read", "statuses": "write"}
    for step in STEPS:
        run = step.get("run", "")
        assert "${{" not in run  # values reach the shell as variables, never as code
        if step["name"] != "Compare old and new behaviour":
            assert "head/" not in run and "GITHUB_WORKSPACE" not in run
        if "uses" in step:
            assert re.fullmatch(r"actions/[\w-]+@[0-9a-f]{40}", step["uses"])
        if "checkout" in step.get("uses", ""):
            assert step["with"]["persist-credentials"] is False
    check = next(s for s in STEPS if s.get("id") == "check")
    assert set(check["env"]) == {"EQUIVGATE_SANDBOX"} and check["env"]["EQUIVGATE_SANDBOX"] == "docker"
    lock = (ROOT_DIR / "uv.lock").read_text(encoding="utf-8")
    for line in (HERE / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, version = line.split("==")
            assert f'name = "{name}"\nversion = "{version}"' in lock
