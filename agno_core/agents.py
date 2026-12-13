"""Four specialist Agno 3.3 agents enforcing separation of duties."""

from __future__ import annotations

import os
from pathlib import Path

from agno.agent import Agent
from agno.db.sqlite import SqliteDb
from agno.models.openai import OpenAIChat

from agno_core.tools import (
    inspect_legacy_db_schema,
    read_legacy_files,
    read_modern_module,
    read_regulatory_bulletin,
    write_modern_module,
)


ROOT_DIR = Path(__file__).resolve().parent.parent
AGNO_RUNTIME_DB = ROOT_DIR / "data" / "agno_runtime.db"
AGNO_RUNTIME_DB.parent.mkdir(parents=True, exist_ok=True)


def get_runtime_db() -> SqliteDb:
    """Return the shared SqliteDb backing Agno runtime, sessions, and learning."""
    return SqliteDb(db_file=str(AGNO_RUNTIME_DB))


def get_tokenharbor_model() -> OpenAIChat:
    """Configure OpenAIChat against TokenHarbour's OpenAI-compatible endpoint."""
    base_url = (
        os.getenv("TOKENHARBOR_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or "https://tokenharbor.ai/v1"
    )
    api_key = os.getenv("TOKENHARBOR_API_KEY") or os.getenv("OPENAI_API_KEY") or "thk_placeholder"
    model_id = os.getenv("MODEL_ID") or "gpt-5.4-mini"
    return OpenAIChat(id=model_id, api_key=api_key, base_url=base_url, timeout=90.0, max_retries=1)


def build_agents(db: SqliteDb | None = None) -> dict[str, Agent]:
    """Instantiate the four specialist EquivGate agents."""
    shared_db = db or get_runtime_db()
    model = get_tokenharbor_model()

    legacy_archaeologist = Agent(
        id="legacy-archaeologist",
        name="Legacy Archaeologist",
        role="Inspects legacy Python modules and SQLite schema read-only",
        model=model,
        db=shared_db,
        tools=[read_legacy_files, inspect_legacy_db_schema],
        instructions=[
            "Read the legacy Python files and SQLite schema using your tools.",
            "Document every business rule: per-item ROUND_DOWN depreciation, FL H2 50% hurricane deductible waiver, "
            "annual payout caps, 15-day filing cutoff, and exact SQLite updates to policy_accumulators and claim_ledger.",
            "Never modify any files.",
        ],
        markdown=True,
    )

    regulatory_auditor = Agent(
        id="regulatory-auditor",
        name="Regulatory Auditor",
        role="Audits Bulletin 2026-04 against legacy intake_router.py",
        model=model,
        db=shared_db,
        tools=[read_regulatory_bulletin, read_legacy_files],
        instructions=[
            "Read Bulletin 2026-04 and legacy/intake_router.py.",
            "Identify any statutory conflicts between Bulletin 2026-04 Sec 4.2 (30-day filing window) "
            "and the legacy 15-day cutoff (LATE_FILING_15D).",
            "Report conflicts clearly without altering any code.",
        ],
        markdown=True,
    )

    modernizer_agent = Agent(
        id="modernizer-agent",
        name="Modernizer Agent",
        role="Generates and patches workspace/modern_claims_engine.py",
        model=model,
        db=shared_db,
        tools=[write_modern_module, read_modern_module, read_legacy_files, inspect_legacy_db_schema],
        instructions=[
            "You MUST call the write_modern_module(python_code=...) tool to save complete, runnable Python code to workspace/modern_claims_engine.py.",
            "If workspace/modern_claims_engine.py already exists, call read_modern_module() first so you only patch what is needed.",
            "Do NOT just paste code in your text reply; always invoke write_modern_module(python_code=...) defining adjudicate_modern_claim(claim, db_path).",
            "Preserve exact Decimal arithmetic, per-item ROUND_DOWN depreciation, FL H2 50% deductible waiver, "
            "annual payout caps, and exact updates to policy_accumulators and claim_ledger.",
            "STATUTORY FILING WINDOW RULE: Keep 15-day cutoff (LATE_FILING_15D) when enforce_30d_ruling is False. "
            "ONLY when ENFORCE_2026_30D / enforce_30d_ruling=True is explicitly stated in your input or session state, "
            "change the default cutoff in workspace/modern_claims_engine.py to 30 days (filing_lag_days > 30 -> LATE_FILING_30D).",
        ],
        markdown=True,
    )

    compliance_gate_agent = Agent(
        id="compliance-gate-agent",
        name="Compliance Gate Agent",
        role="Explains regulatory conflicts to the Compliance Officer (advisory only)",
        model=model,
        db=shared_db,
        learning=True,
        # No state-changing tools: rulings and releases are recorded only by the EquivGate API,
        # which checks scopes, separation of duties and replay evidence on the server.
        tools=[read_regulatory_bulletin],
        instructions=[
            "Present regulatory conflicts referencing Bulletin 2026-04 Sec 4.2.",
            "Explain what the Compliance Officer is being asked to approve; you cannot record rulings or release code.",
        ],
        markdown=True,
    )

    return {
        "legacy_archaeologist": legacy_archaeologist,
        "regulatory_auditor": regulatory_auditor,
        "modernizer_agent": modernizer_agent,
        "compliance_gate_agent": compliance_gate_agent,
    }
