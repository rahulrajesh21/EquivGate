# EquivGate

**EquivGate** is a **Legacy-to-Modern Behavioral Equivalence & Cutover Gate Engine** built on **Agno 3.3 (`AgentOS`)**, **Python 3.12**, **FastAPI**, **PostgreSQL / SQLite**, and **Next.js**.

---

## 1. What Is This Project?

**EquivGate** proves that a modernized Python rewrite behaves identically to the legacy system (**Python**, **Java**, or **Node.js**) it replaces—before any cutover happens.

Instead of trusting LLM self-checks or hand-picked unit tests, EquivGate runs the legacy and modern systems side by side on pinned training cases and a hidden per-run holdout set, comparing both outputs and database state row-for-row. It separates **unintended migration bugs** from **planned compliance rule changes** awaiting sign-off, gates production cutover behind role-based human approval, and issues a cryptographically signed (**Ed25519**) certificate backed by an immutable audit ledger.

---
https://github.com/user-attachments/assets/8a221977-717a-48ea-8366-74ff7e66493f

## 2. System Architecture

EquivGate enforces a **strict separation between Probabilistic Generation and Deterministic Verification/Control**. Agents only produce code bundles; the server owns state transitions, sandbox execution, replay verdicts, approvals, certification, and release.

```mermaid
flowchart LR
    subgraph UI["Frontend (Next.js, :3000)"]
        Page["page.tsx"]
        Meter["EquivalenceMeter"]
        Diff["DiffInspector"]
        Gate["ComplianceGateCard<br/>(rule approvals)"]
        Cert["CertificateModal"]
    end

    subgraph API["API (FastAPI + Agno AgentOS, app.py, :7777)"]
        Auth["AuthMiddleware<br/>JWT + RBAC scopes"]
        Routes["/api/runs/start · /status · /cancel<br/>/api/compliance/ruling<br/>/api/cutover/commit · /api/releases/:id/approve<br/>/api/certificate/:id · /api/ledger/verify<br/>/api/project"]
        Redact["Holdout redaction<br/>(approver and not submitter)"]
    end

    subgraph Control["Control plane (control/)"]
        Runs["RunStore<br/>state machine"]
        Queue["JobQueue<br/>LOOP1 / LOOP2"]
        Worker["Worker<br/>decide_outcome"]
        Gates["Gates<br/>SoD · approver_role · evidence"]
        Cands["CandidateRegistry<br/>content-addressed code"]
        Verif["verification.py<br/>replay_latest_candidate"]
        Release["Release controller<br/>re-verifies before writes"]
    end

    subgraph AI["Probabilistic plane (agno_core/)"]
        Arch["Legacy Archaeologist"]
        Aud["Regulatory Auditor<br/>(advisory)"]
        Mod["Modernizer Agent"]
        CG["Compliance Gate Agent"]
        Hooks["tool_hooks<br/>intercept privileged writes"]
    end

    subgraph Engine["Deterministic engine (engine/)"]
        Project["project.py<br/>loads EQUIVGATE_PROJECT"]
        Inputs["inputs.py<br/>pin train/holdout/baseline/code"]
        Replay["replay.py<br/>fork · run · snapshot"]
        Sandbox["sandbox_runner<br/>isolated candidate exec"]
        Classifier["classifier.py<br/>bug / awaiting / expected change"]
        Compare["comparison.py<br/>exact · decimal · ignore · unordered · normalise"]
        Rules["rules.py<br/>safe condition language"]
        Coverage["coverage.py<br/>traced legacy lines · partitions · boundaries"]
        CertSvc["certificate.py<br/>Ed25519 signed"]
        Ledger["ledger + audit_store<br/>hash-chained, append-only"]
        Artifacts["ArtifactStore<br/>sha256, read-only files"]
    end

    subgraph Plugins["Plug-ins (plugins/*), selected by EQUIVGATE_PROJECT"]
        Ins["insurance_claims<br/>project.yaml · legacy · fixtures<br/>holdout.py · rules/BULLETIN-2026-04-S4.2"]
        Pay["payroll_tax<br/>project.yaml · legacy · fixtures<br/>holdout.py · rules/DOR-2026-07-S3"]
    end

    DB[("Control DB<br/>SQLite dev / Postgres<br/>runs · jobs · ledger · certificates")]
    State[("Baseline state<br/>data/*_master.db")]

    UI -->|HTTP + bearer token| Auth --> Routes
    Routes --> Redact
    Routes --> Runs & Gates & Release & Project
    Runs --> Queue --> Worker
    Worker -->|LOOP1 / LOOP2 handlers| AI
    Mod -->|write_candidate| Cands --> Artifacts
    AI -->|replay step: training only| Verif
    Worker -->|holdout replay, hidden| Verif
    Verif --> Replay
    Replay --> Sandbox
    Replay --> Classifier --> Compare & Rules
    Replay --> Coverage
    Replay --> State
    Project --> Plugins
    Inputs --> Project
    Runs --> Inputs
    Worker --> CertSvc --> Ledger
    Gates --> Ledger
    Verif --> Ledger
    Release --> CertSvc
    Hooks --> Ledger
    Ledger --> DB
    Runs --> DB
    Queue --> DB
```

