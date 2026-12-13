# EquivGate

**EquivGate** is a Legacy-to-Modern Behavioral Equivalence Engine built on **Agno 3.3 (`AgentOS`)**, **FastAPI**, **SQLite**, and **Next.js**.

It enforces a strict separation between:
- **Probabilistic Control Plane (`agno_core/`)**: Agno specialist agents (`legacy_archaeologist`, `regulatory_auditor`, `modernizer_agent`, `compliance_gate_agent`) orchestrated in a two-loop `Workflow` with `tool_hooks` write interception and `AuthMiddleware` HS256 JWT RBAC.
- **Deterministic Verification Plane (`engine/`)**: Zero-LLM isolated subprocess execution (`sandbox_runner.py`), per-iteration forked SQLite clones (`forked_replay.py`), exact `Decimal` + SQLite row diffing (`diff_classifier.py`), audit logging (`audit_store.py`), and Cutover Certificate generation (`certificate.py`).

## Prerequisites
- Python 3.12 (`uv` venv at `equivgate/.venv`)
- Java 21+ JDK (`java`, `javac` with `jdk.jdi`) and `sqlite3` CLI (for Java legacy plug-ins such as `loan_origination`)
- Node.js 22.5+ (`frontend/node_modules`, plus built-in `node:sqlite` & `node:inspector` for `notion_workspace`)
- Copy `.env.example` to `.env` and configure `OPENAI_API_KEY` (TokenHarbour key), `OPENAI_BASE_URL=https://tokenharbor.ai/v1`, `MODEL_ID=gpt-5.4-mini`, `JWT_VERIFICATION_KEY` (required; the server will not start without it) and `EQUIVGATE_ENV=dev` for the local demo.

## Start Commands

### 1. Reset Demo State (1 second)
```bash
cd equivgate
.venv/bin/python scripts/reset_demo.py
```

### 2. Start Backend (`http://localhost:7777`)
```bash
cd equivgate
.venv/bin/python app.py
```
In dev this also starts 2 embedded workers. Deployed setups run the API with `EQUIVGATE_EMBEDDED_WORKERS=0` and workers as their own processes (`python -m control.worker`), all pointing at the same Postgres (`EQUIVGATE_DATABASE_URL`; `docker compose up -d` gives you one locally).

### 3. Start Frontend (`http://localhost:3000`)
```bash
cd equivgate/frontend
npm run dev
```

## Security model (migration Phase 1: close the holes)
The server decides; the UI and prompts never do. See the architecture review for Phases 2-6.

| Control | Where |
|---|---|
| No built-in JWT secret: startup fails without `JWT_VERIFICATION_KEY`; under 32 bytes is refused outside dev | `auth/jwt_tokens.py` |
| Defaults to production: without `EQUIVGATE_ENV=dev`, `/api/auth/demo-tokens` and `/api/runs/reset` return 404 | `control/settings.py`, `app.py` |
| Binds to `127.0.0.1` by default; MCP server is off unless `EQUIVGATE_ENABLE_MCP=1` | `app.py` |
| AgentOS run/write routes (`POST /workflows/*/runs`, `/agents/*/runs`, ...) return 403; only `/api/` can change state | `auth/route_guard.py` |
| Approval gate: run must exist, be awaiting approval (0 bugs, 0 DB diffs, >0 conflicts), approver ≠ submitter | `control/gates.py` |
| Loop 2 starts only with an approved `ENFORCE_2026_30D` ruling on record (the client flag alone does nothing) | `control/gates.py`, `agno_core/workflow.py` |
| Release gate: certificate must be `cutover_ready`; PRODUCTION needs a committer ≠ submitter; workflows only rehearse (SHADOW) | `control/gates.py` |
| Agents have no tools that record rulings or release code | `agno_core/agents.py` |
| Candidate code runs with an empty environment in a private work dir. `docker` backend: no network, read-only root, no caps, non-root, limits. `local` backend (dev): `sandbox-exec` on macOS blocks network, process spawning and reads of the project/home/temp dirs | `engine/sandbox_runner.py` |

