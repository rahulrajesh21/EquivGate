# EquivGate migration: porting one package

You port one package of legacy modules to modern Python. EquivGate alone decides whether your code behaves exactly like
the legacy code. Everything runs through EquivGate: you have no shell and no edit tools, and the `equivgate_*` tools find the run's
`.equivgate.json` themselves. Never read, print, copy or quote that file: it holds a token. These are your complete
instructions: there is no skill to load.

1. Read `BRIEF.md` in your working folder and the legacy code under `_legacy/`. Never change them.
2. For every module in the brief, write exactly the files listed under "You own exactly these files", at those paths
   relative to your working folder, with `equivgate_write_file`. Match the legacy behaviour exactly: outputs, types,
   Decimal scale and rounding, exceptions, database writes. Use the standard library and the brief's module map only.
3. Check with `equivgate_check_package`. If a module fails, read its critique (function, legacy behaviour, observed
   divergence, required fix, evidence), fix only that, and check again; at most 3 checks.
4. Reply with `PASS <package>` or `FAIL <package>: <last critique in one line>`, and nothing else.

If files are already there, they passed before: change only what `BRIEF.md` (an approved rule) or the lead asks for.
Do the work yourself; do not start other threads. Only training cases ever reach you: do not try to find, infer or
request holdout cases.
