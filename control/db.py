"""One database for run state, jobs, candidates and evidence.

Postgres in deployed environments (``EQUIVGATE_DATABASE_URL=postgresql+psycopg://...``);
a local SQLite file in dev so the demo still runs with no services. Both use the same
schema and the same code paths, so state changes are transactional either way.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from sqlalchemy import (
    DDL,
    Boolean,
    Column,
    Engine,
    Float,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    insert,
    inspect,
    select,
)

from control import settings


log = logging.getLogger("equivgate.db")

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SQLITE_PATH = ROOT_DIR / "data" / "equivgate.db"

metadata = MetaData()

runs = Table(
    "runs",
    metadata,
    Column("run_id", String(64), primary_key=True),
    Column("created_at", String(40), nullable=False),
    Column("updated_at", String(40), nullable=False),
    Column("submitter_sub", String(255), nullable=False),
    Column("submitter_role", String(64), nullable=False),
    Column("mode", String(16), nullable=False),
    Column("state", String(32), nullable=False),
    Column("version", Integer, nullable=False, default=0),
    Column("current_stage", Text, nullable=True),
    Column("current_agent", Text, nullable=True),
    Column("stage_history", Text, nullable=False, default="[]"),
    Column("error", Text, nullable=True),
)

run_transitions = Table(
    "run_transitions",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(64), nullable=False, index=True),
    Column("ts", String(40), nullable=False),
    Column("from_state", String(32), nullable=True),
    Column("to_state", String(32), nullable=False),
    Column("actor", String(255), nullable=False),
    Column("reason", Text, nullable=True),
)

jobs = Table(
    "jobs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(64), nullable=False, index=True),
    Column("kind", String(32), nullable=False),
    Column("status", String(16), nullable=False),  # queued | running | succeeded | failed | cancelled
    Column("attempts", Integer, nullable=False, default=0),
    Column("max_attempts", Integer, nullable=False, default=2),
    Column("timeout_seconds", Integer, nullable=False, default=1800),
    Column("payload_json", Text, nullable=False, default="{}"),
    Column("worker_id", String(128), nullable=True),
    Column("lease_until", Float, nullable=True),
    Column("cancel_requested", Boolean, nullable=False, default=False),
    Column("error", Text, nullable=True),
    Column("created_at", String(40), nullable=False),
    Column("updated_at", String(40), nullable=False),
    Column("started_at", Float, nullable=True),
    Column("finished_at", String(40), nullable=True),
    Index("ix_jobs_status_id", "status", "id"),
)

# At most one queued/running job per run: steps of a run never overlap, even under races.
Index(
    "uq_jobs_one_active_per_run",
    jobs.c.run_id,
    unique=True,
    postgresql_where=jobs.c.status.in_(["queued", "running"]),
    sqlite_where=jobs.c.status.in_(["queued", "running"]),
)

candidates = Table(
    "candidates",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(64), nullable=False),
    Column("seq", Integer, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("source", String(64), nullable=False),
    Column("line_count", Integer, nullable=False),  # all files of the candidate
    Column("file_count", Integer, nullable=False, server_default="1"),
    Column("created_at", String(40), nullable=False),
    UniqueConstraint("run_id", "seq", name="uq_candidates_run_seq"),
)

# Folder checks started from the console. Not evidence: outside the ledger, and nothing is released from them.
folder_checks = Table(
    "folder_checks",
    metadata,
    Column("check_id", String(64), primary_key=True),
    Column("created_at", String(40), nullable=False, index=True),
    Column("finished_at", String(40), nullable=True),
    Column("requested_by", String(255), nullable=False),
    Column("project", String(255), nullable=False),
    Column("folder", Text, nullable=False),
    Column("entry", Text, nullable=True),
    Column("legacy", Text, nullable=True),
    Column("status", String(32), nullable=False),
    Column("verdict", String(32), nullable=True),
    Column("error", Text, nullable=True),
    Column("result", Text, nullable=True),
)

replay_runs = Table(
    "replay_runs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(64), nullable=False, index=True),
    Column("iteration", Integer, nullable=False),
    Column("split", String(16), nullable=False, server_default="train"),
    Column("ts", String(40), nullable=False),
    Column("status", String(32), nullable=False),
    Column("matched", Integer, nullable=False),
    Column("total", Integer, nullable=False),
    Column("migration_bug_count", Integer, nullable=False),
    Column("regulatory_conflict_count", Integer, nullable=False),
    Column("db_row_mismatch_count", Integer, nullable=False),
    Column("total_dollar_drift", String(32), nullable=False),
    Column("candidate_sha256", String(64), nullable=True),
    Column("report_sha256", String(64), nullable=True),
    Column("report_json", Text, nullable=False),
)

virtual_write_ledger = Table(
    "virtual_write_ledger",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", String(40), nullable=False),
    Column("run_id", String(64), nullable=False, index=True),
    Column("mode", String(16), nullable=False),
    Column("tool_name", String(128), nullable=False),
    Column("actor_role", String(64), nullable=False),
    Column("args_json", Text, nullable=False),
    Column("status", String(32), nullable=False),
)

compliance_rulings = Table(
    "compliance_rulings",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", String(40), nullable=False),
    Column("run_id", String(64), nullable=False, index=True),
    Column("rule_id", String(128), nullable=False),
    Column("rule_sha256", String(64), nullable=True),
    Column("candidate_sha256", String(64), nullable=True),
    Column("officer_sub", String(255), nullable=False),
    Column("rationale", Text, nullable=False),
)

# --- Evidence ledger (Phase 3) ----------------------------------------------------------------

ledger_entries = Table(
    "ledger_entries",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),  # contiguous 1..n, set by the ledger
    Column("ts", String(40), nullable=False),
    Column("run_id", String(64), nullable=True, index=True),
    Column("kind", String(48), nullable=False),
    Column("actor", String(255), nullable=False),
    Column("payload_json", Text, nullable=False),
    Column("payload_sha256", String(64), nullable=False),
    Column("prev_hash", String(64), nullable=False),
    Column("entry_hash", String(64), nullable=False, unique=True),
)

# Single-row chain head. Appenders lock this row first, so the chain is strictly sequential.
ledger_head = Table(
    "ledger_head",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("seq", Integer, nullable=False),
    Column("head_hash", String(64), nullable=False),
)

certificates = Table(
    "certificates",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(64), nullable=False, index=True),
    Column("issued_at", String(40), nullable=False),
    Column("certificate_sha256", String(64), nullable=False, unique=True),
    Column("key_id", String(64), nullable=False),
    Column("body_json", Text, nullable=False),
    Column("signature", Text, nullable=False),
    Column("ledger_entry_id", Integer, nullable=False),
)

release_approvals = Table(
    "release_approvals",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(64), nullable=False, index=True),
    Column("certificate_sha256", String(64), nullable=False),
    Column("approver_sub", String(255), nullable=False),
    Column("ts", String(40), nullable=False),
)

# Migration swarm activity board: every agent post and handoff, for human observability (swarm/board.py).
swarm_messages = Table(
    "swarm_messages",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(64), nullable=False, index=True),
    Column("ts", String(40), nullable=False),
    Column("author", String(64), nullable=False),
    Column("mentions_json", Text, nullable=False, default="[]"),
    Column("kind", String(32), nullable=False),
    Column("task_id", String(32), nullable=True),
    Column("status", String(32), nullable=True),
    Column("text", Text, nullable=False),
    Column("payload_json", Text, nullable=False, default="{}"),
)

schema_meta = Table(
    "schema_meta",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("version", Integer, nullable=False),
)

SCHEMA_VERSION = 7
GENESIS_HASH = "0" * 64

ALL_TABLES = [
    runs, run_transitions, jobs, candidates, replay_runs, virtual_write_ledger, compliance_rulings,
    ledger_entries, ledger_head, certificates, release_approvals, swarm_messages, schema_meta,
]

# Evidence never changes once written: UPDATE and DELETE are rejected by the database itself.
# (Deployed Postgres also gives the app role INSERT/SELECT only on these: deploy/postgres_roles.sql.)
APPEND_ONLY_TABLES = [
    ledger_entries, certificates, release_approvals, replay_runs, compliance_rulings,
    virtual_write_ledger, run_transitions, candidates, swarm_messages,
]

event.listen(
    metadata,
    "before_create",
    DDL(
        "CREATE OR REPLACE FUNCTION equivgate_append_only() RETURNS trigger AS $$ "
        "BEGIN RAISE EXCEPTION 'append-only table %%', TG_TABLE_NAME; END $$ LANGUAGE plpgsql"
    ).execute_if(dialect="postgresql"),
)
for _table in APPEND_ONLY_TABLES:
    _name = _table.name
    event.listen(
        _table,
        "after_create",
        DDL(
            f"CREATE TRIGGER {_name}_no_update BEFORE UPDATE ON {_name} "
            f"BEGIN SELECT RAISE(ABORT, 'append-only table {_name}'); END"
        ).execute_if(dialect="sqlite"),
    )
    event.listen(
        _table,
        "after_create",
        DDL(
            f"CREATE TRIGGER {_name}_no_delete BEFORE DELETE ON {_name} "
            f"BEGIN SELECT RAISE(ABORT, 'append-only table {_name}'); END"
        ).execute_if(dialect="sqlite"),
    )
    event.listen(
        _table,
        "after_create",
        DDL(
            f"CREATE TRIGGER {_name}_append_only BEFORE UPDATE OR DELETE ON {_name} "
            f"FOR EACH ROW EXECUTE FUNCTION equivgate_append_only()"
        ).execute_if(dialect="postgresql"),
    )
    event.listen(
        _table,
        "after_create",
        DDL(
            f"CREATE TRIGGER {_name}_no_truncate BEFORE TRUNCATE ON {_name} "
            f"FOR EACH STATEMENT EXECUTE FUNCTION equivgate_append_only()"
        ).execute_if(dialect="postgresql"),
    )


class DatabaseConfigError(RuntimeError):
    pass


def database_url() -> str:
    """EQUIVGATE_DATABASE_URL, or a local SQLite file in dev. Production must name a database."""
    import os

    url = os.getenv("EQUIVGATE_DATABASE_URL")
    if url:
        return url
    if settings.is_dev():
        return sqlite_url(DEFAULT_SQLITE_PATH)
    raise DatabaseConfigError("EQUIVGATE_DATABASE_URL is required outside EQUIVGATE_ENV=dev (use Postgres)")


def sqlite_url(path: str | Path) -> str:
    return f"sqlite:///{Path(path).resolve()}"


_ENGINES: dict[str, Engine] = {}
_LOCK = threading.Lock()


def _configure_sqlite(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()


def get_engine(url: str | None = None) -> Engine:
    """Process-wide engine per URL, with the schema created on first use."""
    target = url or database_url()
    with _LOCK:
        engine = _ENGINES.get(target)
        if engine is None:
            if target.startswith("sqlite"):
                path = target.removeprefix("sqlite:///")
                Path(path).parent.mkdir(parents=True, exist_ok=True)
                engine = create_engine(target, connect_args={"check_same_thread": False, "timeout": 30})
                _configure_sqlite(engine)
            else:
                engine = create_engine(target, pool_pre_ping=True, pool_size=10, max_overflow=10)
            _ensure_schema(engine)
            _ENGINES[target] = engine
        return engine


def _ensure_schema(engine: Engine) -> None:
    """Create the schema, or rebuild an older dev schema. Deployed databases need a migration."""
    existed = inspect(engine).has_table("runs")
    if existed:
        version = None
        if inspect(engine).has_table("schema_meta"):
            with engine.connect() as conn:
                version = conn.execute(select(schema_meta.c.version).where(schema_meta.c.id == 1)).scalar()
        if version != SCHEMA_VERSION:
            if not settings.is_dev():
                raise DatabaseConfigError(
                    f"Database schema is v{version}, this code needs v{SCHEMA_VERSION}; run a migration first"
                )
            log.warning("dev database schema v%s is outdated; rebuilding as v%s (dev data is discarded)",
                        version, SCHEMA_VERSION)
            metadata.drop_all(engine)
    metadata.create_all(engine)
    with engine.begin() as conn:
        if conn.execute(select(schema_meta.c.id)).first() is None:
            conn.execute(insert(schema_meta).values(id=1, version=SCHEMA_VERSION))
        if conn.execute(select(ledger_head.c.id)).first() is None:
            conn.execute(insert(ledger_head).values(id=1, seq=0, head_hash=GENESIS_HASH))


def reset_schema(engine: Engine) -> None:
    """Dev only: drop and recreate every table (the only way to clear append-only evidence)."""
    if not settings.is_dev():
        raise RuntimeError("reset_schema only runs with EQUIVGATE_ENV=dev")
    metadata.drop_all(engine)
    _ensure_schema(engine)


def dispose_engines() -> None:
    """Drop pooled connections (tests use this to simulate a process restart)."""
    with _LOCK:
        for engine in _ENGINES.values():
            engine.dispose()
        _ENGINES.clear()
