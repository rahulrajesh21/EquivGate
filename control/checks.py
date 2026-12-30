"""Folder checks started from the console: queued one at a time, with their results kept so they can be reopened.

The judging itself is ``control.folder_check``. A stored result is what that report already shows (training
differences, and only counts for the hidden cases), so it can be shown to whoever wrote the code. It is not evidence:
it is not in the ledger and cannot release anything.

A person can decide a rule for a repository here. That decision is in the ledger, and later checks of the repository
follow it: an approved rule replaces the legacy behaviour, a rejected one leaves it as it was.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, insert, select, update

from control import ask_person, db, web_apps, web_check, what_ran
from control import folder_check as fc
from control.gates import GateError
from control.recordings import use_of
from engine import ledger
from engine.project import ROOT_DIR, ProjectConfigError, load_project, project_path
from engine.sandbox_server import SandboxDown, ServerFailed

log = logging.getLogger("equivgate.checks")

RUNNING, DONE, NOT_CHECKED = "RUNNING", "DONE", "NOT_CHECKED"
APPROVED, REJECTED = "APPROVED", "REJECTED"
APPROVE, REJECT = "Approve the rule", "Reject the rule"  # RULE_CHOICES in our River Pilot build's checks.rs
RULE_DECIDED = "FOLDER_RULE_DECIDED"
INTERRUPTED = "EquivGate was restarted during this check. Run it again."

_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="folder-check")
_ACTIVE: set[str] = set()  # checks queued or running in this process; any other RUNNING row was cut off by a restart
_SEEDING = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _rule(rule: Any) -> dict[str, str]:
    return {"id": rule.id, "title": rule.title, "source": rule.source, "applies_when": rule.applies_when.source,
            "text": rule.generator_hint}


def projects() -> list[dict[str, Any]]:
    """The installed projects a folder can be checked against."""
    try:
        active = project_path()
    except ProjectConfigError:
        active = None
    out = []
    for path in sorted((ROOT_DIR / "plugins").glob("*/project.yaml")):
        try:
            project = load_project(path)
        except (ProjectConfigError, OSError) as exc:
            log.warning("project %s cannot be loaded: %s", path, exc)
            continue
        out.append({"id": project.id, "title": project.title, "active": path.resolve() == active,
                    "rules": [_rule(rule) for rule in project.rules.values()]})
    return out


def _load(project_id: str):
    for path in sorted((ROOT_DIR / "plugins").glob("*/project.yaml")):
        try:
            project = load_project(path)
        except (ProjectConfigError, OSError):
            continue
        if project.id == project_id:
            return project
    raise fc.FolderError(f"There is no project {project_id!r} in EquivGate")


def _clip(value: Any, limit: int = 600) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)
    text = text.replace("```", "'''")  # it is shown inside a code block
    return text if len(text) <= limit else f"{text[:limit]}…"


def _both(old: Any, new: Any, limit: int = 200) -> tuple[str, str]:
    """Two values that differ, as they are read; as data where they would read the same, such as 1 and "1"."""
    read = _clip(old, limit), _clip(new, limit)
    return read if read[0] != read[1] else (_clip(json.dumps(old, default=str), limit), _clip(json.dumps(new, default=str), limit))


def _difference(diff: dict[str, Any], old_name: str = "old") -> str:
    """One training difference as plain lines: where, the input, and each field's old and new value."""
    old, new = diff.get("expected"), diff.get("actual")
    where = f"{diff['table']} row {diff.get('primary_key')}" if diff.get("table") else f"case {diff.get('case_id')}"
    lines = [where] + ([f"  input: {_clip(diff['case'])}"] if diff.get("case") else [])
    if not isinstance(old, dict) or not isinstance(new, dict):
        lines += [f"  {old_name}: {_clip(old)}", f"  new: {_clip(new)}"]
    else:
        for name in diff.get("fields") or [k for k in {**old, **new} if old.get(k) != new.get(k)]:
            was, now = _both(old.get(name), new.get(name))
            lines += [f"  {name}: {old_name} {was}, new {now}"]
    return "\n".join(lines)


