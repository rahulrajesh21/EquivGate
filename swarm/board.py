"""The shared activity board: every post and handoff of a swarm, logged as it happens, for humans.

Agents never read the board. An agent holds only a write handle (``Board.poster``): it posts, and the
mention router (swarm/router.py) hands each tagged agent that one message and its payload.

The board is also where the swarm's safeguards are enforced, so no agent can talk its way past them:

  * task states move only along ASSIGNED -> IN_REVIEW -> (REVISION_REQUESTED -> IN_REVIEW)* -> DONE | ESCALATED,
    and only the right role may make each move (the task's worker submits, its paired verifier rules);
  * a worker may submit only the files its task owns (tasks never overlap, so neither do submissions);
  * a task gets at most ``max_attempts`` reviews: a revision request after the last attempt is refused,
    and the verifier must escalate instead;
  * DONE and ESCALATED must tag @Coordinator, so the Coordinator always hears how each task ended.

Messages are stored in ``swarm_messages`` (append-only, like the rest of the evidence).
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import Engine, insert, select

from control import db
from swarm import protocol as p


class BoardRefused(ValueError):
    """A post that would break a safeguard. Nothing is delivered; the board logs the refusal instead."""


class TaskTracker:
    """The authoritative state of every task, moved only by posts the board accepts."""

    def __init__(self, max_attempts: int = p.MAX_ATTEMPTS) -> None:
        self.max_attempts = max_attempts
        self.tasks: dict[str, dict[str, Any]] = {}

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {tid: dict(t) for tid, t in self.tasks.items()}

    def check(self, author: str, task_id: str | None, status: str | None, payload: dict[str, Any],
              mentions: list[str]) -> None:
        if status is None:
            return
        if status not in p.TASK_STATES:
            raise BoardRefused(f"Unknown task status {status!r}")
        if not task_id:
            raise BoardRefused(f"A {status} post needs a task id")
        task = self.tasks.get(task_id)

        if status == p.ASSIGNED:
            if author != p.COORDINATOR:
                raise BoardRefused("Only the Coordinator assigns tasks")
            if task is not None:
                raise BoardRefused(f"Task {task_id} is already assigned")
            spec = payload.get("task") or {}
            owned = set(spec.get("owned_files") or [])
            if not owned:
                raise BoardRefused(f"Task {task_id} owns no files")
            for other_id, other in self.tasks.items():
                overlap = owned & set(other["owned_files"])
                if overlap:
                    raise BoardRefused(f"Task {task_id} overlaps {other_id} on {sorted(overlap)}")
            if spec.get("worker") not in mentions:
                raise BoardRefused(f"Task {task_id} must tag its worker @{spec.get('worker')}")
            return

        if task is None:
            raise BoardRefused(f"Unknown task {task_id}")
        current = task["status"]
        if current in p.TERMINAL:
            raise BoardRefused(f"Task {task_id} is already {current}")

        if status == p.IN_REVIEW:
            if author != task["worker"]:
                raise BoardRefused(f"Only {task['worker']} submits {task_id}")
            if current not in {p.ASSIGNED, p.REVISION_REQUESTED}:
                raise BoardRefused(f"Task {task_id} is {current}; it is not waiting for a submission")
            attempt = int(payload.get("attempt") or 0)
            if attempt != task["attempts"] + 1:
                raise BoardRefused(f"Task {task_id} expects attempt {task['attempts'] + 1}, got {attempt}")
            if attempt > self.max_attempts:
                raise BoardRefused(f"Task {task_id} has used all {self.max_attempts} attempts")
            stray = set(payload.get("files") or {}) - set(task["owned_files"])
            if stray:
                raise BoardRefused(f"{author} may not write {sorted(stray)}: {task_id} owns {task['owned_files']}")
            if task["verifier"] not in mentions:
                raise BoardRefused(f"A submission of {task_id} must tag its verifier @{task['verifier']}")
            return

        if author != task["verifier"] and not (status == p.ESCALATED and author == p.COORDINATOR):
            raise BoardRefused(f"Only {task['verifier']} rules on {task_id}")
        if author == task["verifier"] and current != p.IN_REVIEW:
            raise BoardRefused(f"Task {task_id} is {current}; there is no submission to rule on")
        if status == p.REVISION_REQUESTED:
            if task["attempts"] >= self.max_attempts:
                raise BoardRefused(f"Task {task_id} failed attempt {task['attempts']} of {self.max_attempts}: escalate it")
            if task["worker"] not in mentions:
                raise BoardRefused(f"A critique of {task_id} must tag its worker @{task['worker']}")
            critique = payload.get("critique") or {}
            missing = [k for k in ("function", "legacy_behavior", "observed_divergence", "required_fix") if not critique.get(k)]
            if missing:
                raise BoardRefused(f"A critique of {task_id} must give {missing}")
        if status == p.ESCALATED and author == task["verifier"] and task["attempts"] < self.max_attempts:
            raise BoardRefused(f"Task {task_id} has attempts left ({task['attempts']} of {self.max_attempts}); request a revision")
        if status in p.TERMINAL and p.COORDINATOR not in mentions and author != p.COORDINATOR:
            raise BoardRefused(f"{status} for {task_id} must tag @{p.COORDINATOR}")

    def apply(self, task_id: str | None, status: str | None, payload: dict[str, Any]) -> None:
        if status is None or task_id is None:
            return
        if status == p.ASSIGNED:
            spec = payload["task"]
            self.tasks[task_id] = {
                "status": p.ASSIGNED, "attempts": 0, "worker": spec["worker"], "verifier": spec["verifier"],
                "owned_files": list(spec["owned_files"]), "title": spec.get("title", task_id),
            }
            return
        task = self.tasks[task_id]
        if status == p.IN_REVIEW:
            task["attempts"] += 1
        task["status"] = status


class Board:
    """One swarm's board. ``post`` validates, stores, then hands the message to the router."""

    def __init__(self, run_id: str, engine: Engine | None = None, max_attempts: int = p.MAX_ATTEMPTS) -> None:
        self.run_id = run_id
        self.engine = engine or db.get_engine()
        self.tracker = TaskTracker(max_attempts)
        self._agents: set[str] = {p.BOARD}
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._lock = threading.RLock()

    def register(self, name: str) -> None:
        self._agents.add(name)

    def subscribe(self, listener: Callable[[dict[str, Any]], None]) -> None:
        self._listeners.append(listener)

    def poster(self, author: str) -> Callable[..., dict[str, Any]]:
        """A write-only handle for one agent: it can post as itself and read nothing back."""
        if author not in self._agents:
            raise ValueError(f"Unknown agent {author!r}")

        def post(text: str, **kw: Any) -> dict[str, Any]:
            return self.post(author, text, **kw)

        return post

    def post(self, author: str, text: str, *, kind: str = "update", task_id: str | None = None,
             status: str | None = None, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(payload or {})
        with self._lock:
            if author not in self._agents:
                raise BoardRefused(f"Unknown author {author!r}")
            mentions = [m for m in p.mentions_in(text) if m in self._agents and m != author]
            try:
                self.tracker.check(author, task_id, status, payload, mentions)
            except BoardRefused as exc:
                if author != p.BOARD:
                    self._store_and_route(p.BOARD, f"@{author} refused: {exc}", "refused", task_id, None,
                                          {"refused_kind": kind, "reason": str(exc)}, [author])
                raise
            message = self._store_and_route(author, text, kind, task_id, status, payload, mentions)
            self.tracker.apply(task_id, status, payload)
            return message

    def _store_and_route(self, author: str, text: str, kind: str, task_id: str | None, status: str | None,
                         payload: dict[str, Any], mentions: list[str]) -> dict[str, Any]:
        ts = datetime.now(timezone.utc).isoformat()
        values = {
            "run_id": self.run_id, "ts": ts, "author": author, "mentions_json": json.dumps(mentions),
            "kind": kind, "task_id": task_id, "status": status, "text": text,
            "payload_json": json.dumps(payload, default=str),
        }
        with self.engine.begin() as conn:
            message_id = int(conn.execute(insert(db.swarm_messages).values(**values)).inserted_primary_key[0])
        message = {"id": message_id, **{k: v for k, v in values.items() if not k.endswith("_json")},
                   "mentions": mentions, "payload": payload}
        for listener in self._listeners:
            listener(message)  # under the board lock: every inbox sees messages in board order
        return message


def read_board(run_id: str, after_id: int = 0, limit: int = 500, engine: Engine | None = None) -> list[dict[str, Any]]:
    """Messages for humans (the API and UI), oldest first. Agents never call this."""
    t = db.swarm_messages
    with (engine or db.get_engine()).connect() as conn:
        rows = conn.execute(
            select(t).where(t.c.run_id == run_id, t.c.id > after_id).order_by(t.c.id).limit(limit)
        ).fetchall()
    out = []
    for row in rows:
        r = dict(row._mapping)
        r["mentions"] = json.loads(r.pop("mentions_json") or "[]")
        r["payload"] = json.loads(r.pop("payload_json") or "{}")
        out.append(r)
    return out


def summarize_tasks(messages: list[dict[str, Any]], max_attempts: int = p.MAX_ATTEMPTS) -> list[dict[str, Any]]:
    """Task cards for the UI, replayed from the board log (the same moves the tracker accepted)."""
    tasks: dict[str, dict[str, Any]] = {}
    for m in messages:
        tid, status = m.get("task_id"), m.get("status")
        if not tid or not status:
            continue
        if status == p.ASSIGNED:
            spec = (m.get("payload") or {}).get("task") or {}
            tasks[tid] = {
                "task_id": tid, "title": spec.get("title", tid), "worker": spec.get("worker"),
                "verifier": spec.get("verifier"), "owned_files": spec.get("owned_files", []),
                "legacy_files": spec.get("legacy_files", []), "kind": spec.get("kind"),
                "status": p.ASSIGNED, "attempts": 0, "max_attempts": max_attempts, "updated_at": m["ts"],
            }
            continue
        task = tasks.get(tid)
        if task is None:
            continue
        if status == p.IN_REVIEW:
            task["attempts"] += 1
        task["status"] = status
        task["updated_at"] = m["ts"]
    return list(tasks.values())
