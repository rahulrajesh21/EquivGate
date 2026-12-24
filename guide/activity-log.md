# The activity log

[Back to the README](../README.md)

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

## Which functions ran

Every check counts which functions and lines of both apps ran while they were compared, and lists those that did not. "Checked" means that a function ran, not that every case of it is right. The numbers never change the verdict. Functions are counted for Python and JavaScript; for old Java code only lines are counted, and for other programs nothing. Files that never loaded, such as tools and scripts for the browser, are listed apart. The code is in `control/tested.py`.
