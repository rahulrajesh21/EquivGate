"""The pull request check: judge the code in a pull request with settings the pull request cannot change.

    python scripts/check_pr.py --trusted DEFAULT_BRANCH_CHECKOUT --head PULL_REQUEST_CHECKOUT

Run by integrations/github/equivgate.yml. The settings are ``.github/equivgate.json`` on the default branch:

    project         the EquivGate project file, inside the EquivGate checkout (required)
    legacy          the folder with the old code; left out whole, so new code that calls it fails
    folder          the folder the new code imports from (default: the repository itself)
    entry           file.py:function to call, or the file a program starts with (default: found by name)
    server          the file that starts the new web server, for a project with a web app (default: found by name)
    approved_rules  rules a person has approved; the new code must follow them instead of the legacy code

Nothing from the pull request runs outside the sandbox. Exit status: 0 no bugs, 1 the code behaves differently,
2 it could not be checked. When cases are held for a rule nobody has approved the status is 0, because no code change
would settle it; the workflow then keeps a separate "EquivGate rules" status pending until a person decides.
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from control import folder_check as fc  # noqa: E402
from engine.project import ProjectConfigError  # noqa: E402
from scripts.check_folder import EXIT, render  # noqa: E402

SETTINGS = fc.SETTINGS


def read_settings(trusted: Path) -> dict[str, Any]:
    try:
        text = (trusted / SETTINGS).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise fc.FolderError(f"The default branch has no {SETTINGS}") from None
    return fc.parse_settings(text)


def check(trusted: Path, head: Path) -> dict[str, Any]:
    settings = read_settings(trusted)
    head = head.resolve()
    project = fc.settings_project(settings)
    if not project.baseline_path.is_file():
        project.seed()
    return fc.check_folder(fc.inside(head, settings.get("folder", ".")), settings.get("entry"), project,
                           leave_out=[fc.inside(head, settings["legacy"])] if settings.get("legacy") else (),
                           approved_rules=settings.get("approved_rules", ()), server=settings.get("server"))


def show(text: str) -> None:
    """Print to the job log. The text can quote the pull request's code, so GitHub must not read commands in it."""
    if os.getenv("GITHUB_ACTIONS") != "true":
        print(text, flush=True)
        return
    token = secrets.token_hex(16)
    print(f"::stop-commands::{token}\n{text}\n::{token}::", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--trusted", type=Path, required=True, help="checkout of the default branch: the settings")
    parser.add_argument("--head", type=Path, required=True, help="checkout of the pull request: the code to judge")
    args = parser.parse_args(argv)
    try:
        result = check(args.trusted, args.head)
    except (fc.FolderError, ProjectConfigError, FileNotFoundError) as exc:
        show(f"Cannot check: {exc}\nThe settings are {SETTINGS} on the default branch; a pull request cannot change them.")
        return EXIT[fc.CANNOT_RUN]
    show(render(result))
    waiting = result["verdict"] == fc.NEEDS_APPROVAL
    if waiting:
        show("\nNo code change is needed for the held cases: a person decides on the rule.")
    if result["verdict"] in {fc.PASS, fc.NEEDS_APPROVAL} and os.getenv("GITHUB_OUTPUT"):
        rules = ", ".join(result["rules_to_approve"])
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write(f"state={'pending' if waiting else 'success'}\n")
            out.write(f"description={f'A person must decide: {rules}' if waiting else 'No rule is waiting'}"[:139] + "\n")
    return 0 if waiting else EXIT[result["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
