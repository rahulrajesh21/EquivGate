"""Four specialist Agno 3.3 agents enforcing separation of duties."""

from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from agno.agent import Agent
from agno.db.sqlite import SqliteDb
from agno.models.openai import OpenAIChat

from agno_core.tools import (
    delete_candidate_file,
    inspect_baseline_state,
    read_candidate,
    read_legacy_files,
    read_rules_and_documents,
    submit_candidate,
    write_candidate,
    write_candidate_file,
)
from engine.project import load_project


ROOT_DIR = Path(__file__).resolve().parent.parent
AGNO_RUNTIME_DB = ROOT_DIR / "data" / "agno_runtime.db"
AGNO_RUNTIME_DB.parent.mkdir(parents=True, exist_ok=True)


def get_runtime_db() -> SqliteDb:
    """Return the shared SqliteDb backing Agno runtime, sessions, and learning."""
    return SqliteDb(db_file=str(AGNO_RUNTIME_DB))


_ENDPOINT_SUFFIXES = ("/chat/completions", "/completions", "/responses")


def model_base_url(url: str) -> str:
    """The API base the OpenAI client expects (e.g. .../v1).

    The client appends /chat/completions itself, so a full endpoint URL pasted
    into the base-URL setting would otherwise be requested twice over and 404.
    """
    base = url.strip().rstrip("/")
    for suffix in _ENDPOINT_SUFFIXES:
        if base.endswith(suffix):
            return base[: -len(suffix)]
    return base


