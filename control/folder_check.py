"""Judge a finished folder of code, whoever wrote it. EquivGate gives the author nothing: no brief, no split, no plan.

The legacy code and the folder's code run on the same cases, and their outputs and database rows are compared.
The only thing EquivGate must be told is which file and function to call (``entry``); any layout is fine.

What makes the answer trustworthy:

* the code runs in the usual sandbox, which holds only the folder's own files. A copy of the legacy program in the
  folder is left out, so code that merely calls it fails instead of passing. Single legacy files kept unchanged in
  the new code (a Python helper that needed no change) are allowed and listed;
* besides the project's training cases it runs hidden cases, generated from a new random seed on every check.
  Only their counts are reported, never the cases, so the report can be shown to whoever wrote the code;
* where the project has a web app, its server and page are compared too (``control.web_check``). A pass always means
  that everything the project lists was compared: what cannot be compared here is "not checked", never a pass;
* a case that a registered rule covers is held for a person to approve: it is not judged, so it is neither a pass
  nor a bug.

This is a verdict, not evidence: nothing is stored here, and no certificate is issued. Approvals and certificates
still need a run.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
import re
import secrets
import subprocess
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

from control import recordings as rec
from control import web_check
from control.tested import GIVEN, HIDDEN, RECORDED, Seen
from control.candidates import MAX_CANDIDATE_BYTES, CandidateRejected, check_bundle, is_asset, module_name, normalize_path
from engine.coverage import coverage_summary
from engine.plugins import PythonFunctionSystem, SystemRunError
from engine.program import ProgramNotReady, ProgramSpec
from engine.project import ROOT_DIR, CandidateContract, Project, load_project
from engine.replay import run_replay
from engine.sandbox_runner import BINARY_SUFFIXES, file_bytes, run_candidate_sandbox

PASS, BUGS, NEEDS_APPROVAL, CANNOT_RUN = "PASS", "BUGS", "NEEDS_APPROVAL", "CANNOT_RUN"
SKIP_DIRS = {"__pycache__", "node_modules", "venv", "site-packages"}
MAX_DETAILS = 5
MAX_UNLIKE = 0.1  # of a recording: when the old app itself does more than this in another way, the replay proves nothing

SETTINGS = ".github/equivgate.json"  # in the checked repository; scripts/check_pr.py describes its keys

# The author does not know that EquivGate compares plain mappings, so a typed record is a fine result. This module is
# added next to the code in the sandbox and calls it; a record becomes {field: value}, and the values are compared
# exactly as before.
CALLER = "_equivgate_call.py"
_CALLER_CODE = """\
import dataclasses
import importlib


def _plain(value):
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def call(case, state_path):
    return _plain(getattr(importlib.import_module(%r), %r)(case, state_path))
"""

_SETTINGS_KEYS = {"project": str, "legacy": str, "folder": str, "entry": str, "server": str,
                  "approved_rules": list}
_REMOVE_RECORDING = "To leave it out: python scripts/record_use.py remove"
_SAY_SERVER = f'--server path/to/server.py, or "server" in {SETTINGS} on the default branch'
_SAY_ENTRY = f'--entry file.py:function, or "entry" in {SETTINGS} on the default branch'


class FolderError(ValueError):
    """The folder cannot be checked as given; the message says what to change."""


class NotReady(FolderError):
    """EquivGate or this computer is the reason, so there is nothing to change in the code."""


def inside(root: Path, relative: str) -> Path:
    """A folder inside ``root``. A link could lead to EquivGate's own files on this machine, so it is refused."""
    path = root / relative
    if path.resolve() != Path(os.path.normpath(path)) or not path.resolve().is_relative_to(root):
        raise FolderError(f"{relative} must be a real folder inside {root.name}, not a link or a path out of it")
    return path.resolve()


def parse_settings(text: str) -> dict[str, Any]:
    """A repository's settings. The caller reads them from the default branch, not from the code being judged."""
    try:
        settings = json.loads(text)
    except ValueError as exc:
        raise FolderError(f"{SETTINGS} on the default branch is not valid JSON: {exc}") from exc
    if not isinstance(settings, dict) or "project" not in settings:
        raise FolderError(f'{SETTINGS} must be an object with at least "project"')
    for key, value in settings.items():
        if key not in _SETTINGS_KEYS or not isinstance(value, _SETTINGS_KEYS[key]):
            raise FolderError(f"{SETTINGS}: {key!r} is unknown or has the wrong type; it can have {sorted(_SETTINGS_KEYS)}")
    if not all(isinstance(rule, str) for rule in settings.get("approved_rules", [])):
        raise FolderError(f"{SETTINGS}: approved_rules must be a list of rule ids")
    return settings


