"""The notion demo's plain functions, ported by an author who chose the names, the inputs and the types, and the mapping
of each to the old function whose job it does (module_check/mapping.py)."""

from __future__ import annotations

from typing import Any

REDESIGNED: dict[str, str] = {
    "workspace/limits.py": '''
MAX_FREE_BLOCKS = 1000
MAX_FREE_GUESTS = 5


def can_add_blocks(plan, used, extra):
    return plan != "FREE" or used + extra <= MAX_FREE_BLOCKS


def guest_problem(plan, guests, *, guest, known=None):
    if guest and not known and plan == "FREE" and guests >= MAX_FREE_GUESTS:
        return "FREE_GUEST_LIMIT"
    return None
''',
    "workspace/trash.py": '''
from dataclasses import dataclass


@dataclass
class Decision:
    ok: bool
    why: str | None = None


def may_restore(in_trash, age, *, keep_days):
    if not in_trash:
        return Decision(False, "NOT_IN_TRASH")
    if age > keep_days:
        return Decision(False, f"TRASH_EXPIRED_{keep_days}D")
    return Decision(True)


def may_trash(in_trash):
    return Decision(not in_trash, "ALREADY_IN_TRASH" if in_trash else None)
''',
    "workspace/access.py": '''
from enum import Enum


class Role(Enum):
    NONE = "NONE"
    VIEWER = "VIEWER"
    COMMENTER = "COMMENTER"
    EDITOR = "EDITOR"
    OWNER = "OWNER"

    @property
    def rank(self):
        return list(Role).index(self)


NEEDED = {"SHARE_PAGE": Role.OWNER}


def decide(action, role, granted, locked):
    """(allowed, role in effect, why not)"""
    best = max(role, Role(granted["role"]) if granted else Role.NONE, key=lambda r: r.rank)
    if best.rank < NEEDED.get(action, Role.EDITOR).rank:
        return False, best, "PERMISSION_DENIED"
    if locked and best is not Role.OWNER and action not in ("SHARE_PAGE", "TRASH_PAGE", "RESTORE_PAGE"):
        return False, best, "PAGE_LOCKED"
    return True, best, None
''',
    "workspace/sizes.py": '''
from decimal import ROUND_HALF_EVEN, Decimal


def size_kb(byte_count):
    return (Decimal(max(0, byte_count)) / 1000).quantize(Decimal("0.01"), ROUND_HALF_EVEN)


def text_of(kb):
    return f"{kb:.2f}"


def total(stored, change):
    return text_of(Decimal(stored or "0") + change)
''',
}

MAPPINGS: list[dict[str, Any]] = [
    {"legacy": "quota.js:checkBlockQuota", "modern": "workspace/limits.py:can_add_blocks",
     "inputs": {"plan": "workspace.plan_tier", "used": "workspace.block_count", "extra": "blockDelta"},
     "output": {"allowed": "result"}, "not_compared": ["reason"]},
    {"legacy": "quota.js:checkGuestQuota", "modern": "workspace/limits.py:guest_problem",
     "inputs": {"plan": "workspace.plan_tier", "guests": "workspace.guest_count", "guest": "isGuest", "known": "existingPermission"},
     "output": {"reason": "result"}, "not_compared": ["allowed"]},
    {"legacy": "retention.js:evaluateRestore", "modern": "workspace/trash.py:may_restore",
     "inputs": {"in_trash": "page.is_trashed", "age": "page.days_in_trash", "keep_days": "retentionDays"},
     "output": {"allowed": "result.ok", "reason": "result.why"}},
    {"legacy": "retention.js:evaluateTrash", "modern": "workspace/trash.py:may_trash",
     "inputs": {"in_trash": "page.is_trashed"}, "output": {"allowed": "result.ok", "reason": "result.why"}},
    {"legacy": "permissions.js:authorizeAction", "modern": "workspace/access.py:decide",
     "inputs": {"action": "action", "role": {"from": "actorRole", "convert": "enum_value", "enum": "workspace/access.py:Role"},
                "granted": "explicitPermission", "locked": "isLocked"},
     "output": {"allowed": "result.0", "reason": "result.2",
                "role": {"from": "result.1", "convert": "enum_value", "enum": "workspace/access.py:Role"}}},
    {"legacy": "storage_math.js:roundHalfEvenKb", "modern": "workspace/sizes.py:size_kb",
     "inputs": {"byte_count": "bytes"}, "output": {"from": "result", "convert": "cents_decimal"}},
    {"legacy": "storage_math.js:formatKb", "modern": "workspace/sizes.py:text_of",
     "inputs": {"kb": {"from": "hundredths", "convert": "cents_decimal"}}, "output": "result"},
    {"legacy": "storage_math.js:addKb", "modern": "workspace/sizes.py:total",
     "inputs": {"stored": "existingStr", "change": {"from": "deltaHundredths", "convert": "cents_decimal"}}, "output": "result"},
    {"legacy": "permissions.js:normalizeRole", "modern": None, "reason": "The Role enum does this"},
]
