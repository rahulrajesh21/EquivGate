---
name: migrate
description: Move an old app to a new language with exactly the same behaviour. Reads the old app, asks the user a few short questions, then plans a warp and waits for Build. Use when the user sends /migrate, or asks to migrate, port, rewrite or modernize an existing app and has not yet said all that is needed.
---

# Migrate

The user gives an old app. You find out what is needed, ask only what the code cannot tell you, and write a plan the
user can start with Build. Change no files before Build.

## 1. Read the old app

Use the app in this thread's workspace; when there is none, or
more than one fits, ask which folder it is first.

Read the code before you ask anything. Find out:

- its language, how it starts, and its parts: pages, server addresses, commands, files, database tables;
- its tests and example data;
- a new version that already exists, in the folder, on another branch or in another worktree;
- anything that looks like a mistake, or that two people could understand in two ways. Note the file and line.

## 2. Ask

The user sent `/migrate` to be asked. Send the questions together, in one `ask_question` call, in short and simple words,
with choices and your recommendation.

Always ask these three. Only the message that started this migration can answer one of them. An answer from an earlier
migration, even of the same app, is not an answer now: make it your recommendation and say where it comes from.
Neither is a plan that still waits for Build, or a note in your scratchpad: ask, then revise that plan.

1. **New language:** which language should the new app use?
2. **The same or changed:** should everything stay exactly the same, or is there something you want to change?
3. **Packages:** may the new app use outside packages, or only what comes with the language?

Ask these only when they apply, and five questions at most in all:

4. **Finished before:** a new version already exists. Start again from nothing, or continue with that one?
5. **Odd behaviour:** say what the old app does, in one line each. Keep it, or fix it? Recommend keeping it.
6. **Size:** the app is large. Do one small part first and show it, or everything at once?

Then end your turn. Do not guess an answer and do not plan before the answers are there. If the user ignores a question,
use your recommendation and list it in the plan under "Decided for you". Never do that for the new language: ask again.

## 3. Plan

Load `river-pilot-warps` and `plan`, and plan a warp. The plan starts with these parts, filled in with the answers:

- **Goal:** the old app, the new language, and what must be the same: pages, answers, error messages and saved data.
- **Limits:** the old app's folder and the database structure do not change. The new app goes in its own folder:
  `modern/`, unless the user or the project says otherwise. No new features. The packages rule.
- **Decisions:** each answer, and what was decided for the user.
- **Team:** first the shared interfaces, kept short. Then the parts at the same time, each with its own thread, worktree
  and files. One review round for each part, which reports wrong behaviour only and not style.
- **Done when:** the new app starts, and the old and the new app give the same results for normal, empty, wrong and very
  large input. Each part's report shows the commands that ran and their results.

Each worker knows only its own prompt, so put the limits, the decisions and "Done when" in every one.

Wait for Build.

## 4. While it runs

- A worker that finds something unclear reports the file and line and does not guess. Ask the user, and let the other
  work go on.
- The old app decides what is right. A document or note that says otherwise is a question for the user, not a reason to
  change the behaviour.
- At the end, tell the user in a few lines: what was built, how to start it, what was compared and with what result, and
  what is still open. Do not say that something works when nobody ran it.
