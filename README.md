# EquivGate

**EquivGate** is a **Legacy-to-Modern Behavioral Equivalence & Cutover Gate Engine** built on **Python 3.12**, **FastAPI**, **Agno 3.3 (`AgentOS`)**, **PostgreSQL / SQLite**, and **Next.js**.

---

## 1. What Is This Project?

Modernizing mission-critical legacy codebases (Python, Java, or Node.js) into maintainable Python carries two hard risks:

1. **Silent behavioral regressions** — subtle differences in rounding modes (`ROUND_HALF_EVEN` vs `ROUND_HALF_UP`), boundary comparisons (`<` vs `<=`), carry-over state across transactions, or database row mutations.
2. **Entangled policy changes** — real migrations often coincide with new compliance or business rules (e.g., extending a filing/retention window from 15 to 30 days, or lowering a credit score floor). Teams need to distinguish *unintended migration bugs* from *expected policy deltas* awaiting sign-off.

Passing a handful of developer-written unit tests or trusting an LLM's self-reported "tests pass" isn't enough—agents can hardcode training IDs, miss edge cases that training never exercised, or modify code after review.

**EquivGate solves this by making verification, compliance gating, and cutover cryptographic and deterministic:**

- **Multi-language modular migration**: Splits multi-file **Python**, **Java**, and **Node.js** legacy systems into per-module tasks ported by either a single **Agno Workflow** or a parallel **Multi-Agent Swarm** (`Coordinator` + `Workers` + `Verifiers`).
- **Deterministic equivalence + rule classification**: Executes untrusted modern Python inside an isolated sandbox on forked SQLite state clones, comparing outputs (`Decimal` scale & types) and every database row against the legacy reference—separating unexplained bugs from cases governed by registered YAML compliance rules.
- **Hidden per-run holdout verification**: Pins training inputs, baseline state, and a freshly generated randomized holdout set (with exact boundary and half-cent rounding traps) by SHA-256 at run creation. Generators never see holdout inputs or failures.
- **Two-loop Human-in-the-Loop (HITL) governance**: Loop 1 proves parity with existing legacy behavior; a Compliance Officer (distinct from the submitter) approves registered rules via RBAC; Loop 2 patches only the affected module(s) against the parameterized legacy oracle.
- **Tamper-evident cutover**: Records every artifact, replay, ruling, and transition in an append-only, SHA-256 hash-chained evidence ledger and issues an **Ed25519-signed Cutover Certificate** re-verified before `SHADOW` and `PRODUCTION` release.

### Plug-In Domains (Zero Domain Logic in Core)

All business logic, fixtures, rules, and holdout generators live strictly under `plugins/<name>/` (enforced by [tests/test_phase5_plugins.py](tests/test_phase5_plugins.py)). Switching domains is a single config flag (`EQUIVGATE_PROJECT`):

| Plug-in | Legacy Stack | Modules | Registered Compliance Rule |
|---|---|---|---|
| `plugins/insurance_claims` | Python (`entrypoint.py` + 6 helpers) | 7 -> `modern_claims_engine.py` + `modern_claims/*` | `BULLETIN-2026-04-S4.2`: extend filing window 15d -> 30d |
| `plugins/payroll_tax` | Python (`payroll_calc.py` + 5 helpers) | 6 -> `modern_payroll_engine.py` + `modern_payroll/*` | `DOR-2026-07-S3`: lower senior tax exemption age 67 -> 65 |
| `plugins/loan_origination` | **Java** (`LegacyLoanEngine.java` + 6 classes, JDI traced) | 7 -> `modern_loan_engine.py` + `modern_loans/*` | `FCAD-2026-09-S2.1`: lower credit score floor 680 -> 640 |
| `plugins/notion_workspace` | **Node.js** + HTML/CSS UI (`entrypoint.js` + 5 modules, V8 traced) | 6 -> `modern_notion_engine.py` + `modern_notion/*` | `POLICY-2026-11-S3`: extend trash recovery window 15d -> 30d |

---

## 2. System Architecture

EquivGate enforces a **strict separation between Probabilistic Generation and Deterministic Verification/Control**. Agents only produce code bundles; the server owns state transitions, sandbox execution, replay verdicts, approvals, certification, and release.

