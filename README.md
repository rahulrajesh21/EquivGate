# EquivGate

**EquivGate** is a **Legacy-to-Modern Behavioral Equivalence & Cutover Gate Engine** built on **Agno 3.3 (`AgentOS`)**, **Python 3.12**, **FastAPI**, **PostgreSQL / SQLite**, and **Next.js**.

---

## 1. What Is This Project?

**EquivGate** proves that a modernized Python rewrite behaves identically to the legacy system (**Python**, **Java**, or **Node.js**) it replaces—before any cutover happens. A finished folder can also be checked from any language to any language: see [Any language to any language](#any-language-to-any-language).

Instead of trusting LLM self-checks or hand-picked unit tests, EquivGate runs the legacy and modern systems side by side on pinned training cases and a hidden per-run holdout set, comparing both outputs and database state row-for-row. It separates **unintended migration bugs** from **planned compliance rule changes** awaiting sign-off, gates production cutover behind role-based human approval, and issues a cryptographically signed (**Ed25519**) certificate backed by an immutable audit ledger.

There are two ways to use it:

| | [Check finished code](#4-checking-finished-code) | Full run |
|---|---|---|
| Who writes the new code | Anyone: [River Pilot](https://github.com/riverai-org/river-pilot) agents, another tool, or a person | EquivGate's own agents, or River Pilot through EquivGate |
| What EquivGate does | Only judges the result | Plans, judges, asks for approvals and releases |
| Layout of the new code | Any | The one in the project's `project.yaml` |
| You get | A verdict: passed, not passed, or a rule to decide | A signed certificate |

In both, no AI decides the verdict.

---
https://github.com/user-attachments/assets/8a221977-717a-48ea-8366-74ff7e66493f

## 2. System Architecture

EquivGate enforces a **strict separation between Probabilistic Generation and Deterministic Verification/Control**. Agents only write code. EquivGate runs it, compares it and gives the verdict, and a person approves. There are two paths, and both use the same deterministic engine.

### Path 1: Checking finished code

Somebody else writes the code, and EquivGate only checks it. EquivGate Pilot uses this path.

```mermaid
flowchart TB
    Writer["<b>New code</b><br/>from River Pilot agents, another tool or a person"]
    Pilot["<b>EquivGate Pilot</b><br/>by itself, when the team is done"]
    CLI["<b>Command line</b><br/>scripts/check_folder.py"]
    PR["<b>Pull request</b><br/>scripts/check_pr.py"]
    Server["<b>EquivGate server</b>, app.py :7777<br/>/api/checks, control/checks.py"]

    Writer --> Pilot & CLI & PR
    Pilot --> Server

    Project["<b>Project file</b><br/>plugins/NAME/project.yaml"]
    Log["<b>Activity log</b> of real or simulated people<br/>control/recordings.py, simulated_use.py"]

    subgraph Check["The check, without AI: control/folder_check.py"]
        Do["<b>Do the same in both apps</b><br/>cases: engine/replay.py<br/>requests, clicks, activity log: control/web_check.py"]
        Old["<b>Old app</b><br/>no network: engine/offline.py"]
        New["<b>New app</b><br/>sandbox: engine/sandbox_*.py"]
        Compare["<b>Compare</b><br/>answers, screens and databases"]
        Ran["<b>Which functions ran</b><br/>control/tested.py"]
    end

    Server & CLI & PR --> Do
    Project & Log --> Do
    Do --> Old & New
    Old & New --> Compare
    Old & New -.-> Ran

    Report["<b>Report</b><br/>the verdict, with examples"]
    Person["<b>A person decides</b><br/>ship it, send it back to the team, or approve a rule"]
    Ledger[("<b>Ledger</b><br/>decisions about rules")]

    Compare --> Report
    Ran -. "shown, does not change the verdict" .-> Report
    Report --> Person
    Person -->|only a rule| Ledger
```

- **The two apps never meet.** Each has its own copy of the same database.
- **The new code is not trusted.** It runs in a sandbox: no network, no other programs, and it cannot read the old code.
- **The old app is trusted, but cut off.** It may read its files, and it cannot reach other services. What this does not cover yet is in [part C](#c-deterministic-verification-holdout--evidence-plane).
- **Then it starts again.** Code that was sent back, or a decision about a rule, leads to a new check.
- **EquivGate sends agents nothing.** What a check found reaches them only when a person chooses to send it back.

What is compared, and how, is in [Checking Finished Code](#4-checking-finished-code).

### Path 2: A full run

EquivGate plans the work, has it written, judges it, and ends with approvals and a signed certificate. Here the new code is always Python. It is written by one agent, by the swarm or by an outside agent (`generator`: `agent`, `swarm` or `external`). All three go through the same checks and approvals.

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

    Swarm["Swarm (swarm/)<br/>workers and verifiers"]
    Outside["Outside agent, such as River Pilot<br/>control/external.py"]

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
        Loan["loan_origination (Java)<br/>rules/FCAD-2026-09-S2.1"]
        Notion["notion_workspace (Node.js + web page)<br/>rules/POLICY-2026-11-S3"]
        Notes["quick_notes (Node.js + web page)<br/>no rule changes"]
    end

    DB[("Control DB<br/>SQLite dev / Postgres<br/>runs · jobs · ledger · certificates")]
    State[("Baseline state<br/>data/*_master.db")]

    UI -->|HTTP + bearer token| Auth --> Routes
    Routes --> Redact
    Routes --> Runs & Gates & Release & Project
    Runs --> Queue --> Worker
    Worker -->|LOOP1 / LOOP2 handlers| AI
    Worker -->|"generator: swarm"| Swarm
    Worker -->|"generator: external"| Outside
    Mod -->|write_candidate| Cands --> Artifacts
    Swarm -->|merged modules| Cands
    Outside -->|final candidate| Cands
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

Two more plug-ins are for path 1 only: `stock_ledger` (C++ to JavaScript) and `timeoff` (a whole Node.js web app to Python).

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
- **The old app has no network either**: While the old app is checked, it reaches nothing but itself, so a check cannot send a real message, charge a card or change a database server that is in use. On macOS the system refuses it for the app and every program it starts. On Linux only Node.js apps are held back, and not the programs they start. Legacy *Python functions* run inside EquivGate and are not held back at all: do not check any that contact other services.
- **Pluggable legacy adapters**: Executes and traces line coverage uniformly across Python, compiled Java (via JDI), and Node.js (via V8 Inspector), with forked SQLite state clones and row-by-row comparisons.
- **Hidden holdout & anti-overfitting**: Pins training inputs, baseline database state, and a freshly seeded holdout set by SHA-256 at run start. Generators only ever see training results; holdout evaluation runs independently on the worker and redacts case details from submitters.
- **Cryptographic audit trail & cutover**: Chains every event into a global SHA-256 hash-linked, trigger-protected append-only ledger, builds **Ed25519-signed** Cutover Certificates solely from ledger entries, and re-verifies the signature, ledger chain, candidate hashes, legacy hashes, and pinned inputs before permitting shadow or production release.

---

## 3. Local Setup & Running

### Prerequisites
- **Python 3.12** (`uv` virtualenv at `equivgate/.venv`)
- **Java 21+ JDK** (`java`, `javac` with `jdk.jdi`) and `sqlite3` CLI (for `loan_origination`)
- **Node.js 22.5+** (`frontend/node_modules`, plus built-in `node:sqlite` and `node:inspector` for `notion_workspace` and `quick_notes`)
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

### Useful Environment Variables
- `EQUIVGATE_PROJECT`: selects active domain (`plugins/insurance_claims/project.yaml`, `plugins/payroll_tax/project.yaml`, `plugins/loan_origination/project.yaml`, `plugins/notion_workspace/project.yaml`, `plugins/quick_notes/project.yaml`, `plugins/stock_ledger/project.yaml`, or `plugins/timeoff/project.yaml`).
- `EQUIVGATE_SWARM_MAX_WORKERS`: default `4` (max `8`).
- `EQUIVGATE_SWARM_BRAIN`: `llm` (default), `reference` (deterministic Python port for offline demos), or `river` (each task's code is written by a [River Pilot](https://github.com/riverai-org/river-pilot) agent through its CLI; the verifier, holdout and certificate are unchanged). See `swarm/river_pilot.py` for its settings (`EQUIVGATE_RIVER_PILOT_CMD`, `_WORKDIR`, `_TIMEOUT`, `_MODEL`, `_EFFORT`) and `swarm/river-pilot-integration-plan.md` for the plan and the security setup. River Pilot agents can run shell commands: on the same machine as EquivGate, use it with demo plug-ins only.
- `EQUIVGATE_SWARM_MODEL_TIMEOUT`: seconds a swarm worker waits for one model call (default `600`; writing a large module can take several minutes).
- `EQUIVGATE_SWARM_REVIEWER`: `probe` (default), `advisory`, or `off`.
- `EQUIVGATE_EXTERNAL_TIMEOUT`: seconds a run waits for an outside generator (default `7200`).

### Tests

```bash
.venv/bin/python -m pytest tests                         # makes no model calls; about 3 minutes; the page check needs Chrome or another Chromium browser
cd frontend && npx tsc --noEmit && npx eslint .
```

---

## 4. Checking Finished Code

Give EquivGate a folder with the new code. It does the same things in the old and the new app and compares what happens. **What the old app does is the right answer**, unless a person has approved a rule that changes it. So nobody writes down what should happen, and no AI takes part in the check.

```mermaid
flowchart LR
    Same["The same action,<br/>data and time"] --> Old["Old app"]
    Same --> New["New app"]
    Old --> Compare["Compare the answer, the screen<br/>and the database"]
    New --> Compare
    Compare -->|all the same| Pass["Passed"]
    Compare -->|a difference| Bugs["Not passed, with examples"]
```

For example, both apps get "add the department Bakery". If both show it but only the old app saves it, the screens match and the databases do not, so the check does not pass.

**What is done in both apps**

| | How | Compared | Where it comes from |
|---|---|---|---|
| **Cases** | Calls the project's main function or program | Every output and database row | A list in the project, and random ones |
| **Requests** | Sends the same HTTP request to both web servers | Status, content type, redirect address and answer, and the database after each request | A list in the project, and random ones |
| **Clicks** | One browser opens both apps, and each click or key goes to the same spot of both | After each step the text, the pixels, errors and what was sent; the database at the end | A list in the project, and random ones |
| **Activity log** | Sends what people did in the old app to both, in the same order | The same as for requests | [Real people, or simulated ones](#learn-from-real-use) |

An app without a web server has only cases, and an app that is only a web app has no cases. The new page may be written in any way, as long as it looks and works the same. The activity log uses no browser, so it finds a wrong answer or wrong data, but not a button that does nothing. Clicks find that. The code is in `control/folder_check.py` and `control/web_check.py`.

**What stays the same from check to check.** The rules, the project's lists and the activity log never change by themselves. The random cases, requests and clicks (called *hidden*) are new for every check, so that code cannot be written to pass only the known ones. Of these, reports show only how many differed. So a mistake that only a random one found may not show up in the next check, although it is still there.

```bash
.venv/bin/python scripts/check_folder.py FOLDER --project plugins/quick_notes/project.yaml
```

| Exit status | Verdict | Meaning |
|---|---|---|
| 0 | Passed | The same behaviour in every case |
| 1 | Not passed | An output, a database row, a server answer or the page is different, with examples from the training cases |
| 2 | No verdict | The code crashed, there is no function to call or no server to start, or something is missing on this computer (the sandbox, or a browser for the page) |
| 3 | A rule to decide | No bugs, but some cases fall under a rule nobody has approved, so they were not judged |

EquivGate finds the function to call by its name; add `--entry file.py:function` if it cannot. The new web server is the file that can be started as a program and reads its port and database from the same environment variables as the old one; add `--server file.py` if there are several. The same check is on a screen at `http://localhost:3000/checks` (dev only, because it reads any folder you name).

**What a new project needs.** A person, or an agent whose work a person reads, writes one `project.yaml` in `plugins/`:

| | Needed? |
|---|---|
| How the old app starts, and which database tables to compare | Yes |
| A database with sample data, or a copy with nothing private in it | Yes |
| For a web app with a login: who can sign in, and a small function that sets their passwords | Yes |
| Lists of requests and clicks | Not with an activity log |
| Cases and a function that makes random ones | Only without `type: web_app` |

**Adding a web app to a project.** Add a `web` section to its `project.yaml`; `plugins/quick_notes/project.yaml` is the example. It needs an old Node.js server that exports `createServer(dbPath)`, a SQLite database, new code in Python, and a project without rules. The page check needs Chrome, Chromium, Edge or Brave.

**An app that is only a web app.** With `type: web_app` as the legacy system there is no function to call: only the server, its pages and the database are compared. `plugins/timeoff` is the example, the open-source app [TimeOff.Management](https://github.com/timeoff-management/timeoff-management-application) (MIT). Its `web` section uses what such an app needs:

- `as: Ann` in a request says who asks. Each person has their own cookies, so they can sign in. `form: {...}` sends a form.
- `today: 2026-12-15T10:00:00Z` tells both apps that it is this moment, so a check gives the same result on any day. SQLite's own clock (`datetime('now')`) cannot be told.
- Of a page that the server writes for each request, the words, links and forms must match, not the HTML. The browser compares its look.
- A request can also have `headers`, and `files` for a form with an upload: `{field: {name, type, text}}`.
- `any_order: true` on a table is for rows the old app adds at the same moment; `html: [column]` is for columns that hold HTML.
- Page steps can also `open` an address, `hover`, `wait`, and `choose` in a list. `first_steps` run before the random clicks, which stay away from `leave_out`.

Install the old app's packages once: `(cd plugins/timeoff/legacy && npm ci && npm rebuild sqlite3 --ignore-scripts=false)`. Every page is compared. Two things are not, because both need another server: signing in through a company's LDAP server, and sending messages (they are compared as the app records them).

### Any language to any language

The old code, the new code or both can be a program in any language that this computer can build and run. `plugins/stock_ledger` is the example: a C++ program, checked against its JavaScript rewrite in `tests/stock_port`.

```bash
.venv/bin/python scripts/check_folder.py tests/stock_port --project plugins/stock_ledger/project.yaml
```

Such a program reads one JSON action per line from standard input and prints one JSON result per line, in the same order. Anything else it wants to say goes to standard error. Its database is the SQLite file named by an environment variable. If the old app does not work like this yet, give it a small main program that does.

The project file says how to build and start each side:

```yaml
systems:
  legacy:
    type: program
    code_dir: plugins/stock_ledger/legacy
    filename: main.cpp
    sources: [.cpp, .hpp]                 # which files are code
    build: [c++, -std=c++17, -o, "{out}/stock", "**/*.cpp", -lsqlite3]   # leave out if there is nothing to build
    run: ["{out}/stock"]
    db_env: STOCK_DB                      # the variable with the path of the database
  candidate:
    type: program
    filename: main.js
    sources: [.js, .mjs, .cjs]
    run: [node, --jitless, --no-warnings, "{entry}"]
    db_env: STOCK_DB
```

`{entry}` is the file the program starts with, `{out}` the folder for what the build makes, and `**/*.cpp` every matching file. With the Docker sandbox each side also needs an `image` that has its compiler or interpreter; EquivGate does not download it.

What it cannot do yet:

- Only a finished folder can be checked. A run, where EquivGate's own swarm writes the code, still makes Python.
- The web server and the web page can be compared only when the new code is Python.
- Both sides use only what their language and this computer already have. Packages from npm, Maven and the like are not installed.
- It does not measure how many of the old lines the cases ran, so good training and hidden cases matter more.
- The program is started once for all the cases. If it stops in the middle, there is no verdict for the single cases.

### Learn from real use

Record what people really do with the old app. From then on, every check of that project also replays it on the old and the new app, starting from a copy of the database as it was when the recording began.

**A web app.** Leave the old app running and start the recorder in front of it. Use the address the recorder prints until you press Ctrl-C:

```bash
.venv/bin/python scripts/record_use.py web --project plugins/quick_notes/project.yaml --database data/quick_notes.db --server http://localhost:4200 --port 4300
```

**A program.** Put this in the place where the old command is started. The program works as always, and each run adds its actions to the recording:

```bash
.venv/bin/python scripts/record_use.py program --project plugins/stock_ledger/project.yaml --database stock.db --name shop -- ./stock
```

**A log you already have.** With one JSON action per line, and the database as it was before the first one:

```bash
.venv/bin/python scripts/record_use.py add --project plugins/stock_ledger/project.yaml --database before.db actions.jsonl
```

**Nobody to record.** Simulated people can use the old web app instead. They sign in, read the pages the old app gives them, follow links, fill in forms, mistype a password, click twice. Nobody writes the actions down by hand, and no AI is used; the same `--seed` gives the same people:

```bash
.venv/bin/python scripts/record_use.py simulate --project plugins/timeoff/project.yaml
```

`web.use` in the project file says who they are, on which days they work, what they type, and what they never do. Some only visit, some open a link in a message the app sent, and what nobody has tried yet, such as another date format in the settings, is tried first. Each day starts with the data that the day before left. A longer log finds more; two logs with other seeds do not find the same.

With such a log a web project needs no tests written by hand: leave out `requests`, `request_generator` and `page`. The check then replays the log, and opens up to 40 of its pages in the browser to compare how they look. It does not press buttons there. A page that a script builds has no links or forms in its HTML, so what its scripts ask for is named in `asks`. Reports say "simulated use": it shows how the app can be used, not how your people use it. The code is in `control/simulated_use.py`.

`list`, `show NAME [NUMBER]` and `remove NAME` manage the recordings.

- **Private.** Apart from passwords, recordings hold real data, unchanged. They stay in `data/recordings` on this computer, outside git, and only your user can read them. The report, the card and the agents get counts, the names of fields that differ, the page's address without ids or names, the functions that ran, and plain numbers that differ, such as 0.5 and 3.5. They get no text, no date and nothing that looks like a phone or account number. A number can still be private, for example a salary. To see the values yourself, add `--show-recorded` to `scripts/check_folder.py`. An agent that runs commands as your user could still open the files.
- **Made-up ids.** An id the old server made from the clock is different in a replay. List its pattern in `generated_ids` in the project file; each app then gets its own id. The page check does not compare that spot in the picture either.
- **Apps with a login.** People sign in after the recorder has started. The recording says "person 1" and "person 2" instead of keeping their cookies, and a made-up password stands in the place of each real one. For the replay, everybody in the recording's copy of the database gets the made-up password. This needs one setting in the project file, because every app stores passwords in its own way:

  ```yaml
  web:
    sign_in:
      path: /login                # where people sign in
      refused: "30\\d /login/?"    # the status, and the address it sends on to, when the password is wrong
      set_passwords: plugins.timeoff.fixtures.people:set_passwords   # called with the database file and the password
  ```

- **The old app runs twice.** What it does differently each time, such as a random number, is not compared, and the report says in how many actions that was so.
- **Where to look.** When a request differs, both apps do the requests once more and EquivGate lists the functions that ran, for example `update_profile (app.py) → get_name, get_age, get_address`. The list starts with functions that few other requests use. It is only a hint: pass or fail comes from the answers and the database alone, and names are not matched between the apps. For the old app, who called whom is read from the text of the functions that ran. The project's own requests get the same lists, and the team reads them when you choose "Fix the differences".
- **A replay that went another way is no pass.** If the old app now answers more than one in ten actions with another status or sends people elsewhere, for example because nobody could sign in, the check says that the recording cannot be replayed.
- **Not recorded.** Of real people, cookies and sign-in headers are not kept, so an app that signs in with a token in a header cannot be replayed yet. Neither can streams, web sockets and uploads larger than 1 MB.
- **Speed.** The recorder passes on one request at a time and keeps the first 2,000 actions. It is made for a test or pilot group, not for a busy live server.
- **Web apps need a `web` section** in the project file, so the new code must be Python. Programs work in any language.

**How much was checked.** Every check counts which functions and lines of both apps ran while they were compared, and lists those that did not. "Checked" means that a function ran, not that every case of it is right. The numbers never change the verdict. Functions are counted for Python and JavaScript; for old Java code only lines are counted, and for other programs nothing. Files that never loaded, such as tools and scripts for the browser, are listed apart. The code is in `control/tested.py`.

**What a pass does not mean.** The check calls the project's main function or program. It does not compare the smaller functions one by one. On the page it sees only the window of 1280 × 900 pixels in the light colour scheme, in one browser, and only what the steps reach. A pass means no difference was found in the cases that ran; it is not a certificate.

### With River Pilot

EquivGate Pilot is our build of River Pilot. Its agents write the code their own way, with no instructions from EquivGate, and the check starts by itself when their work ends.

```mermaid
flowchart LR
    You["You: one prompt"] --> Plan["Plan, then Build"]
    Plan --> Team["Agents work at the same time<br/>and review each part"]
    Team --> Check["EquivGate checks<br/>the finished code"]
    Check --> Card["Badge and card"]
    Card -->|ship it, or not yet| You
    Card -->|send it back| Team
    Card -->|approve or reject a rule| Window["EquivGate's own window<br/>on your Mac"]
    Window --> Check
```

1. Commit `.github/equivgate.json` to the default branch of the repository you migrate. Repositories without it are not checked.
   ```json
   {"project": "plugins/quick_notes/project.yaml", "legacy": "legacy"}
   ```
   `"entry"` and `"server"` can name the function to call and the server to start.
2. Keep EquivGate running (`integrations/macos/service.sh install` on a Mac).
3. Build the app from a River Pilot checkout: `RIVER_PILOT_SRC=<checkout> sh integrations/river-pilot/equivgate-pilot/build-app.sh`.
4. Install the `/migrate` skill once: `cp -R integrations/river-pilot/migrate ~/.agents/skills/`.
5. Send `/migrate` to its Chief of Staff, with the app's folder. It reads the old app, asks you up to five questions, and writes a plan that waits for **Build**. To write the prompt yourself instead, see the [plan](swarm/river-pilot-integration-plan.md#like-rivers-demo-one-prompt-a-team-one-decision).

The skill is a prompt for River Pilot's agents. It says nothing about EquivGate, which still only checks the finished code.

The report opens beside the thread. **Overview** has the verdict and the first differences, **Coverage** the functions that ran and those that did not, **Tests** what was compared, and **History** the earlier checks. It can also start the old and the new app side by side, for you to try.

Only a person can approve or reject a rule: an agent can answer a card, but the decision is the button pressed in EquivGate's own window. "Ship it" is your answer to the team; it merges and releases nothing. River Pilot's agents can run commands as your user, so use one machine for both with demo projects only.

### On pull requests

`integrations/github/` holds the same check as a GitHub workflow. A bug fails the check, with the differences in its log. A rule nobody has decided leaves a separate status pending for a person. It was tested with the workflow's own commands, but it has not run on GitHub yet. The set-up steps are in the [plan](swarm/river-pilot-integration-plan.md#the-pull-request-check).

### River Pilot inside a full run

Start a run with `generator: "external"` and an outside agent writes the code, while EquivGate's hidden cases, approvals and certificate stay the same. The run's submitter gets the agent a token that works for that run only. The agent reads its tasks, checks modules and candidates, and submits one final candidate per loop.

- `integrations/river-pilot/equivgate-migrate/` is the skill a River Pilot lead agent follows.
- `EQUIVGATE_SWARM_BRAIN=river` keeps EquivGate's own swarm and lets a River Pilot agent write each module.

The [plan](swarm/river-pilot-integration-plan.md) has the design, the security set-up and the results of every trial.

---

## 5. Key API Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /api/project` | Active domain summary, candidate contract, fields, tables, and rules |
| `POST /api/checks` | Dev only: check a finished folder (`folder`, `project`, optional `entry` and `legacy`); `POST /api/checks/repository` checks the repository a `folder` is in by its committed `.github/equivgate.json`; `GET /api/checks` lists checks (`?folder=` for one folder), `GET /api/checks/{check_id}` returns one with its result, `POST /api/checks/{check_id}/apps` runs the legacy and the modernized web app and returns their addresses (`GET` only looks, `…/apps/stop` ends both), `GET /api/check-projects` lists the projects |
| `POST /api/checks/{check_id}/rule` | Dev only: asks the person at this Mac, in a window, to approve or reject a rule (`rule_id`, `decision`, optional `reason` to fill in). Only the button they press decides |
| `POST /api/runs/start` | Pin inputs & start Loop 1 (`generator`: `"agent"`, `"swarm"` or `"external"`, `mode`: `"SHADOW"` / `"PRODUCTION"`) |
| `POST /api/runs/{run_id}/generator-token` | A token for an outside generator, valid for this one run. With it: `GET …/tasks` and `…/progress`, `POST …/split`, `…/check-module`, `…/check-candidate` and `…/candidates` |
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
