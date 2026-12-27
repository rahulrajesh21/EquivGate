---
name: equivgate-migrate
description: Migrate legacy code to modern Python for an EquivGate run, with one child thread per EquivGate task and EquivGate's verifier as the only judge. Use when the user asks to migrate, port or modernize code "for EquivGate", gives an EquivGate run, or mentions .equivgate.json.
---

# EquivGate migration

EquivGate decides whether the new code behaves exactly like the legacy code. You write the code; EquivGate
checks it. Never judge equivalence yourself, and never call a module done until EquivGate says it passed.

All calls go through `scripts/equivgate.py` in this skill's folder (run it with `python3`). It finds the run's
`.equivgate.json` by itself (in the working folder or a parent). Never print, copy or quote that file: it holds a
token. Never edit EquivGate's own files, install packages, or use the network for anything but this script.

## Lead thread

1. `python3 <skill>/scripts/equivgate.py tasks --out tasks` — writes one folder per task:
   `tasks/<id>/BRIEF.md` (the exact brief, interface and module map) and `tasks/<id>/_legacy/...`.
   Read the printed summary. If `loop` is `loop2`, rules were approved: read `rule_note`; only change what the
   rules change, and start from the files you submitted before (in `candidate/`). Check every task unchanged first:
   one that passes stays as it is. A rule changes a default; a value that a caller passes is still followed.
2. Plan: one child thread per task. Task ownership is disjoint by construction, so children never touch the
   same file. Write the plan with `create_plan` only if the user asked to review it first.
3. Spawn each child with `warp` `op: spawn`, `cwd: <absolute path of tasks/<id>>`, and a prompt that is
   complete on its own (see **Child prompt**). Run them in parallel, then `op: wait`.
4. When a child reports a pass, copy its owned files into `candidate/` at the same relative paths.
   If a child reports a failure after 3 checks, read its last critique and either retry it once with the
   critique, or stop and tell the user which task is stuck. Do not submit with a failing module.
5. With every task in `candidate/`: `python3 <skill>/scripts/equivgate.py check-candidate --dir candidate`.
   It replays the whole program on the training cases (not recorded). Differences listed under
   `awaiting_rules` are rule changes a person must approve: they are expected, not bugs. Any
   `migration_bugs` or `db_row_diffs` are real: send the owning child the evidence and check again.
6. `python3 <skill>/scripts/equivgate.py submit --dir candidate` — once per loop; it cannot be undone.
7. `python3 <skill>/scripts/equivgate.py progress --wait` and report the state to the user in one or two
   sentences:
   - `AWAITING_APPROVAL`: a compliance officer must approve the rule in EquivGate. When it is approved the run
     returns to `VERIFYING` with `waiting_for_code: true`: start again at step 1 (loop 2).
   - `CERTIFIED`: done. EquivGate signed a certificate.
   - `FAILED`: quote the `error`. Holdout details are hidden from you by design; do not guess them.

## Child prompt

Give each child this, with the paths filled in:

> You port one EquivGate task. Your working folder is `<tasks/id>`. Read `BRIEF.md` and the legacy code under
> `_legacy/`; never change them. Write exactly the files listed under "You own exactly these files", at those
> paths relative to your working folder. Match the legacy behaviour exactly (outputs, types, Decimal scale and
> rounding, exceptions, database writes). Use the standard library and the module map only.
> Check with `python3 <skill>/scripts/equivgate.py check-module <id>`. If it fails, read the critique
> (function, legacy behaviour, observed divergence, required fix, evidence), fix only that, and check again;
> at most 3 checks. Reply with "PASS <id>" or "FAIL <id>: <last critique in one line>". Nothing else.

## Rules

- EquivGate's verdict is the only verdict. A reviewer thread may comment on style; it can never pass or fail a
  module.
- Only training cases ever reach you. Do not try to find, infer or request holdout cases.
- Approvals, releases and certificates are for people in EquivGate. Never claim a run is approved or released.