def settings_project(settings: dict[str, Any]) -> Project:
    path = (ROOT_DIR / settings["project"]).resolve()
    if not path.is_relative_to(ROOT_DIR) or not path.is_file():
        raise FolderError(f"{SETTINGS}: there is no project file {settings['project']} in EquivGate")
    return load_project(path)


def _git(folder: Path, *args: str) -> str | None:
    """git's output, or None where it fails. Only for commands that run nothing the repository configures."""
    try:
        done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError) as exc:
        raise NotReady(f"git could not read {folder}: {exc}") from exc
    return done.stdout if done.returncode == 0 else None


def _default_branch(root: Path) -> str | None:
    remote = (_git(root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD") or "").strip()
    for ref in filter(None, (remote, "refs/heads/main", "refs/heads/master")):
        if _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}") is not None:
            return ref
    return None


def repository_top(folder: Path) -> Path | None:
    top = _git(folder, "rev-parse", "--show-toplevel")
    return Path(top.rstrip("\n")).resolve() if top else None


def repository_settings(folder: Path) -> tuple[Path, dict[str, Any]] | None:
    """The top folder of the repository ``folder`` is in, and its settings; None when it has none.

    They are read from the commit of the default branch, never from the working files, so an agent that edits the
    settings file along with its code does not change how that code is judged.
    """
    root = repository_top(folder)
    if root is None:
        return None
    ref = _default_branch(root)
    text = _git(root, "cat-file", "blob", f"{ref}:{SETTINGS}") if ref else None
    return None if text is None else (root, parse_settings(text))


def repository_id(folder: Path) -> str:
    """The same for every worktree of a repository; for a folder outside git, the folder itself."""
    shared = _git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return str(Path(shared.rstrip("\n")).resolve()) if shared else str(folder.resolve())


def adds_code(top: Path, root: Path, files: dict[str, str]) -> bool:
    """Whether ``files``, read from ``root``, hold any code the default branch does not already have.

    git only lists what is committed; the files are hashed here, because `git status` runs filters that the
    repository can configure.
    """
    ref = _default_branch(top)
    listed = _git(top, "ls-tree", "-r", "-z", ref) if ref else None
    if listed is None:
        return bool(files)
    committed = {path: head.split()[2] for head, _, path in (line.partition("\t") for line in listed.split("\0") if line)}
    for rel in files:
        data = (root / rel).read_bytes()
        known = committed.get((root / rel).relative_to(top).as_posix(), "")
        blob = hashlib.new("sha256" if len(known) == 64 else "sha1", f"blob {len(data)}\0".encode() + data)
        if blob.hexdigest() != known:
            return True
    return False


def _is_test(rel: str, program: ProgramSpec | None = None) -> bool:
    parts = rel.split("/")
    if program:  # stock.test.js, stock_test.go, test_stock.cpp: their own main would be built into the program
        stem = parts[-1].rsplit(".", 1)[0]
        return stem.startswith("test_") or stem.endswith(("_test", ".test", ".spec")) \
            or any(p in {"tests", "test", "__tests__"} for p in parts[:-1])
    return parts[-1] == "conftest.py" or parts[-1].startswith("test_") or parts[-1].endswith("_test.py") \
        or any(p in {"tests", "test"} for p in parts[:-1])


def _legacy_hashes(project: Project) -> tuple[set[str], str | None]:
    """Hashes of the legacy program's files that the sandbox could run, and its entry file's."""
    legacy, program = project.legacy, project.candidate.program
    if program:
        files = [(rel, path) for rel, path in legacy.hash_entries() if program.is_source(rel) and path.read_bytes().strip()]
        first = getattr(legacy, "entry", None) or getattr(legacy, "module", "")
        if isinstance(legacy, PythonFunctionSystem):
            first = legacy.module.rsplit(".", 1)[-1] + ".py"
        return ({_sha(path.read_bytes()) for _, path in files},
                next((_sha(path.read_bytes()) for rel, path in files if rel == first), None))
    if not isinstance(legacy, PythonFunctionSystem):
        return set(), None
    entry = ROOT_DIR / (legacy.module.replace(".", "/") + ".py")
    paths = {path for _, path in legacy.hash_entries()} | ({entry} if entry.is_file() else set())
    hashes = {path: _sha(path.read_bytes()) for path in paths if path.read_bytes().strip()}
    return set(hashes.values()), hashes.get(entry)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@contextmanager
def _readable(folder: Path) -> Iterator[None]:
    """Says which file or folder EquivGate has no permission to read. Leaving it out would hide code from the check."""
    try:
        yield
    except PermissionError as exc:
        path = Path(exc.filename or folder)
        name = path.relative_to(folder).as_posix() if path != folder and path.is_relative_to(folder) else str(path)
        raise FolderError(f"EquivGate has no permission to read {name}, so the code cannot be checked. "
                          "Allow reading it, then check again") from exc


def _unlisted(error: OSError) -> None:
    """os.walk skips a folder it cannot list without a word."""
    if isinstance(error, PermissionError):
        raise error


def read_folder(folder: Path, project: Project, leave_out: Sequence[Path] = ()) -> tuple[dict[str, str], dict[str, list[str]]]:
    """The folder's code as a bundle, and what was left out of it and why. ``leave_out``: folders to skip whole."""
    legacy = _legacy_hashes(project)
    with _readable(folder):
        return _read_folder(folder, project, leave_out, *legacy)


def _read_folder(folder: Path, project: Project, leave_out: Sequence[Path], legacy: set[str],
                 legacy_entry: str | None) -> tuple[dict[str, str], dict[str, list[str]]]:
    program = project.candidate.program
    is_code = program.is_source if program else lambda name: name.endswith(".py")
    files: dict[str, str] = {}
    left_out: dict[str, list[str]] = {"legacy_program": [], "legacy_folder": [], "tests": [], "links": [], "not_importable": []}
    legacy_dirs: list[Path] = []  # folders holding a copy of the legacy program
    for root, dirs, names in os.walk(folder, onerror=_unlisted):
        here = Path(root)
        left_out["links"] += [(here / d).relative_to(folder).as_posix() for d in dirs if (here / d).is_symlink()]
        left_out["legacy_folder"] += [(here / d).relative_to(folder).as_posix() for d in dirs if here / d in leave_out]
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")
                         and not (here / d).is_symlink() and here / d not in leave_out)
        plain = [here / n for n in names if is_code(n) and (here / n).is_file() and not (here / n).is_symlink()]
        if legacy_entry and any(_sha(p.read_bytes()) == legacy_entry for p in plain):
            legacy_dirs.append(here)
        in_legacy = any(here == d or d in here.parents for d in legacy_dirs)
        for name in sorted(names):
            path = here / name
            rel = path.relative_to(folder).as_posix()
            if name.startswith(".") or program and name == "package-lock.json" or not (is_code(name) or is_asset(rel)):
                continue
            if path.is_symlink():  # it could point at anything on this machine
                left_out["links"].append(rel)
                continue
            if not path.is_file():  # reading a pipe would wait for ever
                left_out["not_importable"].append(rel)
                continue
            large = path.stat().st_size > MAX_CANDIDATE_BYTES  # not read: it could be any size
            data = b"" if large else path.read_bytes()
            if in_legacy and _sha(data) in legacy:
                left_out["legacy_program"].append(rel)
                continue
            if _is_test(rel, program):
                left_out["tests"].append(rel)
                continue
            try:
                name_in_bundle = normalize_path(rel, program)
                if large:
                    raise FolderError(f"{rel} is larger than {MAX_CANDIDATE_BYTES // 1024} KB, so the code cannot be checked")
                files[name_in_bundle] = data.decode("utf-8-sig" if is_code(name) else "utf-8",
                                                    "surrogateescape" if path.suffix in BINARY_SUFFIXES else "strict")
            except (CandidateRejected, UnicodeDecodeError):
                left_out["not_importable"].append(rel)
    return files, {k: v for k, v in left_out.items() if v}


