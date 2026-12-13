# Workspace Data Retention & Access Policy 2026-11 (sample)

*A fictional workspace governance policy written for the EquivGate Notion workspace migration example.*

## Section 1 — Scope
This policy governs collaborative workspace page edits, block creation, guest sharing, and trash recovery operations occurring on or after **November 1, 2026**.

## Section 3 — Trash Recovery Retention Window
1. Workspace members must extend the trash recovery retention window for deleted pages from **15 days** (`TRASH_EXPIRED_15D`) to **30 days** (`TRASH_EXPIRED_30D`).
2. `RESTORE_PAGE` requests for pages trashed more than 15 days and up to 30 days (`15 < days_in_trash <= 30`) must no longer fail with `TRASH_EXPIRED_15D` and shall restore the page under `APPLIED` / `RESTORED`, resetting `is_trashed = 0`, `days_in_trash = 0`, and incrementing `revision`.
3. `RESTORE_PAGE` requests where `days_in_trash > 30` remain rejected, returning reason code `TRASH_EXPIRED_30D` instead of `TRASH_EXPIRED_15D`.
4. Subsequent edits or `CREATE_BLOCK` actions against a restored page must succeed cleanly using the restored page state, subject to workspace `FREE_BLOCK_LIMIT` (`1000` blocks) and `FREE_GUEST_LIMIT` (`5` guests) quotas and role/lock authorization.
