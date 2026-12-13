"""Migration swarm: a Coordinator, parallel Workers and deterministic Verifiers that talk only by @mention.

  board.py      shared activity board (append-only, for humans) and the task state machine it enforces
  router.py     mention router: delivers a tagged message and its payload to that agent's queue only
  planner.py    the Coordinator's analysis: non-overlapping module tasks, worker count, verifier pairing
  verifier.py   module verification against the legacy system's behaviour (no LLM)
  agents.py     the three roles, each with its own isolated inbox and history
  brains.py     how a Worker writes code: an LLM agent, or the reference port used offline and in tests
  runner.py     runs one swarm for a run and hands the integrated candidate to the normal replay gates
"""
