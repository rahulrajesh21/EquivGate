# Settings and API

[Back to the README](../README.md)

## Commands

| Command | What it does |
|---|---|
| `scripts/check_folder.py` | Checks a folder with finished code |
| `scripts/check_pr.py` | The same for a pull request, with settings that the pull request cannot change |
| `scripts/record_use.py` | Makes, lists, shows and removes [activity logs](activity-log.md) |
| `scripts/reset_demo.py` | Makes the sample data of `EQUIVGATE_PROJECT` and deletes the control database |
| `scripts/export_ledger.py` | Exports the ledger for write-once storage |

`--help` lists the options of each. In dev, checks can also be started on a screen, at http://localhost:3000/checks.

## Environment variables

Put them in `.env`. `.env.example` has the rest, with an explanation of each.

- `EQUIVGATE_PROJECT`: selects active domain (`plugins/insurance_claims/project.yaml`, `plugins/payroll_tax/project.yaml`, `plugins/loan_origination/project.yaml`, `plugins/notion_workspace/project.yaml`, `plugins/quick_notes/project.yaml`, `plugins/stock_ledger/project.yaml`, or `plugins/timeoff/project.yaml`).
- `EQUIVGATE_SWARM_MAX_WORKERS`: default `4` (max `8`).
- `EQUIVGATE_SWARM_BRAIN`: `llm` (default), `reference` (deterministic Python port for offline demos), or `river` (each task's code is written by a [River Pilot](https://github.com/riverai-org/river-pilot) agent through its CLI; the verifier, holdout and certificate are unchanged). See `swarm/river_pilot.py` for its settings (`EQUIVGATE_RIVER_PILOT_CMD`, `_WORKDIR`, `_TIMEOUT`, `_MODEL`, `_EFFORT`) and `swarm/river-pilot-integration-plan.md` for the plan and the security setup. River Pilot agents can run shell commands: on the same machine as EquivGate, use it with demo plug-ins only.
- `EQUIVGATE_SWARM_MODEL_TIMEOUT`: seconds a swarm worker waits for one model call (default `600`; writing a large module can take several minutes).
- `EQUIVGATE_SWARM_REVIEWER`: `probe` (default), `advisory`, or `off`.
- `EQUIVGATE_EXTERNAL_TIMEOUT`: seconds a run waits for an outside generator (default `7200`).

## API endpoints

Almost all need a bearer token. The server lists every endpoint at http://localhost:7777/docs.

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