def _functions(code: str, arguments: int | None = None) -> set[str]:
    """Top-level functions; with ``arguments``, only those that can be called with that many positional arguments."""
    def fits(a: ast.arguments) -> bool:
        most = len(a.posonlyargs) + len(a.args)
        needs_keyword = any(d is None for d in a.kw_defaults)
        return arguments is None or (most - len(a.defaults) <= arguments <= most and not needs_keyword)

    try:
        return {n.name for n in ast.parse(code).body if isinstance(n, ast.FunctionDef) and fits(n.args)}
    except SyntaxError:
        return set()


def _only_passes_on(code: str, name: str) -> bool:
    """Whether top-level ``name`` does nothing but hand its own arguments to ``something.name`` in another module."""
    function = [n for n in ast.parse(code).body if isinstance(n, ast.FunctionDef) and n.name == name][-1]
    body = function.body[1:] if ast.get_docstring(function) is not None else function.body
    if function.decorator_list or not body or not isinstance(body[-1], ast.Return):
        return False
    *before, last = body
    module, call = None, last.value
    for step in before:  # at most: finding the module to call
        match step:
            case ast.Import(names=[alias]) | ast.ImportFrom(names=[alias]):
                module = alias.asname or alias.name
            case ast.Assign(targets=[ast.Name(id=target)], value=ast.Call(
                    func=ast.Attribute(value=ast.Name(id="importlib"), attr="import_module"),
                    args=[ast.Constant()], keywords=[])):
                module = target
            case _:
                return False
    arguments = [a.arg for a in (*function.args.posonlyargs, *function.args.args)]
    if len(before) > 1 or function.args.vararg or function.args.kwarg or function.args.kwonlyargs:
        return False
    match call:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=called), attr=attr), args=passed, keywords=[]):
            return (attr == name and (not before or called == module)
                    and [a.id if isinstance(a, ast.Name) else None for a in passed] == arguments)
    return False


