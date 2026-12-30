# EquivGate

**Did the new version of your app stay the same as the old one? EquivGate checks it, without AI.**

When an old app is rewritten in a new language, small things break: a rounding, a date format, a row that is not saved. EquivGate runs the old and the new app side by side, does the same things in both, and compares every answer, every screen and every database row. If something differs, the new code does not pass, and you see where.

AI agents may write the new code. They never decide whether it is right.

https://github.com/user-attachments/assets/8a221977-717a-48ea-8366-74ff7e66493f

**Contents:** [Set up](#set-up) · [How a check works](#how-a-check-works) · [What it can check](#what-it-can-check) · [Check your own app](#check-your-own-app) · [Activity log](#activity-log) · [With River Pilot](#with-river-pilot) · [Architecture](#architecture) · [Set up the server](#set-up-the-server) · [Limits](#limits) · [More documentation](#more-documentation)

## Set up

You need a Mac or Linux, [uv](https://docs.astral.sh/uv/), and Node.js 22.5 or newer. No account and no AI key. On Windows, use Ubuntu in WSL: [every step](guide/wsl.md).

```bash
uv sync
cp .env.example .env
.venv/bin/python -m plugins.notion_workspace.fixtures.seed_data
.venv/bin/python scripts/check_folder.py FOLDER --project plugins/notion_workspace/project.yaml
```

For `timeoff`, install its packages once and seed its sample database:

```bash
(cd plugins/timeoff/legacy && npm ci && npm rebuild sqlite3 --ignore-scripts=false)
.venv/bin/python -c "from plugins.timeoff.fixtures.seed_data import seed_baseline; seed_baseline()"
.venv/bin/python scripts/check_folder.py FOLDER --project plugins/timeoff/project.yaml
```

## How a check works

```mermaid
flowchart LR
    Same["The same action<br/>and the same data"] --> Old["Old app"]
    Same --> New["New app"]
    Old --> Compare["Compare the answer, the screen<br/>and the database"]
    New --> Compare
    Compare -->|all the same| Pass["Passed"]
    Compare -->|a difference| Bugs["Not passed, with examples"]
```

**What the old app does is the right answer**, unless a person has approved a rule that changes it. So nobody writes down what should happen. For example, both apps get "add the department Bakery". If both show it but only the old app saves it, the screens match and the databases do not, so the check does not pass.

| What is done in both apps | How | What is compared |
|---|---|---|
| **Cases** | Calls the project's main function or program | Every output and database row |
| **Requests** | Sends the same HTTP request to both web servers | Status, content type, redirect address and answer, and the database after each request |
| **Clicks** | One browser opens both apps, and each click or key goes to the same spot of both | After each step the text, the pixels, errors and what was sent; the database at the end |
| **Activity log** | Sends what people did in the old app to both, in the same order | The same as for requests |

- **Known and hidden.** Cases, requests and clicks come from a list in the project and from a random generator. The random ones, called *hidden*, are new for every check, so code cannot be written to pass only the known ones. Reports show only how many of them differed.
- **What can change between two checks.** The rules, the lists and the activity log stay the same. The hidden part does not, so a mistake that only a hidden case found may not show up in the next check, although it is still there.
- **Any code is fine.** The new app may be written in any way, with other functions and other names, as long as it behaves and looks the same.
- **How much was checked.** Every report counts the functions and lines that ran in both apps, and lists those that did not. This never changes the verdict.

There are four verdicts. The number is the exit status of `scripts/check_folder.py`:

| | Verdict | Meaning |
|---|---|---|
| 0 | Passed | No difference was found |
| 1 | Not passed | An answer, a database row or the page is different |
| 2 | No verdict | The code crashed, or something is missing: a function to call, a server to start, the sandbox or a browser |
| 3 | A rule to decide | No bugs, but some cases fall under a planned change that nobody has approved yet |

## What it can check

| Old app | New app | Example in `plugins/` |
|---|---|---|
| A web app in Node.js: its server, its pages and its database | Python | `timeoff`: a whole holiday planner, the open-source app [TimeOff.Management](https://github.com/timeoff-management/timeoff-management-application) |
| A program in any language that reads and writes JSON lines | Any language | Bring your own `project.yaml` (see [The project file](guide/project-file.md)) |
| A function in Python, Java or Node.js | Python | `notion_workspace` |

The database is SQLite in all of them.

## Check your own app

1. **Write a project file.** A person, or an agent whose work a person reads, writes one `project.yaml` in a new folder in `plugins/`. Start from the example that is closest to your app. The settings are in [The project file](guide/project-file.md).

   | What it needs | |
   |---|---|
   | How the old app starts, and which database tables to compare | Always |
   | A database with sample data, or a copy with nothing private in it | Always |
   | Who can sign in, and a small function that sets their passwords | For a web app with a login |
   | Lists of requests and clicks | Not with an activity log |
   | Cases, and a function that makes random ones | Only without `type: web_app` |

2. **Make an activity log** if it is a web app. See [below](#activity-log).
3. **Check the folder with the new code:**

   ```bash
   .venv/bin/python scripts/check_folder.py FOLDER --project plugins/NAME/project.yaml
   ```

   EquivGate finds the function to call, or the server to start, by itself. If it cannot, add `--entry file.py:function` or `--server file.py`. `--json` prints the full result.

The new web server must read its port and its database from the same environment variables as the old one.

## Activity log

An activity log is what people did in the old app. Every check then does the same in both apps, starting from the database as it was at that time. With one, a web project needs no tests written by hand.

**From real people.** Put the recorder in front of the running old app and use the address that it prints:

```bash
.venv/bin/python scripts/record_use.py web --project plugins/timeoff/project.yaml --database data/timeoff.db --server http://localhost:3000 --port 4300
```

**From simulated people,** when there is nobody to record. They sign in, follow links, fill in forms and make mistakes, by fixed rules and without AI:

```bash
.venv/bin/python scripts/record_use.py simulate --project plugins/timeoff/project.yaml
```

Recordings of real people hold real data. They stay in `data/recordings` on your computer, outside git, and agents never get their text, names or dates. [The activity log](guide/activity-log.md) explains this, sign-in, and recording programs.

## With River Pilot

EquivGate Pilot is our build of [River Pilot](https://github.com/riverai-org/river-pilot), an app in which a team of AI agents writes code. The agents work their own way, with no instructions from EquivGate. When they are done, the check starts by itself.

```mermaid
flowchart LR
    You["You: one prompt"] --> Plan["Plan, then Build"]
    Plan --> Team["Agents work at the same time<br/>and review each part"]
    Team --> Check["EquivGate checks<br/>the finished code"]
    Check --> Card["Badge and card"]
    Card -->|ship it, or not yet| You
    Card -->|send it back| Team
    Card -->|approve or reject a rule| Window["EquivGate's own window<br/>on your computer"]
    Window --> Check
```

1. Commit `.github/equivgate.json` to the default branch of the repository you migrate. Repositories without it are not checked.
   ```json
   {"project": "plugins/notion_workspace/project.yaml", "legacy": "legacy"}
   ```
   `"entry"` and `"server"` can name the function to call and the server to start.
2. Keep EquivGate running: see [Set up the server](#set-up-the-server).
3. Build the app from a River Pilot checkout: `RIVER_PILOT_SRC=<checkout> sh integrations/river-pilot/equivgate-pilot/build-app.sh`. On Linux and in WSL it needs [some packages](guide/wsl.md) first.
4. Install the `/migrate` skill once: `cp -R integrations/river-pilot/migrate ~/.agents/skills/`.
5. Send `/migrate` to its Chief of Staff, with the app's folder. It reads the old app, asks you up to five questions, and writes a plan that waits for **Build**.

The report opens beside the thread. **Overview** has the verdict and the first differences, **Coverage** the functions that ran and those that did not, **Tests** what was compared, and **History** the earlier checks. It can also start the old and the new app side by side, for you to try.

**You decide, not an agent.** An agent can answer a card, but a rule is approved only by the button that a person presses in EquivGate's own window. "Ship it" is your answer to the team; it merges and releases nothing.

**On pull requests.** `integrations/github/` holds the same check as a GitHub workflow. It was tested with the workflow's own commands, but it has not run on GitHub yet. The steps are in the [plan](guide/river-pilot-plan.md#the-pull-request-check).

## Architecture

Agents only write code. EquivGate runs it, compares it and gives the verdict, and a person approves.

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
- **The new code is not trusted.** On a Mac it runs in a sandbox: no network, no other programs, and it cannot read the old code. On Linux that needs the Docker sandbox: see [Limits](#limits).
- **The old app is trusted, but cut off.** It may read its files, and it cannot reach other services, so a check sends no real message and charges no card. [Limits](#limits) says where this does not hold yet.
- **EquivGate sends agents nothing.** What a check found reaches them only when a person chooses to send it back.

**The full run.** EquivGate can also run a whole migration: it plans the work, River Pilot writes the code, and EquivGate judges it, asks for approvals, and ends with a signed certificate. It uses the same engine, and has its own page: [A full run](guide/full-run.md).

| Folder | What is in it |
|---|---|
| `control/` | The checks, the activity log, and the state, approvals and releases of full runs |
| `engine/` | Runs both apps, compares them, and keeps the ledger. No AI |
| `plugins/` | One folder for each old app: its project file, sample data and rules |
| `scripts/` | The commands |
| `integrations/` | EquivGate Pilot, the `/migrate` skill, the GitHub workflow and the login service for macOS |
| `module_check/` | A full run's checks of one module at a time |
| `frontend/` | The console for full runs, in a browser |

EquivGate is written in Python 3.12 with FastAPI, and has no AI in it; the sign-in check comes from [Agno](https://github.com/agno-agi/agno). It keeps its own data in SQLite or PostgreSQL. The console uses Next.js, and the parts of EquivGate Pilot are in Rust and TypeScript.

## Set up the server

EquivGate Pilot and full runs need the server. `scripts/check_folder.py` does not.

1. Do the first two commands of [Set up](#set-up).
2. Make a key with the command below, and put it in `.env` as `JWT_VERIFICATION_KEY`. The server does not start without one.
   ```bash
   .venv/bin/python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```
3. Start it on http://localhost:7777, on a Mac also at every login and after a crash:
   ```bash
   sh integrations/macos/service.sh install
   ```
   `restart` it after changing EquivGate's Python code or `.env`; `uninstall` removes it. To start it by hand instead, and always on Linux, run `.venv/bin/python app.py`, not both.

Some projects need more:

| For | Install |
|---|---|
| Clicks and pages | Chrome, Chromium, Edge or Brave |
| `timeoff` | Its packages: `(cd plugins/timeoff/legacy && npm ci && npm rebuild sqlite3 --ignore-scripts=false)` |
| A full run | River Pilot, which writes the code |

Make a project's sample data once with `.venv/bin/python -m plugins.NAME.fixtures.seed_data`. For `timeoff`, use `.venv/bin/python -c "from plugins.timeoff.fixtures.seed_data import seed_baseline; seed_baseline()"`.

**Tests.** They make no model calls and take about 3 minutes:

```bash
.venv/bin/python -m pytest tests
```

## Limits

**A pass is not a proof.** It means that no difference was found in what ran. The Coverage part of the report shows what did not run.

- **The activity log sends messages, not real clicks.** It finds a wrong answer or wrong data, but not a button that does nothing. Clicks find that.
- **Small functions are not compared one by one.** EquivGate calls the main function, the program or the server, and counts which functions ran behind it. A [mapping](guide/function-mapping.md) can compare some of them, as an early hint.
- **One window.** Pages are compared in one browser, at 1280 × 900 pixels, in the light colour scheme, and only where the steps lead.
- **Web apps:** the old one in Node.js, the new one in Python, a SQLite database, and no planned rule changes.
- **Other services** are not compared, for example a company's LDAP server or sending an e-mail. What the app records about them is.
- **On Linux the sandbox must be Docker.** The default one (`EQUIVGATE_SANDBOX=local`) keeps the new code from neither your files nor the network there. Set `EQUIVGATE_SANDBOX=docker`, or check only code you trust.
- **The network block** for the old app is complete on macOS. On Linux only Node.js apps are held back, and not the programs they start. Old *Python functions* run inside EquivGate and are not held back at all: do not check any that contact other services.
- **Agents run as you.** River Pilot's agents can run commands and open your files, so use it on the same computer as EquivGate for demo projects only.

## More documentation

| | |
|---|---|
| [The project file](guide/project-file.md) | Every setting for web apps and for programs in any language |
| [The activity log](guide/activity-log.md) | Recording, simulated people, privacy, sign-in, and what is not recorded |
| [Mapping functions](guide/function-mapping.md) | Checking single functions of code whose author chose the names |
| [Windows, with WSL](guide/wsl.md) | Installing, building and starting everything in Ubuntu, and what is different there |
| [A full run](guide/full-run.md) | From the first line of code to a signed certificate |
| [Settings and API](guide/reference.md) | Environment variables, commands and endpoints |
| [River Pilot and EquivGate](guide/river-pilot-plan.md) | The design, the security set-up and the results of every trial |