```
┌────────────────────────────────────────────────────────────────────────────┐
│ Frontend (Next.js / React) — localhost:3000                                │
│ EquivalenceMeter · DiffInspector · SwarmPanel (Hive Graph / Board) · Certs │
└──────────────────────────────────────┬─────────────────────────────────────┘
                                       │ HS256 JWT + Scoped REST / SSE
┌──────────────────────────────────────▼─────────────────────────────────────┐
│ Control & Security Plane (app.py · auth/ · control/)                       │
│  • RouteGuardMiddleware (blocks direct AgentOS /workflows/*/runs writes)   │
│  • RunStore state machine (optimistic version lock) + Durable JobQueue     │
│  • Separation-of-duties gates (submitter ≠ rule approver ≠ prod committer) │
│  • CandidateRegistry (content-addressed SHA-256 bundles, max 64 modules)   │
└───────────┬───────────────────────────────────────────┬────────────────────┘
            │ Loop 1 / Loop 2 Jobs                      │ Deterministic Replay
┌───────────▼───────────────────────────┐ ┌─────────────▼────────────────────┐
│ Generation Plane (Choose 1 per run)   │ │ Verification & Evidence Plane    │
│                                       │ │ (engine/)                        │
│ A) Single-Agent Workflow (agno_core/) │ │  • SandboxedPythonSystem:        │
│    Archaeologist · Auditor ·          │ │    Docker (--network=none, RO) / │
│    Modernizer · Compliance Gate       │ │    macOS sandbox-exec in dev     │
│                                       │ │  • Legacy Adapters:              │
│ B) Migration Swarm (swarm/)           │ │    Python / Java (JDI) / Node.js │
│    • Coordinator (disjoint module     │ │  • Forked SQLite state snapshots │
│      plan, 1 Verifier per 2 Workers)  │ │  • Rule Classifier + Oracle      │
│    • Router + append-only Board       │ │  • Pinned Train + Hidden Holdout │
│      (@mention-only isolated inboxes) │ │  • Multi-file Coverage Tracing   │
│    • Parallel Workers (write_module)  │ │  • Hash-chained Ledger (triggers)│
│    • Deterministic Verifiers +        │ │  • Ed25519 Cutover Certificate   │
│      Literal-Test Model Reviewer      │ └──────────────────────────────────┘
└───────────────────────────────────────┘
```

### Layer-by-Layer Breakdown

#### A. Control, Security & Durability Plane (`app.py`, `auth/`, `control/`)
- **Server-authoritative state machine (`control/runs.py`)**:
  `CREATED -> GENERATING -> AWAITING_APPROVAL -> APPROVED -> VERIFYING -> CERTIFIED -> SHADOW_RELEASED -> RELEASED` (or `FAILED` / `CANCELLED`). Updates use an optimistic `version` check so concurrent writers cannot race, and every transition is logged to `run_transitions`.
- **Durable queue (`control/queue.py`, `control/worker.py`)**: Workers lease jobs with heartbeats, reclaim stale leases after crashes, enforce timeouts and cancellation, and guarantee at most one active job per run via a partial unique index. Workers settle runs strictly from replay evidence—never from agent text output.
- **Zero-trust API & RBAC (`auth/`)**: HS256 JWTs (`JWT_VERIFICATION_KEY` required at startup; demo endpoints disabled outside `EQUIVGATE_ENV=dev`). `RouteGuardMiddleware` returns `403` on direct AgentOS mutation routes (`/workflows/*/runs`, `/agents/*/runs`), forcing all state changes through gated `/api/*` endpoints.
- **Separation of duties (`control/gates.py`)**: Rule approval (`POST /api/compliance/ruling`) requires `approver_role` (e.g., `compliance_officer`) and `approver != submitter`. `PRODUCTION` cutover requires `SHADOW_RELEASED` first plus a second approver (`POST /api/releases/{run_id}/approve`) distinct from both submitter and committer.
- **Multi-module candidate registry (`control/candidates.py`, `engine/artifacts.py`)**: Validates AST syntax, relative importable `.py` paths (no `..`, no stdlib shadowing, <= 64 files, <= 512 KiB/file, <= 2 MiB total), stores files and manifest by SHA-256, and exposes `workspace/runs/<run_id>/`.

