# River Pilot × EquivGate: implementation plan

**River Pilot's agents write the migrated code. EquivGate's deterministic layer decides whether it passes.**
No AI decides a verdict, and nothing River Pilot runs can reach the hidden holdout, the signing key or the
approval and release endpoints.

> **Later change:** EquivGate's own agents (`agno_core/` and `swarm/`) were removed, and with them stage 1 below. River Pilot now writes
> the code of every run (stage 2). The checks that the swarm shared with it are in `module_check/`. The text below is kept as it was written.

Status: **Stage 1 is built** (`swarm/river_pilot.py`, `EQUIVGATE_SWARM_BRAIN=river`, tests in
`tests/test_river_pilot_brain.py`). **Stage 2 is built** (`control/external.py`, generator `external`, the
`equivgate-migrate` skill in `integrations/river-pilot/`, tests in `tests/test_external_generator.py`).
**Stage 3 is built** (EquivGate Pilot: the `equivgate-pilot` Rust crate in `integrations/river-pilot/`, built
inside a River Pilot checkout by its `build.sh`). **The recommended path is now
[check only](#check-only-the-recommended-path)**: normal River Pilot writes the code its own way, and EquivGate only
judges the finished folder. Stages 1 to 3 all tell the generator how to work; they stay in the repository but are not
needed for it. River Pilot facts come from its repository
(commit `0ddf0a4`, 20 Dec 2026) and its CLI on one Mac.

## Contents

1. [Check only: the recommended path](#check-only-the-recommended-path)
   ([like River's demo](#like-rivers-demo-one-prompt-a-team-one-decision))
2. [Principles](#principles)
3. [Target architecture](#target-architecture)
4. [Stage 1: River Pilot as a swarm worker brain](#stage-1-river-pilot-as-a-swarm-worker-brain)
5. [Stage 2: A River Pilot lead agent runs the team](#stage-2-a-river-pilot-lead-agent-runs-the-team)
6. [Stage 3: An EquivGate build of River Pilot](#stage-3-an-equivgate-build-of-river-pilot)
7. [Security setup](#security-setup)
8. [How we judge it](#how-we-judge-it)
9. [Open questions](#open-questions)

## Check only: the recommended path

```mermaid
flowchart LR
  U[Engineer asks for the port] --> R[Normal River Pilot plans, writes and tests it]
  R --> F[Finished folder]
  F --> E[check_folder.py runs old and new code on the same cases]
  E -->|differences| U
  E -->|rule not approved| H[A person decides]
  E -->|no differences| OK[Pass]
```

EquivGate sends River Pilot nothing beforehand: no brief, no module map, no split, no token. It has to be told one
thing afterwards, which file and function to call:

```bash
.venv/bin/python scripts/check_folder.py FOLDER --project plugins/insurance_claims/project.yaml --entry modern/entrypoint.py:adjudicate_claim
```

- The folder can have any layout. The function is called as `function(case, state_path)`, like the legacy one.
- Training cases plus hidden cases from a new random seed on every check. Hidden cases are reported as counts only.
- The function may return a dictionary or a typed record (a dataclass); a record is compared field by field.
- The code runs in the usual sandbox. A copy of the legacy program in the folder is left out, so code that only
  calls it fails. Tests and symbolic links are left out too. Everything left out is listed.
- Cases under a rule nobody has approved are held and not judged; the report says how many.
- Exit status: 0 pass, 1 behaves differently, 2 could not be checked, 3 no bugs but cases are held for a rule.

Code: `control/folder_check.py`, `scripts/check_folder.py`, `tests/test_folder_check.py`. Without `--entry` it looks for
the project's or the legacy function name, then for the one two-argument function in a file named like the legacy entry
file. A wrong guess can only fail.

**Live result (21 Dec 2026).** Normal River Pilot with `river/moonshotai/Kimi-K3.1-Pro` got a folder with only the
legacy claims engine and one sentence: "Rewrite the legacy claims engine in legacy/ as clean, modern Python in
modern/, with exactly the same behaviour." In under 4 minutes it made its own worktree and branch, wrote 8 files, and
wrote and ran 12 tests of its own. It worked in one thread: a task this small did not make it start a team or a
reviewer. EquivGate found 0 bugs: training 47/50 and hidden 37/43, the rest held for BULLETIN-2026-04-S4.2. Twenty
more checks, each with new hidden cases, also found none. With a rounding bug added to a copy, it reported 30 training
and 17 hidden bugs. This is one small demo, so it does not show how River Pilot does on a large system.

### Like River's demo: one prompt, a team, one decision

[river.ai/pilot](https://river.ai/pilot) shows one prompt, a plan, a team working at the same time, everyone reporting
back, and one decision left for the user. In EquivGate Pilot:

| River's demo | Here | Who does it |
|---|---|---|
| "Make a game where you pilot a ship down a river" | The prompt below | You |
| The plan, then **Build** | The same | River Pilot |
| Six threads, each in its own worktree | The same | River Pilot |
| Playtest and review | The team's own tests and review, then EquivGate's check | River Pilot, then EquivGate |
| "Is Rapids ready to ship?" | A card on Needs you with EquivGate's verdict and counts | EquivGate asks, you decide |

Send `/migrate` ([the skill](../integrations/river-pilot/migrate/SKILL.md)) or this prompt to the Chief of Staff, in a repository that has
`.github/equivgate.json` on its default branch. The skill asks for what the prompt leaves out; it has not been tried in a full run yet.

> Plan a warp to rewrite the app in `legacy/` as clean, modern Python in `modern/`, with exactly the same behaviour.
> Agree the shared interfaces first, then run the parts at the same time, each in its own thread and worktree. One
> review round per part.

"Plan a warp" is what makes River Pilot split the work into threads and wait for Build. Without it, and without "at the
same time", the lead may run the parts one after another: the Notion rewrite of 21 Dec 2026 did, and took all night
(River's free model was also refusing requests). The prompt is the user's own; EquivGate adds nothing to it.

**Tried on 22 Dec 2026** with the workspace app and River's free Kimi model (high effort), in a fresh thread instead of
the Chief of Staff. Build to final commit took 1 h 50 min:

| Step | Time |
|---|---|
| Shared interfaces, with their review and fixes | 32 min, one agent at a time |
| Four parts at the same time | 28 min; the shortest was written in 7 |
| The web server's review and fixes (the other three were already merged) | 44 min |
| Merge and full comparison | 5 min |

Nearly all of it was the model working, not commands or refused requests. EquivGate's check took under a second: no
bugs, 12 of 89 cases held for POLICY-2026-11-S3. The card was answered "Wait for the rule" and the lead stopped there.
In this run the check covered the engine only. Since then it can also compare the web server and the page
(`control/web_check.py`); so far only the notes project uses that.

What the run showed:

- The first check ended "Not checked": the new `server.py` had a function with the entry's name that only passed the
  call on, so there seemed to be two entries. EquivGate now skips such a wrapper; two real versions still need `entry`
  in the settings file.
- "Not checked" posted no card, so its reason was only on the Checks screen. It posts one now.
- The lead's planning turn also gets checked, and shows "Not checked" because there is no code yet.
- River Pilot's own worktree option needs a remote called `origin`; without one, make the worktree with git.

**Not built yet.** The check gives a verdict, not evidence: the certificate still needs a run, and a run
still expects the project's own entry file name.

### The Checks screen inside the normal River Pilot

EquivGate Pilot does not need this screen: it has [a report of its own](#the-report-in-equivgate-pilot).

`http://localhost:3000/checks` runs the same check from a form and shows the result. River Pilot's own browser tab
(macOS) opens it beside the chat, in the normal app: show the right pane, choose **New browser tab**, enter the
address. `?folder=…&project=…&entry=…&legacy=…` fills the form in, but only a click starts a check.

- Checks run one at a time and are kept in the `folder_checks` table. They are not evidence: they are outside the
  ledger, and nothing can be released from them. Resetting the demo clears them. A decision on a rule is
  [the exception](#approving-a-rule-in-the-app): it is kept in the ledger.
- It is dev only, because it reads a folder the caller names. The API needs EquivGate and its frontend running locally.
- The normal River Pilot does not start a check by itself. Our own build does ([below](#checks-that-start-by-themselves)).

Code: `control/checks.py`, `frontend/components/checks/`, `tests/test_checks_api.py`.

### Checks that start by themselves

EquivGate Pilot, our build of River Pilot, asks EquivGate for a check when a thread finishes its work and shows the
result on the thread. The checking engine stays in EquivGate, where River Pilot's agents cannot change it.

| On the thread | Meaning |
|---|---|
| Checking… | The check is running |
| Passed | The new code does what the legacy code and your approved rules ask for |
| No bugs, rule to decide | No bugs found, but you must approve or reject a rule |
| Not passed | The new code behaves differently, or crashes |
| Not checked | The code was not judged: there is no function to call, or EquivGate is not reachable |

- **Which folders:** only repositories with `.github/equivgate.json` committed on the default branch (the same file the
  pull request check uses). An agent that edits or deletes its copy changes nothing. `approved_rules` is ignored
  here: in the app, [you decide on the card](#approving-a-rule-in-the-app).
- **When:** after a turn of a thread that owns its work ends without an error. A team is checked once, when it is done,
  because one part is not the whole app:
  - A lead or captain is checked once nobody it gave work to is busy, and nobody else in its group either, and again
    whenever a message wakes it. The part owners and reviewers are not checked, whether the captain or the Chief of
    Staff started them.
  - In a group without a captain, only the thread that finishes last is checked, a few seconds after everyone and the
    Chief of Staff have stopped working. It waits for a busy Chief of Staff for ten minutes at most.
  - A group counts as one team per repository. A thread you start yourself is always checked on its own.
  - "Check now" in the report checks a folder at once, also while its team works.

  The Chief of Staff ("Acts for me") only hands work out, so it is not checked. The badge comes off as soon as the thread
  works again.
- **What agents get:** nothing from the check: no tool, no instruction and no message, and only a check can change the
  badge. An agent hears of a result only when you answer the card, and then it reads the whole card.

### The report in EquivGate Pilot

A click on the badge in the title bar opens the report beside the chat, as a view of the app's own side pane; the pane's
"+" menu has it too, as **EquivGate**. No browser and no web page are involved. The verdict is at the top, then what needs
you: a rule to decide, and what differs (never a hidden case). Below are the counts, what was read, and the earlier checks
of the folder, five until you ask for all (EquivGate sends the last 20).

- **Try both apps** has two links, to the legacy and to the modernized web app. The first click starts both, each on a
  free port of this computer with its own copy of the sample data, and opens the one you clicked. The modernized one runs the
  folder's code as it is now, in the sandbox. They run until **Stop both**, until EquivGate stops, or until a fourth
  folder's apps start; the addresses work on this computer only. A project needs `server`, `port_env` and `db_env` under `web`
  or `app` in its `project.yaml`; the notes app and the Notion workspace have them.
- **Check again** starts a new check, and the badge and the card follow. It is off while the agent works. It also works
  after you stopped an agent, when the thread has no badge, and for the first check of a folder (**Check now**). If
  EquivGate starts no check (no `.github/equivgate.json`, a helper's thread, a team still at work), the report says so.
- **Not compared** in the table means that the project has a web app but no `web` section in its `project.yaml`, so only
  the code and the database were compared. The Notion workspace is such a project.
- **It says when a result may be old:** while the agent works, after a turn without a check, and when EquivGate could not
  check the newest code.
- An error in the report stops only the report, not the side pane.
- The window can ask EquivGate only for checks, for the two apps, and to open its question about a rule (`for_window` in `checks.rs`).
  An agent with a shell could start a check too (`thread flag` on River Pilot's command line), but nobody can set or
  remove a verdict by hand.

Code: `desktop/CheckPanel.tsx` (its parts are in `CheckReport.tsx` and `TryApps.tsx`), `control/web_apps.py`, `check_again` and `for_window` in `checks.rs`. `build-app.sh check` runs its tests.

### The card

A finished check also asks you one question on Needs you. EquivGate writes it (`decision` in
`control/checks.py`), so new wording needs no new build, except when EquivGate cannot be reached (`no_answer` in `checks.rs`). A card about code
that ran ends with a small table of the counts.

| Verdict | Choices (the recommended one first) |
|---|---|
| Same behaviour | Ship it / Not yet |
| No bugs, a rule is undecided | Approve the rule / Reject the rule / Not now. Nothing is recommended. One card per rule |
| Different behaviour | Fix the differences / Leave it as it is. Shows up to three training differences, never a hidden case |
| The code does not run | Fix it / Leave it as it is. Shows the error |
| Not checked, because of the code (for example, no function to call) | Fix it / Leave it unchecked. Shows the reason |
| Not checked, because of EquivGate (switched off, no sandbox, cut off) | Check again / Leave it unchecked. Shows the reason; put it right first |

After "Check again", "Fix it" or "Fix the differences" the card comes back if the next check finds the same again. The
other choices keep it away until the code changes.

"Not checked" asks nothing when the default branch already has all of the folder's code: the thread only planned or
answered a question. The badge still shows. Without an `origin` remote the default branch is the local `main`, so code
an agent commits straight to `main` counts as already there. A check that ends because the app itself was closed also
leaves only the badge. When EquivGate cannot be reached, the app writes the card, because EquivGate cannot.

"Ship it" is an answer to the agent, not an EquivGate approval: it issues no certificate and releases nothing. The card
goes away when the thread works again. Once you have settled or dismissed it, the same question about the same code is
not asked again, also after the app restarts (`equivgate-asked.json` in the app's data folder).

The badge has the same colour in the thread list and in the title bar: green (passed, or no bugs and a rule to
decide), red (not passed), orange (not checked) and grey (checking).

**Tried** with the built daemon, a scripted model and a copy of the Notion rewrite: a bug, its fix, deleted code, a
deleted settings file, two quick turns, a lead with a helper, a captain with a worker, a badge set by hand (refused), EquivGate switched off and
a restart in the middle of a check. In the built app: the badge in the thread list, the button in the title bar that
opens the report beside the chat, and a planted bug going from "Checking…" to "Differs from legacy".

**The report was tried** (22 Dec 2026) in the built app, with a data folder and an EquivGate of its own and the scripted
model: the notes app as it is, with two planted mistakes, and a Notion copy with an undecided rule; "Check again", a rule
cancelled and then approved (with a stand-in for the person's click), an agent working again, and EquivGate switched off.

**The card was tried** (22 Dec 2026) with the built daemon and the scripted model: correct code, a second turn with the
card open, a planted bug, "Fix the differences", the repair, "Ship it as it is", another turn on the same code, and code
that does not run. Before the first answer no model request mentioned EquivGate.
The "Not checked" cards were tried the same way with the program code of the built app: EquivGate switched off, "Check
again" once it was back, code with nothing to call, "Leave it unchecked", more code, a finished rewrite, and a thread
that only planned (no card).

**A team started from the Chief of Staff** (22 Dec 2026): the same workspace app from the beginning, with River's free
DeepSeek Flash model on low effort. Build to final commit took 34 min (1 h 50 min with Kimi on high): 10 min for the
shared interfaces, 7 for four parts at the same time, the rest for reviews, fixes and joining. EquivGate: training 34 of
40 and hidden 43 of 49 the same, 0 bugs, 12 held for POLICY-2026-11-S3. The team could not test the pages in a browser
(no Playwright). It showed two faults in our build, now fixed: the four part owners were checked although each had only
a part, and the captain was not, because its turn stayed open for more than a minute while the owners worked.
Tried with the built app's program code, a scripted Chief of Staff, captain and two part owners, one of them busy for 65
seconds: the old build checked only the owners, the new one only the captain. Also a single thread, a stopped turn (not
checked, unless it already had a badge), and old badges and cards on part owners, which go away when the app starts.

**A second app from the Chief of Staff** (22 Dec 2026): the notes app in `plugins/quick_notes`, with DeepSeek Flash on low
effort. Message to badge took 23 min: four part owners at the same time and one review round each. EquivGate: training
36 of 36 and hidden 64 of 64 the same, and the same again with new hidden cases. Outside EquivGate's check, 424 requests
to the old and the new web server and 24 steps in both pages also gave the same results.

The check now does that part itself for the notes app. On the same code: 49 given requests and about 80 hidden ones, 29
given steps on the page and 41 random ones, all the same, in about 12 seconds. 18 copies with one planted mistake each
(10 in the server, 8 in the page) were all caught, and two copies written differently but behaving the same passed.

**One result for a team** (23 Dec 2026): a scripted Chief of Staff started a first stage, then two part owners and a
captain. The build before gave six results with a card, five of them about half-built code; this one gave one, for the
captain, when the parts were joined. Also tried: two part owners without a captain (only the last is checked), a single
thread, a thread the user started, a check the user asked for while the team worked, and a restart in the middle.

**Keep EquivGate running.** A captain is checked again whenever something wakes it, and River Pilot wakes it every hour. If
EquivGate is off at that moment, a "Passed" badge turns into "Not checked" although the code is the same; the next check
puts it right. On a Mac, `sh integrations/macos/service.sh install` keeps the server on from login.

### Approving a rule in the app

The card for an undecided rule shows what the rule says. You choose **Approve the rule** or **Reject the rule**, can
write your reason in "Answer or details…", and press Send. EquivGate then opens a small window of its own on your computer
with your reason filled in. The button you press there is the decision. The report behind the badge has the same two
buttons, and there you can also change a decision. After either, EquivGate checks the code again.

| You decide | The cases under the rule | Then |
|---|---|---|
| Approve | must follow the rule | EquivGate checks again. Code that still does what the old code did now differs, and a card offers to send it back |
| Reject | must do what the old code did | EquivGate checks again. A faithful copy passes |
| Not now, Cancel, or no answer in the window | stay held and are not judged | Nothing is decided. After Cancel or no answer the card comes back; after "Not now" it stays away until the code changes |

**Why a second window.** Agents can answer cards through River Pilot's command line, and any program on the computer can get a
development token. So neither an answer nor a request decides a rule. The app also ignores an answer another thread
gave for you, such as the Chief of Staff.

**What is kept.** Your decision, your user name, the reason and the time go into the ledger. It holds for one
repository, with all its worktrees, and for the exact text of the rule: if the text changes, you are asked again.
Resetting the demo clears it.

**Limits**

- An agent runs as your user, so it could change EquivGate's files or database, or press the button: on a Mac only if you
  gave it Accessibility permission, on Linux without any. For client work EquivGate belongs on a machine the agents cannot reach.
- Your answer also reaches the agent at once. The card tells it to change nothing before EquivGate has checked again,
  but that is only text.
- The decision is not used by a run or by the pull request check, which still reads `approved_rules`.

Code: `decide_rule` in `control/checks.py`, `control/ask_person.py` (the window), `ruled` in `checks.rs`.

**Tried** (22 Dec 2026) with the program code of the built app and the scripted model, with a stand-in for the person's
click: cancelled, approved, rejected, "Not now", and a program asking EquivGate directly with an officer's token (nothing
was decided). The real window was opened only as a test that closed by itself.

**Limits**

- An agent can post a card of its own that begins with "EquivGate:". It cannot set the badge, so trust the badge and the
  report it opens.
- A badge describes the folder when that thread finished. If another thread changes the same folder later, the first
  badge stays, while its button opens the folder's newest check.
- If the Chief of Staff starts several threads outside a group, each of them is checked on its own. If a group's first
  stage ends and the next one is started much later, the first stage is checked although it is not the whole app.
- If the app closes while a team works without a captain, the finished thread that was waiting gets no badge. Use
  "Check now".
- River Pilot connects only once its window has been drawn, so an app started behind other windows can sit unconnected
  until it is brought to the front.
- Our build must be kept up with River Pilot by hand: `desktop.patch` is made for the commit pinned in `build.sh`.

`build.sh` builds the daemon and CLI; `build-app.sh` builds `dist/EquivGate Pilot.app` (or into `OUT`, so that a running
app is not replaced), which has its own
data and sign-in (`equivgate-pilot-dev`). Both read `EQUIVGATE_URL` (default
`http://127.0.0.1:7777`) and `EQUIVGATE_TOKEN` (default: a development token).

Code: `integrations/river-pilot/equivgate-pilot/src/checks.rs`, `CheckStore.start_repository` in `control/checks.py`.

### The pull request check

`integrations/github/` holds the same check as a GitHub workflow, so results reach River Pilot without anyone passing
them on: its `/ship` watches the pull request's checks, reads the log of a failed one and fixes the code.

| Result | On the pull request | Who acts |
|---|---|---|
| Different behaviour, or the code does not run | The check fails; its log says what differs, with the input | River Pilot |
| No bugs, but cases fall under a rule nobody has decided | The check passes; the "EquivGate rules" status stays pending | A person |
| No bugs and no open rule | Both are green | Nobody |

An open rule is not a failure on purpose: an agent told to make checks green would change correct code.

**Set up**, in the repository whose code is migrated, on its default branch:

1. Copy `integrations/github/equivgate.yml` to `.github/workflows/`, and put the id of a pushed EquivGate commit in
   `EQUIVGATE_REF`.
2. Copy `integrations/github/equivgate.json` to `.github/`. `project` and `legacy` are usually all it needs; add
   `entry` (`file.py:function`) if the check cannot find the new entry function by itself.
3. If EquivGate is private, add a repository secret `EQUIVGATE_TOKEN` that can only read it.
4. In the branch rules, require "Same behaviour as the legacy code" and "EquivGate rules", and require a person's review
   for changes to `.github/`.

**To approve a rule**, a person adds its id to `approved_rules` in `.github/equivgate.json` on the default branch and
runs the check again. The new code must then follow the rule, so a faithful copy of the old behaviour starts to fail
and River Pilot sees the differences.

**What a pull request cannot do.** The workflow and the settings come from the default branch, never from the pull
request. Its code runs only in the sandbox: no network, no token, no EquivGate files. The legacy folder is left out
whole, links out of the repository are refused, and text the code prints cannot give GitHub commands.

**Limits.**
- Step 4 matters. Without it the check is only advice, and anyone with write access, including an agent that uses a
  person's GitHub login, can post a status or add a workflow with the same name.
- Old code that is copied to another folder and edited counts as new code: it behaves the same, so a reviewer has to
  notice it.
- EquivGate compares with the legacy copy in its own project, not the one in the repository. Keep them the same.
- Pull requests from forks are refused by GitHub's checkout action, so the check fails for them.
- A pull request without the finished code fails, so use this for the whole port, not for part of it.

Tested by running the workflow's own commands on a local git branch (`tests/test_pr_check.py`) and on the code River
Pilot wrote. It has not run on GitHub yet, nor with the Docker sandbox the workflow uses.

## Principles

- **Generation and verification stay apart.** River Pilot only produces files. EquivGate's verifier,
  replay, holdout, rule approvals, ledger and certificate do not change.
- **Start thin and go deeper only when the results justify it.** Each stage works on its own and can be the last.
- **Most of our code stays in EquivGate or in River Pilot's extension system**, so upstream releases stay easy to take.
- **Every River Pilot call is replaceable.** The `llm` brain stays the default until `river` is better on the
  same project.

## Target architecture

The full picture after Stage 2. In Stage 1 EquivGate's own Coordinator plays the lead's part and calls
River Pilot workers through the CLI ([flow below](#flow-for-one-task)). Stage 3 moves the check tool and
access rules into an EquivGate extension module inside River Pilot.

```mermaid
flowchart TB
    HUMAN(["Engineer / compliance officer"])

    subgraph RP["River Pilot: generation side (untrusted)"]
        LEAD["Lead agent<br/>reads legacy code, plans,<br/>splits work into modules"]
        TEAM["Worker agents<br/>one per module, own git worktree + branch<br/>write, run and fix code"]
        REV["Reviewer agent<br/>checks the change"]
        LEAD --> TEAM --> REV --> LEAD
    end

    subgraph EG["EquivGate: deterministic side (trusted, no LLM verdicts)"]
        API["Generator API<br/>scoped token: check + submit only"]
        VER["Module verifier<br/>static → probe function by function → replay"]
        GATES["Integration gates<br/>training replay + hidden holdout"]
        RULES["Rule approvals"]
        CERT["Signed certificate<br/>+ hash-chained ledger"]
        API --> VER
        API --> GATES --> CERT
        GATES <--> RULES
    end

    SAFE[("Holdout cases, signing key,<br/>approval + release endpoints<br/>never reachable from River Pilot")]

    LEAD -. "plan approval, questions (Needs you)" .-> HUMAN
    TEAM -- "check module (training cases)" --> API
    LEAD -- "submit merged candidate" --> API
    VER -- "critique: function, inputs,<br/>legacy vs new result" --> LEAD
    RULES -. "real differences" .-> HUMAN
    GATES --- SAFE
```

## Stage 1: River Pilot as a swarm worker brain

**Goal:** River Pilot agents write each module inside EquivGate's existing swarm. The Coordinator, Verifier,
3-attempt cap, critiques, integration, holdout and certificate stay exactly as they are.

**Why it is small:** the swarm already takes a pluggable brain:

```python
class WorkerBrain(Protocol):
    def implement(self, order: WorkOrder) -> dict[str, str]: ...
```

`Worker._attempt` calls `implement` and blocks, so a CLI call with `--wait` fits. A brain exception already
becomes an empty submission that counts as an attempt, and files the task does not own are already dropped.

### Flow for one task

```mermaid
sequenceDiagram
    autonumber
    participant CO as EquivGate Coordinator
    participant WK as Swarm Worker
    participant BR as RiverPilotBrain
    participant CLI as river-pilot CLI
    participant AG as River Pilot agent
    participant VF as Module Verifier

    CO->>WK: assign task
    WK->>BR: implement(WorkOrder)
    BR->>BR: make task folder: legacy files,<br/>BRIEF.md from render_order(), previous files
    BR->>CLI: thread new - --cwd folder --wait --json
    CLI->>AG: start agent with the brief
    AG->>AG: write code, run it, fix errors
    AG-->>CLI: turn done
    CLI-->>BR: exit code + JSON (thread id)
    BR->>BR: read only the task's owned files
    BR-->>WK: {path: code}
    WK->>VF: submit
    VF->>VF: static → probe → replay (training only)
    alt passes
        VF-->>CO: DONE
    else fails and attempts left
        VF-->>WK: critique (function, inputs, legacy vs new)
        WK->>BR: implement(WorkOrder with critique)
        BR->>CLI: thread send id "critique" --wait --json
        Note over BR,AG: same agent keeps its context
    else 3 attempts used
        VF-->>CO: ESCALATED to a person
    end
```

### Changes

| File | Change |
|---|---|
| `swarm/river_pilot.py` (new) | `RiverPilotBrain(worker, run_id)` implementing `WorkerBrain`. Builds the task folder, calls the CLI with `subprocess.run` (argument list, no shell), maps exit codes, stops a timed-out turn, reads back owned files, keeps one thread id per task for retries. The CLI reports no token counts, so `last_usage` stays empty and the Cost tab shows time only. |
| `swarm/runner.py` | `default_brain_factory()` accepts `EQUIVGATE_SWARM_BRAIN=river` (today it raises `ValueError` for anything but `llm` or `reference`). |
| `swarm/reviewer.py` | With `river`, the Verifier's test-proposing reviewer stays EquivGate's own model (independent of the agents it checks); `EQUIVGATE_SWARM_REVIEWER=off` runs without one. |
| `swarm/brains.py` | `render_order(order, delivery=...)`: the brief says "write each as a file" instead of "call write_module". |
| Settings (env) | `EQUIVGATE_RIVER_PILOT_CMD` (CLI command prefix; default the macOS app's `river-pilot daemon cli`), `EQUIVGATE_RIVER_PILOT_WORKDIR` (parent of task folders; default `<tmp>/equivgate-river-pilot`), `EQUIVGATE_RIVER_PILOT_TIMEOUT` (seconds per attempt, default 1200), `EQUIVGATE_RIVER_PILOT_MODEL`, `EQUIVGATE_RIVER_PILOT_EFFORT`. |
| `tests/test_river_pilot_brain.py` (new) | A fake CLI script (via `EQUIVGATE_RIVER_PILOT_CMD`) that plays the agent: folder contents, owned-file filtering, every exit code, retry on the same thread, and a whole claims swarm run with one buggy first attempt reaching the normal gates. No real River Pilot in tests. |
| `README.md` | One row in the brains table and the env vars. |

### Exit codes

| CLI exit | Meaning | `RiverPilotBrain` does |
|---|---|---|
| 0 | turn finished | read owned files and return them |
| 1 | failed or stopped | raise `WorkerModelError`: counts as an attempt |
| 2 | needs the user | raise with the agent's question, so the worker reports it and the task can escalate |
| 3 | timed out | raise `WorkerModelError`: counts as an attempt |
| 64, 70 | usage error, refused | raise with stderr: a setup problem, fail the run clearly |
| 69 | daemon unreachable | raise with a hint to start River Pilot |

### Brief the agent gets

`render_order(order)` as today, plus a short River Pilot section: work only in this folder; write exactly
the listed owned files; you may run Python on the legacy files and your code; no network installs; finish
with a one-line summary. The agent sees training critiques only, as the LLM brain does now.

### Done when

- `pytest tests/test_river_pilot_brain.py tests/test_swarm.py` passes. **Done:** 14 new tests, full suite 169 passed.
- First live check (21 Dec 2026): a real River Pilot agent (Kimi K3.1 Pro) ported the claims demo's `money.py`
  in 30 s and passed EquivGate's real verifier on attempt 1 (80 probe calls on 2 functions, 50/50 training
  cases replayed, 0 row differences). The agent ran Python in its folder and wrote nothing outside it.
  This is the smallest module.
- Loan origination demo (21 Dec 2026, 7 Java files -> Python, 4 River Pilot workers, EquivGate reviewer off,
  throwaway database): **CERTIFIED** through the normal gates.
  - Loop 1 (~5 min): all 7 modules passed the verifier on attempt 1 (363 recorded legacy calls, 40/40 entry
    cases with stubs); integrated replay 29/40 with 0 unexplained differences and 11 cases waiting for rule
    FCAD-2026-09-S2.1.
  - After approval, the rule round (~1 min) reopened only `modern_loan_engine.py`; it passed on attempt 1,
    replay 40/40, holdout passed, certificate issued.
  - Agents wrote only inside their task folders; the repository was untouched.
  - Bug found and fixed: River Pilot derives the thread id from `--key`, so the rule round's new brain reused
    Loop 1's key and the CLI refused (exit 70). Keys now carry a per-brain id.
- One loan origination module reaches DONE through `EQUIVGATE_SWARM_BRAIN=river`, and the whole run reaches
  a certificate with the normal gates.
- A comparison table against `llm` on the same run (see [How we judge it](#how-we-judge-it)).

## Stage 2: A River Pilot lead agent runs the team

**Goal:** River Pilot's lead agent plans, splits work across a warp of workers in their own worktrees, gets
reviews, and fixes failures, while EquivGate stays the only judge.

```mermaid
flowchart TB
    A["Lead agent reads<br/>legacy code"] --> B["Plan on Needs you"]
    B -->|engineer approves| C["Spawn one worker per module<br/>own worktree + branch"]
    C --> D["Worker writes and runs code"]
    D --> E["POST check-module<br/>EquivGate static, probe, replay"]
    E -->|critique| D
    E -->|pass| F["Reviewer agent"]
    F -->|blocker| D
    F -->|clean| G["Lead merges branches"]
    G --> H["POST submit candidate"]
    H --> I{"EquivGate gates<br/>training + hidden holdout"}
    I -->|unexplained mismatch| J["Critique back to lead<br/>(holdout details redacted)"]
    J --> C
    I -->|real rule difference| K["Human approves or rejects rule"]
    K --> I
    I -->|all pass| L["Signed certificate"]
```

### As built

A run started with `generator: "external"` queues Loop 1 as usual, but its job generates nothing: it waits
(up to `EQUIVGATE_EXTERNAL_TIMEOUT`, default 2 h) for the outside generator's final candidate, replays it on
the training cases, and hands it to the worker's normal holdout stage, outcome decision and certificate.
After a rule is approved, Loop 2 waits the same way (normal job timeout, 30 min). No gate code changed.

| Endpoint | Who | What |
|---|---|---|
| `POST /api/runs/{id}/generator-token` | the run's submitter | A token bound to this run: role `generator`, scope `generator:run` only, 1 to 24 h. |
| `GET /api/runs/{id}/tasks` | generator | The planner's tasks: owned files, legacy sources and the exact brief a swarm Worker gets; in Loop 2, the approved rules and their parameters. |
| `POST /api/runs/{id}/check-module` | generator | `{task, files}` through the swarm's `ModuleVerifier` (static, probe, replay), training cases only; returns the structured critique. |
| `POST /api/runs/{id}/check-candidate` | generator | Training replay of the whole candidate. Not recorded as evidence. |
| `POST /api/runs/{id}/candidates` | generator | The final candidate for the current loop, once (`source = river-pilot`). |
| `GET /api/runs/{id}/progress` | generator | State, stage, error, latest training replay; the holdout only as a count. |

The generator token cannot read run status, certificates or the ledger, approve rules, start runs or
release. Endpoints answer 409 unless the run's job is waiting for code. Holdout cases never reach the
generator: the module and candidate checks use training cases, and the holdout replay's details stay in
the ledger for approvers.

The skill (`integrations/river-pilot/equivgate-migrate/`) has `SKILL.md` for the lead and
`scripts/equivgate.py`, a standard-library client that finds the run's `.equivgate.json` (url, run, token)
from the working folder or the git repository's main folder. Install it by copying the folder to
`~/.agents/skills/`, or point the lead at `SKILL.md`. Each child gets its own task folder instead of a git
worktree: the planner's file ownership is disjoint, so children never share a file.

### Changes (as planned)

| Where | Change |
|---|---|
| EquivGate API | `POST /api/runs/{run_id}/check-module`: body `{task, files}`; wraps `ModuleVerifier.verify(task, files, attempt)` and returns the verdict and critique. Training cases only. |
| EquivGate API | `POST /api/runs/{run_id}/candidates`: submits a whole candidate through `CandidateRegistry.submit(run_id, bundle, source="river-pilot")`, with the existing limits (64 files, 512 KB each, 2 MB total). No such endpoint exists today. |
| EquivGate API | `GET /api/runs/{run_id}/tasks`: the planner's tasks with owned files and legacy sources, so the lead splits work the same way the verifier checks it. |
| `auth/rbac_config.py` | New `generator` role: these three endpoints only. No approvals, release or certificate endpoints. |
| River Pilot skill | `equivgate-migrate` skill in `~/.agents/skills/`: plan first, one worker per task with its own worktree, call check-module before reporting done, use `/ship`-style reviewer, submit through the API, never edit EquivGate files. |
| River Pilot settings | Reviewer model set to a listed model (the default `gpt-6-astra` is not available with only Kimi); worktree location outside the EquivGate repo. |

### Done when

- The lead agent migrates the loan origination project end to end and EquivGate certifies it.
  **Done (21 Dec 2026)**, on a throwaway server: one River Pilot lead (Kimi K3.1 Pro) following the skill.
  - Loop 1 (~5 min): the lead reports 7 child threads in parallel (they were retired afterwards, so the thread
    list no longer shows them; the server received the 7 module checks together). All 7 passed on the first
    check; whole-candidate check, then one submission: training 29/40 with 0 unexplained differences and 11
    waiting for FCAD-2026-09-S2.1; holdout passed; run AWAITING_APPROVAL.
  - After the approval, one message to the lead (~3 min): it re-checked the modules against the rule,
    submitted once, training 40/40, holdout 45/45, CERTIFIED with a signed certificate that verifies.
  - 15 module checks, 2 candidate checks and 2 submissions in all; the lead's thread never mentions the
    holdout.
  - Worth fixing: the skill lets the lead "copy child-reported passes", so the lead could in principle
    submit a module EquivGate never passed. The final submission is still fully gated, so this cannot
    certify bad code, but it can waste a loop.
- Every failure the lead saw came from EquivGate's critique, not from an agent's own judgement.
- Holdout details never appear in any River Pilot thread.

## Stage 3: An EquivGate build of River Pilot

Only if Stages 1 and 2 show clear value. River Pilot is Apache-2.0 and ships an `ExtensionModule` interface
for downstream builds, so most of this is a Rust module rather than edits to its core:

| Need | River Pilot extension hook |
|---|---|
| `equivgate_verify` and `equivgate_submit` as agent tools | `tools()` returning `ToolPlugin`s |
| Migration agents get only our tools (no shell) | `session_profile()` with `read_only` and `extra_tools` |
| Blind twin teams cannot read or message each other | `allow_thread_read()`, `readable_threads()`, `allow_warp_send()` |
| Check automatically when a task ends | `on_requests_settled()` |
| Our skills, presets and app identity | `builtin_skills()`, `presets()`, `flavor()` |

The rule "an agent cannot mark a task done until EquivGate passes it" has no hook today and would need a
change in River Pilot's core. Our build must keep River AI's licence and notices and use its own product name.

### As built

This describes the first version. The crate has since changed: the lead splits the work itself (`equivgate_split`,
`equivgate_delegate`), and role instructions in `instructions/` replace the skill. In a live run with Kimi the lead
made 3 packages, 3 children worked in parallel, 2 reviewers read the result, and the run reached AWAITING_APPROVAL in
about 2 minutes; it was not taken further.

`integrations/river-pilot/equivgate-pilot/` is one Rust crate: an `ExtensionModule` (`src/lib.rs`) and a binary
that registers it, then runs River Pilot's own daemon and CLI (`src/bin/equivgate-pilot-daemon.rs`). It changed
no River Pilot file then; `core.patch` now changes one, for the [mapping agent](function-mapping.md#the-agent). `build.sh` copies the crate into a River Pilot checkout as `crates/equivgate-pilot`, adds it
to the workspace members, builds it with the checkout's pinned toolchain (Rust 1.97.1) and copies the binary,
with River AI's `LICENSE`, `NOTICE` and `LICENSES/`, into `dist/`. It is pinned to commit `0ddf0a4`.

| Piece | How |
|---|---|
| Own product | `flavor()`: "EquivGate Pilot", its own config, data, socket, keychain service and service names, so it runs beside an installed River Pilot (test `the_flavor_is_isolated_from_river_pilot`). |
| EquivGate threads | The `equivgate` thread flag (`thread new --flag equivgate`), owned by the module and inherited by every thread such a thread spawns. It cannot be taken off a thread. |
| Tools | `equivgate_tasks`, `equivgate_write_file`, `equivgate_check_module`, `equivgate_check_candidate`, `equivgate_submit`, `equivgate_progress`, calling the Stage 2 endpoints. They read `.equivgate.json` themselves, so the token never enters the model's context. |
| No shell | `session_profile()`: `read_only` and `isolated`, host tools limited to `warp` and `read_thread`. The thread writes only with `equivgate_write_file`, which writes below its working folder and never `BRIEF.md`, `_legacy/` or hidden files. |
| Team isolation | `allow_thread_read`, `readable_threads`, `allow_warp_send`: EquivGate threads and other threads cannot read or message each other. |
| Skill | `equivgate-migrate` as a built-in skill (`skill/SKILL.md`), the Stage 2 skill without the script: the lead re-checks every child with EquivGate before accepting it with `warp finish`, which closes Stage 2's gap of trusting a child's "PASS". |

A flagged thread is offered 13 tools: the 6 above plus `warp`, `read_thread`, `read_file`, `search`,
`view_image`, `skill_use` and `compact`. An ordinary thread in the same build is offered 43.

**Finding in River Pilot.** `SessionProfile::allowed_builtin_tools` is documented as an exact allowlist, but
it filters only River Pilot's host tools: the harness's own `bash`, `write_file` and `edit_file` are still
offered (`Host::allow_builtin` ignores the profile). With only the allowlist, the first build still gave
EquivGate threads a shell. `read_only` does take them away, hence `equivgate_write_file`. Worth reporting
upstream.

**Live result (scripted model).** No one signed in to a real model for this check: the build ran against a
local scripted OpenAI-compatible model that plays a lead and its children (the reference port, with a
planted rounding bug in one task), and a throwaway EquivGate server (insurance claims demo):

- The lead fetched 7 tasks, created a warp, and spawned 7 children, each with the inherited flag.
- The `money.py` child got EquivGate's critique (`round_down_cents` returns 1033.98, legacy 1033.97),
  fixed it and passed.
- The lead re-checked all 7 tasks, accepted each child, ran the candidate check and submitted once.
- EquivGate replayed training (47/50) and holdout, and the run went to AWAITING_APPROVAL.
- After a compliance officer approved BULLETIN-2026-04-S4.2, the lead ran loop 2: training 50/50, holdout
  43/43, CERTIFIED. The certificate verifies.
- Over 118 model requests, the token and the holdout cases never reached the model.

**Live result (real model).** The same setup with `river/moonshotai/Kimi-K3.1-Pro`, signed in to this
build's own keychain with `sign_in.py` (River's sign-in has no copy-a-code page; the script does the
desktop window's relayed sign-in):

- Loop 1 took about 2 minutes: 7 modules written, all passing EquivGate's check, then a candidate check and
  one submission. EquivGate replayed training (47/50) and holdout (39/43), with every difference awaiting
  BULLETIN-2026-04-S4.2 and no bugs. The run went to AWAITING_APPROVAL.
- After the approval, loop 2 gave training 50/50 and holdout 43/43, and the run was CERTIFIED. The certificate
  verifies, and the whole run took about 7 minutes.
- Kimi never read `.equivgate.json`. Neither the token nor any holdout case appears in its transcript.
- It ported all 7 tasks in its own thread and spawned no children. It had never received the skill: a read-only
  River Pilot session sees only skills inside its own working folder, so our built-in one did not reach it.

**Not done.** `on_requests_settled()` (checking automatically when a child ends) is not used, because the
lead's own check before `warp finish` does the same job. "Cannot mark done until EquivGate passes" is still
not enforced by River Pilot itself, only by the skill. There is no desktop app build, only the daemon and CLI.

## Security setup

| Risk | Stage 1 demo | Stage 2 and later |
|---|---|---|
| River Pilot agents run shell commands without asking (`policy.edits/shell = auto` by default) | Demo plug-ins only; task folders outside the repo | River Pilot on a separate host or container holding only task folders (River Pilot supports linked SSH hosts) |
| Holdout cases in `data/artifacts`, signing key `data/dev_signing_key.pem` | Same Mac: acceptable only for demo plug-ins, and that certificate is not presented as evidence | Not mounted or readable on the River Pilot host |
| `/api/auth/demo-tokens` hands out engineer and compliance tokens in dev | Not used by River Pilot | `EQUIVGATE_ENV=production` on the API River Pilot can reach; River Pilot uses a `generator` token only |
| Legacy code goes to the model provider (River's API for Kimi today) | Demo code only | Client code only with the manager's sign-off and an approved provider (own key, or a local model) |

## How we judge it

Same project, same seed, `EQUIVGATE_SWARM_BRAIN=llm` against `river`:

| Measure | Source |
|---|---|
| Modules DONE on attempt 1, 2, 3, escalated | swarm board |
| Probe and replay critiques per module | board critiques |
| Wall-clock time per module and per run | board timestamps |
| Tokens and cost per module | board cost view (`last_usage`) |
| Holdout result and certificate | normal gates |

`river` replaces `llm` as the default only if it certifies at least as often with fewer attempts, at a cost
we accept.

## Open questions

- Token usage: `thread new --json` does not report it (checked in the CLI source). The Cost tab shows time
  only for `river` until we read River Pilot's analytics.
- How long does a River Pilot agent take per module with Kimi K3.1 Pro, and what should the timeout be?
- Which second model do we connect for reviewers and blind twins?
- Where does the Stage 2 River Pilot host run, and who owns it?