def _find_program(files: dict[str, str], program: ProgramSpec, usual: str, entry: str | None) -> str:
    """The file a program starts with: the one given, the usual one, one with its name in a folder, or the only one."""
    if entry:
        if entry not in files:
            raise FolderError(f"The entry file {entry} is not among the folder's code: {sorted(files)[:20]}")
        return entry
    code = sorted(path for path in files if program.is_source(path))
    named = [usual] if usual in files else [path for path in code if path.rsplit("/", 1)[-1] == usual.rsplit("/", 1)[-1]]
    for found in (named, code):
        if len(found) == 1 or found and not program.needs_entry:  # a build that takes every file has no first one
            return found[0]
    raise FolderError(f"Which file starts the program? {'Several are' if named else 'None is'} named {usual}. "
                      f'Say it with --entry path/to/file, or "entry" in {SETTINGS} on the default branch')


def find_entry(files: dict[str, str], project: Project, entry: str | None = None) -> tuple[str, str]:
    """``entry`` is "path/to/file.py:function". Without it, look for the project's or the legacy function's name."""
    if project.candidate.program:
        return _find_program(files, project.candidate.program, project.candidate.filename, entry), ""
    if entry:
        path, sep, function = entry.partition(":")
        if not sep or not function.isidentifier():
            raise FolderError(f"The entry must look like path/to/file.py:function, not {entry!r}")
        if path not in files:
            raise FolderError(f"The entry file {path} is not among the folder's code: {sorted(files)[:20]}")
        return path, function
    legacy = getattr(project.legacy, "function", None) or getattr(project.legacy, "method", None) or ""
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", legacy).lower()  # executeOrder, rewritten in Python: execute_order
    names = [name for name in dict.fromkeys((project.candidate.entrypoint, legacy, snake)) if name]
    for name in names:
        found = [path for path, code in files.items() if path.endswith(".py") and name in _functions(code)]
        if len(found) > 1:  # a server's own wrapper around the function is not a second version of it
            found = [path for path in found if not _only_passes_on(files[path], name)] or found
        if len(found) == 1:
            return found[0], name
        if found:
            raise FolderError(f"{name} is defined in {found}; say which: {_SAY_ENTRY}")
    # Otherwise the one two-argument function in a file named like the legacy entry file. If that is the wrong
    # function the check fails; it can never make wrong code pass.
    module = getattr(project.legacy, "module", None)  # package.entry in Python, entry.js in JavaScript
    if module:
        name = (module.rsplit(".", 1)[-1] if isinstance(project.legacy, PythonFunctionSystem) else Path(module).stem) + ".py"
        guesses = [(path, f) for path, code in files.items() if path.rsplit("/", 1)[-1] == name
                   for f in _functions(code, arguments=2) if not f.startswith("_")]
        if len(guesses) == 1:
            return guesses[0]
    raise FolderError(f"No function named {' or '.join(names)} at the top level of any file; "
                      f"say what to call: {_SAY_ENTRY}")


