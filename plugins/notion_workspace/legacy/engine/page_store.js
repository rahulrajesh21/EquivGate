"use strict";

const { DatabaseSync } = require("node:sqlite");

function openStore(dbPath) {
  return new DatabaseSync(dbPath);
}

function loadPageContext(db, pageId, principal) {
  const page = db
    .prepare(
      "SELECT page_id, workspace_id, parent_page_id, title, is_trashed, days_in_trash, " +
        "is_locked, public_access, block_count, revision FROM pages WHERE page_id = ?"
    )
    .get(pageId);
  if (!page) {
    throw new Error(`Unknown page_id: ${pageId}`);
  }
  const workspace = db
    .prepare(
      "SELECT workspace_id, plan_tier, block_count, guest_count, storage_kb, last_event_id " +
        "FROM workspaces WHERE workspace_id = ?"
    )
    .get(page.workspace_id);
  const permId = `${pageId}:${principal}`;
  const permission = db
    .prepare(
      "SELECT permission_id, page_id, principal, role, is_guest, status " +
        "FROM page_permissions WHERE permission_id = ?"
    )
    .get(permId);
  return { page, workspace, permission };
}

function recordLedger(db, event, outcome) {
  db.prepare(
    "INSERT INTO activity_ledger (event_id, workspace_id, page_id, action, actor_role, status, " +
      "reason_code, resulting_role, block_delta, storage_kb_delta) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
  ).run(
    outcome.event_id,
    outcome.workspace_id,
    outcome.page_id,
    String(event.action),
    String(event.actor_role),
    outcome.status,
    outcome.reason_code,
    outcome.resulting_role,
    outcome.block_delta,
    outcome.storage_kb_delta
  );
}

function updateWorkspaceTotals(db, workspaceId, blockCount, guestCount, storageKb, lastEventId) {
  db.prepare(
    "UPDATE workspaces SET block_count = ?, guest_count = ?, storage_kb = ?, last_event_id = ? " +
      "WHERE workspace_id = ?"
  ).run(blockCount, guestCount, storageKb, lastEventId, workspaceId);
}

function updatePageState(db, pageId, isTrashed, daysInTrash, isLocked, publicAccess, blockCount, revision) {
  db.prepare(
    "UPDATE pages SET is_trashed = ?, days_in_trash = ?, is_locked = ?, public_access = ?, " +
      "block_count = ?, revision = ? WHERE page_id = ?"
  ).run(isTrashed, daysInTrash, isLocked, publicAccess, blockCount, revision, pageId);
}

function upsertPermission(db, permId, pageId, principal, role, isGuest, existing) {
  if (existing) {
    db.prepare(
      "UPDATE page_permissions SET role = ?, is_guest = ?, status = ? WHERE permission_id = ?"
    ).run(role, isGuest, "ACTIVE", permId);
  } else {
    db.prepare(
      "INSERT INTO page_permissions (permission_id, page_id, principal, role, is_guest, status) " +
        "VALUES (?, ?, ?, ?, ?, ?)"
    ).run(permId, pageId, principal, role, isGuest, "ACTIVE");
  }
}

module.exports = {
  openStore,
  loadPageContext,
  recordLedger,
  updateWorkspaceTotals,
  updatePageState,
  upsertPermission,
};