#### B. Generation Plane: Single-Agent vs. Polyglot Swarm (`agno_core/`, `swarm/`)
1. **Single-Agent Workflow (`agno_core/workflow.py`, `agno_core/agents.py`)**:
   - **Loop 1**: `Legacy Archaeologist` + `Regulatory Auditor` run in parallel, followed by a `Modernizer Agent` + deterministic `Forked Replay Verification` loop until `migration_bug_count == 0`.
   - **Loop 2**: Triggered server-side only after all pending rules are approved; `Modernizer Agent` patches the candidate for the approved rules and replays until `EQUIVALENT`.
2. **Multi-Agent Migration Swarm (`swarm/`)**:
   - **Coordinator & Planner (`swarm/planner.py`)**: Splits Python, Java, or Node.js legacy codebases into disjoint per-module tasks (`assert_disjoint` checked at plan and merge). Caps workers at `min(max_workers, tasks)` balanced by legacy line count, pairing 1 Verifier per 2 Workers (`Worker-k -> Verifier-ceil(k/2)`).
   - **Append-only Board & Isolated Inboxes (`swarm/board.py`, `swarm/router.py`)**: Humans observe everything via `GET /api/swarm/{run_id}/board` (rendered as an interactive Hive Graph in the UI). Agents cannot read the board—they receive only messages that `@mention` them. The board state machine enforces ownership, attempt caps (`MAX_ATTEMPTS = 3`), and required critique schemas.
   - **Module Verification (`swarm/verifier.py`)**:
     - *Python legacy*: Static import/contract check -> recorded call probes (`sys.settrace` with exact `Decimal` scale) -> swap-in replay (replacing one legacy module at a time inside a copy of the legacy package) -> **Model Reviewer** (`swarm/reviewer.py`) that reads uncovered legacy lines and proposes concrete Python-literal calls verified deterministically in the sandbox.
     - *Java & Node.js legacy (`swarm/polyglot.py`)*: Because Python modules cannot be swapped into a JVM or Node runtime, legacy training calls crossing source-file boundaries are recorded once—via **Java JDI** (`JdiCallRecorder.java` + `CallCodec.java`) or **wrapped CommonJS `require`** (`engine/node_runner/runner.js`)—into a language-neutral tagged JSON format (`Decimal` scale, DB snapshots before/after stateful calls, and exported/static constants). Each Python module (and entry module) is then verified independently in the sandbox with every sibling module stubbed to return its recorded legacy answers (raising `StubMiss` on unexpected calls).
   - **Swarm Loop 2 (`run_rule_round` in `swarm/runner.py`)**: Re-records the legacy reference with the approved rule parameters, triages every `DONE` task in parallel, reopens only the affected module(s) (typically just the entry module) starting from its `DONE` code, and merges the updated branches.

#### C. Deterministic Verification, Holdout & Evidence Plane (`engine/`)
- **Sandbox isolation (`engine/sandbox_runner.py`)**: Candidates execute with an empty environment inside a private directory. Production/default uses throwaway Docker containers (`--network=none`, `--read-only`, `--cap-drop=ALL`, non-root user, memory/CPU/PID limits, optional gVisor `runsc`); macOS dev uses `sandbox-exec` seatbelt denial of network, forks, and reads outside the workdir/interpreter.
- **Pluggable Legacy Adapters (`engine/plugins.py`, `engine/project.py`)**:
  - `PythonFunctionSystem`: `sys.settrace` line coverage (`path:line`).
  - `JavaMethodSystem`: Compiles with `javac -g` (content-addressed cache in `data/java_cache/`), runs batches over `SqliteClient`, traces multi-file coverage via `JdiLineTracer` (`jdk.jdi`).
  - `NodeFunctionSystem`: Executes CommonJS batches via `runner.js`, uses built-in `node:sqlite`, and collects V8 `node:inspector` `Profiler.startPreciseCoverage` multi-file line coverage.
