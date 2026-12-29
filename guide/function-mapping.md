# Mapping functions

In a full run EquivGate fixes every name, so it can check each function. After `/migrate` the agents have chosen their own names, inputs and types. A mapping says which new function does the job of an old one, so that single functions can still be checked, before the whole app is finished.

**It is a hint, never a verdict.** Only the [check of the whole app](../README.md#how-a-check-works) can pass new code, and it reads no mapping.

There are two ways to get one. Neither starts by itself yet.

**An agent writes it.** Needs the server, and EquivGate Pilot running and signed in:

```
python scripts/map_functions.py FOLDER
```

Add `--project ID` when the folder's repository has no `.github/equivgate.json`.

**You write it.** Needs no server. Keep `mapping.json` outside the folder: it is not part of the new app.

```
python scripts/check_functions.py FOLDER mapping.json --project plugins/NAME/project.yaml
```

## The agent

It has two tools and no others: no shell, no search, and none of River Pilot's own tools for files.

| Tool | What it can do |
|---|---|
| `open_file` | Open a file that EquivGate chose: the old files with a function to map, and the new Python code. Not the tests, the old main file or anything else |
| `write_mapping` | Send the mapping. One that does not fit is refused with the reason, ten times at most. One that fits is locked |

1. EquivGate copies the new code. The agent reads that copy, and the same copy is tested.
2. The agent sends the mapping. EquivGate checks that it fits, without running the new code.
3. EquivGate locks the mapping, keeps its fingerprint, and only then tests the functions.
4. The result goes to you, and a function that differs also to the captain. The mapping agent is never told what was found.
5. The agent's thread in EquivGate Pilot gets a badge, once the agent's turn has ended:

| Badge | Meaning |
|---|---|
| Testing functions… | EquivGate is testing |
| Functions match | Every function that could be tested answers as the old one did |
| Functions differ | At least one does not, or its mapping is wrong |
| Functions not tested | No mapping that fits, the new code did not run, or a function that was tested before no longer can be |

They look like the badges of a check of the whole app, but only that check says "Passed" and can pass the app. Neither you nor an agent can set one by hand.

A click on the badge opens the result beside the chat: what each function was called with and what differs, which ones are the same, and why the others were not tested. The app keeps it until you delete the thread. The terminal shows the same.

## When a function differs

EquivGate sends the bug to the captain of the team, and the captain decides who fixes it: the same agent, another one, or the captain.

```mermaid
flowchart LR
  E[EquivGate finds a bug] --> C[Captain]
  C -->|decides| A[Same agent]
  C -->|decides| B[Another agent]
  A --> T[EquivGate tests again]
  B --> T
  T -->|still differs| C
```

- The captain gets the function, both calls, the old and the new answer, and the name of the agent that wrote it. The name comes from git: EquivGate looks in whose folder the commit was made, also after a merge, a rebase or a cherry-pick.
- The captain is the one of the agent that wrote the code, not of whoever else works in the folder.
- When the team is done and the code in the tested folder has changed, EquivGate tests again with the same locked mapping. The captain hears nothing only when everything that was tested before now matches. It is told when something still differs, and also when a function, some of its calls or the whole folder could not be tested any more.
- A turn that you stopped, or that failed, does not count as done.
- After three tries the captain is asked to turn to you.
- The message says that the mapping may be wrong. It has only recorded cases that agents may see, never hidden ones.
- Without a captain nobody is told. The report behind the badge says who was, and when sending failed.
- A new mapping of the same folder that gives a result takes the place of the old one.
- Closing the app or restarting the server ends this. Start the mapping again then.

## What it cannot do

Other agents cannot write to the mapping agent or read it. The new code can still hold a comment that tries to mislead it, and an agent can be wrong, so a function can be left out or matched badly. The result shows both, and the check of the whole app does not depend on it.

Jobs are kept in memory: they end when the server restarts.

## The file

A list with one object per old function:

```json
[{
  "legacy": "quota.js:checkBlockQuota",
  "modern": "workspace/limits.py:can_add_blocks",
  "inputs": {"plan": "workspace.plan_tier", "used": "workspace.block_count", "extra": "blockDelta"},
  "output": {"allowed": "result"},
  "not_compared": ["reason"]
}]
```

| Key | Meaning |
|---|---|
| `inputs` | For each input of the new function, the old value it gets |
| `output` | For each field of the old answer, the part of the new answer that must be equal: `result`, `result.total`, or `result.0` for the first of several. When the old answer has no fields, just that part |
| `not_compared` | Fields of the old answer that are left out. Each must be named |
| `"modern": null` | Nothing matches. `reason` says why |

## Other types

`{"from": "amountCents", "convert": "cents_decimal"}` in place of a name converts the value:

| Converter | Old | New |
|---|---|---|
| `cents_decimal` | `1500` | `Decimal("15.00")` |
| `iso_date` | `"2026-12-15"` | `date(2026, 12, 15)` |
| `enum_value` | `"ACTIVE"` | `Status.ACTIVE`, with `"enum": "models.py:Status"` |

A converter works on a whole value, not on the values inside a list. Values are always compared in the old form. A converter never rounds, so `Decimal("15.005")` is a difference. It must also give every recorded input back unchanged.

When the old caller gave no value, the default of the new input is used. Without a default the new input gets `None`. The result counts these calls.

## Results

| | |
|---|---|
| Same | Every recorded call that was compared gave the same answer. Calls that were not compared are counted below it |
| Different | The new function answered differently, stopped the program, or had no answer after 5 seconds. The input and both answers are shown |
| Not checked | It could not be compared: nothing matches, it uses the database, no training case calls it, it never answers anything, the parts do not fit, or the new code did not run |
| Mapping refused | The mapping is wrong, for example it has a calculation or says nothing about a field |

## Why a mapping cannot repair wrong code

It holds names only. There is no place for a calculation, a condition or a fixed value.

Tried on the Notion demo (28 Dec 2026), with eight functions rewritten under other names, inputs and types:

- 19 of 24 planted bugs were found. The other five need an input that the 40 training events do not have, such as a workspace that reaches exactly 1,000 blocks.
- For every bug found outside `decide`, all possible choices of old values as inputs were tried, about 51,000. None made a bug disappear.

## Limits

- **A wrong mapping can blame right code**, for example when it gives the number of guests where the number of blocks belongs. Look at the inputs that are shown first.
- **What is left out is not compared.** The result always names it.
- **Only answers and errors are compared**, not what a function changes in its inputs. When both end in an error, that counts as the same, and the result shows both errors.
- **It does not see whether the app uses the function.** A right function that nothing calls is still "same".
- **Only functions that one old file uses from another**, of an old app in Java or JavaScript, and only those that do not use the database. Java methods that share a name, and JavaScript functions whose inputs cannot be read from their first line (such as arrow functions), are not checked.
