"use strict";

const { authorizeAction, normalizeRole } = require("./permissions");
const { evaluateRestore, evaluateTrash } = require("./retention");
const { checkBlockQuota, checkGuestQuota } = require("./quota");
const { addKb, formatKb, roundHalfEvenKb } = require("./storage_math");
const {
  openStore,
  loadPageContext,
  recordLedger,
  updateWorkspaceTotals,
  updatePageState,
  upsertPermission,
} = require("./page_store");

const VALID_ACTIONS = new Set([
  "CREATE_BLOCK",
  "UPDATE_PAGE",
  "SHARE_PAGE",
  "TRASH_PAGE",
  "RESTORE_PAGE",
]);

function rejectOutcome(db, event, workspaceId, pageId, role, reasonCode) {
  const outcome = {
    event_id: String(event.event_id),
    workspace_id: workspaceId,
    page_id: pageId,
    status: "REJECTED",
    reason_code: reasonCode,
    resulting_role: role,
    block_delta: 0,
    storage_kb_delta: "0.00",
  };
  recordLedger(db, event, outcome);
  return outcome;
}

function executeNotionAction(event, dbPath, params = {}) {
  const eventId = String(event.event_id);
  const pageId = String(event.page_id);
  const action = String(event.action);
  const actorRole = String(event.actor_role || "VIEWER");
  const principal = String(event.principal || "member@acme.io");
  const retentionDays = Number(
    params && Object.prototype.hasOwnProperty.call(params, "trash_retention_days")
      ? params.trash_retention_days
      : 15
  );

  const db = openStore(dbPath);
  try {
    const { page, workspace, permission } = loadPageContext(db, pageId, principal);
    const workspaceId = workspace.workspace_id;

    if (!VALID_ACTIONS.has(action)) {
      return rejectOutcome(db, event, workspaceId, pageId, actorRole, "INVALID_ACTION");
    }

    const auth = authorizeAction(action, actorRole, permission, page.is_locked);
    if (!auth.allowed) {
      return rejectOutcome(db, event, workspaceId, pageId, auth.role, auth.reason);
    }

    if (action === "TRASH_PAGE") {
      const check = evaluateTrash(page);
      if (!check.allowed) {
        return rejectOutcome(db, event, workspaceId, pageId, auth.role, check.reason);
      }
      updatePageState(
        db,
        pageId,
        1,
        0,
        page.is_locked,
        page.public_access,
        page.block_count,
        Number(page.revision) + 1
      );
      const outcome = {
        event_id: eventId,
        workspace_id: workspaceId,
        page_id: pageId,
        status: "APPLIED",
        reason_code: "MOVED_TO_TRASH",
        resulting_role: auth.role,
        block_delta: 0,
        storage_kb_delta: "0.00",
      };
      recordLedger(db, event, outcome);
      return outcome;
    }

    if (action === "RESTORE_PAGE") {
      const check = evaluateRestore(page, retentionDays);
      if (!check.allowed) {
        return rejectOutcome(db, event, workspaceId, pageId, auth.role, check.reason);
      }
      updatePageState(
        db,
        pageId,
        0,
        0,
        page.is_locked,
        page.public_access,
        page.block_count,
        Number(page.revision) + 1
      );
      const outcome = {
        event_id: eventId,
        workspace_id: workspaceId,
        page_id: pageId,
        status: "APPLIED",
        reason_code: "RESTORED",
        resulting_role: auth.role,
        block_delta: 0,
        storage_kb_delta: "0.00",
      };
      recordLedger(db, event, outcome);
      return outcome;
    }

    if (Number(page.is_trashed) === 1) {
      return rejectOutcome(db, event, workspaceId, pageId, auth.role, "PAGE_IN_TRASH");
    }

    if (action === "SHARE_PAGE") {
      const targetRole = normalizeRole(event.target_role);
      const targetPrincipal = String(event.target_principal || "").trim();
      if (!targetRole || targetRole === "NONE" || !targetPrincipal) {
        return rejectOutcome(db, event, workspaceId, pageId, auth.role, "INVALID_EVENT");
      }
      const isGuest = Number(event.is_guest ? 1 : 0);
      const targetPermId = `${pageId}:${targetPrincipal}`;
      const existing = db
        .prepare("SELECT permission_id, is_guest FROM page_permissions WHERE permission_id = ?")
        .get(targetPermId);
      const guestCheck = checkGuestQuota(workspace, isGuest, existing);
      if (!guestCheck.allowed) {
        return rejectOutcome(db, event, workspaceId, pageId, auth.role, guestCheck.reason);
      }
      upsertPermission(db, targetPermId, pageId, targetPrincipal, targetRole, isGuest, existing);
      const newGuests = Number(workspace.guest_count) + (!existing && isGuest === 1 ? 1 : 0);
      const nextPublic = Object.prototype.hasOwnProperty.call(event, "public_access")
        ? (event.public_access ? 1 : 0)
        : page.public_access;
      updatePageState(
        db,
        pageId,
        page.is_trashed,
        page.days_in_trash,
        page.is_locked,
        nextPublic,
        page.block_count,
        Number(page.revision) + 1
      );
      updateWorkspaceTotals(db, workspaceId, workspace.block_count, newGuests, workspace.storage_kb, eventId);
      const outcome = {
        event_id: eventId,
        workspace_id: workspaceId,
        page_id: pageId,
        status: "APPLIED",
        reason_code: "SHARE_UPDATED",
        resulting_role: auth.role,
        block_delta: 0,
        storage_kb_delta: "0.00",
      };
      recordLedger(db, event, outcome);
      return outcome;
    }

    const blockDelta = Number(event.block_delta || 0);
    const contentBytes = Number(event.content_bytes || 0);
    if (action === "CREATE_BLOCK") {
      if (blockDelta <= 0 || contentBytes < 0) {
        return rejectOutcome(db, event, workspaceId, pageId, auth.role, "INVALID_EVENT");
      }
      const quota = checkBlockQuota(workspace, blockDelta);
      if (!quota.allowed) {
        return rejectOutcome(db, event, workspaceId, pageId, auth.role, quota.reason);
      }
      const kbHundredths = roundHalfEvenKb(contentBytes);
      const kbDeltaStr = formatKb(kbHundredths);
      updatePageState(
        db,
        pageId,
        page.is_trashed,
        page.days_in_trash,
        page.is_locked,
        page.public_access,
        Number(page.block_count) + blockDelta,
        Number(page.revision) + 1
      );
      updateWorkspaceTotals(
        db,
        workspaceId,
        Number(workspace.block_count) + blockDelta,
        workspace.guest_count,
        addKb(workspace.storage_kb, kbHundredths),
        eventId
      );
      const outcome = {
        event_id: eventId,
        workspace_id: workspaceId,
        page_id: pageId,
        status: "APPLIED",
        reason_code: "BLOCK_CREATED",
        resulting_role: auth.role,
        block_delta: blockDelta,
        storage_kb_delta: kbDeltaStr,
      };
      recordLedger(db, event, outcome);
      return outcome;
    }

    // UPDATE_PAGE
    if (contentBytes < 0) {
      return rejectOutcome(db, event, workspaceId, pageId, auth.role, "INVALID_EVENT");
    }
    const kbHundredths = roundHalfEvenKb(contentBytes);
    const kbDeltaStr = formatKb(kbHundredths);
    const nextLocked = Object.prototype.hasOwnProperty.call(event, "lock_page")
      ? (event.lock_page ? 1 : 0)
      : page.is_locked;
    updatePageState(
      db,
      pageId,
      page.is_trashed,
      page.days_in_trash,
      nextLocked,
      page.public_access,
      page.block_count,
      Number(page.revision) + 1
    );
    updateWorkspaceTotals(
      db,
      workspaceId,
      workspace.block_count,
      workspace.guest_count,
      addKb(workspace.storage_kb, kbHundredths),
      eventId
    );
    const outcome = {
      event_id: eventId,
      workspace_id: workspaceId,
      page_id: pageId,
      status: "APPLIED",
      reason_code: "PAGE_UPDATED",
      resulting_role: auth.role,
      block_delta: 0,
      storage_kb_delta: kbDeltaStr,
    };
    recordLedger(db, event, outcome);
    return outcome;
  } finally {
    db.close();
  }
}

module.exports = {
  executeNotionAction,
};
