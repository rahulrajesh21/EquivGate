"use strict";

const FREE_BLOCK_LIMIT = 1000;
const FREE_GUEST_LIMIT = 5;

function checkBlockQuota(workspace, blockDelta) {
  if (
    workspace.plan_tier === "FREE" &&
    Number(workspace.block_count) + Number(blockDelta) > FREE_BLOCK_LIMIT
  ) {
    return { allowed: false, reason: "FREE_BLOCK_LIMIT" };
  }
  return { allowed: true, reason: null };
}

function checkGuestQuota(workspace, isGuest, existingPermission) {
  if (
    Number(isGuest) === 1 &&
    !existingPermission &&
    workspace.plan_tier === "FREE" &&
    Number(workspace.guest_count) >= FREE_GUEST_LIMIT
  ) {
    return { allowed: false, reason: "FREE_GUEST_LIMIT" };
  }
  return { allowed: true, reason: null };
}

module.exports = {
  FREE_BLOCK_LIMIT,
  FREE_GUEST_LIMIT,
  checkBlockQuota,
  checkGuestQuota,
};