### Layer-by-Layer Breakdown

#### A. Control, Security & Durability Plane
- **Server-authoritative state machine**: Moves every run along `CREATED -> GENERATING -> AWAITING_APPROVAL -> APPROVED -> VERIFYING -> CERTIFIED -> SHADOW_RELEASED -> RELEASED` (or `FAILED` / `CANCELLED`) using optimistic version checks so concurrent writers cannot race, while logging every transition.
- **Durable job queue & workers**: Leases generation and verification jobs with heartbeats, reclaims stale leases after worker crashes, enforces timeouts and cancellations, and allows at most one active job per run. Workers settle runs strictly from deterministic replay evidence rather than agent prose.
- **Zero-trust auth & RBAC**: Enforces HS256 JWT authentication and scoped permissions on every action, disables dev-only helpers in production, and blocks direct AgentOS mutation routes so all state changes go through gated server workflows.
- **Separation of duties**: Requires rule approvals from an authorized compliance role distinct from the run submitter, and requires `PRODUCTION` cutovers to follow a `SHADOW` release plus a second approver distinct from both the submitter and committer.
- **Multi-module candidate registry**: Validates Python syntax, relative importable module structure, and size/file limits (up to 64 modules), then stores each module and manifest immutably by SHA-256 hash.

#### B. Generation Plane: Single-Agent vs. Polyglot Swarm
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

#### C. Deterministic Verification, Holdout & Evidence Plane
- **Isolated sandbox execution**: Runs untrusted candidate bundles with an empty environment inside a private directory—using throwaway Docker containers with no network, read-only root, dropped capabilities, and resource limits in production, or macOS seatbelt isolation locally.
- **Pluggable legacy adapters**: Executes and traces line coverage uniformly across Python, compiled Java (via JDI), and Node.js (via V8 Inspector), with forked SQLite state clones and row-by-row comparisons.
- **Hidden holdout & anti-overfitting**: Pins training inputs, baseline database state, and a freshly seeded holdout set by SHA-256 at run start. Generators only ever see training results; holdout evaluation runs independently on the worker and redacts case details from submitters.
- **Cryptographic audit trail & cutover**: Chains every event into a global SHA-256 hash-linked, trigger-protected append-only ledger, builds **Ed25519-signed** Cutover Certificates solely from ledger entries, and re-verifies the signature, ledger chain, candidate hashes, legacy hashes, and pinned inputs before permitting shadow or production release.

---

## 3. Local Setup & Running

