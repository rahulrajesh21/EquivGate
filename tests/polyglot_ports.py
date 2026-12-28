"""Hand-written Python ports of the JavaScript plug-in, one module per legacy file, for the tests.

They keep each legacy file's interface under Python names (what the planner asks of a port),
so the verifier can check them module by module against the recorded legacy calls."""

from __future__ import annotations

NOTION_PORT: dict[str, str] = {
    "modern_notion/storage_math.py": '''
def round_half_even_kb(bytes):
    safe = max(0, int(bytes))
    hundredths, rem = divmod(safe, 10)
    if rem > 5 or (rem == 5 and hundredths % 2 != 0):
        hundredths += 1
    return hundredths


def format_kb(hundredths):
    whole, frac = divmod(int(hundredths), 100)
    return f"{whole}.{frac:02d}"


def parse_kb(value):
    text = str(value or "0.00").strip()
    whole, _, frac = text.partition(".")
    return int(whole) * 100 + int((frac + "00")[:2])


def add_kb(existing_str, delta_hundredths):
    return format_kb(parse_kb(existing_str) + int(delta_hundredths))
''',
    "modern_notion/permissions.py": '''
ROLE_RANK = {
    "NONE": 0,
    "VIEWER": 1,
    "COMMENTER": 2,
    "EDITOR": 3,
    "OWNER": 4,
}


def normalize_role(role):
    key = str(role or "NONE").upper()
    return key if key in ROLE_RANK else None


def effective_role(actor_role, explicit_permission):
    base = normalize_role(actor_role) or "NONE"
    explicit = (normalize_role(explicit_permission["role"]) or "NONE") if explicit_permission else "NONE"
    return explicit if ROLE_RANK[explicit] > ROLE_RANK[base] else base


def authorize_action(action, actor_role, explicit_permission, is_locked):
    role = effective_role(actor_role, explicit_permission)
    rank = ROLE_RANK[role]
    if action == "SHARE_PAGE":
        allowed = rank >= ROLE_RANK["OWNER"]
        return {"allowed": allowed, "role": role, "reason": None if allowed else "PERMISSION_DENIED"}
    if action in ("TRASH_PAGE", "RESTORE_PAGE"):
        allowed = rank >= ROLE_RANK["EDITOR"]
        return {"allowed": allowed, "role": role, "reason": None if allowed else "PERMISSION_DENIED"}
    if rank < ROLE_RANK["EDITOR"]:
        return {"allowed": False, "role": role, "reason": "PERMISSION_DENIED"}
    if int(is_locked) == 1 and rank < ROLE_RANK["OWNER"]:
        return {"allowed": False, "role": role, "reason": "PAGE_LOCKED"}
    return {"allowed": True, "role": role, "reason": None}
''',
    "modern_notion/retention.py": '''
def evaluate_trash(page):
    if int(page["is_trashed"]) == 1:
        return {"allowed": False, "reason": "ALREADY_IN_TRASH"}
    return {"allowed": True, "reason": None}


def evaluate_restore(page, retention_days):
    if int(page["is_trashed"]) != 1:
        return {"allowed": False, "reason": "NOT_IN_TRASH"}
    if int(page["days_in_trash"]) > int(retention_days):
        return {"allowed": False, "reason": f"TRASH_EXPIRED_{int(retention_days)}D"}
    return {"allowed": True, "reason": None}
''',
    "modern_notion/quota.py": '''
FREE_BLOCK_LIMIT = 1000
FREE_GUEST_LIMIT = 5


def check_block_quota(workspace, block_delta):
    if workspace["plan_tier"] == "FREE" and int(workspace["block_count"]) + int(block_delta) > FREE_BLOCK_LIMIT:
        return {"allowed": False, "reason": "FREE_BLOCK_LIMIT"}
    return {"allowed": True, "reason": None}


def check_guest_quota(workspace, is_guest, existing_permission):
    if (int(is_guest) == 1 and not existing_permission and workspace["plan_tier"] == "FREE"
            and int(workspace["guest_count"]) >= FREE_GUEST_LIMIT):
        return {"allowed": False, "reason": "FREE_GUEST_LIMIT"}
    return {"allowed": True, "reason": None}
''',
    "modern_notion/page_store.py": '''
import sqlite3


def open_store(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def load_page_context(db, page_id, principal):
    page = db.execute(
        "SELECT page_id, workspace_id, parent_page_id, title, is_trashed, days_in_trash, "
        "is_locked, public_access, block_count, revision FROM pages WHERE page_id = ?",
        (page_id,),
    ).fetchone()
    if page is None:
        raise ValueError(f"Unknown page_id: {page_id}")
    workspace = db.execute(
        "SELECT workspace_id, plan_tier, block_count, guest_count, storage_kb, last_event_id "
        "FROM workspaces WHERE workspace_id = ?",
        (page["workspace_id"],),
    ).fetchone()
    perm_id = f"{page_id}:{principal}"
    permission = db.execute(
        "SELECT permission_id, page_id, principal, role, is_guest, status "
        "FROM page_permissions WHERE permission_id = ?",
        (perm_id,),
    ).fetchone()
    return {"page": page, "workspace": workspace, "permission": permission}


def record_ledger(db, event, outcome):
    db.execute(
        "INSERT INTO activity_ledger (event_id, workspace_id, page_id, action, actor_role, status, "
        "reason_code, resulting_role, block_delta, storage_kb_delta) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            outcome["event_id"],
            outcome["workspace_id"],
            outcome["page_id"],
            str(event["action"]),
            str(event["actor_role"]),
            outcome["status"],
            outcome["reason_code"],
            outcome["resulting_role"],
            outcome["block_delta"],
            outcome["storage_kb_delta"],
        ),
    )


def update_workspace_totals(db, workspace_id, block_count, guest_count, storage_kb, last_event_id):
    db.execute(
        "UPDATE workspaces SET block_count = ?, guest_count = ?, storage_kb = ?, last_event_id = ? "
        "WHERE workspace_id = ?",
        (block_count, guest_count, storage_kb, last_event_id, workspace_id),
    )


def update_page_state(db, page_id, is_trashed, days_in_trash, is_locked, public_access, block_count, revision):
    db.execute(
        "UPDATE pages SET is_trashed = ?, days_in_trash = ?, is_locked = ?, public_access = ?, "
        "block_count = ?, revision = ? WHERE page_id = ?",
        (is_trashed, days_in_trash, is_locked, public_access, block_count, revision, page_id),
    )


def upsert_permission(db, perm_id, page_id, principal, role, is_guest, existing):
    if existing:
        db.execute(
            "UPDATE page_permissions SET role = ?, is_guest = ?, status = ? WHERE permission_id = ?",
            (role, is_guest, "ACTIVE", perm_id),
        )
    else:
        db.execute(
            "INSERT INTO page_permissions (permission_id, page_id, principal, role, is_guest, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (perm_id, page_id, principal, role, is_guest, "ACTIVE"),
        )
''',
    "modern_notion_engine.py": '''
from modern_notion.page_store import (
    load_page_context,
    open_store,
    record_ledger,
    update_page_state,
    update_workspace_totals,
    upsert_permission,
)
from modern_notion.permissions import authorize_action, normalize_role
from modern_notion.quota import check_block_quota, check_guest_quota
from modern_notion.retention import evaluate_restore, evaluate_trash
from modern_notion.storage_math import add_kb, format_kb, round_half_even_kb

TRASH_RETENTION_DAYS = 15
VALID_ACTIONS = {"CREATE_BLOCK", "UPDATE_PAGE", "SHARE_PAGE", "TRASH_PAGE", "RESTORE_PAGE"}


def _reject_outcome(db, event, workspace_id, page_id, role, reason_code):
    outcome = {
        "event_id": str(event["event_id"]),
        "workspace_id": workspace_id,
        "page_id": page_id,
        "status": "REJECTED",
        "reason_code": reason_code,
        "resulting_role": role,
        "block_delta": 0,
        "storage_kb_delta": "0.00",
    }
    record_ledger(db, event, outcome)
    db.commit()
    return outcome


def execute_modern_notion_action(event, db_path, trash_retention_days=TRASH_RETENTION_DAYS):
    retention_days = int(trash_retention_days)
    event_id = str(event["event_id"])
    page_id = str(event["page_id"])
    action = str(event["action"])
    actor_role = str(event.get("actor_role") or "VIEWER")
    principal = str(event.get("principal") or "member@acme.io")

    db = open_store(db_path)
    try:
        ctx = load_page_context(db, page_id, principal)
        page, workspace, permission = ctx["page"], ctx["workspace"], ctx["permission"]
        workspace_id = workspace["workspace_id"]

        if action not in VALID_ACTIONS:
            return _reject_outcome(db, event, workspace_id, page_id, actor_role, "INVALID_ACTION")

        auth = authorize_action(action, actor_role, permission, page["is_locked"])
        if not auth["allowed"]:
            return _reject_outcome(db, event, workspace_id, page_id, auth["role"], auth["reason"])

        if action == "TRASH_PAGE":
            check = evaluate_trash(page)
            if not check["allowed"]:
                return _reject_outcome(db, event, workspace_id, page_id, auth["role"], check["reason"])
            update_page_state(
                db, page_id, 1, 0, page["is_locked"], page["public_access"],
                page["block_count"], int(page["revision"]) + 1,
            )
            outcome = {
                "event_id": event_id, "workspace_id": workspace_id, "page_id": page_id,
                "status": "APPLIED", "reason_code": "MOVED_TO_TRASH",
                "resulting_role": auth["role"], "block_delta": 0, "storage_kb_delta": "0.00",
            }
            record_ledger(db, event, outcome)
            db.commit()
            return outcome

        if action == "RESTORE_PAGE":
            check = evaluate_restore(page, retention_days)
            if not check["allowed"]:
                return _reject_outcome(db, event, workspace_id, page_id, auth["role"], check["reason"])
            update_page_state(
                db, page_id, 0, 0, page["is_locked"], page["public_access"],
                page["block_count"], int(page["revision"]) + 1,
            )
            outcome = {
                "event_id": event_id, "workspace_id": workspace_id, "page_id": page_id,
                "status": "APPLIED", "reason_code": "RESTORED",
                "resulting_role": auth["role"], "block_delta": 0, "storage_kb_delta": "0.00",
            }
            record_ledger(db, event, outcome)
            db.commit()
            return outcome

        if int(page["is_trashed"]) == 1:
            return _reject_outcome(db, event, workspace_id, page_id, auth["role"], "PAGE_IN_TRASH")

        if action == "SHARE_PAGE":
            target_role = normalize_role(event.get("target_role"))
            target_principal = str(event.get("target_principal") or "").strip()
            if not target_role or target_role == "NONE" or not target_principal:
                return _reject_outcome(db, event, workspace_id, page_id, auth["role"], "INVALID_EVENT")
            is_guest = 1 if event.get("is_guest") else 0
            perm_id = f"{page_id}:{target_principal}"
            existing = db.execute(
                "SELECT permission_id, is_guest FROM page_permissions WHERE permission_id = ?",
                (perm_id,),
            ).fetchone()
            guest_check = check_guest_quota(workspace, is_guest, existing)
            if not guest_check["allowed"]:
                return _reject_outcome(db, event, workspace_id, page_id, auth["role"], guest_check["reason"])
            upsert_permission(db, perm_id, page_id, target_principal, target_role, is_guest, existing)
            new_guests = int(workspace["guest_count"]) + (1 if not existing and is_guest == 1 else 0)
            next_public = (1 if event["public_access"] else 0) if "public_access" in event else page["public_access"]
            update_page_state(
                db, page_id, page["is_trashed"], page["days_in_trash"], page["is_locked"],
                next_public, page["block_count"], int(page["revision"]) + 1,
            )
            update_workspace_totals(
                db, workspace_id, workspace["block_count"], new_guests, workspace["storage_kb"], event_id,
            )
            outcome = {
                "event_id": event_id, "workspace_id": workspace_id, "page_id": page_id,
                "status": "APPLIED", "reason_code": "SHARE_UPDATED",
                "resulting_role": auth["role"], "block_delta": 0, "storage_kb_delta": "0.00",
            }
            record_ledger(db, event, outcome)
            db.commit()
            return outcome

        block_delta = int(event.get("block_delta") or 0)
        content_bytes = int(event.get("content_bytes") or 0)
        if action == "CREATE_BLOCK":
            if block_delta <= 0 or content_bytes < 0:
                return _reject_outcome(db, event, workspace_id, page_id, auth["role"], "INVALID_EVENT")
            quota = check_block_quota(workspace, block_delta)
            if not quota["allowed"]:
                return _reject_outcome(db, event, workspace_id, page_id, auth["role"], quota["reason"])
            kb_hundredths = round_half_even_kb(content_bytes)
            kb_delta_str = format_kb(kb_hundredths)
            update_page_state(
                db, page_id, page["is_trashed"], page["days_in_trash"], page["is_locked"],
                page["public_access"], int(page["block_count"]) + block_delta, int(page["revision"]) + 1,
            )
            update_workspace_totals(
                db, workspace_id, int(workspace["block_count"]) + block_delta,
                workspace["guest_count"], add_kb(workspace["storage_kb"], kb_hundredths), event_id,
            )
            outcome = {
                "event_id": event_id, "workspace_id": workspace_id, "page_id": page_id,
                "status": "APPLIED", "reason_code": "BLOCK_CREATED",
                "resulting_role": auth["role"], "block_delta": block_delta, "storage_kb_delta": kb_delta_str,
            }
            record_ledger(db, event, outcome)
            db.commit()
            return outcome

        # UPDATE_PAGE
        if content_bytes < 0:
            return _reject_outcome(db, event, workspace_id, page_id, auth["role"], "INVALID_EVENT")
        kb_hundredths = round_half_even_kb(content_bytes)
        kb_delta_str = format_kb(kb_hundredths)
        next_locked = (1 if event["lock_page"] else 0) if "lock_page" in event else page["is_locked"]
        update_page_state(
            db, page_id, page["is_trashed"], page["days_in_trash"], next_locked,
            page["public_access"], page["block_count"], int(page["revision"]) + 1,
        )
        update_workspace_totals(
            db, workspace_id, workspace["block_count"], workspace["guest_count"],
            add_kb(workspace["storage_kb"], kb_hundredths), event_id,
        )
        outcome = {
            "event_id": event_id, "workspace_id": workspace_id, "page_id": page_id,
            "status": "APPLIED", "reason_code": "PAGE_UPDATED",
            "resulting_role": auth["role"], "block_delta": 0, "storage_kb_delta": kb_delta_str,
        }
        record_ledger(db, event, outcome)
        db.commit()
        return outcome
    finally:
        db.close()
''',
}
NOTION_PORT["modern_notion_app.py"] = '''
"""The workspace web app on the Python engine: serves the unchanged frontend (web/) and its JSON API."""
import json
import os
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from modern_notion_engine import execute_modern_notion_action

WEB_DIR = Path(__file__).resolve().parent / "web"
DEFAULT_DB = Path.cwd() / "data" / "notion_master.db"
MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
}


def _truthy(value):
    return value not in (None, False, 0, "") and value == value


def _number(value):
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else value
    number = float(str(value).strip() or 0)
    return int(number) if number.is_integer() else number


def _json(status, data):
    return status, "application/json; charset=utf-8", json.dumps(
        data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _now_ms():
    return int(time.time() * 1000)


def load_snapshot(db_path):
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    try:
        def rows(sql):
            return [dict(r) for r in db.execute(sql).fetchall()]
        return {
            "workspaces": rows("SELECT * FROM workspaces ORDER BY workspace_id"),
            "pages": rows("SELECT p.*, m.icon, m.cover, m.is_favorite, m.owner_email, m.status_label "
                          "FROM pages p LEFT JOIN page_ui_meta m ON p.page_id = m.page_id ORDER BY p.page_id"),
            "blocks": rows("SELECT * FROM page_blocks ORDER BY page_id, sort_order, block_id"),
            "permissions": rows("SELECT * FROM page_permissions ORDER BY page_id, permission_id"),
            "events": rows("SELECT * FROM activity_ledger ORDER BY rowid DESC LIMIT 30"),
        }
    finally:
        db.close()


def _read_body(body):
    raw = body.decode("utf-8") if body else ""
    return json.loads(raw) if raw else {}


def _action(body, db_path):
    event_id = body.get("event_id") or f"WEB-{_now_ms()}"
    retention_days = _number(body.get("trash_retention_days") or 15)
    event = {
        "event_id": event_id,
        "page_id": body.get("page_id"),
        "action": body.get("action"),
        "actor_role": body.get("actor_role") or "OWNER",
        "principal": body.get("principal") or "owner@acme.io",
        "block_delta": body.get("block_delta"),
        "content_bytes": body.get("content_bytes"),
        "target_principal": body.get("target_principal"),
        "target_role": body.get("target_role"),
        "is_guest": body.get("is_guest"),
        "public_access": body.get("public_access"),
        "lock_page": body.get("lock_page"),
    }
    outcome = execute_modern_notion_action(event, db_path, trash_retention_days=retention_days)
    if outcome["status"] == "APPLIED":
        db = sqlite3.connect(db_path)
        try:
            if body.get("action") == "CREATE_BLOCK" and _truthy(body.get("block")):
                b = body["block"]
                db.execute(
                    "INSERT INTO page_blocks (block_id, page_id, sort_order, kind, content, checked, props_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (b.get("block_id") or f"BLK-{_now_ms()}", body.get("page_id"),
                     _number(b.get("sort_order") or 999), str(b.get("kind") or "paragraph"),
                     str(b.get("content") or ""), 1 if _truthy(b.get("checked")) else 0,
                     json.dumps(b.get("props") or {}, separators=(",", ":"), ensure_ascii=False)),
                )
            elif body.get("action") == "UPDATE_PAGE":
                if isinstance(body.get("title"), str):
                    db.execute("UPDATE pages SET title = ? WHERE page_id = ?", (body["title"], body.get("page_id")))
                if _truthy(body.get("ui_meta")):
                    m = body["ui_meta"]
                    db.execute(
                        "UPDATE page_ui_meta SET icon = COALESCE(?, icon), cover = COALESCE(?, cover), "
                        "is_favorite = COALESCE(?, is_favorite) WHERE page_id = ?",
                        (m.get("icon"), m.get("cover"), m.get("is_favorite"), body.get("page_id")),
                    )
                if _truthy(body.get("update_block")):
                    u = body["update_block"]
                    db.execute(
                        "UPDATE page_blocks SET kind = COALESCE(?, kind), content = COALESCE(?, content), "
                        "checked = COALESCE(?, checked), props_json = COALESCE(?, props_json) WHERE block_id = ?",
                        (u.get("kind"), u.get("content"),
                         None if "checked" not in u else (1 if _truthy(u["checked"]) else 0),
                         json.dumps(u["props"], separators=(",", ":"), ensure_ascii=False)
                         if _truthy(u.get("props")) else None,
                         u.get("block_id")),
                    )
            db.commit()
        finally:
            db.close()
    return _json(200, {"outcome": outcome, "snapshot": load_snapshot(db_path)})


def _create_page(body, db_path):
    page_id = f"PG-{str(_now_ms())[-5:]}"
    db = sqlite3.connect(db_path)
    try:
        db.execute(
            "INSERT INTO pages (page_id, workspace_id, parent_page_id, title, is_trashed, days_in_trash, "
            "is_locked, public_access, block_count, revision) VALUES (?, ?, ?, ?, 0, 0, 0, 0, 1, 1)",
            (page_id, body.get("workspace_id") or "WS-101", body.get("parent_page_id") or "",
             body.get("title") or "Untitled"),
        )
        db.execute(
            "INSERT INTO page_ui_meta (page_id, icon, cover, is_favorite, owner_email, status_label) "
            "VALUES (?, ?, ?, 0, ?, ?)",
            (page_id, body.get("icon") or "\U0001f4c4", body.get("cover") or "gradient-amber",
             body.get("owner_email") or "owner@acme.io", "Draft"),
        )
        db.execute(
            "INSERT INTO page_blocks (block_id, page_id, sort_order, kind, content, checked, props_json) "
            "VALUES (?, ?, 1, 'paragraph', '', 0, '{}')",
            (f"BLK-{_now_ms()}", page_id),
        )
        db.commit()
    finally:
        db.close()
    return _json(200, {"page_id": page_id, "snapshot": load_snapshot(db_path)})


def handle_request(method, path, body, db_path, web_dir):
    pathname = urlsplit(path).path
    try:
        if method == "GET" and pathname == "/api/workspace":
            return _json(200, load_snapshot(db_path))
        if method == "POST" and pathname == "/api/action":
            return _action(_read_body(body), db_path)
        if method == "POST" and pathname == "/api/pages/create":
            return _create_page(_read_body(body), db_path)
        if method == "GET":
            web = Path(web_dir).resolve()
            rel = "index.html" if pathname == "/" else pathname.lstrip("/")
            target = (web / rel).resolve()
            if not str(target).startswith(str(web) + os.sep) or not target.is_file():
                return 404, "", b"Not found"
            return 200, MIME.get(target.suffix, "application/octet-stream"), target.read_bytes()
        return 405, "", b"Method not allowed"
    except Exception as exc:
        return _json(500, {"error": str(exc)})


def serve(port=4101, db_path=None, web_dir=None):
    port = int(os.environ.get("NOTION_PORT", port))
    db_path = str(Path(db_path or os.environ.get("NOTION_DB_PATH") or DEFAULT_DB).resolve())
    web_dir = str(web_dir or WEB_DIR)

    class Handler(BaseHTTPRequestHandler):
        def _handle(self):
            length = int(self.headers.get("Content-Length") or 0)
            status, content_type, payload = handle_request(
                self.command, self.path, self.rfile.read(length) if length else b"", db_path, web_dir)
            self.send_response(status)
            if content_type:
                self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _handle

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Python workspace web app running at http://127.0.0.1:{port} (DB: {db_path})")
    server.serve_forever()


if __name__ == "__main__":
    serve()
'''
NOTION_PORT = {path: source.lstrip("\n") for path, source in NOTION_PORT.items()}