## Durable runs (migration Phase 2)
Runs no longer live in the web process. Restarting the API or a worker loses nothing, and runs never share files.

| Piece | Where |
|---|---|
| One database for run state, jobs, candidates and evidence: Postgres (`EQUIVGATE_DATABASE_URL`) or a dev SQLite file, same schema | `control/db.py` |
| Run state machine: `CREATED → GENERATING → AWAITING_APPROVAL → APPROVED → VERIFYING → CERTIFIED → SHADOW_RELEASED → RELEASED` (or `FAILED` / `CANCELLED`). Illegal moves are refused; a version check means only one writer wins; every move is logged in `run_transitions` | `control/runs.py` |
| Durable job queue: leases plus heartbeats, reclaim after a worker dies, retries (`max_attempts`), timeouts, cancellation, at most one active job per run (partial unique index) | `control/queue.py` |
| Workers settle each run from evidence (the latest replay), not from what the generator says. Loop 2 is queued by the server when a ruling is approved | `control/worker.py`, `agno_core/jobs.py` |
| Candidates must parse and define the project's candidate entrypoint (`adjudicate_modern_claim` in the insurance plug-in). They are stored by SHA-256 (immutable, checked on read), numbered per run, and copied to `workspace/runs/<run_id>/`. Code is no longer scraped from agent prose | `control/candidates.py`, `engine/artifacts.py` |
| Each replay records the candidate hash it ran; the certificate describes that exact candidate | `agno_core/workflow.py`, `engine/certificate.py` |

API additions: `POST /api/runs/{run_id}/cancel`; `/api/runs/{run_id}/status` now includes `meta.state` and `jobs`; `/api/workspace/modern-code?run_id=` returns that run's latest candidate; `/api/audit/ledger` includes `transitions`. Release order is enforced: SHADOW first, then PRODUCTION.

## Trustworthy evidence (migration Phase 3)
Changing the code after verification invalidates the certificate, and so does changing any evidence it rests on.

| Piece | Where |
|---|---|
| **Evidence ledger**: every run creation, transition, candidate, replay, ruling, write, certificate and release approval is one entry. Each entry stores the SHA-256 of its payload and of the previous entry. Appends lock one chain-head row, so the chain stays strictly ordered across processes | `engine/ledger.py` |
| **Append-only in the database**: triggers reject UPDATE, DELETE (and TRUNCATE on Postgres) on all evidence tables, even for the owner. `deploy/postgres_roles.sql` gives the app role INSERT/SELECT only | `control/db.py`, `deploy/postgres_roles.sql` |
| **Certificate service**: builds the certificate from ledger entries only, never from mutable tables. It lists the candidate hash, input-set hashes (cases, baseline DB, legacy code), every ledger entry it relies on and the ledger head, and is signed with Ed25519. It is issued in the same transaction that moves the run to `CERTIFIED`; with no signature there is no certification | `engine/certificate.py`, `engine/signing.py` |
| **Release controller**: before any release write it checks the signature, the certificate hash, the whole ledger chain, the cited entries and head, that no newer candidate exists (in the ledger and in the registry), that the artifact bytes still hash to the certified value, and that the inputs are unchanged | `control/release.py` |
| **Second approver**: a PRODUCTION release needs `POST /api/releases/{run_id}/approve`, bound to the certificate hash, from someone other than the submitter and the committer | `control/gates.py` |

Endpoints: `GET /api/certificates/public-key` (public, for offline verification), `GET /api/ledger?run_id=`, `GET /api/ledger/verify`, `POST /api/releases/{run_id}/approve`. `GET /api/certificate/{run_id}` returns the signed certificate plus a live `verification`, or an unsigned preview before certification.

