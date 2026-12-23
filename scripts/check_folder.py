"""Check a finished folder of migrated code against the legacy code, whoever or whatever wrote it.

    python scripts/check_folder.py FOLDER --project plugins/NAME/project.yaml [--entry file.py:function]
                                    [--server file.py]

FOLDER is the folder the code imports from. When the new code is a program in another language, --entry is only its
file. Needs no server and stores nothing. Exit status: 0 the code behaves the same, 1 it does not, 2 it could not be
checked, 3 no bugs, but cases under an unapproved rule were not judged.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from control import folder_check as fc  # noqa: E402
from control import recordings as rec  # noqa: E402
from control.what_ran import said  # noqa: E402
from engine.project import ProjectConfigError, load_project  # noqa: E402

EXIT = {fc.PASS: 0, fc.BUGS: 1, fc.CANNOT_RUN: 2, fc.NEEDS_APPROVAL: 3}
HEADLINE = {
    fc.PASS: "PASS: the new code behaves the same as the legacy code on every case",
    fc.BUGS: "FAIL: the new code behaves differently from the legacy code",
    fc.CANNOT_RUN: "FAIL: the new code did not run",
    fc.NEEDS_APPROVAL: "NO BUGS in the cases judged; the others fall under a rule that a person must approve first",
}


def describe(diff: dict[str, Any]) -> list[str]:
    """One difference in words: what the new code gave, what was expected, and the input that shows it."""
    expected, actual = diff.get("expected") or {}, diff.get("actual") or {}
    where = f"row {diff['primary_key']} of table {diff['table']}" if "table" in diff else str(diff["case_id"])
    if not expected or not actual:
        lines = [f"  {where}: {'missing from the new code' if expected else 'should not exist'}"]
    else:
        fields = diff.get("fields") or sorted(k for k in expected if expected[k] != actual.get(k))
        lines = [f"  {where}: " + ", ".join(f"{f} is {_short(actual.get(f))}, expected {_short(expected.get(f))}"
                                             for f in fields)]
    if diff.get("case"):
        lines.append(f"    input: {json.dumps(diff['case'], sort_keys=True, default=str)[:900]}")
    return lines


def _short(value: Any) -> str:
    return json.dumps(value, default=str)[:120]


def render(result: dict[str, Any]) -> str:
    headline = HEADLINE[result["verdict"]]
    if result["approved_rules"]:
        headline = headline.replace("the legacy code", "the legacy code with the approved rules")
    lines = [headline, "", f"Called: {result['entry']}  ({len(result['files'])} files)"]
    if result["verdict"] != fc.CANNOT_RUN:
        for name in ("training", "hidden") if result["training"]["cases"] else ():
            c = result[name]
            lines.append(f"{name.capitalize():9} {c['matched']}/{c['cases']} matched, {c['bugs']} bugs, "
                         f"{c['database_row_differences']} database row differences"
                         + (f"; {c['held_for_rules']} held for a rule, not judged "
                            f"({c['held_same_as_legacy']} same as legacy)" if c["held_for_rules"] else ""))
        if result["training"]["legacy_code_run_percent"] is not None:
            lines.append(f"The training cases ran {result['training']['legacy_code_run_percent']}% of the legacy lines.")
    web = result["web"]
    if web and not web["error"]:
        for part, name in (("requests", "requests to the web server"), ("page", "steps on the page")):
            given, hidden = web[part]["training"], web[part]["hidden"]
            lines.append(f"{name.capitalize()}: {given['same']}/{given['cases']} the same, "
                         f"hidden {hidden['same']}/{hidden['cases']}"
                         + (" (a session stops at its first difference)" if part == "page" and (given["different"] or hidden["different"]) else ""))
    for used in result.get("recorded") or []:
        if used["error"]:
            continue
        lines.append(f"{rec.use_of(used).capitalize()}, {used['name']}: {used['same']}/{used['actions']} recorded actions the same"
                     + (f", {used['database_row_differences']} database row differences" if used["database_row_differences"] else "")
                     + (f"; {used['held_for_rules']} held for a rule" if used["held_for_rules"] else "")
                     + (f"; {used['not_replayed']} not replayed (not JSON, or an id that came before)" if used["not_replayed"] else ""))
        if used["unsteady"]:
            lines.append(f"  In {used['unsteady']} of them the old app does something differently each time; those places were not compared.")
        if used["as_recorded"] is not None and used["as_recorded"] < used["actions"]:
            lines.append(f"  The old app now answers {used['actions'] - used['as_recorded']} of them differently than when they were recorded, "
                         "for example because of the date or something that was not recorded. The comparison is of both apps now.")
    counted = [(name, side["functions"]) for name in ("old", "new") if (side := (result.get("coverage") or {}).get(name)) and side["functions"]]
    if counted:
        lines.append("Functions that ran: " + ", ".join(f"{n['ran']} of {n['total']} in the {name}" + (" code" if at == 0 else "")
                                                        for at, (name, n) in enumerate(counted)) + ".")
    if result["approved_rules"]:
        lines.append("Approved rules, which replace the legacy behaviour: " + ", ".join(result["approved_rules"]))
    if result["rules_to_approve"]:
        lines.append("Rules waiting for approval: " + ", ".join(result["rules_to_approve"]))
    for why, paths in result["left_out"].items():
        lines.append(f"Left out ({why.replace('_', ' ')}): {', '.join(paths[:8])}"
                     + (f" and {len(paths) - 8} more" if len(paths) > 8 else ""))
    if result["unchanged_legacy_files"]:
        lines.append("Same as the legacy file, unchanged: " + ", ".join(result["unchanged_legacy_files"]))
    if result["error"]:
        lines += ["", result["error"]]
    if result["differences"]:
        lines += ["", "First differences (training cases):"]
        for diff in result["differences"]:
            lines += describe(diff)
    if web and web["differences"]:
        lines += ["", "First differences of the web app:"]
        for diff in web["differences"]:
            lines += [f"  {diff['where']}: {diff['part']}, {diff['what']} is {_short(diff['new'])}, expected {_short(diff['old'])}"]
            if diff["sent"] is not None:
                lines.append(f"    sent: {_short(diff['sent'])}")
            lines += [f"    {line}" for line in said(diff.get("ran"))]
    real = [used for used in result.get("recorded") or [] if used["first"]]
    for used in real:
        lines += ["", f"First differences in the {rec.use_of(used)} {used['name']}:"]
        for i, diff in enumerate(used["first"]):
            where = f"action {diff['action']}" + (f", {diff['asked']}" if diff.get("asked") else "") if diff["action"] else "at the end"
            values = used["values"][i] if "values" in used else None
            lines.append(f"  {where}: {diff['part']}" + (f", {values['what']} is {_short(values['new'])}, expected {_short(values['old'])}"
                                                         if values else f", {diff['what']}" if diff["what"] else ""))
            if not values and diff.get("numbers"):
                lines.append("    " + ", ".join(f"{new}, expected {old}" for old, new in diff["numbers"]))
            lines += [f"    {line}" for line in said(diff.get("ran"))]
    if real and not any("values" in used for used in real):
        lines.append("  The values are real data, so only plain numbers are shown. To see them all here: --show-recorded")
    if result["verdict"] == fc.BUGS and not real and not result["differences"] and not (web and web["differences"]):
        lines += ["", "Only hidden cases showed the difference, so there is no example to show: "
                      "the training cases miss this behaviour."]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("--project", help="project.yaml to check against (default: EQUIVGATE_PROJECT)")
    parser.add_argument("--entry", help="what to call, as file.py:function, or the file a program starts with (default: found by name)")
    parser.add_argument("--server", help="the file that starts the new web server (default: found by its variables)")
    parser.add_argument("--show-recorded", action="store_true", help="also print values from recorded real use, which is real data")
    parser.add_argument("--json", action="store_true", help="print the full result as JSON")
    args = parser.parse_args(argv)
    try:
        result = fc.check_folder(args.folder, args.entry, load_project(args.project), server=args.server,
                                 show_recorded=args.show_recorded)
    except (fc.FolderError, ProjectConfigError, FileNotFoundError) as exc:
        print(f"Cannot check: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, default=str) if args.json else render(result))
    return EXIT[result["verdict"]]


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(ROOT_DIR / ".env")  # a setting given in the shell wins
    raise SystemExit(main())
