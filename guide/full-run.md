# A full run

[Back to the README](../README.md)

In a full run EquivGate plans the migration, River Pilot writes the code, and EquivGate judges it, asks for approvals and ends with a signed certificate. The new code is always Python. If the code is already written, you do not need this: [check the folder](../README.md#check-your-own-app).

```mermaid
flowchart TB
    Start["<b>Start</b><br/>pins the cases, the database and the old code"] --> Loop1["<b>Loop 1</b><br/>River Pilot writes the code and may<br/>check it on known cases as often as it likes"]
    Loop1 -->|one final version| Known{"Known cases<br/>all the same?"}
    Known -->|no| Failed
    Known -->|yes| Hidden{"Hidden cases<br/>all the same?"}
    Hidden -->|no| Failed["<b>Failed</b>"]
    Hidden -->|yes, but a rule is open| Rule["<b>A person approves the rule</b><br/>not the one who started the run"]
    Rule --> Loop2["<b>Loop 2</b><br/>the approved rule is added,<br/>and all cases run again"]
    Hidden -->|yes| Cert["<b>Signed certificate</b>"]
    Loop2 -->|all the same| Cert
    Loop2 -->|a difference| Failed
    Cert --> Shadow["<b>Shadow release</b>"] --> Second["<b>A second person approves</b>"] --> Release["<b>Production release</b>"]
```

EquivGate has no agents of its own: it waits until River Pilot, or another program with the run's token, sends the code. See [River Pilot in a full run](#river-pilot-in-a-full-run).

## Start one

```bash
# make the sample data and clear earlier runs, checks and the ledger
.venv/bin/python scripts/reset_demo.py

# the server and two workers, on http://localhost:7777
.venv/bin/python app.py

# the console, on http://localhost:3000
cd frontend && npm ci && npm run dev
```

`EQUIVGATE_PROJECT` in `.env` chooses the project. `stock_ledger` and `timeoff` cannot be used here: they only check finished code. `reset_demo.py` deletes the whole control database, so do not run it where you want to keep something.

*Production deployment*: run `app.py` with `EQUIVGATE_EMBEDDED_WORKERS=0` and dedicated workers (`python -m control.worker`) backed by PostgreSQL (`EQUIVGATE_DATABASE_URL`, e.g., `docker compose up -d`).

*The legacy demo apps in a browser*:
```bash
# a Notion-like workspace: http://127.0.0.1:4100
.venv/bin/python -m plugins.notion_workspace.fixtures.seed_data
node plugins/notion_workspace/legacy/server.js

# a small notes app: http://127.0.0.1:4200
.venv/bin/python -m plugins.quick_notes.fixtures.seed_data
NOTES_DB_PATH=data/quick_notes.db node plugins/quick_notes/legacy/server.js
```

*Migrated Notion web app* (after a run; the same frontend on the Python backend):
```bash
NOTION_DB_PATH=data/notion_master.db .venv/bin/python workspace/runs/<run_id>/modern_notion_app.py   # http://127.0.0.1:4101
```

*Check the console's code*: `cd frontend && npx tsc --noEmit && npx eslint .`

## Where things are

| Part | Code |
|---|---|
| Runs and their states, jobs and workers | `control/runs.py`, `control/queue.py`, `control/worker.py` |
| Approvals and releases | `control/gates.py`, `control/release.py` |
| Submitted code, stored by its hash | `control/candidates.py`, `engine/artifacts.py` |
| Replays of known and hidden cases | `control/verification.py`, `engine/replay.py`, `engine/inputs.py` |
| Comparing, sorting differences, rules | `engine/comparison.py`, `engine/classifier.py`, `engine/rules.py` |
| Certificate and ledger | `engine/certificate.py`, `engine/signing.py`, `engine/ledger.py` |
| River Pilot's side: tasks, checks, the final code | `control/external.py`, `control/jobs.py` |
| The plan and the checks of one module | `module_check/` |
| Sign-in and permissions | `auth/` |

## Control, Security & Durability Plane
- **Server-authoritative state machine**: Moves every run along `CREATED -> GENERATING -> AWAITING_APPROVAL -> APPROVED -> VERIFYING -> CERTIFIED -> SHADOW_RELEASED -> RELEASED` (or `FAILED` / `CANCELLED`) using optimistic version checks so concurrent writers cannot race, while logging every transition.
- **Durable job queue & workers**: Leases jobs with heartbeats, reclaims stale leases after worker crashes, enforces timeouts and cancellations, and allows at most one active job per run. A run that waits for code keeps no worker busy. Workers settle runs strictly from deterministic replay evidence rather than agent prose.
- **Zero-trust auth & RBAC**: Enforces HS256 JWT authentication and scoped permissions on every action, disables dev-only helpers in production, and refuses every write outside `/api/`, so all state changes go through the gates.
- **Separation of duties**: Requires rule approvals from an authorized compliance role distinct from the run submitter, and requires `PRODUCTION` cutovers to follow a `SHADOW` release plus a second approver distinct from both the submitter and committer.
- **Multi-module candidate registry**: Validates Python syntax, relative importable module structure, and size/file limits (up to 64 modules), then stores each module and manifest immutably by SHA-256 hash.

## Checking one module at a time

EquivGate splits the old code into one task per module, so agents can work at the same time without sharing a file. River Pilot may group the tasks its own way, and can send any module to `check-module` before the whole is ready. The checks use the known cases only, and no AI. A module that is wrong comes back with the function, what the old code does, what the new code did and what to fix.

- **Python**: the names and parameters must be there. Then calls recorded from the old code are repeated on the new module, with exact `Decimal` scale, and the module takes the old one's place in a copy of the old system for a replay.
- **Java and Node.js**: the calls between files, the constants and the database rows before and after are recorded once. The new Python module is then run alone, and every other module answers from that recording.
- **Web apps** (`app:` in `project.yaml`): one more task is the web server (`handle_request` plus a standard-library `serve()`). It must answer a script of browser requests with the same status, Content-Type, JSON and rows as the old server. The frontend files are carried over unchanged, under `web/`. The final code is checked for this too, once more with its own engine and database, and its server must start in the sandbox: a run with a missing or broken web server fails.
- **Loop 2**: the old code is recorded again with the approved rule's values, so only the modules that the rule changes fail until they are updated.

## Deterministic Verification, Holdout & Evidence Plane
- **Isolated sandbox execution**: Runs untrusted candidate bundles with an empty environment inside a private directory—using throwaway Docker containers with no network, read-only root, dropped capabilities, and resource limits in production, or macOS seatbelt isolation locally.
- **The old app has no network either**: While the old app is checked, it reaches nothing but itself, so a check cannot send a real message, charge a card or change a database server that is in use. On macOS the system refuses it for the app and every program it starts. On Linux only Node.js apps are held back, and not the programs they start. Legacy *Python functions* run inside EquivGate and are not held back at all: do not check any that contact other services.
- **Pluggable legacy adapters**: Executes and traces line coverage uniformly across Python, compiled Java (via JDI), and Node.js (via V8 Inspector), with forked SQLite state clones and row-by-row comparisons.
- **Hidden holdout & anti-overfitting**: Pins training inputs, baseline database state, and a freshly seeded holdout set by SHA-256 at run start. Generators only ever see training results; holdout evaluation runs independently on the worker and redacts case details from submitters.
- **Cryptographic audit trail & cutover**: Chains every event into a global SHA-256 hash-linked, trigger-protected append-only ledger, builds **Ed25519-signed** Cutover Certificates solely from ledger entries, and re-verifies the signature, ledger chain, candidate hashes, legacy hashes, and pinned inputs before permitting shadow or production release.

## River Pilot in a full run

The run's submitter gets the agent a token that works for that run only. The agent reads its tasks, checks modules and candidates, and submits one final candidate per loop.

`integrations/river-pilot/equivgate-migrate/` is the skill a River Pilot lead agent follows. The [plan](river-pilot-plan.md) has the design, the security set-up and the results of every trial.