Export for WORM storage: `python scripts/export_ledger.py OUT_DIR [--from-id N]` writes JSONL plus a manifest (chain head, file hash) to upload with a retention lock (e.g. S3 Object Lock).

To verify a certificate offline: remove `signature` from `json`, serialise the rest as canonical JSON (sorted keys, separators `,` and `:`, UTF-8), and check the Ed25519 signature with the public key.

## Honest verification (migration Phase 4)
A candidate that hard-codes claim IDs fails the holdout, so passing the tests the generator learned from is not enough.

| Piece | Where |
|---|---|
| **Pinned inputs**: when a run is created, its training set (`plugins/insurance_claims/fixtures/claims_50.json`), a freshly generated holdout set and the baseline DB are stored by hash, and an `INPUTS_PINNED` ledger entry records them. Replays read inputs by hash, never from mutable files | `engine/inputs.py` |
| **Hidden holdout**: about 43 claims per run, generated from a random seed that is never stored. They have unpredictable claim IDs and include: the rule's required boundary cases (filing lag 15, 16, 30, 31); edge cases built from the baseline policies (ACV exactly at the deductible, one cent over, a payout that exactly exhausts the annual cap, a half-cent ROUND_DOWN trap on FL H2, depreciation clamped to zero, no items); and 30 random claims | `plugins/insurance_claims/holdout.py`, `engine/inputs.py` |
| **Training-only feedback**: the generator's loop replays the training set only. The worker runs the holdout replay itself after the generator finishes, and never hands the result back | `control/verification.py`, `control/worker.py` |
| **Certification needs both**: training and holdout replays of the same final candidate must show no unexplained difference, on the pinned inputs, with every required boundary case present. A failed holdout fails the run, with counts only in the reason | `control/worker.py`, `engine/certificate.py` |
| **Coverage report**: every replay records the share of legacy decision lines executed while computing the expected outputs (traced), how often each outcome occurred, input partitions, and any missing boundary cases. The certificate carries the train and holdout coverage | `engine/coverage.py` |
| **Who sees the holdout**: holdout cases and per-claim outputs are shown only to approvers who did not submit the run. Everyone else, including every generator (agent or developer), sees counts and coverage only | `control/verification.py`, `app.py` |

The coverage report already found one gap: the fixed training set never produces a `BELOW_DEDUCTIBLE` outcome, while every holdout set does.

## Plug-ins (migration Phase 5)
The core has no insurance terms in it: everything about claims lives in `plugins/insurance_claims/`, and a test (`tests/test_phase5_plugins.py`) fails if an insurance word or one of the plug-in's identifiers shows up in `control/`, `engine/`, `auth/`, `agno_core/`, `scripts/`, `app.py` or the frontend.

| Piece | Where |
|---|---|
| **Project config**: one YAML file names the systems, state, inputs, comparison spec, coverage partitions, rule registry and generator briefs. `EQUIVGATE_PROJECT` selects it (optional while only one `plugins/*/project.yaml` is installed). Its SHA-256 is pinned per run, so a release is refused if the config or any rule changed since certification | `plugins/insurance_claims/project.yaml`, `engine/project.py` |
| **Four interfaces**: `SystemAdapter` (`PythonFunctionSystem` for the legacy code, `SandboxedPythonSystem` for candidates), `StateAdapter` (`SqliteFileState`: fork a baseline, snapshot tables), `InputSource` (training fixture plus the plug-in's holdout generator), `Oracle` (`LegacyWithParamsOracle`: legacy code with a rule's parameters, run as one batch since state carries across cases) | `engine/plugins.py` |
| **Comparison spec as config**: per-field `exact`, `decimal(places=N)`, `ignore`, `unordered`, or `normalise(<name>)`; a drift field; per-table column comparators | `engine/comparison.py` |
| **Rules as data**: each rule is a YAML file with `applies_when` (a restricted expression: comparisons, `and`/`or`/`not`, arithmetic; no calls or attributes), the oracle and parameters for the expected change, `also_changes`, `required_boundary_cases` and `approver_role` | `plugins/insurance_claims/rules/`, `engine/rules.py` |
| **Generic classifier**: a difference no rule explains is a bug; a case an unapproved rule applies to is awaiting approval; once a rule is approved, the oracle's output becomes the expected output | `engine/classifier.py`, `engine/replay.py` |
| **Approvals per rule**: `POST /api/compliance/ruling` takes `{run_id, rule_id, rationale}`. The approver must hold the rule's `approver_role` and must not be the submitter. Loop 2 is queued once every rule the evidence waits on is approved; the certificate lists every rule, its hash and its approval | `control/gates.py`, `engine/certificate.py` |
| **Domain-neutral UI and generator**: `GET /api/project` gives the UI its nouns, fields, tables and rules; agent briefs and tools come from the project's `generator` section | `app.py`, `frontend/`, `agno_core/` |