def _require_sandbox(project: Project, tmp: Path) -> None:
    """Something did not run: make sure it is the code's fault. A sandbox that cannot run anything is ours."""
    probe = tmp / "probe.py"
    probe.write_text("def probe(case, state_path):\n    return {}\n", encoding="utf-8")
    out = run_candidate_sandbox([{}], project.state.fork(project.baseline_path, tmp / "probe.db").location, probe, "probe")
    if not out.get("ok"):
        raise NotReady(f"The sandbox is not working, so the code was not judged: {out.get('error')}\n"
                       "Start Docker, or on a development machine set EQUIVGATE_ENV=dev to use the local sandbox.")


def _counts(report: dict[str, Any], project: Project) -> dict[str, int]:
    held = report["regulatory_conflicts"]
    return {"cases": report["total"], "matched": report["matched"], "bugs": report["migration_bug_count"],
            "database_row_differences": report["db_row_mismatch_count"],
            "held_for_rules": report["regulatory_conflict_count"],
            # these cases are not judged; whether the new code still does what the legacy code did is only information
            "held_same_as_legacy": sum(1 for h in held if h["expected"] is not None and h["actual"] is not None
                                       and not project.comparison.differing_fields(h["expected"], h["actual"]))}


def _find_server(files: dict[str, str], web: web_check.WebSpec, server: str | None) -> str:
    try:
        return web_check.find_server(files, web, server)
    except web_check.NoServer as exc:
        raise FolderError(f"{exc}\nSay which: {_SAY_SERVER}") from exc


def _no_cases() -> dict[str, Any]:
    """What a replay reports for an app that is only a web app: there was nothing to call."""
    return {"status": "EQUIVALENT", "total": 0, "matched": 0, "migration_bug_count": 0, "regulatory_conflict_count": 0,
            "db_row_mismatch_count": 0, "migration_bugs": [], "db_row_diffs": [], "regulatory_conflicts": [],
            "awaiting_rules": {}, "coverage": None, "error": None}


def load_code(root: Path, project: Project, leave_out: Sequence[Path] = (),
              entry: str | None = None) -> tuple[dict[str, str], dict[str, list[str]], CandidateContract]:
    """The folder's code as it is judged, what was left out of it, and the contract with the function to call."""
    files, left_out = read_folder(root, project, [Path(p).resolve() for p in leave_out])
    if not files:
        raise FolderError(f"No code to check in {root}" + (f" (left out: {left_out})" if left_out else ""))
    path, function = (_find_server(files, web_check.WebSpec.of(project), entry), "") if project.web_only else find_entry(files, project, entry)
    contract = replace(project.candidate, filename=path, entrypoint=function,
                       **({} if project.candidate.program else {"signature": f"{function}(case, state_path)"}))
    try:
        return check_bundle(files, contract), left_out, contract
    except CandidateRejected as exc:
        raise FolderError(str(exc)) from exc


def code_sha256(bundle: dict[str, str]) -> str:
    return hashlib.sha256("".join(f"{p}\0{t}\0" for p, t in bundle.items()).encode("utf-8", "surrogateescape")).hexdigest()


def _field(what: str) -> str:
    """Where a difference is, without what could be somebody's data: a key can be a name or an id."""
    parts = [part for part in what.split(" › ") if re.fullmatch(r"[A-Za-z_][A-Za-z_ ]{0,40}", part)]
    return " › ".join(dict.fromkeys((parts[0], parts[-1]))) if parts else ""


# A count or an amount. Not what more likely is a phone number, an account, a date or a code: many digits, or a 0 in front.
_PLAIN_NUMBER = re.compile(r"[-+]?(?:(?:0|[1-9]\d{0,6})(?:[.,]\d{1,4})?|[1-9]\d{0,2}(?:,\d{3}){1,2}(?:\.\d{1,4})?)")
_AROUND = "()[]:;,.%€$£"


