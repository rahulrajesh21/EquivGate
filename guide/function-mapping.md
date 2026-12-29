# Mapping functions

In a full run EquivGate fixes every name, so it can check each function. After `/migrate` the agents have chosen their own names, inputs and types. A mapping says which new function does the job of an old one, so that single functions can still be checked, before the whole app is finished.

**It is a hint, never a verdict.** Only the [check of the whole app](../README.md#how-a-check-works) can pass new code, and it reads no mapping.

```
python scripts/check_functions.py FOLDER mapping.json --project plugins/NAME/project.yaml
```

Keep `mapping.json` outside the folder: it is not part of the new app. For now it is written by hand. No agent writes one yet, and EquivGate Pilot does not use it.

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