Approving a rule can move expected outputs beyond the cases its condition names: in the training set, approving the 30-day window lets two claims on `POL-013` pay out, which uses up its deductible, so a later 1-day claim on that policy is expected to pay $1,000 more.

## A second domain (migration Phase 6)
`plugins/payroll_tax/` verifies a payroll withholding engine on the same core, with no core changes: `EQUIVGATE_PROJECT=plugins/payroll_tax/project.yaml` is the only switch. The UI, API, queue, gates, certificate and release flow are the same.

| Piece | Payroll plug-in |
|---|---|
| Legacy system | six modules in `legacy/`: `payroll_calc.py` (entry point), `federal.py`, `state_tax.py`, `rates.py`, `ytd_store.py`, `money.py`. Social Security up to the wage base (YTD carry-over), Medicare and Additional Medicare above 200,000.00 YTD, state withholding with per-period allowances, a senior exemption with an annual cap, two brackets and half-to-even rounding |
| State | `data/payroll_master.db` (built by `fixtures/seed_data.py`): `employee_ytd` (16 employees at mid-year, some near the wage base or the Medicare threshold) and `paystub_ledger` |
| Inputs | 40 training paystubs (`fixtures/paystubs_40.json`); a hidden holdout of about 44 per run (`holdout.py`) with exact-threshold edge cases (wage base reached and one cent over, Medicare threshold, zero taxable wages, a half-cent state tax, senior exemption exhausted, rejected stubs), boundary ages and random stubs |
| Rule | `rules/dor-2026-07-s3.yaml`: a fictional Revenue Notice lowers the senior exemption age from 67 to 65 (`65 <= age < 67`, code `SENIOR_67` becomes `SENIOR_65`, boundary ages 64-67) |

In `tests/test_phase6_payroll.py` a payroll run goes through the API and worker to a signed certificate and a production release, with multi-module candidates (`modern_payroll/…` plus the entry module). A candidate that rounds state tax half up instead of half to even passes training but fails the holdout's half-cent case. The core-terms test now rejects payroll words and identifiers as well as insurance ones.

One limit the second domain showed: the `legacy_with_params` oracle applies a rule's parameters to every case in the batch, so it does not honour `effective_from` for cases dated before it. Both plug-ins' inputs are all dated after their rule takes effect. A rule that splits a batch by date needs an oracle that does.

## A third domain & Java legacy stack (Phase 7)
`plugins/loan_origination/` verifies a **legacy Java** commercial loan origination and amortization engine (entry point `LegacyLoanEngine.java` and six helper classes) migrated to a **modern Python** candidate (`modern_loan_engine.py`), selected with `EQUIVGATE_PROJECT=plugins/loan_origination/project.yaml`.