def _web_difference(diff: dict[str, Any]) -> str:
    lines = [f"{diff['part']}, {diff['where']}"] + ([f"  sent: {_clip(diff['sent'], 300)}"] if diff["sent"] is not None else [])
    was, now = _both(diff["old"], diff["new"])
    return "\n".join([*lines, f"  {diff['what']}: old {was}, new {now}", *(f"  {line}" for line in what_ran.said(diff.get("ran")))])


def _web_counts(web: dict[str, Any] | None) -> str:
    if not web or web["error"]:
        return ""
    answers = sum(web["requests"][split]["different"] for split in ("training", "hidden"))
    screens = sum(web["page"][split]["different"] for split in ("training", "hidden"))
    said = f"{answers} of the web server's answers differ" if answers else "The web server's answers are the same"
    return f" {said}, and " + ("the page does not look or work the same." if screens else "the page is the same.")


def _not_proved(used: dict[str, Any]) -> str:
    """What a replay could not compare, so that a pass does not claim it."""
    return ((f" {used['unlike']} of them went another way in the old app than when they were recorded." if used["unlike"] else "")
            + (f" In {used['unsteady']} of them the old app does something differently each time; those places were not compared."
               if used["unsteady"] else ""))


def _real_use(result: dict[str, Any]) -> str:
    """Counts, names of fields and numbers that differ: the agents read this card, and recordings hold real people's data."""
    said = ""
    for used in result.get("recorded") or []:
        rows = used["database_row_differences"]
        if not used["different"] and not rows:
            held = used["held_for_rules"]
            said += (f"\n\nReplay of {use_of(used)}, {used['name']}: {used['same']} of {used['actions']} recorded actions did the same"
                     + (f", and {held} are held for a rule." if held else ".") + _not_proved(used))
            continue
        places = "; ".join(dict.fromkeys(
            (f"action {f['action']}, " if f["action"] else "") + f["part"] + (f" ({f['what']})" if f["what"] else "") for f in used["first"]))
        said += (f"\n\nReplay of {use_of(used)}, {used['name']}: {used['same']} of {used['actions']} recorded actions did the same"
                 + (f", and {rows} database rows differ" if rows else "") + f". First differences: {places}. "
                 "Recordings hold real data, so of the values only plain numbers that differ are shown.")
        blocks = []
        for f in used["first"]:
            gave = [f"{side} app gave:  {', '.join(pair[at] for pair in f['numbers'])}" for at, side in enumerate(("Old", "New"))] if f.get("numbers") else []
            ran = what_ran.said(f.get("ran"))
            if gave or ran:
                where = f"action {f['action']}, {f.get('asked') or f['what']}" if f["action"] else f["what"]
                blocks.append("\n".join([f"Different: {where}", *gave, *ran]))
        if blocks:
            said += "\n\n```\n" + "\n\n".join(blocks) + "\n```"
            if "code ran:" in said:
                said += "\n\nThe functions that ran are a hint where to look. Their names need not match."
    return said


def _table(result: dict[str, Any]) -> str:
    """The report's counts for the card, as a Markdown table."""
    training, hidden, web = result["training"], result["hidden"], result.get("web")
    rows = [("Engine cases the same", *(f"{part['matched']} of {part['cases']}" for part in (training, hidden)))] if training["cases"] else []
    if training["held_for_rules"] or hidden["held_for_rules"]:
        rows.append(("Engine cases held for a rule", training["held_for_rules"], hidden["held_for_rules"]))
    if training["cases"]:
        rows.append(("Database rows that differ", training["database_row_differences"], hidden["database_row_differences"]))
    if web and not web["error"]:
        rows += [(name, *(f"{web[part][split]['same']} of {web[part][split]['cases']}" for split in ("training", "hidden")))
                 for name, part in (("Server answers the same", "requests"), ("Page steps the same", "page"))]
    return "\n".join(["| | Given | Hidden |", "|---|---|---|", *(f"| {name} | {given} | {new} |" for name, given, new in rows)])


