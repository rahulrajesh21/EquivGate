# EquivGate

**EquivGate** is a Legacy-to-Modern Behavioral Equivalence Engine built on **Agno 3.3 (`AgentOS`)**, **FastAPI**, **SQLite**, and **Next.js**.

It enforces a strict separation between:
- **Probabilistic Control Plane (`agno_core/`)**: Agno specialist agents (`legacy_archaeologist`, `regulatory_auditor`, `modernizer_agent`, `compliance_gate_agent`) orchestrated in a two-loop `Workflow` with `tool_hooks` write interception and `AuthMiddleware` HS256 JWT RBAC.
- **Deterministic Verification Plane (`engine/`)**: Zero-LLM isolated subprocess execution (`sandbox_runner.py`), per-iteration forked SQLite clones (`forked_replay.py`), exact `Decimal` + SQLite row diffing (`diff_classifier.py`), audit logging (`audit_store.py`), and Cutover Certificate generation (`certificate.py`).

## Prerequisites
- Python 3.12 (`uv` venv at `equivgate/.venv`)
- Node.js 20+ (`frontend/node_modules`)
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
| Candidates must parse and define `adjudicate_modern_claim`. They are stored by SHA-256 (immutable, checked on read), numbered per run, and copied to `workspace/runs/<run_id>/`. Code is no longer scraped from agent prose | `control/candidates.py`, `engine/artifacts.py` |
| Each replay records the candidate hash it ran; the certificate describes that exact candidate | `agno_core/workflow.py`, `engine/certificate.py` |

API additions: `POST /api/runs/{run_id}/cancel`; `/api/runs/{run_id}/status` now includes `meta.state` and `jobs`; `/api/workspace/modern-code?run_id=` returns that run's latest candidate; `/api/audit/ledger` includes `transitions`. Release order is enforced: SHADOW first, then PRODUCTION.

## Trustworthy evidence (migration Phase 3)
Changing the code after verification invalidates the certificate, and so does changing any evidence it rests on.

| Piece | Where |
|---|---|
| **Evidence ledger**: every run creation, transition, candidate, replay, ruling, write, certificate and release approval is one entry. Each entry stores the SHA-256 of its payload and of the previous entry. Appends lock one chain-head row, so the chain stays strictly ordered across processes | `engine/ledger.py` |
| **Append-only in the database**: triggers reject UPDATE, DELETE (and TRUNCATE on Postgres) on all evidence tables, even for the owner. `deploy/postgres_roles.sql` gives the app role INSERT/SELECT only | `control/db.py`, `deploy/postgres_roles.sql` |
| **Certificate service**: builds the certificate from ledger entries only, never from mutable tables. It lists the candidate hash, input-set hashes (claims, baseline DB, legacy code), every ledger entry it relies on and the ledger head, and is signed with Ed25519. It is issued in the same transaction that moves the run to `CERTIFIED`; with no signature there is no certification | `engine/certificate.py`, `engine/signing.py` |
| **Release controller**: before any release write it checks the signature, the certificate hash, the whole ledger chain, the cited entries and head, that no newer candidate exists (in the ledger and in the registry), that the artifact bytes still hash to the certified value, and that the inputs are unchanged | `control/release.py` |
| **Second approver**: a PRODUCTION release needs `POST /api/releases/{run_id}/approve`, bound to the certificate hash, from someone other than the submitter and the committer | `control/gates.py` |

Endpoints: `GET /api/certificates/public-key` (public, for offline verification), `GET /api/ledger?run_id=`, `GET /api/ledger/verify`, `POST /api/releases/{run_id}/approve`. `GET /api/certificate/{run_id}` returns the signed certificate plus a live `verification`, or an unsigned preview before certification.

Export for WORM storage: `python scripts/export_ledger.py OUT_DIR [--from-id N]` writes JSONL plus a manifest (chain head, file hash) to upload with a retention lock (e.g. S3 Object Lock).

To verify a certificate offline: remove `signature` from `json`, serialise the rest as canonical JSON (sorted keys, separators `,` and `:`, UTF-8), and check the Ed25519 signature with the public key.

## Connecting `os.agno.com`
1. Ensure the backend is running on `http://localhost:7777` (`GET /health` and `GET /config` return `200 OK`).
2. Open `https://os.agno.com/?endpoint=http%3A%2F%2Flocalhost%3A7777` (or click the `os.agno.com (localhost:7777)` badge in the dashboard top bar) to inspect live AgentOS traces, agents, and workflow runs. Inspection is read-only: running agents or workflows from there is blocked unless `EQUIVGATE_EXPOSE_AGENTOS_RUNS=1` in dev.

## 5-Minute Demo Checklist
1. **Reset & Verify**: Run `.venv/bin/python scripts/reset_demo.py` and open `http://localhost:3000`.
2. **Role & Mode**: Confirm Top Bar shows `Engineer` role (`workflows:run, agents:run, replay:read`) and `SHADOW` mode.
3. **Run Proof (Loop 1)**: Click `Run Modernization & Equivalence Proof` (the run is queued and picked up by a worker). Watch Loop 1 converge migration bugs to `0` (`47/50`), leaving 3 `REGULATORY_CONFLICT` claims (16-30d lag) flagged against Bulletin 2026-04 Sec 4.2.
4. **Test RBAC Gate (`403` -> `200`)**:
   - While `Engineer` is selected, click `Approve: Enforce 2026 30-Day Rule` -> observe live `HTTP 403 Forbidden` from Agno `AuthMiddleware`.
   - Switch role to `Compliance Officer` and click `Approve: Enforce 2026 30-Day Rule` -> returns `200 OK`, records the ruling, moves the run to `APPROVED` and queues Loop 2 on the server,, and drives Loop 2 to `50/50` (`$0.00` drift, `0` DB row diffs). The run must be started as `Engineer`: separation of duties refuses an approval from the run's own submitter.
5. **Shadow Write Interception & Certificate**:
   - Click `Invoke commit_cutover_release (SHADOW)` -> logged as `INTERCEPTED_SHADOW` in `virtual_write_ledger`, and the run moves to `SHADOW_RELEASED` (a PRODUCTION release is only accepted after this).
   - Click `View & Export Cutover Certificate` -> inspect and export JSON/Markdown proof.