| Piece | Loan origination plug-in |
|---|---|
| Java legacy adapter | `JavaMethodSystem` (`engine/plugins.py`) + domain-neutral runner (`engine/java_runner/`): compiles `.java` sources with `javac -g` (content-addressed cache under `data/java_cache/`), runs batches over SQLite via persistent `sqlite3`, and collects line coverage via JDI (`jdk.jdi` `JdiLineTracer`) |
| Legacy system | seven classes in `legacy/com/equivgate/loans/`: `LegacyLoanEngine` (entry point), `ApplicationScreen`, `DebtCapacity`, `RiskPricing`, `Amortization`, `LoanLedger`, `Money`. 40% annual revenue debt-capacity cap (`ROUND_DOWN`), credit-line carry-over across loans, risk-based APR bps bands (+75 bps >36m, -50 bps `SECURED`), `ROUND_HALF_EVEN` origination fees, iterative scale-12 `ROUND_HALF_EVEN` monthly compounding, and `ROUND_HALF_UP` monthly payment / total interest |
| State | `data/loan_master.db` (built by `fixtures/seed_data.py`): `borrower_accounts` (16 commercial accounts) and `loan_ledger` |
| Inputs | 40 training applications (`fixtures/loans_40.json`); per-run hidden holdout (`holdout.py`) with exact credit-line bounds, half-cent banker's-rounding fee traps, revenue-cap clamps, invalid applications, and boundary credit scores |
| Rule | `rules/fcad-2026-09-s2.1.yaml`: fictional Fair Credit Access Directive lowers the credit score floor from 680 to 640 (`640 <= credit_score < 680`, `BELOW_FLOOR_680` -> `BELOW_FLOOR_640` for `< 640`, boundary scores `639, 640, 679, 680`) |

## A fourth domain & Notion-style JS/HTML/SQLite stack (Phase 8)
`plugins/notion_workspace/` verifies a **legacy JavaScript + HTML/CSS + SQLite** collaborative workspace engine styled and runnable like Notion (`legacy/server.js` + `legacy/web/` UI backed by six engine modules under `legacy/engine/`), migrated to **modern Python** (`modern_notion_engine.py` + `modern_notion/*`), selected with `EQUIVGATE_PROJECT=plugins/notion_workspace/project.yaml`.

| Piece | Notion workspace plug-in |
|---|---|
| Node legacy adapter | `NodeFunctionSystem` (`engine/plugins.py`) + domain-neutral runner (`engine/node_runner/runner.js`): runs CommonJS JS batches in-process with V8 `node:inspector` `Profiler.startPreciseCoverage` multi-file line tracing (`file.js:line`) |
| Legacy backend engine | six modules in `legacy/engine/`: `entrypoint.js` (`executeNotionAction`), `storage_math.js` (`ROUND_HALF_EVEN` to 0.01 KB), `permissions.js` (`NONE < VIEWER < COMMENTER < EDITOR < OWNER`, `PAGE_LOCKED`), `retention.js` (`15`-day `TRASH_EXPIRED_15D`), `quota.js` (`1000` free blocks, `5` free guests), `page_store.js` (`node:sqlite` `DatabaseSync`) |
| Runnable Notion UI | Vanilla HTML/CSS/JS workspace (`legacy/web/{index.html,styles.css,app.js}`) served by `node plugins/notion_workspace/legacy/server.js` at `http://127.0.0.1:4100` (sidebar page tree, dark mode, slash commands, inline tables, checkboxes, lock/share modals, trash recovery window selector) |
| State | `data/notion_master.db` (built by `fixtures/seed_data.py`): verified tables `workspaces`, `pages`, `page_permissions`, `activity_ledger` plus UI presentation tables `page_ui_meta` and `page_blocks` |
| Inputs | 40 training events (`fixtures/events_40.json`, with `PG-106` trash-restore + knock-on block creation); per-run hidden holdout (`holdout.py`) with free-tier limit boundaries, `.xx5` KB half-even rounding traps, locked pages, and retention boundary ages |
| Rule | `rules/policy-2026-11-s3.yaml`: fictional Workspace Data Retention Policy 2026-11 extends the trash recovery window from 15 days to 30 days (`15 < days_in_trash <= 30`, `TRASH_EXPIRED_15D` -> `TRASH_EXPIRED_30D` for `> 30`, boundary ages `15, 16, 30, 31`) |

