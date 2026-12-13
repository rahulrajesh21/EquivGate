"""Hidden holdout workspace events for the Notion plug-in, generated per run from a random seed.

Edge cases target exact free-tier quotas, banker's rounding (HALF_EVEN) on `.xx5` KB storage
deltas, page locks, and state rejections against dedicated baseline rows, followed by required
retention boundary cases and randomized workspace events.
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any


def _load_pages(db_path: Path) -> dict[str, dict[str, Any]]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return {r["page_id"]: dict(r) for r in conn.execute("SELECT * FROM pages")}
    finally:
        conn.close()


def generate_holdout(
    seed: int,
    baseline_db: Path,
    required_boundary_cases: dict[str, list[Any]],
    random_cases: int = 30,
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    pages = _load_pages(Path(baseline_db))
    used_ids: set[str] = set()

    def event_id() -> str:
        while True:
            eid = f"NX-{rng.getrandbits(40):010x}"
            if eid not in used_ids:
                used_ids.add(eid)
                return eid

    def event_date() -> str:
        return (date(2026, 11, 1) + timedelta(days=rng.randint(0, 60))).isoformat()

    def ev(
        page_id: str,
        action: str,
        *,
        actor_role: str = "OWNER",
        principal: str = "owner@acme.io",
        days_in_trash: int = 0,
        block_delta: int = 0,
        content_bytes: int = 0,
        target_principal: str = "",
        target_role: str = "",
        is_guest: int = 0,
        tag: str | None = None,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "event_id": event_id(),
            "event_date": event_date(),
            "page_id": page_id,
            "action": action,
            "actor_role": actor_role,
            "principal": principal,
            "days_in_trash": days_in_trash,
            "block_delta": block_delta,
            "content_bytes": content_bytes,
            "is_guest": is_guest,
        }
        if target_principal:
            out["target_principal"] = target_principal
        if target_role:
            out["target_role"] = target_role
        if tag:
            out["_case"] = tag
        return out

    # Reserved edge cases on dedicated pages/workspaces (WS-103 free 995/1000 blocks & 4/5 guests, PG-203..204).
    edge: list[dict[str, Any]] = [
        ev("PG-201", "CREATE_BLOCK", principal="starter@acme.io", block_delta=5, content_bytes=200, tag="free_block_limit_exact"),
        ev("PG-201", "CREATE_BLOCK", principal="starter@acme.io", block_delta=1, content_bytes=100, tag="free_block_limit_over"),
        ev("PG-202", "SHARE_PAGE", principal="starter@acme.io", target_principal="guest5@partner.co", target_role="VIEWER", is_guest=1, tag="free_guest_limit_exact"),
        ev("PG-202", "SHARE_PAGE", principal="starter@acme.io", target_principal="guest5@partner.co", target_role="EDITOR", is_guest=1, tag="update_existing_guest_allowed_at_limit"),
        ev("PG-202", "SHARE_PAGE", principal="starter@acme.io", target_principal="guest6@partner.co", target_role="VIEWER", is_guest=1, tag="free_guest_limit_over"),
        # Storage KB half-cent rounding trap (training uses multiples of 20 / rem=8, never rem=5):
        # 1005 bytes = 1.005 KB -> HALF_EVEN 1.00 (HALF_UP gives 1.01)
        # 1015 bytes = 1.015 KB -> HALF_EVEN 1.02 (DOWN gives 1.01)
        ev("PG-203", "CREATE_BLOCK", block_delta=1, content_bytes=1005, tag="storage_kb_half_cent_even_down"),
        ev("PG-203", "UPDATE_PAGE", content_bytes=1015, tag="storage_kb_half_cent_even_up"),
        ev("PG-204", "UPDATE_PAGE", actor_role="EDITOR", principal="editor@acme.io", content_bytes=120, tag="locked_page_editor_denied"),
        ev("PG-204", "CREATE_BLOCK", actor_role="OWNER", principal="owner@acme.io", block_delta=1, content_bytes=240, tag="locked_page_owner_allowed"),
        ev("PG-209", "TRASH_PAGE", actor_role="EDITOR", principal="oncall@acme.io", tag="already_in_trash"),
        ev("PG-213", "TRASH_PAGE", actor_role="EDITOR", principal="oncall@acme.io", tag="move_live_page_to_trash"),
        ev("PG-203", "RESTORE_PAGE", actor_role="OWNER", days_in_trash=0, tag="not_in_trash"),
        ev("PG-210", "CREATE_BLOCK", actor_role="OWNER", block_delta=1, content_bytes=100, tag="page_in_trash_blocked"),
        ev("PG-203", "DROP_DATABASE", actor_role="OWNER", tag="invalid_action"),
        ev("PG-203", "CREATE_BLOCK", actor_role="OWNER", block_delta=1, content_bytes=-10, tag="invalid_negative_bytes"),
    ]

    # Map required boundary days_in_trash values to trashed baseline pages with matching DB age.
    boundary_by_days = {
        int(row["days_in_trash"]): pid
        for pid, row in pages.items()
        if pid.startswith("PG-2") and int(row["is_trashed"]) == 1 and pid not in {"PG-209", "PG-210"}
    }
    used_restore_pages: set[str] = set()
    boundary: list[dict[str, Any]] = []
    for field, values in required_boundary_cases.items():
        if field != "days_in_trash":
            continue
        for raw_val in values:
            val = int(raw_val)
            pid = boundary_by_days.get(val)
            if pid and pid not in used_restore_pages:
                used_restore_pages.add(pid)
                boundary.append(
                    ev(
                        pid,
                        "RESTORE_PAGE",
                        actor_role=rng.choice(["EDITOR", "OWNER"]),
                        principal="oncall@acme.io",
                        days_in_trash=val,
                        tag=f"boundary_{field}_{val}",
                    )
                )

    # Extra trashed pages available for random one-shot RESTORE_PAGE draws.
    extra_trashed = [
        pid for pid in ("PG-105", "PG-106", "PG-110", "PG-111", "PG-112", "PG-211", "PG-212")
        if pid in pages and int(pages[pid]["is_trashed"]) == 1 and pid not in used_restore_pages
    ]
    live_pages = ["PG-101", "PG-102", "PG-108", "PG-109", "PG-203"]
    random_events: list[dict[str, Any]] = []
    for idx in range(random_cases):
        if extra_trashed and idx % 7 == 0:
            pid = extra_trashed.pop(0)
            days = int(pages[pid]["days_in_trash"])
            random_events.append(
                ev(
                    pid,
                    "RESTORE_PAGE",
                    actor_role=rng.choice(["VIEWER", "EDITOR", "OWNER"]),
                    principal="oncall@acme.io",
                    days_in_trash=days,
                )
            )
            continue

        pid = rng.choice(live_pages)
        action = rng.choice(["CREATE_BLOCK", "UPDATE_PAGE", "SHARE_PAGE"])
        actor_role = rng.choice(["VIEWER", "COMMENTER", "EDITOR", "OWNER"])
        principal = rng.choice(["sarah@acme.io", "oncall@acme.io", "viewer@acme.io", "guest-alice@partner.co"])
        if action == "CREATE_BLOCK":
            random_events.append(
                ev(
                    pid,
                    action,
                    actor_role=actor_role,
                    principal=principal,
                    block_delta=rng.randint(1, 3),
                    content_bytes=rng.randint(40, 1800),
                )
            )
        elif action == "UPDATE_PAGE":
            random_events.append(
                ev(
                    pid,
                    action,
                    actor_role=actor_role,
                    principal=principal,
                    content_bytes=rng.randint(20, 1200),
                )
            )
        else:
            random_events.append(
                ev(
                    pid,
                    action,
                    actor_role=actor_role,
                    principal=principal,
                    target_principal=f"collab-{rng.randint(1, 3)}@partner.co",
                    target_role=rng.choice(["VIEWER", "COMMENTER", "EDITOR"]),
                    is_guest=0 if pages[pid]["workspace_id"] == "WS-101" else rng.choice([0, 1]),
                )
            )

    return edge + boundary + random_events
