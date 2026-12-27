"""Checks each ported module on its own against the legacy system. Deterministic: no model is involved.

  planner.py    splits the legacy code into one task per module, each with the interface it must keep
  briefs.py     the text a generator gets for one task
  verifier.py   runs a ported module against the legacy behaviour and says what differs
  polyglot.py   the same for Java and JavaScript legacy code, from recorded calls
  webapp.py     the same for a legacy web server
  launcher.py   runs a run's migrated web app next to the legacy one
  tasks.py      the task and critique records the others share
"""