def _numbers(old: Any, new: Any) -> list[list[str]]:
    """[[old, new], ...]: the plain numbers in which two real values differ. Nothing else of them, not even that text differs."""
    if isinstance(old, dict) and isinstance(new, dict):
        return next((_numbers(old[k], new[k]) for k in old if k in new and old[k] != new[k]), [])
    if any(isinstance(v, bool) or not isinstance(v, (int, float, str)) for v in (old, new)):
        return []
    texts = [str(v) for v in (old, new)]
    words = [text.split() for text in texts]
    if max(map(len, texts)) >= 200:  # the comparison cut it off there, perhaps inside a number
        words = [part[:-1] for part in words]

    def plain(side: list[str], at: int) -> str | None:
        word = side[at].strip(_AROUND)
        beside = [side[i] for i in (at - 1, at + 1) if 0 <= i < len(side)]
        return word if _PLAIN_NUMBER.fullmatch(word) and not any(re.fullmatch(r"[-+()/.\d]*\d[-+()/.\d]*", w) for w in beside) else None

    found = []
    for kind, a, b, c, d in difflib.SequenceMatcher(None, *words, autojunk=False).get_opcodes():
        if kind == "replace" and b - a == d - c:
            pairs = [[plain(words[0], a + i), plain(words[1], c + i)] for i in range(b - a)]
            found += [pair for pair in pairs if all(pair) and pair[0] != pair[1]]
    return found[:3]  # type: ignore[return-value]


def _count_cases(seen: Seen, by: str, project: Project, report: dict[str, Any], code: Path, cases: Sequence[dict[str, Any]], start: Path) -> None:
    """Which code ran for these cases. The comparison is done, and nothing here can change it."""
    try:
        seen.cases(by, report["coverage"])
        if not project.candidate.program:
            seen.new_cases(by, project, code, cases, start)
    except Exception:
        seen.complete = False


def _replay_cases(project: Project, recorded: rec.Recording, code: Path, tmp: Path, approved: Sequence[str], seen: Seen) -> dict[str, Any]:
    cases, numbers, answers = rec.cases_of(project, recorded)
    if not cases:
        return {"actions": 0, "same": 0, "different": 0, "as_recorded": None, "differences": [], "error": None}
    report = run_replay(project, run_id="folder", iteration=0, cases=cases, candidate_code=code, baseline=recorded.start,
                        clones_dir=tmp / "recorded" / recorded.name, split="recorded", approved_rules=approved)
    if report["status"] == "SANDBOX_ERROR":
        return {"error": report["error"]}
    _count_cases(seen, RECORDED, project, report, code, cases, recorded.start)
    number_of = {str(case[project.case_id_field]): number for case, number in zip(cases, numbers)}
    known = [(answer, now) for answer, now in zip(answers, report["legacy_results"]) if isinstance(answer, dict)]
    return {
        "actions": report["total"], "same": report["matched"], "different": report["migration_bug_count"],
        "database_row_differences": report["db_row_mismatch_count"], "held_for_rules": report["regulatory_conflict_count"],
        "awaiting_rules": sorted(report["awaiting_rules"]), "not_replayed": len(recorded.actions()) - len(cases),
        "as_recorded": sum(not project.comparison.differing_fields(was, now) for was, now in known) if len(known) == len(cases) else None,
        "differences": [{"action": number_of[str(bug["case_id"])], "part": "result", "what": field,
                         "old": (bug["expected"] or {}).get(field), "new": (bug["actual"] or {}).get(field)}
                        for bug in report["migration_bugs"][:MAX_DETAILS] for field in (bug["fields"] or ["no result"])]
                       + [{"action": None, "part": "database", "what": " › ".join((row["table"], *sorted(
                              k for k in {**(row["expected"] or {}), **(row["actual"] or {})}
                              if (row["expected"] or {}).get(k) != (row["actual"] or {}).get(k))[:1])),
                           "old": row["expected"], "new": row["actual"]} for row in report["db_row_diffs"][:MAX_DETAILS]],
        "error": None}


def _recorded(recorded: rec.Recording, found: dict[str, Any], values: bool) -> dict[str, Any]:
    """What a check says about a replay. Real people's data is in the values, so they are only for the person who asks
    for them on this computer; the report, the card and the agents get counts, names of fields and numbers that differ."""
    out = {"name": recorded.name, "kind": recorded.kind, "recorded_at": recorded.recorded_at,
           "simulated": recorded.simulated, "actions": 0, "same": 0, "different": 0,
           "database_row_differences": 0, "held_for_rules": 0, "awaiting_rules": [], "not_replayed": 0, "as_recorded": None, "unlike": 0, "unsteady": 0,
           "first": [], **found}
    differences = out.pop("differences", [])
    out["first"] = [{"action": d["action"], "part": d["part"], "what": d["what"] if d["part"] == "result" else _field(d["what"]),
                     **{key: d[key] for key in ("asked", "ran") if key in d},
                     **({"numbers": numbers} if (numbers := _numbers(d["old"], d["new"])) else {})} for d in differences]
    if values:
        out["values"] = differences
    elif out["error"]:
        out["error"] = "The new code stopped during the replay. What it said is not shown, because it can hold real data."
    return out


