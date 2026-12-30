"""Let an agent of EquivGate Pilot write the mapping of a folder of new code, then check its functions with it.

    python scripts/map_functions.py FOLDER [--project ID] [--model NAME] [--effort low]

Needs EquivGate's server and EquivGate Pilot, running and signed in. The agent can only open the files that EquivGate
chose and send the mapping (control/mappings.py). EquivGate locks the mapping, tests the functions, and prints the result
here; the agent never sees it. ``--project`` is needed only where the folder's repository has no .github/equivgate.json.

This is an early hint, not a verdict: only a check of the whole app can pass it. Exit status: 0 every function that was
checked is the same, 1 one is different, 2 nothing was checked or new code did not run.

EQUIVGATE_URL is the server (default http://127.0.0.1:7777), EQUIVGATE_TOKEN a token for it (default: a development one),
and EQUIVGATE_PILOT the program (default: the app or the daemon in integrations/river-pilot/equivgate-pilot/dist).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.check_functions import exit_status, failure, render  # noqa: E402

FLAG, CONFIG = "equivgate-mapper", ".equivgate-mapping.json"  # as in the Pilot's src/mapper.rs
DIST = ROOT_DIR / "integrations/river-pilot/equivgate-pilot/dist"
PROGRAMS = (DIST / "EquivGate Pilot.app/Contents/MacOS/equivgate-pilot", DIST / "equivgate-pilot-linux/equivgate-pilot",
            DIST / "equivgate-pilot-daemon")


class Failed(RuntimeError):
    pass


def call(method: str, path: str, token: str | None = None, body: Any = None) -> Any:
    url = (os.environ.get("EQUIVGATE_URL") or "http://127.0.0.1:7777").rstrip("/")
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})}
    request = urllib.request.Request(url + path, method=method, headers=headers,
                                     data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        try:
            why = json.loads(exc.read()).get("detail")
        except ValueError:
            why = exc.reason
        raise Failed(f"EquivGate refused: {why}") from exc
    except OSError as exc:
        raise Failed(f"EquivGate's server is not reachable at {url}: {exc}") from exc


def program() -> str:
    named = os.environ.get("EQUIVGATE_PILOT")
    found = named or next((str(p) for p in PROGRAMS if p.is_file()), None)
    if not found:
        raise Failed("EquivGate Pilot is not built. See integrations/river-pilot/equivgate-pilot/build-app.sh")
    return found


def ask_agent(pilot: str, job: dict[str, Any], model: str | None, effort: str | None, patience: int) -> str:
    """Start the agent in an empty folder of its own and wait until its turn ends. Returns its last words."""
    home = Path(tempfile.mkdtemp(prefix="equivgate-mapper-"))
    config = home / CONFIG
    try:
        with open(os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
            url = (os.environ.get("EQUIVGATE_URL") or "http://127.0.0.1:7777").rstrip("/")
            json.dump({"url": url, "mapping_id": job["mapping_id"], "token": job["token"]}, file)
        command = [pilot, "cli", "thread", "new", "-", "--flag", FLAG, "--cwd", str(home), "--title", "Map functions",
                   "--wait", "--timeout", str(patience), *(["--model", model] if model else []), *(["--effort", effort] if effort else [])]
        try:
            done = subprocess.run(command, input=job["prompt"], capture_output=True, text=True, timeout=patience + 60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Failed(f"EquivGate Pilot did not answer: {exc}") from exc
        if done.returncode:
            raise Failed(f"The agent did not finish: {(done.stderr or done.stdout).strip()[-600:]}")
        return done.stdout.strip()
    finally:
        config.unlink(missing_ok=True)  # the job is over, and with it the token. The empty folder stays: the thread names it


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("--project", help="the project's id, as in its project.yaml")
    parser.add_argument("--model")
    parser.add_argument("--effort")
    parser.add_argument("--timeout", type=int, default=900, help="seconds the agent may take (default: 900)")
    parser.add_argument("--json", action="store_true", help="print the job with its mapping as JSON")
    args = parser.parse_args(argv)
    try:
        pilot = program()
        token = os.environ.get("EQUIVGATE_TOKEN") or call("GET", "/api/auth/demo-tokens")["engineer"]["token"]
        folder = str(Path(args.folder).expanduser().resolve())
        job = call("POST", "/api/mappings", token, {"folder": folder, **({"project": args.project} if args.project else {})})
        print(f"The agent maps {job['functions']} old functions...", file=sys.stderr)
        failed, said = None, ""
        try:
            said = ask_agent(pilot, job, args.model, args.effort, args.timeout)
        except Failed as exc:  # it may have sent the mapping before it failed
            failed = exc
        while (found := call("GET", f"/api/mappings/{job['mapping_id']}", token))["status"] == "CHECKING":
            time.sleep(0.5)
        if found["status"] != "DONE":
            raise Failed(found["error"] or failed or f"The agent sent no mapping that fits. It said: {said[-600:] or 'nothing'}")
    except Failed as exc:
        print(failure(exc), file=sys.stderr)
        return 2
    print(json.dumps(found, indent=2) if args.json else render(found["result"]))
    return exit_status(found["result"])


if __name__ == "__main__":
    raise SystemExit(main())
