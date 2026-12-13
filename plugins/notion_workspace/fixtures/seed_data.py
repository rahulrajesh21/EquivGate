"""Deterministic baseline database and 40 training events for the Notion workspace plug-in.

    python -m plugins.notion_workspace.fixtures.seed_data            # rebuild data/notion_master.db
    python -m plugins.notion_workspace.fixtures.seed_data --fixture  # also rewrite fixtures/events_40.json
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[3]
DATA_DIR = ROOT_DIR / "data"
FIXTURES_DIR = Path(__file__).resolve().parent
MASTER_DB_PATH = DATA_DIR / "notion_master.db"
TRAIN_PATH = FIXTURES_DIR / "events_40.json"

# Verified state tables (mirrored in project.yaml state.tables)
WORKSPACES: list[tuple[str, str, int, int, str, str]] = [
    ("WS-101", "FREE", 960, 3, "240.00", ""),   # primary workspace (approaches 1000 blocks & 5 guests in train)
    ("WS-102", "TEAM", 420, 8, "1420.50", ""),  # unlimited workspace
    ("WS-103", "FREE", 995, 4, "100.00", ""),   # dedicated holdout quota edge-case workspace
]

# page_id -> (workspace_id, parent_page_id, title, is_trashed, days_in_trash, is_locked, public_access, block_count, revision)
PAGES: list[tuple[str, str, str, str, int, int, int, int, int, int]] = [
    # WS-101 live + trashed hierarchy
    ("PG-101", "WS-101", "", "Product Roadmap Q4", 0, 0, 0, 0, 12, 4),
    ("PG-102", "WS-101", "PG-101", "Launch Checklist", 0, 0, 0, 0, 8, 2),
    ("PG-103", "WS-101", "", "Security Architecture Spec", 0, 0, 1, 0, 14, 7),  # locked page
    ("PG-104", "WS-101", "PG-101", "User Research Notes", 1, 8, 0, 0, 5, 3),     # trashed 8d (<=15d)
    ("PG-105", "WS-101", "PG-101", "Legacy API Deprecation", 1, 20, 0, 0, 6, 2), # trashed 20d (15<d<=30)
    ("PG-106", "WS-101", "", "Design System Guidelines", 1, 22, 0, 0, 9, 5),    # trashed 22d (carry-over restore + create)
    ("PG-107", "WS-101", "", "2025 Archived Wiki", 1, 35, 0, 0, 11, 6),          # trashed 35d (>30d -> 15D->30D)
    ("PG-108", "WS-101", "PG-103", "Q4 OKR Tracker", 0, 0, 0, 1, 7, 1),          # public page with inline table
    # WS-102 team workspace + additional policy window pages for training
    ("PG-109", "WS-102", "", "Incident Runbook", 0, 0, 0, 0, 15, 3),
    ("PG-110", "WS-102", "", "Compliance Audit Draft", 1, 28, 0, 0, 4, 2),       # 15<28<=30
    ("PG-111", "WS-102", "", "Expired RFC 012", 1, 42, 0, 0, 5, 1),              # >30d
    ("PG-112", "WS-102", "", "Billing Migration Plan", 1, 16, 0, 0, 6, 2),       # boundary 16d (15<16<=30)
    ("PG-113", "WS-102", "", "Sprint 14 Retro", 1, 18, 0, 0, 4, 1),              # 15<18<=30
    ("PG-114", "WS-102", "", "Partner Onboarding Brief", 1, 30, 0, 0, 5, 2),     # boundary 30d (15<30<=30)
    ("PG-115", "WS-102", "", "Vendor Evaluation Notes", 1, 31, 0, 0, 3, 1),      # boundary 31d (>30d)
    ("PG-116", "WS-102", "", "Release 2.4 Scratchpad", 1, 15, 0, 0, 4, 1),       # boundary 15d (<=15d)
    # Dedicated holdout pages (quota exact/over, rounding, locked, [15,16,30,31] + random restores)
    ("PG-201", "WS-103", "", "Starter Hub", 0, 0, 0, 0, 10, 1),
    ("PG-202", "WS-103", "PG-201", "Guest Collaboration Doc", 0, 0, 0, 0, 10, 1),
    ("PG-203", "WS-102", "", "Latency Benchmarks", 0, 0, 0, 0, 20, 2),
    ("PG-204", "WS-102", "", "Board Pack Draft", 0, 0, 1, 0, 5, 3),              # locked
    ("PG-205", "WS-102", "", "Archive Sample 15d", 1, 15, 0, 0, 3, 1),
    ("PG-206", "WS-102", "", "Archive Sample 16d", 1, 16, 0, 0, 3, 1),
    ("PG-207", "WS-102", "", "Archive Sample 30d", 1, 30, 0, 0, 3, 1),
    ("PG-208", "WS-102", "", "Archive Sample 31d", 1, 31, 0, 0, 3, 1),
    ("PG-209", "WS-102", "", "Workspace Ideas", 1, 19, 0, 0, 3, 1),
    ("PG-210", "WS-102", "", "Q3 Postmortem", 1, 25, 0, 0, 4, 1),
    ("PG-211", "WS-102", "", "Design Critique", 1, 12, 0, 0, 2, 1),
    ("PG-212", "WS-102", "", "Old Onboarding Guide", 1, 38, 0, 0, 5, 1),
    ("PG-213", "WS-102", "", "Temp Scratchpad", 0, 0, 0, 0, 2, 1),
]

PERMISSIONS: list[tuple[str, str, str, str, int, str]] = [
    ("PG-101:owner@acme.io", "PG-101", "owner@acme.io", "OWNER", 0, "ACTIVE"),
    ("PG-101:sarah@acme.io", "PG-101", "sarah@acme.io", "EDITOR", 0, "ACTIVE"),
    ("PG-102:guest-alice@partner.co", "PG-102", "guest-alice@partner.co", "EDITOR", 1, "ACTIVE"),
    ("PG-103:owner@acme.io", "PG-103", "owner@acme.io", "OWNER", 0, "ACTIVE"),
    ("PG-103:bob@acme.io", "PG-103", "bob@acme.io", "EDITOR", 0, "ACTIVE"),
    ("PG-108:guest-design@studio.co", "PG-108", "guest-design@studio.co", "COMMENTER", 1, "ACTIVE"),
    ("PG-108:guest-legal@counsel.co", "PG-108", "guest-legal@counsel.co", "VIEWER", 1, "ACTIVE"),
    ("PG-109:oncall@acme.io", "PG-109", "oncall@acme.io", "OWNER", 0, "ACTIVE"),
]

# UI-only presentation tables (used by legacy/server.js, excluded from state comparison)
PAGE_UI_META: dict[str, tuple[str, str, int, str, str]] = {
    "PG-101": ("🚀", "gradient-slate", 1, "owner@acme.io", "In Progress"),
    "PG-102": ("📋", "gradient-sage", 1, "sarah@acme.io", "Ready"),
    "PG-103": ("🔐", "gradient-amber", 0, "owner@acme.io", "Locked"),
    "PG-104": ("💡", "gradient-rose", 0, "sarah@acme.io", "In Trash"),
    "PG-105": ("🧩", "gradient-slate", 0, "owner@acme.io", "In Trash"),
    "PG-106": ("✨", "gradient-rose", 0, "sarah@acme.io", "In Trash"),
    "PG-107": ("🗓", "gradient-amber", 0, "owner@acme.io", "Expired"),
    "PG-108": ("📊", "gradient-sage", 1, "owner@acme.io", "Published"),
    "PG-109": ("📄", "gradient-amber", 0, "oncall@acme.io", "Verified"),
    "PG-110": ("📋", "gradient-slate", 0, "oncall@acme.io", "In Trash"),
    "PG-111": ("🧩", "gradient-rose", 0, "oncall@acme.io", "Expired"),
    "PG-112": ("💳", "gradient-slate", 0, "oncall@acme.io", "In Trash"),
    "PG-113": ("🗒", "gradient-sage", 0, "oncall@acme.io", "In Trash"),
    "PG-114": ("🤝", "gradient-amber", 0, "oncall@acme.io", "In Trash"),
    "PG-115": ("📑", "gradient-rose", 0, "oncall@acme.io", "Expired"),
    "PG-116": ("📝", "gradient-slate", 0, "oncall@acme.io", "In Trash"),
    "PG-201": ("📄", "gradient-slate", 0, "starter@acme.io", "Draft"),
    "PG-202": ("🤝", "gradient-sage", 0, "starter@acme.io", "Draft"),
    "PG-203": ("⚡", "gradient-amber", 0, "oncall@acme.io", "Active"),
    "PG-204": ("📦", "gradient-rose", 0, "owner@acme.io", "Locked"),
    "PG-205": ("📄", "gradient-slate", 0, "oncall@acme.io", "In Trash"),
    "PG-206": ("📄", "gradient-slate", 0, "oncall@acme.io", "In Trash"),
    "PG-207": ("📄", "gradient-slate", 0, "oncall@acme.io", "In Trash"),
    "PG-208": ("📄", "gradient-slate", 0, "oncall@acme.io", "In Trash"),
    "PG-209": ("💡", "gradient-sage", 0, "oncall@acme.io", "In Trash"),
    "PG-210": ("🔍", "gradient-amber", 0, "oncall@acme.io", "In Trash"),
    "PG-211": ("🎨", "gradient-rose", 0, "oncall@acme.io", "In Trash"),
    "PG-212": ("📚", "gradient-slate", 0, "oncall@acme.io", "In Trash"),
    "PG-213": ("🗒", "gradient-amber", 0, "oncall@acme.io", "Active"),
}

UI_BLOCKS: list[tuple[str, str, int, str, str, int, dict[str, Any]]] = [
    ("BLK-101", "PG-101", 1, "callout", "Live Legacy Engine (Node.js + SQLite): edits, checkboxes, slash commands, sharing, and trash recovery hit the real backend rules.", 0, {"icon": "💡"}),
    ("BLK-102", "PG-101", 2, "h2", "Deliverables Database", 0, {}),
    (
        "BLK-103",
        "PG-101",
        3,
        "database",
        "Deliverables",
        0,
        {
            "rows": [
                {"name": "Block CRDT Sync Engine", "status": "In Review", "owner": "Sarah K.", "due": "Nov 18", "tone": "blue"},
                {"name": "Guest Quota Enforcement", "status": "Done", "owner": "Alex M.", "due": "Nov 12", "tone": "green"},
                {"name": "Trash Recovery 30d Migration", "status": "Pending Sign-off", "owner": "Compliance", "due": "Nov 24", "tone": "amber"},
            ]
        },
    ),
    ("BLK-104", "PG-101", 4, "todo", "Verify HALF_EVEN storage KB accounting on block payloads", 1, {}),
    ("BLK-105", "PG-101", 5, "todo", "Collect compliance approval for POLICY-2026-11-S3 (15d -> 30d trash window)", 0, {}),
    (
        "BLK-106",
        "PG-101",
        6,
        "toggle",
        "Storage & quota formulas enforced on every action",
        0,
        {"open": True, "details": "Free tier caps workspaces at 1,000 blocks and 5 external guests. Byte deltas round to 0.01 KB using banker's rounding (HALF_EVEN)."},
    ),
    ("BLK-107", "PG-101", 7, "code", "if (daysInTrash > trashRetentionDays) return 'TRASH_EXPIRED_' + trashRetentionDays + 'D';", 0, {}),
    ("BLK-108", "PG-101", 8, "divider", "", 0, {}),
    ("BLK-109", "PG-102", 1, "h2", "Pre-Launch Readiness", 0, {}),
    ("BLK-110", "PG-102", 2, "todo", "Enable public sharing only from Owner role", 1, {}),
    ("BLK-111", "PG-102", 3, "todo", "Audit external guest seats before opening beta invites", 0, {}),
    ("BLK-112", "PG-102", 4, "bullet_list", "Type '/' inside any block to convert or insert headings, callouts, checklists, or code.", 0, {}),
    ("BLK-113", "PG-103", 1, "callout", "This page is locked. Only Owners may append blocks or update content; Editors receive PAGE_LOCKED.", 0, {"icon": "🔐"}),
    ("BLK-114", "PG-103", 2, "h2", "Access Control Matrix", 0, {}),
    ("BLK-115", "PG-103", 3, "bullet_list", "OWNER >= EDITOR >= COMMENTER >= VIEWER >= NONE", 0, {}),
    ("BLK-116", "PG-108", 1, "h1", "Q4 Key Results", 0, {}),
    (
        "BLK-117",
        "PG-108",
        2,
        "database",
        "OKRs",
        0,
        {
            "rows": [
                {"name": "Zero Parity Bugs in Cutover", "status": "On Track", "owner": "Platform", "due": "Dec 01", "tone": "green"},
                {"name": "30-Day Trash Policy Live", "status": "Policy Review", "owner": "Compliance", "due": "Nov 20", "tone": "amber"},
            ]
        },
    ),
    ("BLK-118", "PG-109", 1, "h2", "On-Call Recovery Playbook", 0, {}),
    ("BLK-119", "PG-109", 2, "paragraph", "Use the top-right Role and Retention selectors in the demo bar to test how the live Node engine enforces permissions and trash expiry.", 0, {}),
]


def _ev(
    idx: int,
    date_str: str,
    page_id: str,
    action: str,
    actor_role: str = "EDITOR",
    principal: str = "sarah@acme.io",
    days_in_trash: int = 0,
    block_delta: int = 0,
    content_bytes: int = 0,
    target_principal: str = "",
    target_role: str = "",
    is_guest: int = 0,
    public_access: int | None = None,
    lock_page: int | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "event_id": f"EV-{100 + idx}",
        "event_date": date_str,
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
    if public_access is not None:
        out["public_access"] = public_access
    if lock_page is not None:
        out["lock_page"] = lock_page
    return out


def build_training_events() -> list[dict[str, Any]]:
    """Build 40 workspace events dated >= 2026-11-01.

    All `content_bytes` stay multiples of 20 (sometimes ending in 8 mod 10? No, wait: multiples of 20
    plus selected non-.xx5 values ending in 8 to exercise roundup branch safely) so no training event
    ever lands on a half-cent `.xx5` KB boundary (reserved for the hidden holdout rounding trap).
    """
    events: list[dict[str, Any]] = [
        # Block creation & updates across WS-101 & WS-102 (non-half-cent bytes)
        _ev(1, "2026-11-02", "PG-101", "CREATE_BLOCK", "OWNER", "owner@acme.io", block_delta=3, content_bytes=128),   # .128 -> .13
        _ev(2, "2026-11-02", "PG-102", "CREATE_BLOCK", "EDITOR", "sarah@acme.io", block_delta=2, content_bytes=420),
        _ev(3, "2026-11-03", "PG-102", "UPDATE_PAGE", "VIEWER", "guest-alice@partner.co", content_bytes=200),       # elevated by DB permission -> APPLIED
        _ev(4, "2026-11-03", "PG-101", "CREATE_BLOCK", "VIEWER", "viewer@acme.io", block_delta=1, content_bytes=100), # PERMISSION_DENIED
        _ev(5, "2026-11-04", "PG-101", "UPDATE_PAGE", "COMMENTER", "commenter@acme.io", content_bytes=140),          # PERMISSION_DENIED
        _ev(6, "2026-11-04", "PG-103", "CREATE_BLOCK", "EDITOR", "bob@acme.io", block_delta=1, content_bytes=240),    # PAGE_LOCKED
        _ev(7, "2026-11-05", "PG-103", "UPDATE_PAGE", "OWNER", "owner@acme.io", content_bytes=360, lock_page=1),      # OWNER allowed on locked page
        _ev(8, "2026-11-05", "PG-101", "SHARE_PAGE", "EDITOR", "sarah@acme.io", target_principal="g1@ext.co", target_role="VIEWER", is_guest=1), # PERMISSION_DENIED
        _ev(9, "2026-11-06", "PG-101", "SHARE_PAGE", "OWNER", "owner@acme.io", target_principal="g1@ext.co", target_role="VIEWER", is_guest=1, public_access=1),  # guest 4/5
        _ev(10, "2026-11-06", "PG-101", "SHARE_PAGE", "OWNER", "owner@acme.io", target_principal="g2@ext.co", target_role="COMMENTER", is_guest=1),              # guest 5/5
        _ev(11, "2026-11-07", "PG-101", "SHARE_PAGE", "OWNER", "owner@acme.io", target_principal="g1@ext.co", target_role="EDITOR", is_guest=1),                 # update existing guest (allowed at 5/5)
        _ev(12, "2026-11-07", "PG-101", "SHARE_PAGE", "OWNER", "owner@acme.io", target_principal="g3@ext.co", target_role="VIEWER", is_guest=1),                 # FREE_GUEST_LIMIT
        _ev(13, "2026-11-08", "PG-104", "RESTORE_PAGE", "EDITOR", "sarah@acme.io", days_in_trash=8),                  # <=15d -> RESTORED in Loop 1 & Loop 2
        _ev(14, "2026-11-08", "PG-105", "RESTORE_PAGE", "EDITOR", "sarah@acme.io", days_in_trash=20),                 # POLICY-2026-11-S3 #1
        _ev(15, "2026-11-09", "PG-106", "RESTORE_PAGE", "OWNER", "owner@acme.io", days_in_trash=22),                  # POLICY-2026-11-S3 #2 (starts carry-over)
        _ev(16, "2026-11-09", "PG-107", "RESTORE_PAGE", "EDITOR", "sarah@acme.io", days_in_trash=35),                 # also_changes (15D -> 30D) #1
        _ev(17, "2026-11-10", "PG-101", "RESTORE_PAGE", "OWNER", "owner@acme.io", days_in_trash=0),                   # NOT_IN_TRASH
        _ev(18, "2026-11-10", "PG-104", "CREATE_BLOCK", "EDITOR", "sarah@acme.io", block_delta=2, content_bytes=640), # PG-104 was restored in EV-113 -> succeeds!
        _ev(19, "2026-11-11", "PG-106", "CREATE_BLOCK", "OWNER", "owner@acme.io", block_delta=2, content_bytes=500),  # Knock-on! PAGE_IN_TRASH (Loop1) -> BLOCK_CREATED (Loop2)
        _ev(20, "2026-11-11", "PG-107", "UPDATE_PAGE", "OWNER", "owner@acme.io", content_bytes=120),                  # PG-107 still in trash -> PAGE_IN_TRASH
        _ev(21, "2026-11-12", "PG-108", "TRASH_PAGE", "VIEWER", "viewer@acme.io"),                                    # PERMISSION_DENIED
        _ev(22, "2026-11-12", "PG-108", "TRASH_PAGE", "EDITOR", "sarah@acme.io"),                                     # MOVED_TO_TRASH
        _ev(23, "2026-11-13", "PG-108", "TRASH_PAGE", "OWNER", "owner@acme.io"),                                      # ALREADY_IN_TRASH
        _ev(24, "2026-11-13", "PG-108", "RESTORE_PAGE", "EDITOR", "sarah@acme.io", days_in_trash=0),                  # trashed 0d -> RESTORED
        _ev(25, "2026-11-14", "PG-109", "CREATE_BLOCK", "EDITOR", "oncall@acme.io", block_delta=5, content_bytes=2048), # .048 -> .05 (TEAM plan)
        _ev(26, "2026-11-14", "PG-109", "UPDATE_PAGE", "OWNER", "oncall@acme.io", content_bytes=980),
        _ev(27, "2026-11-15", "PG-109", "SHARE_PAGE", "OWNER", "oncall@acme.io", target_principal="ext-team@client.io", target_role="EDITOR", is_guest=1), # TEAM unlimited guests
        _ev(28, "2026-11-15", "PG-110", "RESTORE_PAGE", "EDITOR", "oncall@acme.io", days_in_trash=28),                # POLICY-2026-11-S3 #3
        _ev(29, "2026-11-16", "PG-111", "RESTORE_PAGE", "OWNER", "oncall@acme.io", days_in_trash=42),                 # also_changes #2
        _ev(30, "2026-11-16", "PG-112", "RESTORE_PAGE", "EDITOR", "oncall@acme.io", days_in_trash=16),                # POLICY-2026-11-S3 #4 (boundary 16)
        _ev(31, "2026-11-17", "PG-113", "RESTORE_PAGE", "OWNER", "oncall@acme.io", days_in_trash=18),                 # POLICY-2026-11-S3 #5
        _ev(32, "2026-11-17", "PG-114", "RESTORE_PAGE", "EDITOR", "oncall@acme.io", days_in_trash=30),                # POLICY-2026-11-S3 #6 (boundary 30)
        _ev(33, "2026-11-18", "PG-115", "RESTORE_PAGE", "EDITOR", "oncall@acme.io", days_in_trash=31),                # also_changes #3 (boundary 31)
        _ev(34, "2026-11-18", "PG-116", "RESTORE_PAGE", "EDITOR", "oncall@acme.io", days_in_trash=15),                # boundary 15 -> RESTORED in Loop 1 & Loop 2
        _ev(35, "2026-11-19", "PG-101", "CREATE_BLOCK", "OWNER", "owner@acme.io", block_delta=50, content_bytes=800), # exceeds FREE_BLOCK_LIMIT (967/969 + 50 > 1000)
        _ev(36, "2026-11-19", "PG-101", "CREATE_BLOCK", "OWNER", "owner@acme.io", block_delta=0, content_bytes=100),  # INVALID_EVENT
        _ev(37, "2026-11-20", "PG-102", "UPDATE_PAGE", "EDITOR", "sarah@acme.io", content_bytes=-20),                 # INVALID_EVENT
        _ev(38, "2026-11-20", "PG-101", "SHARE_PAGE", "OWNER", "owner@acme.io", target_principal="", target_role="VIEWER", is_guest=0), # INVALID_EVENT
        _ev(39, "2026-11-21", "PG-101", "PURGE_WORKSPACE", "OWNER", "owner@acme.io"),                                 # INVALID_ACTION
        _ev(40, "2026-11-21", "PG-102", "CREATE_BLOCK", "EDITOR", "sarah@acme.io", block_delta=4, content_bytes=1600),
    ]
    return events


def seed_baseline() -> Path:
    """Create data/notion_master.db with Notion workspace, page, block, permission & ledger tables."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if MASTER_DB_PATH.exists():
        MASTER_DB_PATH.unlink()
    conn = sqlite3.connect(str(MASTER_DB_PATH))
    try:
        conn.executescript(
            """
            CREATE TABLE workspaces (
                workspace_id TEXT PRIMARY KEY,
                plan_tier TEXT NOT NULL,
                block_count INTEGER NOT NULL,
                guest_count INTEGER NOT NULL,
                storage_kb TEXT NOT NULL,
                last_event_id TEXT NOT NULL
            );
            CREATE TABLE pages (
                page_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                parent_page_id TEXT NOT NULL,
                title TEXT NOT NULL,
                is_trashed INTEGER NOT NULL,
                days_in_trash INTEGER NOT NULL,
                is_locked INTEGER NOT NULL,
                public_access INTEGER NOT NULL,
                block_count INTEGER NOT NULL,
                revision INTEGER NOT NULL
            );
            CREATE TABLE page_permissions (
                permission_id TEXT PRIMARY KEY,
                page_id TEXT NOT NULL,
                principal TEXT NOT NULL,
                role TEXT NOT NULL,
                is_guest INTEGER NOT NULL,
                status TEXT NOT NULL
            );
            CREATE TABLE activity_ledger (
                event_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                page_id TEXT NOT NULL,
                action TEXT NOT NULL,
                actor_role TEXT NOT NULL,
                status TEXT NOT NULL,
                reason_code TEXT NOT NULL,
                resulting_role TEXT NOT NULL,
                block_delta INTEGER NOT NULL,
                storage_kb_delta TEXT NOT NULL
            );
            CREATE TABLE page_ui_meta (
                page_id TEXT PRIMARY KEY,
                icon TEXT NOT NULL,
                cover TEXT NOT NULL,
                is_favorite INTEGER NOT NULL,
                owner_email TEXT NOT NULL,
                status_label TEXT NOT NULL
            );
            CREATE TABLE page_blocks (
                block_id TEXT PRIMARY KEY,
                page_id TEXT NOT NULL,
                sort_order INTEGER NOT NULL,
                kind TEXT NOT NULL,
                content TEXT NOT NULL,
                checked INTEGER NOT NULL,
                props_json TEXT NOT NULL
            );
            """
        )
        conn.executemany(
            "INSERT INTO workspaces (workspace_id, plan_tier, block_count, guest_count, storage_kb, last_event_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            WORKSPACES,
        )
        conn.executemany(
            "INSERT INTO pages (page_id, workspace_id, parent_page_id, title, is_trashed, days_in_trash, "
            "is_locked, public_access, block_count, revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            PAGES,
        )
        conn.executemany(
            "INSERT INTO page_permissions (permission_id, page_id, principal, role, is_guest, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            PERMISSIONS,
        )
        conn.executemany(
            "INSERT INTO page_ui_meta (page_id, icon, cover, is_favorite, owner_email, status_label) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [(pid, *vals) for pid, vals in PAGE_UI_META.items()],
        )
        conn.executemany(
            "INSERT INTO page_blocks (block_id, page_id, sort_order, kind, content, checked, props_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(bid, pid, order, kind, content, chk, json.dumps(props)) for bid, pid, order, kind, content, chk, props in UI_BLOCKS],
        )
        conn.commit()
    finally:
        conn.close()
    return MASTER_DB_PATH


def write_training_fixture() -> Path:
    events = build_training_events()
    TRAIN_PATH.write_text(json.dumps(events, indent=2) + "\n", encoding="utf-8")
    return TRAIN_PATH


if __name__ == "__main__":
    db = seed_baseline()
    print(f"seeded baseline database: {db}")
    if "--fixture" in sys.argv:
        fixture = write_training_fixture()
        print(f"wrote training fixture: {fixture}")