def decision(check: dict[str, Any]) -> dict[str, Any] | None:
    """The question a finished check leaves for a person, or None when there is nothing to decide.

    Our River Pilot build posts it as a card on the thread that wrote the code. Nothing reaches an agent until the
    person answers, and then the agent reads this whole card, so it holds only what the report already shows.
    """
    if check["status"] == NOT_CHECKED:
        return _not_checked(check)
    result = check.get("result")
    if check["status"] != DONE or not result:
        return None
    asked = _judged(result)
    if asked and result["verdict"] != fc.CANNOT_RUN:
        asked["context"] += f"{_real_use(result)}\n\n{_table(result)}"
    return asked and {"about": result["code_sha256"], **asked}


def _not_checked(check: dict[str, Any]) -> dict[str, Any] | None:
    """``about`` changes with the code or the reason, so a new problem is asked about and an answered one is not."""
    why = check.get("not_checked") or {}  # empty: a restart cut the check off
    if why.get("nothing_new"):
        return None  # a plan or an answer, not code
    error = str(check.get("error") or "").strip() or "no reason given"
    about = hashlib.sha256(f"{why.get('code', '')}\0{error}".encode()).hexdigest()
    reason = f"```\n{_clip(error, 1200)}\n```"
    if why.get("in_code"):
        return {"about": about, "question": "EquivGate: this code could not be checked. Send it back?",
                "options": ["Fix it", "Leave it unchecked"], "recommendation": "Fix it",
                "blocked_on": "Decide whether the team fixes this.",
                "context": f"EquivGate has not judged this code, so it may or may not behave like the old code.\n\n{reason}"}
    return {"about": about, "question": "EquivGate: this code was not checked. Check it again?",
            "options": ["Check again", "Leave it unchecked"], "recommendation": "Check again",
            "blocked_on": "Fix the problem below first, then choose Check again.",
            "context": "The problem is with EquivGate or this computer, not with the code, so the team has nothing to "
                       f"change. The code may or may not behave like the old code.\n\n{reason}"}