- **Hidden Holdout & Anti-Overfitting (`engine/inputs.py`, `engine/coverage.py`, `control/verification.py`)**: At run start, training cases, baseline DB, and a freshly seeded holdout set are pinned by SHA-256 (`INPUTS_PINNED`). Generators receive training feedback only; the worker runs holdout verification independently, and holdout case payloads are redacted from non-approvers and submitters.
- **Cryptographic Audit Trail & Cutover (`engine/ledger.py`, `engine/certificate.py`, `engine/signing.py`, `control/release.py`)**:
  - `ledger_entries` forms a global SHA-256 hash chain locked per append and protected by SQLite/PostgreSQL triggers that block `UPDATE`, `DELETE`, and `TRUNCATE` (`deploy/postgres_roles.sql` grants app role `INSERT`/`SELECT` only).
  - Certificates are built solely from ledger entries, bound to candidate/legacy/input/config SHA-256 hashes, and signed with **Ed25519**.
  - `control/release.py` re-verifies the Ed25519 signature, entire ledger chain, artifact bytes, legacy code + runner hash, and input hashes before committing `SHADOW_RELEASED` or `RELEASED` (`virtual_write_ledger`).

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

*Standalone Legacy Notion UI*:
```bash
.venv/bin/python -m plugins.notion_workspace.fixtures.seed_data
node plugins/notion_workspace/legacy/server.js   # http://127.0.0.1:4100
```

### Useful Environment Variables
- `EQUIVGATE_PROJECT`: selects active domain (`plugins/insurance_claims/project.yaml`, `plugins/payroll_tax/project.yaml`, `plugins/loan_origination/project.yaml`, or `plugins/notion_workspace/project.yaml`).
- `EQUIVGATE_SWARM_MAX_WORKERS`: default `4` (max `8`).
- `EQUIVGATE_SWARM_BRAIN`: `llm` (default) or `reference` (deterministic Python port for offline demos).
- `EQUIVGATE_SWARM_REVIEWER`: `probe` (default), `advisory`, or `off`.

---

## 4. Key API Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /api/project` | Active domain summary, candidate contract, fields, tables, and rules |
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

---

## 5. Verification & 5-Minute Interview Demo

### Automated Test Suite
```bash
.venv/bin/pytest -q
```
Covers security/RBAC gates, durable worker crash recovery, hash-chain tamper detection, hidden holdout traps, domain plug-in isolation, Python multi-module swarm + reviewer + Loop 2, and cross-language Java (`JdiCallRecorder`) & Node.js (`runner.js`) bridged swarm certification. (If the live server is running, pass `EQUIVGATE_DATABASE_URL=sqlite:////tmp/eg_test.db` so test resets stay isolated.)

### 5-Minute Demo Flow
1. **Select a domain & reset**: Set `EQUIVGATE_PROJECT` in `.env` (e.g., `plugins/notion_workspace/project.yaml` or `plugins/insurance_claims/project.yaml`), run `scripts/reset_demo.py`, and open `http://localhost:3000`.
2. **Start Loop 1 (Swarm or Single Agent)**: In `Engineer` role + `SHADOW` mode, pick **Swarm** and click **Run Modernization & Equivalence Proof**. Watch the Hive Graph / Board split modules across parallel workers, verify calls deterministically, and settle in `AWAITING_APPROVAL` with 0 unexplained migration bugs.
3. **Demonstrate RBAC Separation of Duties**: Try approving the pending rule as `Engineer` -> observe `HTTP 403 Forbidden` (and same-submitter block). Switch to `Compliance Officer`, approve the rule -> `200 OK`, queueing Loop 2 automatically.
4. **Loop 2 & Holdout Certification**: Watch Loop 2 update only the affected entry module, pass both training and hidden holdout replays (`EQUIVALENT`, `$0.00` / `0.00` drift, `0` DB row diffs), and issue the signed certificate (`CERTIFIED`).
5. **Shadow -> Production Cutover**: Commit `SHADOW` release (recorded in `virtual_write_ledger`), inspect the Ed25519-signed Cutover Certificate, and verify ledger chain integrity (`GET /api/ledger/verify`).
