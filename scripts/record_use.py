"""Record how the old app is really used, so that every check replays it on the old and the new app.

    python scripts/record_use.py web     --project P --database DB --server http://localhost:4200 [--port 4300]
    python scripts/record_use.py program --project P --database DB --name NAME -- COMMAND ...
    python scripts/record_use.py add     --project P --database DB actions.jsonl
    python scripts/record_use.py simulate --project P [--actions 1000] [--seed 1] [--name simulated]
    python scripts/record_use.py list    --project P
    python scripts/record_use.py show    --project P NAME [NUMBER]
    python scripts/record_use.py remove  --project P NAME

DB is the database the old app uses; it is only read. ``web`` gives a second address to the old app: use the app there
until you press Ctrl-C. ``program`` runs the old command as always, and can stand in its place. ``add`` takes actions
the old app already logged, with DB as it was before the first one. ``simulate`` needs no people: made-up ones use the old
app, as ``web.use`` in the project file says. ``show`` lists what was done, or everything about one action. Recordings hold real data and stay in
data/recordings on this computer.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qsl, unquote

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from control import recordings as rec  # noqa: E402
from engine.project import Project, ProjectConfigError, load_project  # noqa: E402


def _web(project: Project, args: argparse.Namespace) -> int:
    with rec.Recorder(project, args.server, args.database, args.port, args.name) as recorder:
        print(f"Recording {recorder.recording.name}. Use the old app at {recorder.url} (not at its own address), then press Ctrl-C.",
              flush=True)
        stop = threading.Event()
        for name in (signal.SIGINT, signal.SIGTERM):  # also for a recorder that runs in the background
            signal.signal(name, lambda *_: stop.set())
        while not stop.wait(1):
            pass
    print(f"\nRecorded {recorder.kept} requests in {recorder.recording.folder}")
    if recorder.full:
        print(f"The recording is full: requests after the first {rec.MAX_ACTIONS} were passed on but not recorded.")
    if recorder.lost:
        print(f"{recorder.lost} requests were not recorded: no answer, too large or compressed. The replay may differ from what happened.")
    if recorder.signed_in:
        print(f"{recorder.signed_in} requests carried a sign-in header, which is not kept: the old app may refuse them in a replay.")
    if recorder.people.strangers:
        print(f"{recorder.people.strangers} browsers came with cookies from before the recording, which are not kept. If those people were "
              "signed in already, the replay cannot do what they did: record again and sign in after the recorder has started.")
    if recorder.passwords.replaced:
        print(f"{recorder.passwords.replaced} requests held a password. Made-up ones were recorded instead.")
        if not recorder.passwords.can_sign_in:
            print("The project file has no web.sign_in, so people cannot sign in with them in a replay (see guide/activity-log.md).")
    if not recorder.kept:
        rec.remove(project, recorder.recording.name)
        print("Nothing was recorded, so the recording was removed.")
    return 0


def _simulate(project: Project, args: argparse.Namespace) -> int:
    from control.simulated_use import simulate

    done = simulate(project, args.actions, args.seed, args.name, args.database, lambda line: print(line, flush=True))
    print(f"Recorded {done.actions} actions of simulated people, who used {len(done.used)} different things in the old app (seed {args.seed}).")
    if done.lost:
        print(f"{done.lost} requests were not recorded: no answer, too large or compressed.")
    if done.shut_out:
        print(f"{done.shut_out} times nobody could sign in any more, and it went on from the data before that. See web.use.never and keep.")
    for place in done.crashes:
        print(f"The old app crashed and was started again: {place}")
    return 0


def _line(number: int, action: dict) -> str:
    """One line of a log: who did what, and what the old app answered."""
    if "method" not in action:
        return f"{number:5}  {action['line'][:160]}"
    who = "somebody" if action["as"] is None else f"person {action['as']}"
    body = action["body"].get("text", "a file") if action["body"] != {"text": ""} else ""
    if "x-www-form-urlencoded" in (action.get("type") or ""):
        body = ", ".join(f"{name}={'***' if rec.PASSWORD_FIELD.search(name) else value}" for name, value in parse_qsl(body))
    elif "multipart" in (action.get("type") or ""):
        body = "a file"
    answer = action["answer"]
    return (f"{number:5}  {who:<10} {action['method']:<5} {unquote(action['path'])}" + (f"  [{body[:120]}]" if body else "")
            + f"  -> {answer['status']}" + (f" {answer['location']}" if answer.get("location") else ""))


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv[argv.index("--") + 1:] if "--" in argv else []
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    todo = parser.add_subparsers(dest="todo", required=True)
    parsers = {name: todo.add_parser(name) for name in ("web", "program", "add", "simulate", "list", "show", "remove")}
    for name, sub in parsers.items():
        sub.add_argument("--project", help="project.yaml (default: EQUIVGATE_PROJECT)")
        if name in {"web", "program", "add"}:
            sub.add_argument("--database", type=Path, required=True)
            sub.add_argument("--name", required=name == "program")
        if name in {"show", "remove"}:
            sub.add_argument("name")
    parsers["web"].add_argument("--server", required=True)
    parsers["web"].add_argument("--port", type=int, default=0, help="for the address to use while recording (default: a free one)")
    parsers["add"].add_argument("actions", type=Path)
    parsers["show"].add_argument("number", type=int, nargs="?")
    parsers["simulate"].add_argument("--actions", type=int, default=1000, help="how many to record, over all the days (default: 1000)")
    parsers["simulate"].add_argument("--seed", type=int, default=1, help="another number gives other people and actions")
    parsers["simulate"].add_argument("--name", default="simulated", help="the recordings are NAME-1, NAME-2, ...")
    parsers["simulate"].add_argument("--database", type=Path, help="what the first day starts with (default: the project's sample data)")
    args = parser.parse_args(argv[:argv.index("--")] if "--" in argv else argv)
    if (args.todo == "program") != bool(command):
        parser.error("the old command goes after --, and only with program")
    try:
        project = load_project(args.project)
        if args.todo == "web":
            return _web(project, args)
        if args.todo == "simulate":
            return _simulate(project, args)
        if args.todo == "program":
            status, said = rec.run_program(project, args.database, command, args.name)
            print(said, file=sys.stderr)
            return status if status >= 0 else 128 - status
        if args.todo == "add":
            made, kept = rec.add_actions(project, args.database, args.actions, args.name)
            print(f"Recorded {kept} actions in {made.folder}")
        elif args.todo == "remove":
            rec.remove(project, args.name)
            print(f"Removed {args.name}")
        elif args.todo == "show":
            actions = rec.recording(project, args.name).actions()
            if args.number is None:
                print("\n".join(_line(number, action) for number, action in enumerate(actions, 1)))
                return 0
            if not 1 <= args.number <= len(actions):
                raise rec.RecordingError(f"{args.name} has {len(actions)} actions")
            print(json.dumps(actions[args.number - 1], indent=2, ensure_ascii=False))
        else:
            found = rec.recordings(project)
            print("\n".join(f"{r.name}  {len(r.actions())} {r.kind}, {r.recorded_at}{', simulated' if r.simulated else ''}" for r in found) or "No recordings")
    except (rec.RecordingError, ProjectConfigError, OSError) as exc:
        print(f"Cannot do this: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(ROOT_DIR / ".env")
    raise SystemExit(main())
