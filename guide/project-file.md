# The project file

[Back to the README](../README.md)

Each old app has a folder in `plugins/` with a `project.yaml`. It says how the old app starts and what is compared. [Check your own app](../README.md#check-your-own-app) lists what a new project needs.

## Web apps

**Adding a web app to a project.** Add a `web` section to its `project.yaml`; `plugins/quick_notes/project.yaml` is the example. It needs an old Node.js server that exports `createServer(dbPath)`, a SQLite database, new code in Python, and a project without rules. The page check needs Chrome, Chromium, Edge or Brave.

**An app that is only a web app.** With `type: web_app` as the legacy system there is no function to call: only the server, its pages and the database are compared. `plugins/timeoff` is the example, the open-source app [TimeOff.Management](https://github.com/timeoff-management/timeoff-management-application) (MIT). Its `web` section uses what such an app needs:

- `as: Ann` in a request says who asks. Each person has their own cookies, so they can sign in. `form: {...}` sends a form.
- `today: 2026-12-15T10:00:00Z` tells both apps that it is this moment, so a check gives the same result on any day. SQLite's own clock (`datetime('now')`) cannot be told.
- Of a page that the server writes for each request, the words, links and forms must match, not the HTML. The browser compares its look.
- A request can also have `headers`, and `files` for a form with an upload: `{field: {name, type, text}}`.
- `any_order: true` on a table is for rows the old app adds at the same moment: their order does not count, nor does a key that the database counts up; `html: [column]` is for columns that hold HTML.
- Page steps can also `open` an address, `hover`, `wait`, and `choose` in a list. `first_steps` run before the random clicks, which stay away from `leave_out`.

Install the old app's packages once: `(cd plugins/timeoff/legacy && npm ci && npm rebuild sqlite3 --ignore-scripts=false)`. Every page is compared. Two things are not, because both need another server: signing in through a company's LDAP server, and sending messages (they are compared as the app records them).

## Programs in any language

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

- Only a finished folder can be checked. A [full run](full-run.md) still makes Python.
- The web server and the web page can be compared only when the new code is Python.
- Both sides use only what their language and this computer already have. Packages from npm, Maven and the like are not installed.
- It does not measure how many of the old lines the cases ran, so good training and hidden cases matter more.
- The program is started once for all the cases. If it stops in the middle, there is no verdict for the single cases.