Run the standalone legacy Notion UI anytime:
```bash
cd equivgate
.venv/bin/python -m plugins.notion_workspace.fixtures.seed_data
node plugins/notion_workspace/legacy/server.js   # opens on http://127.0.0.1:4100
```

## Multi-module candidates

Every plug-in's legacy system is split across several files, as a real one would be:

| Plug-in | Legacy files | Suggested modern layout |
|---|---|---|
| insurance-claims | `entrypoint.py`, `intake_router.py`, `depreciation.py`, `deductibles.py`, `settlement.py`, `policy_store.py`, `money.py` | `modern_claims_engine.py` + `modern_claims/…` |
| payroll-tax | `payroll_calc.py`, `federal.py`, `state_tax.py`, `rates.py`, `ytd_store.py`, `money.py` | `modern_payroll_engine.py` + `modern_payroll/…` |
| loan-origination (Java) | `LegacyLoanEngine`, `ApplicationScreen`, `DebtCapacity`, `RiskPricing`, `Amortization`, `LoanLedger`, `Money` | `modern_loan_engine.py` + `modern_loans/…` |
| notion-workspace (JS) | `entrypoint.js`, `storage_math.js`, `permissions.js`, `retention.js`, `quota.js`, `page_store.js` | `modern_notion_engine.py` + `modern_notion/…` |

The generator reads every legacy file (unless `generator.legacy_files` narrows it). Legacy line coverage is traced across all of them and reported as `path:line`. The split did not change behaviour: outputs and final state are identical to the single-file versions on the training set and five holdouts, with and without each rule.

A legacy system is rarely one file, so a candidate need not be one module. A candidate is a bundle of Python files (`{relative_path: source}`), for example one modern module per legacy file:

```yaml
systems:
  candidate:
    filename: modern_loans/engine.py        # the entry module; defines the entrypoint
    entrypoint: adjudicate_modern_loan
    layout:                                 # optional guidance for the generator, not enforced
      - {legacy: LegacyLoanEngine.java, modern: modern_loans/engine.py}
      - {legacy: RateTables.java, modern: modern_loans/rates.py}
```

- **One identity.** Each file is stored by hash, and so is a manifest naming every file's hash and the entry point. The manifest's hash is the candidate hash used by the ledger, certificate and release, so changing any one module is a different candidate. A plain string is still accepted as a one-module bundle, so existing projects are unchanged.
- **Checks.** Paths must be relative `.py` paths of importable names (no `..`, no absolute paths, no standard-library names such as `json.py`). There are at most 64 files: 512 KiB per file and 2 MiB in total. Every file must parse, and the entry module must define the entrypoint.
- **Sandbox.** The bundle is materialized from the artifact store, hash-checked, and copied (`.py` files only) into the sandbox work directory. The entry module is imported from there, so modules can import each other (`from modern_loans import rates`).
- **Generator tools.**
  - `write_candidate_file(path, python_code)` and `delete_candidate_file(path)` stage changes. A draft starts as a copy of the latest candidate, so the modules you don't touch are kept.
  - `submit_candidate()` registers the staged files together.
  - `read_candidate(path="")` lists the modules or reads one.
  - `write_candidate(python_code)` still replaces the entry module and submits at once.
- **Evidence.** The certificate (version 5) lists `modern_artifact.files` (path, sha256, lines). Release re-reads the manifest and every module, and refuses if any was altered or the module list differs from the certificate. `/api/workspace/modern-code` returns every module, and the Generated Code tab has a module picker.
- Database schema v6 adds `candidates.file_count` (dev databases are rebuilt automatically).

## Migration swarm

