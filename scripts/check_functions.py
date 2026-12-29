"""Check single functions of a folder of new code against the old ones, through a mapping (module_check/mapping.py).

    python scripts/check_functions.py FOLDER MAPPING.json --project plugins/NAME/project.yaml

MAPPING.json holds a list of mappings, one per old function. Keep it outside FOLDER: it is not part of the new app. Needs
no server and stores nothing. This is an early hint, not a verdict: only scripts/check_folder.py judges the whole app. Exit
status: 0 every function that was checked is the same, 1 one is different, 2 nothing was checked, a mapping was refused, or
new code did not run.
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
from engine.plugins import SystemRunError  # noqa: E402
from engine.project import ProjectConfigError, load_project  # noqa: E402
from module_check import mapping as mp  # noqa: E402

WORDS = {mp.SAME: "SAME", mp.DIFFERENT: "DIFFERENT", mp.NOT_CHECKED: "NOT CHECKED", mp.REFUSED: "MAPPING REFUSED"}


def plain(text: Any) -> str:
    """One line in which new code, or an agent, cannot hide anything that a terminal would obey."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in str(text))


def failure(why: Any) -> str:
    """The reason that nothing was checked. Only its first line begins at the left, so that none can pass for a result."""
    return "Not checked: " + "\n    ".join(plain(line) for line in str(why).split("\n"))


def render(result: dict[str, Any]) -> str:
    lines = []
    for one in result["functions"]:
        lines.append(f"{WORDS[one['status']]:16} {one['legacy']} -> {one['modern'] or 'nothing'}")
        if one["reason"]:
            lines.append(f"  {one['reason']}")
        elif one["calls"]:
            lines.append(f"  {one['calls'] - one['different']} of {one['calls']} recorded calls the same, "
                         f"with {one['answers']} different old answer{'s' if one['answers'] != 1 else ''}")
        if one["not_compared"]:
            lines.append(f"  Not compared: {', '.join(one['not_compared'])}")
        if one["converted"]:
            lines.append(f"  Compared after converting with {', '.join(one['converted'])}")
        lines += [f"  {note}" for note in one["notes"]]
        for diff in one["differences"]:
            lines += [f"  old: {diff['old_call']}", f"  new: {diff['new_call']}"]
            lines += [f"    {name}: {v['new']}, expected {v['old']}" for name, v in diff["fields"].items()]
    if result["unmapped"]:
        lines += ["", "Old functions without a mapping: " + ", ".join(result["unmapped"])]
    if result.get("not_comparable"):
        lines += ["", "Old functions that cannot be checked one by one:"]
        lines += [f"  {name}: {reason}" for name, reason in result["not_comparable"].items()]
    return "\n".join([*map(plain, lines), "", "Only answers and errors are compared, not what a function changes in its inputs.",
                      "This is a hint, not a verdict. Check the whole app with scripts/check_folder.py."])


def exit_status(result: dict[str, Any]) -> int:
    found = {one["status"] for one in result["functions"]}
    if mp.DIFFERENT in found:
        return 1
    return 2 if mp.REFUSED in found or mp.SAME not in found or not all(one["ran"] for one in result["functions"]) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("mapping", help="a JSON file with a list of mappings")
    parser.add_argument("--project", help="project.yaml to check against (default: EQUIVGATE_PROJECT)")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)
    try:
        mappings = json.loads(Path(args.mapping).read_text(encoding="utf-8"))
        if not isinstance(mappings, list):
            raise mp.MappingError("The mapping file must hold a list")
        folder = Path(args.folder).resolve()
        if not folder.is_dir():
            raise fc.FolderError(f"{args.folder} is not a folder")
        project = load_project(args.project)
        files, _ = fc.read_folder(folder, project)
        old = mp.OldCalls.record(project, project.baseline_path)
        result = mp.check_functions(files, mappings, old, project.state, project.baseline_path)
    except (OSError, ValueError, ProjectConfigError, SystemRunError) as exc:
        print(failure(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2) if args.json else render(result))
    return exit_status(result)


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(ROOT_DIR / ".env")  # a setting given in the shell wins
    raise SystemExit(main())
