#!/usr/bin/env python3
"""EquivGate client for River Pilot agents (standard library only).

Settings come from a JSON file {"url": ..., "run_id": ..., "token": ...}: --config PATH, else $EQUIVGATE_CONFIG,
else the first .equivgate.json found walking up from the current folder or from the git repository's main
folder (so every worktree finds the lead's file). Never print or copy the token.

Commands:
  tasks [--out DIR]            List the tasks; with --out, write DIR/<task>/BRIEF.md and DIR/<task>/_legacy/...
  check-module TASK [--dir D]  Send TASK's owned files (read from D, default .) to EquivGate's verifier.
  check-candidate [--dir D]    Training replay of every task's owned files from D (not recorded).
  submit [--dir D]             Submit every task's owned files from D as the final candidate for this loop.
  progress [--wait]            Run state; with --wait, poll until EquivGate needs nothing more from you.

Exit codes: 0 ok / passed, 1 check failed or run failed, 2 usage or setup error, 3 EquivGate refused (HTTP 4xx).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CONFIG_NAME = ".equivgate.json"


def _find_config(explicit: str | None) -> Path:
    if explicit or os.getenv("EQUIVGATE_CONFIG"):
        return Path(explicit or os.environ["EQUIVGATE_CONFIG"]).expanduser()
    roots = [Path.cwd()]
    try:
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, timeout=10).stdout.strip()
        if common:
            roots.append(Path(common).parent)
    except (OSError, subprocess.SubprocessError):
        pass
    for root in roots:
        for folder in (root, *root.parents):
            if (folder / CONFIG_NAME).is_file():
                return folder / CONFIG_NAME
    raise SystemExit(f"error: no {CONFIG_NAME} found (pass --config or set EQUIVGATE_CONFIG)")


class Client:
    def __init__(self, config: Path) -> None:
        data = json.loads(config.read_text(encoding="utf-8"))
        self.url, self.run_id, self.token = data["url"].rstrip("/"), data["run_id"], data["token"]

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 900) -> dict:
        req = urllib.request.Request(
            f"{self.url}/api/runs/{self.run_id}/{path}", method=method,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail).get("detail", detail)
            except ValueError:
                pass
            print(json.dumps({"refused": exc.code, "detail": detail}, indent=2))
            raise SystemExit(3) from None
        except urllib.error.URLError as exc:
            print(f"error: EquivGate is not reachable at {self.url}: {exc.reason}", file=sys.stderr)
            raise SystemExit(2) from None


def _owned(task: dict, folder: Path) -> dict[str, str]:
    files = {}
    for rel in task["owned_files"]:
        path = folder / rel
        if path.is_file():
            files[rel] = path.read_text(encoding="utf-8")
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="equivgate.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("--config")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_tasks = sub.add_parser("tasks")
    p_tasks.add_argument("--out")
    p_mod = sub.add_parser("check-module")
    p_mod.add_argument("task")
    p_mod.add_argument("--dir", default=".")
    for name in ("check-candidate", "submit"):
        sub.add_parser(name).add_argument("--dir", default=".")
    p_prog = sub.add_parser("progress")
    p_prog.add_argument("--wait", action="store_true")
    p_prog.add_argument("--timeout", type=float, default=1800)
    args = parser.parse_args(argv)
    client = Client(_find_config(args.config))

    if args.cmd == "tasks":
        plan = client.call("GET", "tasks")
        if args.out:
            out = Path(args.out)
            for task in plan["tasks"]:
                folder = out / task["id"]
                for rel, source in task["legacy_sources"].items():
                    target = folder / "_legacy" / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(source, encoding="utf-8")
                (folder / "BRIEF.md").write_text(task["brief"], encoding="utf-8")
        print(json.dumps({
            "loop": plan["loop"], "language": plan["language"], "entry": plan["entry"],
            "approved_rules": plan["approved_rules"], "rule_note": plan["rule_note"],
            "tasks": [{k: t[k] for k in ("id", "title", "legacy_files", "owned_files", "is_entry")}
                      for t in plan["tasks"]],
        }, indent=2))
        return 0

    if args.cmd == "check-module":
        task = next((t for t in client.call("GET", "tasks")["tasks"] if t["id"] == args.task), None)
        if task is None:
            print(f"error: unknown task {args.task}", file=sys.stderr)
            return 2
        files = _owned(task, Path(args.dir))
        if not files:
            print(f"error: none of {task['owned_files']} exists under {args.dir}", file=sys.stderr)
            return 2
        verdict = client.call("POST", "check-module", {"task": args.task, "files": files})
        print(json.dumps(verdict, indent=2, default=str))
        return 0 if verdict["ok"] else 1

    if args.cmd in ("check-candidate", "submit"):
        plan = client.call("GET", "tasks")
        files: dict[str, str] = {}
        missing = []
        for task in plan["tasks"]:
            got = _owned(task, Path(args.dir))
            missing += [rel for rel in task["owned_files"] if rel not in got]
            files.update(got)
        if missing:
            print(f"error: missing files under {args.dir}: {missing}", file=sys.stderr)
            return 2
        if args.cmd == "check-candidate":
            result = client.call("POST", "check-candidate", {"files": files})
            print(json.dumps(result, indent=2, default=str))
            replay = result["replay"]
            clean = not replay.get("migration_bug_count") and not replay.get("db_row_mismatch_count")
            return 0 if clean and replay.get("status") != "SANDBOX_ERROR" else 1
        print(json.dumps(client.call("POST", "candidates", {"files": files}), indent=2))
        return 0

    deadline = time.monotonic() + args.timeout
    while True:
        state = client.call("GET", "progress")
        busy = state["state"] in ("CREATED", "GENERATING", "APPROVED", "VERIFYING") and not state["waiting_for_code"]
        if not args.wait or not busy or time.monotonic() > deadline:
            print(json.dumps(state, indent=2, default=str))
            return 1 if state["state"] == "FAILED" else 0
        time.sleep(5)


if __name__ == "__main__":
    sys.exit(main())