Instead of one modernizer agent, Loop 1 can run a swarm: a **Coordinator**, parallel **Workers** and **Verifiers** (deterministic checks plus a model reviewer whose suggestions are tested) that talk only by `@mention` on a shared board. In the UI, pick **Swarm** (and a worker cap) next to the runtime mode. Over the API, send `POST /api/runs/start {"generator": "swarm", "max_workers": 4}`.

- **Board and router (`swarm/board.py`, `swarm/router.py`).** Every post is stored in `swarm_messages` (append-only) so humans can follow the run at `GET /api/swarm/{run_id}/board?after=<id>`. Agents cannot read the board. Each has write access and its own inbox. The router delivers a post, with its payload, only to the agents the post tags, so each agent's context is just its own history.
- **Coordinator (`swarm/planner.py`, `swarm/agents.py`).** It splits the migration into one task per legacy module. Each task owns one modern file, and no two tasks share a file (checked twice). The worker count is `min(cap, tasks)`, balanced by legacy lines, with one Verifier per two Workers (`Worker-k → Verifier-⌈k/2⌉`). Each assignment tags the worker and its Verifier, and carries the task contract (names, signatures, imports) and only that task's legacy sources. A Java legacy system becomes one whole-candidate task.
- **Workers (`swarm/brains.py`).** Each worker is its own Agno agent with its own session. Its `write_module` tool can write only the files the worker owns. A worker posts its diff and task ID and tags its Verifier.
- **Verifiers (`swarm/verifier.py`).** The verdict is deterministic; a verifier compares a module only against legacy behaviour, on training cases (the holdout stays hidden):
  1. Static: the module parses, and the contract names and signatures are present.
  2. Probe: the legacy run is traced once, recording real calls and results of every legacy function. The same calls are replayed against the worker's functions in the sandbox, and results are compared strictly, including `Decimal` scale and types.
  3. Swap-in replay: the worker's module replaces its legacy module inside a copy of the legacy system. Outputs and state rows are compared for every training case.
  
  When the module is equivalent, the Verifier posts **DONE** and tags `@Coordinator`. When it diverges, the Verifier tags the worker with a critique: `function`, `legacy_behavior`, `observed_divergence`, `required_fix`, plus the check and its evidence.
- **Reviewers (`swarm/reviewer.py`).** The checks above only see behaviour that training cases reach, so a bug in a branch no training case runs passes them. Once they pass, each Verifier's reviewer (its own Agno agent and session) reads the legacy module, the port, the legacy lines training never ran and a few recorded calls. It then proposes concrete calls it suspects behave differently, with literal arguments only (numbers, strings, lists, dicts, `Decimal('...')`; nothing is executed while parsing them). The Verifier makes each call on the legacy function and on the port in the sandbox. A call whose results differ becomes a normal critique (`check: "review"`, with the call and the uncovered legacy lines as evidence) and counts toward the 3 attempts. A concern with no call, or a call whose results match, is posted as a `review_note` that tags no agent and never blocks. A reviewer that fails leaves the deterministic verdict in place. The reviewer is never shown the holdout. Entry points and whole-candidate (Java) tasks are not reviewed.
- **Safeguards.** The board refuses moves outside the protocol: a wrong role, an overlapping assignment, a file the worker does not own, a critique missing a field, or a fourth attempt. A task gets at most 3 reviews. The third failure is **ESCALATED** to `@Coordinator` for human review. The run then fails with the escalated tasks named, and nothing is submitted.
- **Integration.** When every task is DONE, the task branches are merged (disjointness is asserted again) into one multi-module candidate (`source: swarm`). That candidate goes through the usual training replay, hidden holdout, rule approval and certificate gates.
- **Rule round (Loop 2, `run_rule_round`).** Once compliance approves a rule, the same team applies it on the same board; there is no hand-off to the single Modernizer Agent. The approved rules' oracle is the legacy system run with the rules' parameters, so the Verifiers record their reference that way. They then re-check every task's DONE files against it. A task that still passes is not affected and keeps its files. Each affected task is reopened for the worker that owns it. The worker starts from its DONE version, with the rule and the failing check as its brief. Critiques, the reviewer, the 3-attempt cap and escalation work as in Loop 1. The branches are then merged and replayed with the approved rules, and the holdout and certificate follow as usual. For the filing-window rule only the entry point is reopened, because the rule's parameter enters there. The swarm falls back to the Modernizer Agent, and says why on the board, when it cannot run a rule round: the run was not a swarm run, a task never reached DONE, or a rule's oracle is not `legacy_with_params`.
- **Settings.** `EQUIVGATE_SWARM_MAX_WORKERS` (default 4, at most 8). `EQUIVGATE_SWARM_BRAIN=llm` (default) or `reference`: a deterministic port, for demos without a model. `EQUIVGATE_SWARM_REVIEWER=probe` (default: confirmed differences are critiques), `advisory` (everything is a note) or `off`. With `EQUIVGATE_SWARM_BRAIN=reference` there is no model reviewer (set `EQUIVGATE_SWARM_REVIEWER_BRAIN=llm` to add one). The test suite sets the reviewer `off` and uses a scripted reviewer where it needs one. The tests reset the database they use: point them at a scratch database (`EQUIVGATE_DATABASE_URL=sqlite:////tmp/eg_test.db`) while the backend is running, or its worker will pick up the tests' queued jobs.
- Database schema v7 adds `swarm_messages` (dev databases are rebuilt automatically).