### Prerequisites
- **Python 3.12** (`uv` virtualenv at `equivgate/.venv`)
- **Java 21+ JDK** (`java`, `javac` with `jdk.jdi`) and `sqlite3` CLI (for `loan_origination`)
- **Node.js 22.5+** (`frontend/node_modules`, plus built-in `node:sqlite` and `node:inspector` for `notion_workspace`)
- Environment file: copy `.env.example` to `.env` and set `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `MODEL_ID`, `JWT_VERIFICATION_KEY`, `EQUIVGATE_ENV=dev`, and `EQUIVGATE_PROJECT`.

### Start Commands

```bash
# 1. Reset demo state & seed active plugin database (from equivgate/)
.venv/bin/python scripts/reset_demo.py

# 2. Start Backend + 2 embedded workers (http://localhost:7777)
.venv/bin/python app.py

# 3. Start Frontend (http://localhost:3000)
cd frontend && npm run dev
```

*Production deployment*: run `app.py` with `EQUIVGATE_EMBEDDED_WORKERS=0` and dedicated workers (`python -m control.worker`) backed by PostgreSQL (`EQUIVGATE_DATABASE_URL`, e.g., `docker compose up -d`).

*Always on, on a Mac*: `sh integrations/macos/service.sh install` starts the server now and at every login, and again if it stops. `restart` it after changing EquivGate's Python code or `.env`; `uninstall` removes it. It uses port 7777, so do not also run `app.py` by hand.

*Standalone Legacy Notion UI*:
```bash
.venv/bin/python -m plugins.notion_workspace.fixtures.seed_data
node plugins/notion_workspace/legacy/server.js   # http://127.0.0.1:4100
.venv/bin/python -m plugins.quick_notes.fixtures.seed_data
NOTES_DB_PATH=data/quick_notes.db node plugins/quick_notes/legacy/server.js   # http://127.0.0.1:4200, a smaller app: notes with a web page
```

*Migrated Notion web app* (after a swarm run; the same frontend on the Python backend):
```bash
NOTION_DB_PATH=data/notion_master.db .venv/bin/python workspace/runs/<run_id>/modern_notion_app.py   # http://127.0.0.1:4101
```

### Useful Environment Variables
- `EQUIVGATE_PROJECT`: selects active domain (`plugins/insurance_claims/project.yaml`, `plugins/payroll_tax/project.yaml`, `plugins/loan_origination/project.yaml`, `plugins/notion_workspace/project.yaml`, or `plugins/quick_notes/project.yaml`).
- `EQUIVGATE_SWARM_MAX_WORKERS`: default `4` (max `8`).
- `EQUIVGATE_SWARM_BRAIN`: `llm` (default), `reference` (deterministic Python port for offline demos), or `river` (each task's code is written by a [River Pilot](https://github.com/riverai-org/river-pilot) agent through its CLI; the verifier, holdout and certificate are unchanged). See `swarm/river_pilot.py` for its settings (`EQUIVGATE_RIVER_PILOT_CMD`, `_WORKDIR`, `_TIMEOUT`, `_MODEL`, `_EFFORT`) and `swarm/river-pilot-integration-plan.md` for the plan and the security setup. River Pilot agents can run shell commands: on the same machine as EquivGate, use it with demo plug-ins only.
- `EQUIVGATE_SWARM_MODEL_TIMEOUT`: seconds a swarm worker waits for one model call (default `600`; writing a large module can take several minutes).
- `EQUIVGATE_SWARM_REVIEWER`: `probe` (default), `advisory`, or `off`.
- Check a finished folder, whoever wrote it: `.venv/bin/python scripts/check_folder.py FOLDER --project plugins/insurance_claims/project.yaml --entry file.py:function`. It runs the legacy and the new code on the training cases and on new hidden cases, and exits 0 (same behaviour), 1 (different), 2 (could not be checked) or 3 (no bugs, but cases under an unapproved rule were not judged). It gives a verdict, not a certificate. This is the recommended way to use River Pilot: it writes the code its own way and EquivGate only judges it (see `swarm/river-pilot-integration-plan.md`). `integrations/github/` holds the same check for pull requests: a bug fails the check with the differences in its log, and a rule nobody has decided leaves a pending status for a person.
- The same check on a screen: `http://localhost:3000/checks` (dev only, since it reads any folder you name). It keeps the results so you can reopen them, and shows training differences but only counts for the hidden cases. It is narrow enough to sit beside the chat in River Pilot: in the right pane choose **New browser tab** and enter the address; `?folder=…&project=…&entry=…&legacy=…` fills the form in, and `?latest=<folder>` opens the newest check of a folder. EquivGate Pilot, our build of River Pilot, starts this check by itself when an agent finishes, shows the result on the thread and asks you one question about it: ship it, send it back, or approve or reject a rule, which you confirm in a window on your Mac (see "Checks that start by themselves" in the plan). For a team that works at the same time, as in River's demo, begin the prompt with "Plan a warp to…" (the plan has the full prompt).
- `generator: "external"` (in `POST /api/runs/start`): an outside generator such as a River Pilot lead agent writes the code through run-scoped endpoints (tasks, module and candidate checks, one final submission per loop) while the run waits; EquivGate's gates are unchanged. The submitter gets the agent's token from `POST /api/runs/{run_id}/generator-token`. The River Pilot skill is in `integrations/river-pilot/equivgate-migrate/`; `EQUIVGATE_EXTERNAL_TIMEOUT` (default `7200`) is how long Loop 1 waits. `integrations/river-pilot/equivgate-pilot/` builds EquivGate Pilot, River Pilot's daemon and CLI with an EquivGate module compiled in: threads started with `--flag equivgate` (and their children) get EquivGate's tools and no shell (`RIVER_PILOT_SRC=<river-pilot checkout> ./build.sh`; see the plan's Stage 3).

---

## 4. Key API Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /api/project` | Active domain summary, candidate contract, fields, tables, and rules |
| `POST /api/checks` | Dev only: check a finished folder (`folder`, `project`, optional `entry` and `legacy`); `POST /api/checks/repository` checks the repository a `folder` is in by its committed `.github/equivgate.json`; `GET /api/checks` lists checks (`?folder=` for one folder), `GET /api/checks/{check_id}` returns one with its result, `GET /api/check-projects` lists the projects |
| `POST /api/checks/{check_id}/rule` | Dev only: asks the person at this Mac, in a window, to approve or reject a rule (`rule_id`, `decision`, optional `reason` to fill in). Only the button they press decides |
| `POST /api/runs/start` | Pin inputs & start Loop 1 (`generator`: `"agent"` or `"swarm"`, `mode`: `"SHADOW"` / `"PRODUCTION"`) |
| `GET /api/runs/{run_id}/status` | Run state machine metadata, jobs, and redacted/visible replay reports |
| `GET /api/runs/{run_id}/stream` | Server-Sent Events (SSE) stream of live run progress |
| `GET /api/swarm/{run_id}/board?after=<id>` | Append-only swarm board posts, plan, and task cards |
| `GET /api/workspace/modern-code?run_id=` | Latest submitted multi-module candidate source files |
| `POST /api/compliance/ruling` | RBAC-gated rule approval (`approver != submitter`), automatically queueing Loop 2 |
| `GET /api/certificate/{run_id}` | Ed25519-signed Cutover Certificate + live verification status |
| `POST /api/releases/{run_id}/approve` | Second-approver sign-off bound to certificate hash (required for `PRODUCTION`) |
| `POST /api/cutover/commit` | Re-verify certificate/ledger/artifacts and commit `SHADOW` -> `PRODUCTION` |
| `GET /api/ledger/verify` | Verify entire SHA-256 hash chain integrity |
| `GET /api/certificates/public-key` | Ed25519 public key for offline certificate verification |
