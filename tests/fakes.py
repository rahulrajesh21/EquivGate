"""Deterministic stand-ins for the AI generator, so queue/worker/API tests need no LLM."""

from __future__ import annotations

from typing import Any, Callable

from control import queue as q
from control.candidates import CandidateRegistry
from control.verification import replay_latest_candidate
from control.worker import JobContext


RULE_ID = "BULLETIN-2026-04-S4.2"

ENGINE_15D = """
import sqlite3
from decimal import Decimal, ROUND_DOWN

CENT = Decimal("0.01")

def _q(val: Decimal) -> Decimal:
    return val.quantize(CENT, rounding=ROUND_DOWN)

def adjudicate_modern_claim(claim, db_path):
    claim_id = str(claim["claim_id"])
    policy_id = str(claim["policy_id"])
    filing_lag_days = int(claim["filing_lag_days"])
    state = str(claim["state"])
    storm_tier = str(claim.get("storm_tier", "NONE"))
    items = claim.get("items", [])

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        row = cur.execute(
            "SELECT annual_limit, annual_payout_used, deductible_remaining, claims_count "
            "FROM policy_accumulators WHERE policy_id = ?",
            (policy_id,),
        ).fetchone()
        annual_limit = Decimal(str(row["annual_limit"]))
        annual_payout_used = Decimal(str(row["annual_payout_used"]))
        deductible_remaining = Decimal(str(row["deductible_remaining"]))
        claims_count = int(row["claims_count"])

        if filing_lag_days > 15:
            result = {
                "claim_id": claim_id,
                "policy_id": policy_id,
                "status": "DENIED",
                "payout_amount": "0.00",
                "deductible_applied": "0.00",
                "reason_code": "LATE_FILING_15D",
            }
            cur.execute(
                "INSERT INTO claim_ledger "
                "(claim_id, policy_id, status, payout_amount, deductible_applied, reason_code, filing_lag_days, state, storm_tier) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (claim_id, policy_id, result["status"], result["payout_amount"], result["deductible_applied"],
                 result["reason_code"], filing_lag_days, state, storm_tier),
            )
            conn.commit()
            return result

        total_acv = Decimal("0.00")
        for item in items:
            rcv = Decimal(str(item["rcv"]))
            dep_rate = Decimal(str(item["depreciation_rate"]))
            age_years = Decimal(str(item["age_years"]))
            factor = max(Decimal("0.00"), Decimal("1.00") - (dep_rate * age_years))
            total_acv += _q(rcv * factor)

        effective_deductible = deductible_remaining
        if state == "FL" and storm_tier == "H2":
            effective_deductible = _q(deductible_remaining * Decimal("0.50"))

        deductible_applied = _q(min(total_acv, effective_deductible))
        after_deductible = total_acv - deductible_applied
        remaining_cap = max(Decimal("0.00"), annual_limit - annual_payout_used)
        payout_amount = _q(min(after_deductible, remaining_cap))

        if payout_amount <= Decimal("0.00"):
            status = "DENIED"
            reason_code = "ANNUAL_CAP_EXHAUSTED" if remaining_cap <= Decimal("0.00") else "BELOW_DEDUCTIBLE"
        else:
            status = "APPROVED"
            reason_code = "APPROVED_FL_H2" if (state == "FL" and storm_tier == "H2") else "APPROVED_STANDARD"

        cur.execute(
            "UPDATE policy_accumulators "
            "SET annual_payout_used = ?, deductible_remaining = ?, claims_count = ?, last_claim_id = ? "
            "WHERE policy_id = ?",
            (f"{_q(annual_payout_used + payout_amount):.2f}",
             f"{_q(max(Decimal('0.00'), deductible_remaining - deductible_applied)):.2f}",
             claims_count + 1, claim_id, policy_id),
        )
        result = {
            "claim_id": claim_id,
            "policy_id": policy_id,
            "status": status,
            "payout_amount": f"{payout_amount:.2f}",
            "deductible_applied": f"{deductible_applied:.2f}",
            "reason_code": reason_code,
        }
        cur.execute(
            "INSERT INTO claim_ledger "
            "(claim_id, policy_id, status, payout_amount, deductible_applied, reason_code, filing_lag_days, state, storm_tier) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (claim_id, policy_id, result["status"], result["payout_amount"], result["deductible_applied"],
             result["reason_code"], filing_lag_days, state, storm_tier),
        )
        conn.commit()
        return result
    finally:
        conn.close()
"""

ENGINE_30D = ENGINE_15D.replace("if filing_lag_days > 15:", "if filing_lag_days > 30:").replace(
    '"LATE_FILING_15D"', '"LATE_FILING_30D"'
)

# A migration bug the replay must catch: payouts lose the FL H2 deductible waiver.
ENGINE_BUGGY = ENGINE_15D.replace('if state == "FL" and storm_tier == "H2":', "if False:")


def generator(loop1_code: str = ENGINE_15D, loop2_code: str = ENGINE_30D,
              before_replay: Callable[[JobContext], None] | None = None) -> dict[str, Any]:
    """Job handlers that submit fixed candidates and replay them, like the agent loop would."""

    def loop(code: str, apply_approved: bool) -> Callable[[JobContext], None]:
        def handler(ctx: JobContext) -> None:
            ctx.progress("Modernize Code", "Fake Generator")
            CandidateRegistry().submit(ctx.run_id, code, source="fake_generator")
            if before_replay:
                before_replay(ctx)
            ctx.progress("Forked Replay Verification", "Deterministic Replay Engine")
            replay_latest_candidate(ctx.run_id, apply_approved)

        return handler

    return {q.LOOP1: loop(loop1_code, False), q.LOOP2: loop(loop2_code, True)}


def certify_run(client: Any, submitter: dict[str, str], approver: dict[str, str], run_id: str | None = None) -> str:
    """Drive a run through the real API + worker path to CERTIFIED (signed certificate issued)."""
    from control.worker import Worker

    body = {"mode": "SHADOW", **({"run_id": run_id} if run_id else {})}
    res = client.post("/api/runs/start", json=body, headers=submitter)
    assert res.status_code == 200, res.text
    run_id = res.json()["run_id"]
    worker = Worker(generator())
    assert worker.run_once()
    ruling = {"run_id": run_id, "rule_id": RULE_ID, "rationale": "Bulletin 2026-04 Sec 4.2"}
    res = client.post("/api/compliance/ruling", json=ruling, headers=approver)
    assert res.status_code == 200, res.text
    assert worker.run_once()
    state = client.get(f"/api/runs/{run_id}/status", headers=submitter).json()["meta"]["state"]
    assert state == "CERTIFIED", state
    return run_id


def latest_replay(replays: list[dict[str, Any]], split: str = "train") -> dict[str, Any]:
    return [r for r in replays if r.get("split", "train") == split][-1]