def _judged(result: dict[str, Any]) -> dict[str, Any] | None:
    training, hidden, verdict = result["training"], result["hidden"], result["verdict"]
    ran = f"EquivGate ran the old and the new code on {training['cases']} training and {hidden['cases']} hidden cases."
    web = result.get("web")
    if web and not web["error"]:
        asked, used = web["requests"], web["page"]
        ran = "EquivGate" if not training["cases"] else f"{ran} It also"  # an app that is only a web app has no cases
        ran += (f" sent {asked['training']['cases'] + asked['hidden']['cases']} requests to both web servers"
                f" and did {used['training']['cases'] + used['hidden']['cases']} steps on the old and the new page, side by side.")
    held = training["held_for_rules"] + hidden["held_for_rules"] + sum(r["held_for_rules"] for r in result.get("recorded") or [])
    rules = ", ".join(result["rules_to_approve"])
    approved = ", ".join(result.get("approved_rules") or [])
    said = "".join(f"\n\nApproved rule {r['id']}: {r['title']}. {r['text']}" for r in result.get("rules") or []
                   if r["id"] in result["approved_rules"])
    if verdict == fc.PASS:
        if approved:
            return {"question": f"EquivGate: the new code follows {approved} and otherwise does what the old code did. "
                                "Is it ready to ship?",
                    "options": ["Ship it", "Not yet"], "recommendation": "Ship it",
                    "blocked_on": "Decide whether this code ships.",
                    "context": f"{ran} Every output and database row is as it should be.{said}"}
        return {"question": f"EquivGate: same behaviour as the old {'app, with its server and page' if web else 'code'}. "
                            "Is it ready to ship?",
                "options": ["Ship it", "Not yet"], "recommendation": "Ship it",
                "blocked_on": "Decide whether this code ships.",
                "context": f"{ran} Every output and database row is the same"
                           + (", and so are every answer of the server and every screen." if web else ".")}
    if verdict == fc.NEEDS_APPROVAL:
        same = training["held_same_as_legacy"] + hidden["held_same_as_legacy"] == held
        rule_id = result["rules_to_approve"][0]  # one card a rule: the check after a decision asks about the next
        rule = next((r for r in result.get("rules") or [] if r["id"] == rule_id), {"title": "", "text": ""})
        return {"question": f"EquivGate: no bugs. Approve the rule {rule_id}?",
                "options": [APPROVE, REJECT, "Not now"], "recommendation": None,  # EquivGate has no opinion on a rule
                "ruling": {"rule_id": rule_id, "answers": {APPROVE: APPROVED, REJECT: REJECTED}},
                "blocked_on": "Only a person can decide this. EquivGate asks you to confirm in a window of its own.",
                "context": f"**{rule['title']}**\n\n{rule['text']}\n\n"
                           "Approve: the new code must follow the rule. Reject: it must keep doing what the old code "
                           "does. Until the person has confirmed and EquivGate has checked the code again, nothing is "
                           "decided and no code should change for it.\n\n"
                           f"{ran} It found no bugs. {held} cases fall under {rules}, so they were not judged."
                           + (" In those cases the new code still does what the old code did." if same else "")
                           + (f" The other cases follow {approved}, which is approved." if approved else "")}
    if verdict == fc.BUGS:
        found = training["bugs"] + hidden["bugs"]
        rows = training["database_row_differences"] + hidden["database_row_differences"]
        only_real = not (found or rows or fc.web_check.different(web))
        examples = "\n\n".join([_difference(d, "expected" if approved else "old") for d in result["differences"][:3]]
                               + [_web_difference(d) for d in (web or {}).get("differences", [])[:3]])
        engine = f" {found} cases and {rows} database rows differ." if found or rows or not web else " The cases are the same." if training["cases"] else ""
        return {"question": f"EquivGate: the new code does not do what the old code and {approved} ask for. Send it back?"
                            if approved else
                            "EquivGate: the new code behaves differently from the old code. Send it back?",
                "options": ["Fix the differences", "Leave it as it is"], "recommendation": "Fix the differences",
                "blocked_on": "Decide whether the team fixes this.",
                "context": f"{ran}{engine}{_web_counts(web)}"
                           + (f" The {held} cases under {rules} are not counted: the rule is undecided." if held else "")
                           + (f"\n\nExamples{'' if web else ' from the training cases'}:\n\n```\n{examples}\n```" if examples else
                              " Only the recorded use showed it." if only_real else
                              " Only hidden cases showed it, so there is no example: compare the old and the new code.")
                           + said}
    if verdict == fc.CANNOT_RUN:
        error = str(result["error"] or "").strip() or "no error message"
        did = (f"EquivGate started the new web server `{web['server']}`" if web and web["error"] else
               f"EquivGate called `{result['entry']}` with a case and the path of a database")
        shown = (f"{did}, and it failed:\n\n```\n{_clip(error.splitlines()[-1], 300)}\n```\n\nThe end of the traceback:"
                 f"\n\n```\n{_clip(error[-1200:], 1200)}\n```")
        if result.get("entry_module", "") is None:  # a program: its error begins with what went wrong
            shown = f"EquivGate built and started the new program (`{result['entry']}`), and it failed:\n\n```\n{_clip(error, 1200)}\n```"
        return {"question": "EquivGate: the new code did not run. Send it back?",
                "options": ["Fix it", "Leave it as it is"], "recommendation": "Fix it",
                "blocked_on": "Decide whether the team fixes this.",
                "context": shown}
    return None


def repository_code(folder: str) -> tuple[Path, Path, Path | None, dict[str, Any]] | None:
    """The repository ``folder`` is in: its top, the checked folder, the old code's folder in that, and its settings.
    None when it has no settings."""
    path = Path(folder).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise fc.FolderError(f"{folder} is not a folder on this computer")
    found = fc.repository_settings(path)
    if found is None:
        return None
    top, settings = found
    root = fc.inside(top, settings.get("folder", "."))
    legacy = fc.inside(top, settings["legacy"]) if settings.get("legacy") else None
    if legacy and not legacy.is_relative_to(root):
        legacy = None  # outside the checked folder, so it is not read at all
    return top, root, legacy, settings