def check_folder(folder: str | Path, entry: str | None = None, project: Project | None = None,
                 seed: int | None = None, leave_out: Sequence[Path] = (),
                 approved_rules: Sequence[str] = (), rejected_rules: Sequence[str] = (),
                 server: str | None = None, show_recorded: bool = False) -> dict[str, Any]:
    """Run the legacy code and the folder's code on the same cases and say whether they behave the same.

    Cases under a rule in ``approved_rules`` must follow that rule instead of the legacy code; cases under one in
    ``rejected_rules`` must do what the legacy code does. ``server`` is the file that starts the new web server.
    The project's recordings of real use are replayed too; ``show_recorded`` puts values from them in the result."""
    project = project or load_project()
    web = web_check.WebSpec.of(project)
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise FolderError(f"{root} is not a folder")
    if not project.baseline_path.is_file():
        raise NotReady(f"The starting database {project.baseline_path} does not exist yet; "
                       "create the demo data with: python scripts/reset_demo.py")
    unknown = sorted(set(approved_rules) - set(project.rules))
    if unknown:
        raise FolderError(f"Unknown approved rules {unknown}; the project has {sorted(project.rules)}")
    bundle, left_out, contract = load_code(root, project, leave_out, server or entry if project.web_only else entry)
    path, function, program = contract.filename, contract.entrypoint, contract.program
    judged = replace(project, candidate=contract if program else replace(contract, filename=CALLER, entrypoint="call"),
                     rules={rule_id: rule for rule_id, rule in project.rules.items() if rule_id not in rejected_rules})
    if web:
        server = contract.filename if project.web_only else _find_server(bundle, web, server)
    if CALLER in bundle:
        raise FolderError(f"{CALLER} is a name EquivGate uses; rename that file")

    try:
        used = rec.recordings(project)
    except rec.RecordingError as exc:
        raise NotReady(str(exc)) from exc
    if web and project.web_only and not web.requests and not web.steps and not any(one.kind == rec.REQUESTS and one.actions() for one in used):
        raise NotReady(f"There is nothing to compare for {project.id} yet: record people who use the old app, or simulated ones: "
                       "python scripts/record_use.py simulate")
    replays: list[dict[str, Any]] = []
    seed = seed if seed is not None else secrets.randbits(64)
    boundaries = project.required_boundary_cases()
    cases: dict[str, list[Any]] = {"training": [], "hidden": []} if project.web_only else {
        "training": project.inputs.cases("train"),
        "hidden": project.inputs.cases("holdout", seed=seed,
                                       baseline=project.baseline_path, required_boundary_cases=boundaries),
    }
    reports: dict[str, dict[str, Any]] = {}
    seen = Seen()
    with tempfile.TemporaryDirectory(prefix="equivgate_folder_") as tmp:
        code = Path(tmp) / "candidate"
        for rel, text in bundle.items():
            target = code / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(file_bytes(text))
        if function:
            (code / CALLER).write_text(_CALLER_CODE % (module_name(path), function), encoding="utf-8")
        for name, split in (("training", "train"), ("hidden", "holdout")):
            if project.web_only:
                reports[name] = _no_cases()
                continue
            try:
                reports[name] = run_replay(judged, run_id="folder", iteration=0, cases=cases[name], candidate_code=code,
                                           clones_dir=Path(tmp) / "clones", split=split, approved_rules=approved_rules,
                                           required_boundary_cases=boundaries if split == "holdout" else None)
            except ProgramNotReady as exc:
                raise NotReady(f"The code was not judged: {exc}") from exc
            except SystemRunError as exc:
                raise NotReady("The legacy code did not run on this machine, so the new code was not judged: "
                               f"{exc}") from exc
        ran = all(r["status"] != "SANDBOX_ERROR" for r in reports.values())
        for name, by in (("training", GIVEN), ("hidden", HIDDEN)) if ran and not project.web_only else ():
            _count_cases(seen, by, judged, reports[name], code, cases[name], project.baseline_path)
        for recorded in used if ran else []:
            if recorded.kind == rec.CASES:
                try:
                    found = _replay_cases(judged, recorded, code, Path(tmp), approved_rules, seen)
                except Exception as exc:  # what it says can hold real data
                    raise NotReady(f"The recording {recorded.name} cannot be replayed: the old code did not run on it "
                                   f"({type(exc).__name__}). {_REMOVE_RECORDING}") from exc
                replays.append(_recorded(recorded, found, show_recorded))
        if not program and not (ran and all(r["error"] is None for r in replays)):
            _require_sandbox(project, Path(tmp))

    training, hidden = reports["training"], reports["hidden"]
    inputs = {str(c[project.case_id_field]): {k: v for k, v in c.items() if k != "_case"} for c in cases["training"]}
    result: dict[str, Any] = {
        "project": project.id, "folder": str(root), "entry": f"{path}:{function}" if function else path,
        "entry_module": None if program else module_name(path), "files": sorted(bundle), "left_out": left_out,
        "unchanged_legacy_files": sorted(p for p, t in bundle.items() if _sha(file_bytes(t)) in _legacy_hashes(project)[0]),
        "code_sha256": code_sha256(bundle),
        "training": {**_counts(training, project), "legacy_code_run_percent":
                     (coverage_summary(training["coverage"]) or {}).get("legacy_lines_percent")},
        "hidden": _counts(hidden, project),
        # details come from the training cases only; the hidden ones stay hidden
        "differences": ([{**bug, "case": inputs.get(str(bug["case_id"]))} for bug in training["migration_bugs"]]
                        + training["db_row_diffs"])[:MAX_DETAILS],
        "approved_rules": sorted(set(approved_rules)),
        "rejected_rules": sorted(set(rejected_rules)),
        "rules_to_approve": sorted({*training["awaiting_rules"], *hidden["awaiting_rules"],
                                    *(rule for r in replays for rule in r["awaiting_rules"])}),
        "web": None,
        "recorded": replays,
        "error": training.get("error"),
    }
    if web and all(r["status"] != "SANDBOX_ERROR" for r in reports.values()):
        try:
            result["web"] = web_check.check_web(project, web, bundle, str(server), seed, seen, used)
            if result["web"]["error"] and project.web_only:
                with tempfile.TemporaryDirectory(prefix="equivgate_probe_") as probe:
                    _require_sandbox(project, Path(probe))
            if not result["web"]["error"]:
                asked = [r for r in used if r.kind == rec.REQUESTS]
                with ThreadPoolExecutor(max_workers=2) as pool:  # each has three servers of its own
                    found_in = list(pool.map(lambda r: web_check.compare_recorded(project, web, bundle, str(server), r, seen), asked))
                replays += [_recorded(r, found, show_recorded) for r, found in zip(asked, found_in)]
        except web_check.CannotCompare as exc:
            raise NotReady(str(exc)) from exc
    if any(r["status"] == "SANDBOX_ERROR" for r in reports.values()):
        result["verdict"] = CANNOT_RUN
        result["error"] = training.get("error") or "The code failed on the hidden cases, though the training cases ran"
    elif result["web"] and result["web"]["error"]:
        result["verdict"] = CANNOT_RUN
        result["error"] = f"The web server {server} did not start:\n{result['web']['error']}"
    elif stopped := next((r for r in replays if r["error"]), None):
        result["verdict"] = CANNOT_RUN
        result["error"] = f"In the replay of {rec.use_of(stopped)} {stopped['name']}: {stopped['error']}"
    elif any(r["migration_bug_count"] or r["db_row_mismatch_count"] for r in reports.values()) \
            or web_check.different(result["web"]) or any(r["different"] or r["database_row_differences"] for r in replays):
        result["verdict"] = BUGS
    elif gone := next((r for r in replays if r["unlike"] > r["actions"] * MAX_UNLIKE), None):  # both apps refusing alike proves nothing
        raise NotReady(f"The recording {gone['name']} cannot be replayed: the old app now answers {gone['unlike']} of its {gone['actions']} "
                       "actions in another way than when they were recorded, for example because a sign-in is refused. People must sign in "
                       "after the recorder has started, and the project file needs web.sign_in. Record again, or remove it: "
                       f"python scripts/record_use.py remove {gone['name']}")
    elif any(r["regulatory_conflict_count"] for r in reports.values()) or any(r["held_for_rules"] for r in replays):
        result["verdict"] = NEEDS_APPROVAL
    elif all(r["status"] == "EQUIVALENT" for r in reports.values()):
        result["verdict"] = PASS
    else:  # never call an unexplained difference a pass
        result["verdict"] = BUGS
    result["coverage"] = seen.report(project, bundle, web.server if web else None) if result["verdict"] != CANNOT_RUN else None
    return result