def get_tokenharbor_model() -> OpenAIChat:
    """Configure OpenAIChat against TokenHarbour's OpenAI-compatible endpoint."""
    base_url = model_base_url(
        os.getenv("TOKENHARBOR_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or "https://tokenharbor.ai/v1"
    )
    api_key = (
        os.getenv("TOKENHARBOR_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or os.getenv("NVIDIA_API_KEY")
        or "thk_placeholder"
    )
    model_id = os.getenv("MODEL_ID") or "gpt-5.4-mini"
    return OpenAIChat(
        id=model_id,
        api_key=api_key,
        base_url=base_url,
        timeout=90.0,
        max_retries=1,
        # Rate limits (429) and server errors are retried with a doubling wait: 5, 10, 20, 40 s by default.
        retries=_env_int("EQUIVGATE_MODEL_RETRIES", 4, minimum=0),
        delay_between_retries=_env_int("EQUIVGATE_MODEL_RETRY_DELAY", 5, minimum=1),
        exponential_backoff=True,
        **sampling_settings(),
    )


def sampling_settings() -> dict:
    """Optional generation settings from the environment; anything unset keeps the provider's default.

    EQUIVGATE_MODEL_TEMPERATURE, EQUIVGATE_MODEL_TOP_P, EQUIVGATE_MODEL_MAX_TOKENS, EQUIVGATE_MODEL_SEED,
    and EQUIVGATE_MODEL_THINKING=on|off for models that take chat_template_kwargs.enable_thinking.
    """
    settings: dict = {}
    for name, key, cast in (
        ("EQUIVGATE_MODEL_TEMPERATURE", "temperature", float),
        ("EQUIVGATE_MODEL_TOP_P", "top_p", float),
        ("EQUIVGATE_MODEL_MAX_TOKENS", "max_tokens", int),
        ("EQUIVGATE_MODEL_SEED", "seed", int),
    ):
        raw = os.getenv(name)
        if raw:
            try:
                settings[key] = cast(raw)
            except ValueError as exc:
                raise ValueError(f"{name} must be a {cast.__name__}, not {raw!r}") from exc
    thinking = (os.getenv("EQUIVGATE_MODEL_THINKING") or "").strip().lower()
    if thinking:
        if thinking not in {"on", "off", "true", "false", "1", "0"}:
            raise ValueError(f"EQUIVGATE_MODEL_THINKING must be on or off, not {thinking!r}")
        settings["extra_body"] = {"chat_template_kwargs": {"enable_thinking": thinking in {"on", "true", "1"}}}
    return settings


def _env_int(name: str, default: int, minimum: int) -> int:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError as exc:
        raise ValueError(f"{name} must be a whole number, not {raw!r}") from exc


_SLOTS_LOCK = threading.Lock()
_SLOTS: tuple[int, threading.BoundedSemaphore] | None = None


@contextmanager
def model_slot() -> Iterator[None]:
    """Hold one of EQUIVGATE_MODEL_CONCURRENCY model-call slots shared by every agent in this process.

    Unset or 0 means no limit. Set it for providers with tight rate limits, so parallel
    agents queue here instead of all being turned away with 429.
    """
    global _SLOTS
    limit = _env_int("EQUIVGATE_MODEL_CONCURRENCY", 0, minimum=0)
    if limit == 0:
        yield
        return
    with _SLOTS_LOCK:
        if _SLOTS is None or _SLOTS[0] != limit:
            _SLOTS = (limit, threading.BoundedSemaphore(limit))
        gate = _SLOTS[1]
    with gate:
        yield


def build_agents(db: SqliteDb | None = None) -> dict[str, Agent]:
    """Instantiate the four specialist EquivGate agents, briefed from the active project config."""
    shared_db = db or get_runtime_db()
    model = get_tokenharbor_model()
    project = load_project()
    brief = project.generator
    noun = project.case_noun
    contract = project.candidate
    rule_lines = [f"{r.id}: {r.title} (applies when {r.applies_when.source})" for r in project.rules.values()]
    layout_lines = [
        ", ".join(f"{k}: {v}" for k, v in item.items()) for item in contract.layout
    ]
    structure = (
        f"The candidate may be one module or several. Its entry module is {contract.filename}, which must define "
        f"{contract.signature}; other modules are imported from it by their package path "
        f"(e.g. modern/rates.py is `from modern import rates`). Use the standard library only."
    )
    if layout_lines:
        structure += " Suggested layout (legacy -> modern): " + "; ".join(layout_lines) + "."

    legacy_archaeologist = Agent(
        id="legacy-archaeologist",
        name="Legacy Archaeologist",
        role="Inspects the legacy system and its state read-only",
        model=model,
        db=shared_db,
        tools=[read_legacy_files, inspect_baseline_state],
        instructions=[
            "Read the legacy source files and the baseline state schema using your tools.",
            brief.get("discovery_brief", "Document every business rule and every state change the legacy system makes."),
        ],
        markdown=True,
    )

    regulatory_auditor = Agent(
        id="regulatory-auditor",
        name="Regulatory Auditor",
        role="Audits the rule registry against the legacy system",
        model=model,
        db=shared_db,
        tools=[read_rules_and_documents, read_legacy_files],
        instructions=[
            "Read the rule registry, its source documents and the legacy source.",
            brief.get("audit_brief", "Identify where the legacy behaviour conflicts with a registered rule."),
            "Registered rules: " + ("; ".join(rule_lines) or "none") + ".",
        ],
        markdown=True,
    )

    modernizer_agent = Agent(
        id="modernizer-agent",
        name="Modernizer Agent",
        role=f"Generates and patches the candidate (entry module {contract.filename})",
        model=model,
        db=shared_db,
        tools=[write_candidate, write_candidate_file, delete_candidate_file, submit_candidate, read_candidate,
               read_legacy_files, inspect_baseline_state],
        instructions=[
            structure,
            f"For a single module, call write_candidate(python_code=...) with the complete, runnable entry module. "
            f"For several modules, stage each with write_candidate_file(path=..., python_code=...) and then call "
            f"submit_candidate() once; only submitted candidates are replayed.",
            "If a candidate already exists, call read_candidate() first (and read_candidate(path=...) for a module) "
            "so you only patch what is needed; modules you do not rewrite are kept.",
            "Do NOT just paste code in your text reply; always submit it with the tools.",
            f"Replay feedback covers training {noun}s only; certification uses a hidden holdout set of different "
            f"{noun}s and boundary cases. Implement the legacy rules in general: never special-case IDs or amounts.",
            brief.get("build_brief", "Reproduce the legacy outputs and state changes exactly."),
            "Apply a registered rule ONLY when your input says it has been approved for this run.",
        ],
        markdown=True,
    )

    compliance_gate_agent = Agent(
        id="compliance-gate-agent",
        name="Compliance Gate Agent",
        role=f"Explains rules awaiting approval to the {project.approver_label} (advisory only)",
        model=model,
        db=shared_db,
        learning=True,
        # No state-changing tools: approvals and releases are recorded only by the EquivGate API,
        # which checks scopes, separation of duties and replay evidence on the server.
        tools=[read_rules_and_documents],
        instructions=[
            "Present the differences waiting on rule approval, citing each rule's id and source.",
            f"Explain what the {project.approver_label} is being asked to approve; you cannot record approvals or release code.",
        ],
        markdown=True,
    )

    return {
        "legacy_archaeologist": legacy_archaeologist,
        "regulatory_auditor": regulatory_auditor,
        "modernizer_agent": modernizer_agent,
        "compliance_gate_agent": compliance_gate_agent,
    }