## Connecting `os.agno.com`
1. Ensure the backend is running on `http://localhost:7777` (`GET /health` and `GET /config` return `200 OK`).
2. Open `https://os.agno.com/?endpoint=http%3A%2F%2Flocalhost%3A7777` (or click the `os.agno.com (localhost:7777)` badge in the dashboard top bar) to inspect live AgentOS traces, agents, and workflow runs. Inspection is read-only: running agents or workflows from there is blocked unless `EQUIVGATE_EXPOSE_AGENTOS_RUNS=1` in dev.

## 5-Minute Demo Checklist
1. **Reset & Verify**: Set `EQUIVGATE_PROJECT=plugins/insurance_claims/project.yaml` in `.env` (required now that two plug-ins are installed), run `.venv/bin/python scripts/reset_demo.py` and open `http://localhost:3000`.
2. **Role & Mode**: Confirm Top Bar shows `Engineer` role (`workflows:run, agents:run, replay:read`) and `SHADOW` mode.
3. **Run Proof (Loop 1)**: Click `Run Modernization & Equivalence Proof` (the run is queued and picked up by a worker). Watch Loop 1 converge migration bugs to `0` (`47/50`), leaving 3 claims (16-30 day lag) awaiting rule `BULLETIN-2026-04-S4.2`.
4. **Test RBAC Gate (`403` -> `200`)**:
   - While `Engineer` is selected, click `Approve rule BULLETIN-2026-04-S4.2` -> observe live `HTTP 403 Forbidden` from Agno `AuthMiddleware`.
   - Switch role to `Compliance Officer` and click `Approve rule BULLETIN-2026-04-S4.2` -> returns `200 OK`, records the ruling, moves the run to `APPROVED` and queues Loop 2 on the server, which drives Loop 2 to `50/50` (`$0.00` drift, `0` DB row diffs). The run must be started as `Engineer`: separation of duties refuses an approval from the run's own submitter.
5. **Shadow Write Interception & Certificate**:
   - Click `Invoke commit_cutover_release (SHADOW)` -> logged as `INTERCEPTED_SHADOW` in `virtual_write_ledger`, and the run moves to `SHADOW_RELEASED` (a PRODUCTION release is only accepted after this).
   - Click `View & Export Cutover Certificate` -> inspect and export JSON/Markdown proof.
