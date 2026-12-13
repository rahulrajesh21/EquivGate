"use strict";

const ROLE_RANK = {
  NONE: 0,
  VIEWER: 1,
  COMMENTER: 2,
  EDITOR: 3,
  OWNER: 4,
};

function normalizeRole(role) {
  const key = String(role || "NONE").toUpperCase();
  return Object.prototype.hasOwnProperty.call(ROLE_RANK, key) ? key : null;
}

function effectiveRole(actorRole, explicitPermission) {
  const base = normalizeRole(actorRole) || "NONE";
  const explicit = explicitPermission ? normalizeRole(explicitPermission.role) || "NONE" : "NONE";
  return ROLE_RANK[explicit] > ROLE_RANK[base] ? explicit : base;
}

function authorizeAction(action, actorRole, explicitPermission, isLocked) {
  const role = effectiveRole(actorRole, explicitPermission);
  const rank = ROLE_RANK[role];

  if (action === "SHARE_PAGE") {
    return rank >= ROLE_RANK.OWNER
      ? { allowed: true, role, reason: null }
      : { allowed: false, role, reason: "PERMISSION_DENIED" };
  }
  if (action === "TRASH_PAGE" || action === "RESTORE_PAGE") {
    return rank >= ROLE_RANK.EDITOR
      ? { allowed: true, role, reason: null }
      : { allowed: false, role, reason: "PERMISSION_DENIED" };
  }
  if (rank < ROLE_RANK.EDITOR) {
    return { allowed: false, role, reason: "PERMISSION_DENIED" };
  }
  if (Number(isLocked) === 1 && rank < ROLE_RANK.OWNER) {
    return { allowed: false, role, reason: "PAGE_LOCKED" };
  }
  return { allowed: true, role, reason: null };
}

module.exports = {
  ROLE_RANK,
  normalizeRole,
  effectiveRole,
  authorizeAction,
};
