"""Hand-written Python ports of the Java and JavaScript plug-ins, one module per legacy file, for swarm tests.

They keep each legacy file's interface under Python names (what the swarm's planner asks of a worker),
so the verifier can check them module by module against the recorded legacy calls."""

from __future__ import annotations

LOAN_PORT: dict[str, str] = {
    "modern_loans/money.py": '''
from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal("0.00")


def format(value):
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
''',
    "modern_loans/screening.py": '''
from modern_loans.money import ZERO

DEFAULT_MIN_CREDIT_SCORE = 680
MAX_TERM_MONTHS = 120


def decline_reason(requested_principal, term_months, annual_revenue, credit_score, min_credit_score):
    if (requested_principal <= ZERO or term_months <= 0 or term_months > MAX_TERM_MONTHS
            or annual_revenue <= ZERO):
        return "INVALID_APPLICATION"
    if credit_score < min_credit_score:
        return f"BELOW_FLOOR_{min_credit_score}"
    return None
''',
    "modern_loans/capacity.py": '''
from decimal import ROUND_DOWN, Decimal

from modern_loans.money import ZERO

REVENUE_CAP_RATE = Decimal("0.40")


def line_remaining(credit_limit, principal_outstanding):
    return max(credit_limit - principal_outstanding, ZERO)


def approved_principal(requested_principal, annual_revenue, line_remaining):
    revenue_cap = (annual_revenue * REVENUE_CAP_RATE).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    return min(requested_principal, revenue_cap, line_remaining).quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def decline_reason(line_remaining):
    return "CREDIT_LINE_EXHAUSTED" if line_remaining <= ZERO else "REVENUE_CAP_EXCEEDED"
''',
    "modern_loans/pricing.py": '''
from decimal import ROUND_HALF_EVEN, Decimal

SECURED_FEE_RATE = Decimal("0.015")
UNSECURED_FEE_RATE = Decimal("0.0225")


def apr_bps(credit_score, term_months, collateral_tier):
    if credit_score >= 760:
        base = 650
    elif credit_score >= 720:
        base = 775
    elif credit_score >= 680:
        base = 925
    else:
        base = 1150
    if term_months > 36:
        base += 75
    if collateral_tier == "SECURED":
        base -= 50
    return max(500, base)


def origination_fee(approved_principal, collateral_tier):
    rate = SECURED_FEE_RATE if collateral_tier == "SECURED" else UNSECURED_FEE_RATE
    return (approved_principal * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)


def approval_reason(credit_score):
    return "APPROVED_PRIME" if credit_score >= 760 else "APPROVED_STANDARD"
''',
    "modern_loans/amortization.py": '''
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal

from modern_loans.money import ZERO


def monthly_rate(apr_bps):
    return (Decimal(apr_bps) / Decimal("120000")).quantize(Decimal("1E-10"), rounding=ROUND_HALF_EVEN)


def compounding_factor(monthly_rate, term_months):
    one_plus_r = Decimal(1) + monthly_rate
    factor = Decimal(1)
    for _ in range(term_months):
        factor = (factor * one_plus_r).quantize(Decimal("1E-12"), rounding=ROUND_HALF_EVEN)
    return factor


def monthly_payment(principal, monthly_rate, factor):
    return (principal * monthly_rate * factor / (factor - 1)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def total_interest(monthly_payment, term_months, principal):
    return max(monthly_payment * term_months - principal, ZERO).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
''',
    "modern_loans/ledger.py": '''
from decimal import Decimal

from modern_loans.money import format


def load_account(db, account_id):
    row = db.execute("SELECT credit_limit, principal_outstanding, ytd_fees_paid, loans_count "
                     "FROM borrower_accounts WHERE account_id = ?", (account_id,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown account_id: {account_id}")
    return dict(zip(("credit_limit", "principal_outstanding", "ytd_fees_paid", "loans_count"), row))


def update_account(db, account_id, loan_id, account, approved_principal, origination_fee):
    db.execute("UPDATE borrower_accounts SET principal_outstanding = ?, ytd_fees_paid = ?, loans_count = ?, "
               "last_loan_id = ? WHERE account_id = ?",
               (format(Decimal(str(account["principal_outstanding"])) + approved_principal),
                format(Decimal(str(account["ytd_fees_paid"])) + origination_fee),
                int(account["loans_count"]) + 1, loan_id, account_id))


def build_result(loan_id, account_id, status, reason_code, approved_principal, apr_bps, origination_fee,
                 monthly_payment, total_interest):
    return {"loan_id": loan_id, "account_id": account_id, "status": status, "reason_code": reason_code,
            "approved_principal": approved_principal, "apr_bps": apr_bps, "origination_fee": origination_fee,
            "monthly_payment": monthly_payment, "total_interest": total_interest}


def record_decline(db, loan_id, account_id, origination_date, credit_score, collateral_tier, reason_code):
    result = build_result(loan_id, account_id, "DECLINED", reason_code, "0.00", 0, "0.00", "0.00", "0.00")
    insert_ledger(db, result, origination_date, credit_score, collateral_tier)
    return result


def insert_ledger(db, result, origination_date, credit_score, collateral_tier):
    db.execute("INSERT INTO loan_ledger (loan_id, account_id, origination_date, status, reason_code, "
               "approved_principal, apr_bps, origination_fee, monthly_payment, total_interest, credit_score, "
               "collateral_tier) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (result["loan_id"], result["account_id"], origination_date, result["status"], result["reason_code"],
                result["approved_principal"], result["apr_bps"], result["origination_fee"],
                result["monthly_payment"], result["total_interest"], credit_score, collateral_tier))
''',
    "modern_loan_engine.py": '''
import sqlite3
from decimal import Decimal

from modern_loans import amortization, capacity, ledger, pricing, screening
from modern_loans.money import ZERO, format

MIN_CREDIT_SCORE = 680


def adjudicate_modern_loan(loan, db_path):
    loan_id, account_id = str(loan["loan_id"]), str(loan["account_id"])
    origination_date = str(loan["origination_date"])
    requested = Decimal(str(loan["requested_principal"]))
    term_months, credit_score = int(loan["term_months"]), int(loan["credit_score"])
    annual_revenue = Decimal(str(loan["annual_revenue"]))
    tier = str(loan["collateral_tier"])
    db = sqlite3.connect(db_path)
    try:
        account = ledger.load_account(db, account_id)
        screened = screening.decline_reason(requested, term_months, annual_revenue, credit_score, MIN_CREDIT_SCORE)
        if screened is not None:
            result = ledger.record_decline(db, loan_id, account_id, origination_date, credit_score, tier, screened)
            db.commit()
            return result
        remaining = capacity.line_remaining(Decimal(str(account["credit_limit"])),
                                            Decimal(str(account["principal_outstanding"])))
        approved = capacity.approved_principal(requested, annual_revenue, remaining)
        if approved <= ZERO:
            result = ledger.record_decline(db, loan_id, account_id, origination_date, credit_score, tier,
                                           capacity.decline_reason(remaining))
            db.commit()
            return result
        apr = pricing.apr_bps(credit_score, term_months, tier)
        fee = pricing.origination_fee(approved, tier)
        rate = amortization.monthly_rate(apr)
        factor = amortization.compounding_factor(rate, term_months)
        payment = amortization.monthly_payment(approved, rate, factor)
        interest = amortization.total_interest(payment, term_months, approved)
        ledger.update_account(db, account_id, loan_id, account, approved, fee)
        result = ledger.build_result(loan_id, account_id, "APPROVED", pricing.approval_reason(credit_score),
                                     format(approved), apr, format(fee), format(payment), format(interest))
        ledger.insert_ledger(db, result, origination_date, credit_score, tier)
        db.commit()
        return result
    finally:
        db.close()
''',
}
LOAN_PORT = {path: source.lstrip("\n") for path, source in LOAN_PORT.items()}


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


def execute_modern_notion_action(event, db_path):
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
            check = evaluate_restore(page, TRASH_RETENTION_DAYS)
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
NOTION_PORT = {path: source.lstrip("\n") for path, source in NOTION_PORT.items()}
