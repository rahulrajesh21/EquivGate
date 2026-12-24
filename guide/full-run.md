# A full run

[Back to the README](../README.md)

In a full run EquivGate plans the migration, has the code written, judges it, asks for approvals and ends with a signed certificate. The new code is always Python. If the code is already written, you do not need this: [check the folder](../README.md#check-your-own-app).

```mermaid
flowchart TB
    Start["<b>Start</b><br/>pins the cases, the database and the old code"] --> Loop1["<b>Loop 1</b><br/>one agent, the swarm or an outside agent writes the code"]
    Loop1 --> Known{"Known cases<br/>all the same?"}
    Known -->|no: try again| Loop1
    Known -->|yes| Hidden{"Hidden cases<br/>all the same?"}
    Hidden -->|no| Failed["<b>Failed</b>"]
    Hidden -->|yes, but a rule is open| Rule["<b>A person approves the rule</b><br/>not the one who started the run"]
    Rule --> Loop2["<b>Loop 2</b><br/>the approved rule is added,<br/>and all cases run again"]
    Hidden -->|yes| Cert["<b>Signed certificate</b>"]
    Loop2 -->|all the same| Cert
    Loop2 -->|a difference| Failed
    Cert --> Shadow["<b>Shadow release</b>"] --> Second["<b>A second person approves</b>"] --> Release["<b>Production release</b>"]
```

`generator` says who writes the code: `agent` (one agent), `swarm` (EquivGate's team) or `external` (an outside agent). All three go through the same checks and approvals.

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

*Migrated Notion web app* (after a swarm run; the same frontend on the Python backend):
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
| One agent | `agno_core/` |
| The swarm | `swarm/` |
| An outside agent | `control/external.py` |
| Sign-in and permissions | `auth/` |

## Control, Security & Durability Plane
- **Server-authoritative state machine**: Moves every run along `CREATED -> GENERATING -> AWAITING_APPROVAL -> APPROVED -> VERIFYING -> CERTIFIED -> SHADOW_RELEASED -> RELEASED` (or `FAILED` / `CANCELLED`) using optimistic version checks so concurrent writers cannot race, while logging every transition.
- **Durable job queue & workers**: Leases generation and verification jobs with heartbeats, reclaims stale leases after worker crashes, enforces timeouts and cancellations, and allows at most one active job per run. Workers settle runs strictly from deterministic replay evidence rather than agent prose.
- **Zero-trust auth & RBAC**: Enforces HS256 JWT authentication and scoped permissions on every action, disables dev-only helpers in production, and blocks direct AgentOS mutation routes so all state changes go through gated server workflows.
- **Separation of duties**: Requires rule approvals from an authorized compliance role distinct from the run submitter, and requires `PRODUCTION` cutovers to follow a `SHADOW` release plus a second approver distinct from both the submitter and committer.
- **Multi-module candidate registry**: Validates Python syntax, relative importable module structure, and size/file limits (up to 64 modules), then stores each module and manifest immutably by SHA-256 hash.

## Generation Plane: Single-Agent vs. Polyglot Swarm
1. **Single-Agent Workflow**:
   - **Loop 1**: Runs legacy analysis and regulatory auditing in parallel, then iterates code generation against deterministic training replay until zero unexplained migration bugs remain.
   - **Loop 2**: Triggered server-side only after all pending rules are approved, patching the candidate for the approved rules until training and holdout replays achieve full equivalence.
2. **Multi-Agent Migration Swarm**:
   - **Coordinator & Planner**: Splits Python, Java, or Node.js legacy systems into disjoint per-module tasks, caps parallel workers balanced by legacy size, and pairs one Verifier per two Workers.
   - **Append-only Board & Mention Router**: Publishes every post to an append-only board for human observability (rendered as an interactive Hive Graph). Agents cannot read the board—each receives only posts that `@mention` it, while the board enforces file ownership, a 3-attempt cap, and structured critique schemas.
   - **Deterministic Module Verification**:
     - *Python legacy*: Checks static contracts, replays recorded legacy calls with exact `Decimal` scale, swaps each modern module into a copy of the legacy system for training replay, and uses a model reviewer to probe uncovered legacy branches with literal-argument test calls verified in the sandbox.
     - *Java & Node.js legacy*: Records cross-file legacy calls, constants, and before/after SQLite snapshots once during training execution into tagged JSON, then verifies each Python module independently in the sandbox with every sibling module stubbed to return its recorded legacy answers.
     - *Legacy web apps* (`app:` in `project.yaml`): One more task ports the legacy web server to Python (`handle_request` plus a standard-library `serve()`). The legacy server answers a script of browser requests once, and each response and the database rows after it are recorded. The Python server must give the same status, Content-Type, JSON and rows, with the engine stubbed from that recording. The frontend files are carried into the candidate unchanged under `web/`, so the run's workspace holds the whole app.
   - **Swarm Loop 2**: Re-records the legacy reference with approved rule parameters, triages all completed modules in parallel, reopens only the affected module(s) from their verified versions, and merges the updated branches.

```mermaid
flowchart TB
    subgraph Board["Shared board (swarm_messages, append-only)"]
        R["MentionRouter<br/>delivers a post + payload<br/>only to the agents it tags"]
    end

    C["@Coordinator<br/>plans tasks, assigns, handles escalations"]

    subgraph Pod1["Pod 1"]
        W1["@Worker-1<br/>own branch, owned files only"]
        W2["@Worker-2<br/>own branch, owned files only"]
        V1["@Verifier-1<br/>no LLM: static, probe, swap-in"]
    end

    subgraph Pod2["Pod 2"]
        W3["@Worker-3"]
        W4["@Worker-4"]
        V2["@Verifier-2"]
    end

    INT["Integration<br/>assert disjoint files, merge branches"]
    HUM["Human review<br/>(console Graph / Board tabs)"]
    LOOP["Loop 1 gates<br/>training replay → hidden holdout"]

    C <--> R
    W1 <--> R
    W2 <--> R
    W3 <--> R
    W4 <--> R
    V1 <--> R
    V2 <--> R

    W1 -. "reviewed by" .-> V1
    W2 -. "reviewed by" .-> V1
    W3 -. "reviewed by" .-> V2
    W4 -. "reviewed by" .-> V2

    C -- "all tasks DONE" --> INT
    INT -- "multi-module candidate (source: swarm)" --> LOOP
    C -- "ESCALATED task" --> HUM
    Board -. "every post readable by humans" .-> HUM
```

## Deterministic Verification, Holdout & Evidence Plane
- **Isolated sandbox execution**: Runs untrusted candidate bundles with an empty environment inside a private directory—using throwaway Docker containers with no network, read-only root, dropped capabilities, and resource limits in production, or macOS seatbelt isolation locally.
- **The old app has no network either**: While the old app is checked, it reaches nothing but itself, so a check cannot send a real message, charge a card or change a database server that is in use. On macOS the system refuses it for the app and every program it starts. On Linux only Node.js apps are held back, and not the programs they start. Legacy *Python functions* run inside EquivGate and are not held back at all: do not check any that contact other services.
- **Pluggable legacy adapters**: Executes and traces line coverage uniformly across Python, compiled Java (via JDI), and Node.js (via V8 Inspector), with forked SQLite state clones and row-by-row comparisons.
- **Hidden holdout & anti-overfitting**: Pins training inputs, baseline database state, and a freshly seeded holdout set by SHA-256 at run start. Generators only ever see training results; holdout evaluation runs independently on the worker and redacts case details from submitters.
- **Cryptographic audit trail & cutover**: Chains every event into a global SHA-256 hash-linked, trigger-protected append-only ledger, builds **Ed25519-signed** Cutover Certificates solely from ledger entries, and re-verifies the signature, ledger chain, candidate hashes, legacy hashes, and pinned inputs before permitting shadow or production release.

## River Pilot in a full run

Start a run with `generator: "external"` and an outside agent writes the code, while EquivGate's hidden cases, approvals and certificate stay the same. The run's submitter gets the agent a token that works for that run only. The agent reads its tasks, checks modules and candidates, and submits one final candidate per loop.

- `integrations/river-pilot/equivgate-migrate/` is the skill a River Pilot lead agent follows.
- `EQUIVGATE_SWARM_BRAIN=river` keeps EquivGate's own swarm and lets a River Pilot agent write each module.

The [plan](../swarm/river-pilot-integration-plan.md) has the design, the security set-up and the results of every trial.
