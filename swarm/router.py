"""Mention router: the only way anything reaches an agent.

The board calls ``deliver`` with every accepted post. For each agent the post tags, the router puts
one Envelope (that message and its payload, nothing else) on the agent's own queue. An agent that is
not tagged never learns the message exists, and no agent can ask for the board's history.
"""

from __future__ import annotations

import queue
import threading
from typing import Any

from swarm.protocol import Envelope


class MentionRouter:
    def __init__(self) -> None:
        self._inboxes: dict[str, queue.Queue[Envelope]] = {}
        self._lock = threading.Lock()
        self.deliveries: list[tuple[int, str]] = []  # (message id, recipient), for tests and the run summary

    def register(self, name: str) -> "queue.Queue[Envelope]":
        with self._lock:
            if name in self._inboxes:
                raise ValueError(f"Agent {name!r} is already registered")
            inbox: queue.Queue[Envelope] = queue.Queue()
            self._inboxes[name] = inbox
            return inbox

    def deliver(self, message: dict[str, Any]) -> None:
        envelope = Envelope(
            message_id=int(message["id"]),
            sender=str(message["author"]),
            text=str(message["text"]),
            status=message.get("status"),
            task_id=message.get("task_id"),
            payload=dict(message.get("payload") or {}),
        )
        with self._lock:
            for name in message.get("mentions") or []:
                inbox = self._inboxes.get(name)
                if inbox is None or name == envelope.sender:
                    continue
                inbox.put(envelope)
                self.deliveries.append((envelope.message_id, name))