def ready_project(project_id: str) -> Any:
    """The project, with its starting database."""
    project = _load(project_id)
    with _SEEDING:
        if not project.baseline_path.is_file():
            project.seed()
    return project


class CheckStore:
    def __init__(self, engine: Engine | None = None) -> None:
        self.engine = engine or db.get_engine()

    def start(self, folder: str, project_id: str, entry: str | None, legacy: str | None, requested_by: str,
              repository: Path | None = None, server: str | None = None) -> dict[str, Any]:
        """Queue a check and return it at once. Input that can never work is refused here, with a FolderError."""
        _load(project_id)
        root = Path(folder).expanduser()
        if not root.is_absolute():
            raise fc.FolderError("Give the folder's full path, starting with / or ~")
        if not root.is_dir():
            raise fc.FolderError(f"{root} is not a folder on this computer")
        root = root.resolve()
        if legacy:
            fc.inside(root, legacy)
        check_id = f"check-{uuid.uuid4().hex[:8]}"
        _ACTIVE.add(check_id)  # before the row can be read: without it, a running check looks interrupted
        try:
            with self.engine.begin() as conn:
                conn.execute(insert(db.folder_checks).values(
                    check_id=check_id, created_at=_now(), requested_by=requested_by, project=project_id,
                    folder=str(root), entry=entry, legacy=legacy, status=RUNNING))
            _POOL.submit(self._run, check_id, root, project_id, entry, legacy, repository, server)
        except BaseException:
            _ACTIVE.discard(check_id)
            raise
        return self.get(check_id)  # type: ignore[return-value]

    def start_repository(self, folder: str, requested_by: str) -> dict[str, Any] | None:
        """Queue a check of the repository ``folder`` is in, as its own settings say; None when it has none.

        For a caller that knows only where an agent worked, such as our River Pilot build. ``approved_rules`` is left
        out on purpose: on this computer the agent could have committed it, so held cases always wait for a person.
        """
        found = repository_code(folder)
        if found is None:
            return None
        top, root, legacy, settings = found
        return self.start(str(root), fc.settings_project(settings).id, settings.get("entry"),
                          str(legacy.relative_to(root)) if legacy else None, requested_by, top, settings.get("server"))

    def _run(self, check_id: str, root: Path, project_id: str, entry: str | None, legacy: str | None,
             repository: Path | None = None, server: str | None = None) -> None:
        values: dict[str, Any]
        try:
            project = ready_project(project_id)
            decided = self.rule_decisions(project, root)
            ids = {kind: [rule_id for rule_id, d in decided.items() if d["decision"] == kind] for kind in (APPROVED, REJECTED)}
            result = fc.check_folder(root, entry, project, leave_out=[fc.inside(root, legacy)] if legacy else (),
                                     approved_rules=ids[APPROVED], rejected_rules=ids[REJECTED],
                                     server=server)
            result["rules"] = [_rule(project.rules[r]) for r in {*result["rules_to_approve"], *decided}]
            values = {"status": DONE, "verdict": result["verdict"], "result": json.dumps(result, default=str)}
        except (fc.FolderError, ProjectConfigError, FileNotFoundError) as exc:
            in_code = isinstance(exc, fc.FolderError) and not isinstance(exc, fc.NotReady)
            why = {"in_code": in_code, **self._code(root, project_id, legacy, repository)}
            values = {"status": NOT_CHECKED, "error": str(exc), "result": json.dumps(why)}
        except Exception as exc:  # the caller polls this row, so it must always end
            log.exception("folder check %s failed", check_id)
            values = {"status": NOT_CHECKED, "error": f"EquivGate could not finish the check ({type(exc).__name__}: {exc})"}
        try:
            with self.engine.begin() as conn:
                conn.execute(update(db.folder_checks).where(db.folder_checks.c.check_id == check_id)
                             .values(finished_at=_now(), **values))
        finally:
            _ACTIVE.discard(check_id)

    @staticmethod
    def _code(root: Path, project_id: str, legacy: str | None, repository: Path | None) -> dict[str, Any]:
        """Which code a check could not judge, and whether its repository's default branch already has all of it."""
        try:
            files, _ = fc.read_folder(root, _load(project_id), [fc.inside(root, legacy)] if legacy else [])
            return {"code": hashlib.sha256(json.dumps(sorted(files.items())).encode()).hexdigest(),
                    "nothing_new": repository is not None and not fc.adds_code(repository, root, files)}
        except (ValueError, OSError):  # then it is asked about, which is the safe side
            return {}

    @staticmethod
    def _shape(row: Any, active: set[str]) -> dict[str, Any]:
        """``active`` is read before the row, so a check that ends in between is not mistaken for an interrupted one."""
        check = dict(row)
        if check["status"] == RUNNING and check["check_id"] not in active:
            check.update(status=NOT_CHECKED, error=INTERRUPTED)
        return check

    def get(self, check_id: str) -> dict[str, Any] | None:
        active = set(_ACTIVE)
        with self.engine.connect() as conn:
            row = conn.execute(select(db.folder_checks).where(db.folder_checks.c.check_id == check_id)).mappings().first()
        if row is None:
            return None
        check = self._shape(row, active)
        stored = json.loads(row["result"]) if row["result"] else None
        judged = check["status"] == DONE
        check["result"] = stored if judged else None
        check["decision"] = decision({**check, "not_checked": None if judged else stored})
        check["rule_decisions"] = self._decided_for(check)
        return check

    def _decided_for(self, check: dict[str, Any]) -> dict[str, Any]:
        """What a person has decided by now about this check's rules, which can be later than the check."""
        if check["status"] != DONE or not (check["result"].get("rules") or check["result"]["rules_to_approve"]):
            return {}
        try:
            return self.rule_decisions(_load(check["project"]), Path(check["folder"]))
        except (ValueError, OSError):  # the project or the folder is gone
            return {}

    def rule_decisions(self, project: Any, folder: Path) -> dict[str, dict[str, Any]]:
        """rule id -> the newest decision for the repository ``folder`` is in. One about another version of a rule's
        text does not count: the person did not see this one."""
        repository, out = fc.repository_id(folder), {}
        for entry in ledger.entries(self.engine, kinds={RULE_DECIDED}):
            said = entry["payload"]
            if (said["repository"], said["project"]) == (repository, project.id) and said["rule_id"] in project.rules:
                current = said["rule_sha256"] == project.rules[said["rule_id"]].sha256
                out[said["rule_id"]] = {**{k: said[k] for k in ("decision", "by", "reason")}, "at": entry["ts"]} if current else None
        return {rule_id: said for rule_id, said in out.items() if said}

    def decide_rule(self, check_id: str, rule_id: str, decision: str, role: str | None,
                    reason: str = "") -> dict[str, Any]:
        """Ask the person at this computer to approve or reject a rule for the check's repository, and record the answer.

        The caller only starts the question. The answer is the button pressed in the window (``ask_person``), so no
        token and no request can decide a rule."""
        check = self.get(check_id)
        if check is None:
            raise GateError(404, f"Unknown check {check_id}")
        if check["status"] != DONE or rule_id not in {r["id"] for r in check["result"].get("rules") or []}:
            raise GateError(409, f"This check has no cases waiting for {rule_id}. Check the folder again.")
        project, folder = _load(check["project"]), Path(check["folder"])
        rule = project.rules.get(rule_id)
        if rule is None:
            raise GateError(409, f"{rule_id} is no longer one of the project's rules. Check the folder again.")
        if role != rule.approver_role:
            raise GateError(403, f"{rule_id} must be decided by the '{rule.approver_role}' role.")
        if not folder.is_dir():
            raise GateError(409, f"{folder} no longer exists.")
        effect = ("The new code must then follow this rule." if decision == APPROVED
                  else "The new code must then keep doing what the old code does.")
        verb = "Approve" if decision == APPROVED else "Reject"
        where = " ".join(str(folder).split())[-200:]
        try:
            by, reason = ask_person.confirm(f"{verb} {rule_id}?\n\n{rule.title}\n\n{effect}\n\nFor the repository of:\n"
                                            f"{where}\n\nWhy? This is kept with your decision.", verb, reason)
        except ask_person.NoAnswer as exc:
            raise GateError(409, str(exc)) from exc
        with ledger.transaction(self.engine) as conn:
            ledger.append(conn, None, RULE_DECIDED, by, {
                "repository": fc.repository_id(folder), "project": project.id, "rule_id": rule_id,
                "rule_sha256": rule.sha256, "decision": decision, "by": by, "reason": reason,
                "role": role, "check_id": check_id, "code_sha256": check["result"]["code_sha256"]})
        return self.get(check_id)  # type: ignore[return-value]

    def _judged_app(self, check_id: str) -> tuple[dict[str, Any], Any, web_apps.AppSpec | None]:
        check = self.get(check_id)
        if check is None:
            raise GateError(404, f"Unknown check {check_id}")
        try:
            project = _load(check["project"])
        except fc.FolderError as exc:
            raise GateError(409, str(exc)) from exc
        return check, project, web_apps.AppSpec.of(project) if check["result"] else None

    def apps(self, check_id: str) -> dict[str, Any]:
        """Whether the check's folder has a web app to try, and the addresses of the old and the new one if they run."""
        check, _, spec = self._judged_app(check_id)
        return {"available": spec is not None, "running": web_apps.links(check["folder"]) if spec else None}

    def start_apps(self, check_id: str) -> dict[str, Any]:
        """Run the legacy web app and the folder's code as it is now, side by side, until they are stopped."""
        check, project, spec = self._judged_app(check_id)
        if spec is None:
            raise GateError(409, "This project has no web app to open.")
        root, web = Path(check["folder"]), check["result"].get("web") or {}
        try:
            files, _, _ = fc.load_code(root, project, [fc.inside(root, check["legacy"])] if check["legacy"] else [],
                                       check["result"]["entry"])
            server = web_check.find_server(files, spec, web["server"] if web.get("server") in files else None)
            running = web_apps.start(str(root), project, spec, files, server, fc.code_sha256(files))
        except ServerFailed as exc:
            raise GateError(409, f"The modernized app did not start:\n{exc}") from exc
        except (ValueError, OSError, web_check.CannotCompare, SandboxDown) as exc:
            raise GateError(409, str(exc)) from exc
        return {"available": True, "running": running}

    def stop_apps(self, check_id: str) -> dict[str, Any]:
        check, _, spec = self._judged_app(check_id)
        web_apps.stop(check["folder"])
        return {"available": spec is not None, "running": None}

    def recent(self, limit: int = 30, folder: str | None = None) -> list[dict[str, Any]]:
        """The newest checks; with ``folder``, only those of that folder, one inside it or one around it. If there is
        none, those of the repository it is in: an agent may have worked next to the folder that is checked."""
        columns = [c for c in db.folder_checks.c if c.name != "result"]
        active = set(_ACTIVE)
        with self.engine.connect() as conn:
            rows = conn.execute(select(*columns).order_by(db.folder_checks.c.created_at.desc())
                                .limit(None if folder else limit)).mappings().all()
        if folder:
            def around(here: Path) -> list[Any]:
                return [r for r in rows if here.is_relative_to(r["folder"]) or Path(r["folder"]).is_relative_to(here)]

            here = Path(folder).expanduser().resolve()
            found = around(here)
            if not found and here.is_dir():
                try:
                    found = around(fc.repository_top(here) or here)
                except fc.NotReady as exc:  # git did not answer: then there is only the folder to go by
                    log.warning("%s", exc)
            rows = found[:limit]
        return [self._shape(row, active) for row in rows]
