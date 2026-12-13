"use strict";

function evaluateTrash(page) {
  if (Number(page.is_trashed) === 1) {
    return { allowed: false, reason: "ALREADY_IN_TRASH" };
  }
  return { allowed: true, reason: null };
}

function evaluateRestore(page, retentionDays) {
  if (Number(page.is_trashed) !== 1) {
    return { allowed: false, reason: "NOT_IN_TRASH" };
  }
  if (Number(page.days_in_trash) > Number(retentionDays)) {
    return { allowed: false, reason: `TRASH_EXPIRED_${retentionDays}D` };
  }
  return { allowed: true, reason: null };
}

module.exports = {
  evaluateTrash,
  evaluateRestore,
};
