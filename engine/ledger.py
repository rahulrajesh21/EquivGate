"""Append-only, hash-chained evidence ledger.

Every step, decision and write is one entry. Each entry stores the SHA-256 of its payload
and of the previous entry, so editing, deleting or reordering any entry breaks every later
hash. Appenders lock the single chain-head row first, which makes appends strictly
sequential across processes (Postgres row lock / SQLite write lock).
"""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from sqlalchemy import Connection, Engine, insert, select, update

from control import db


def canonical_json(obj: Any) -> bytes:
    """Deterministic JSON bytes: the exact form that gets hashed and signed."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def entry_hash(entry_id: int, ts: str, run_id: str | None, kind: str, actor: str, payload_sha256: str, prev_hash: str) -> str:
    return sha256_hex(
        canonical_json(
            {
                "id": entry_id,
                "ts": ts,
                "run_id": run_id,
                "kind": kind,
                "actor": actor,
                "payload_sha256": payload_sha256,
                "prev_hash": prev_hash,
            }
        )
    )


def _lock_head(conn: Connection) -> None:
    # A no-op UPDATE takes the row lock (Postgres) or the database write lock (SQLite).
    conn.execute(update(db.ledger_head).where(db.ledger_head.c.id == 1).values(seq=db.ledger_head.c.seq))


@contextmanager
def transaction(engine: Engine) -> Iterator[Connection]:
    """Begin a transaction that may append to the ledger. Taking the chain-head lock first keeps
    lock order identical everywhere, so evidence-writing transactions cannot deadlock."""
    with engine.begin() as conn:
        _lock_head(conn)
        yield conn


def append(conn: Connection, run_id: str | None, kind: str, actor: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Append one entry inside the caller's transaction and return it."""
    _lock_head(conn)
    head = conn.execute(select(db.ledger_head).where(db.ledger_head.c.id == 1)).one()
    entry_id = int(head.seq) + 1
    ts = datetime.now(timezone.utc).isoformat()
    payload_bytes = canonical_json(payload)
    payload_sha = sha256_hex(payload_bytes)
    digest = entry_hash(entry_id, ts, run_id, kind, actor, payload_sha, head.head_hash)
    row = {
        "id": entry_id,
        "ts": ts,
        "run_id": run_id,
        "kind": kind,
        "actor": actor,
        "payload_json": payload_bytes.decode("utf-8"),
        "payload_sha256": payload_sha,
        "prev_hash": head.head_hash,
        "entry_hash": digest,
    }
    conn.execute(insert(db.ledger_entries).values(**row))
    conn.execute(update(db.ledger_head).where(db.ledger_head.c.id == 1).values(seq=entry_id, head_hash=digest))
    return row


def entries(
    engine: Engine, run_id: str | None = None, kinds: set[str] | None = None, conn: Connection | None = None
) -> list[dict[str, Any]]:
    t = db.ledger_entries
    stmt = select(t).order_by(t.c.id)
    if run_id is not None:
        stmt = stmt.where(t.c.run_id == run_id)
    if kinds:
        stmt = stmt.where(t.c.kind.in_(sorted(kinds)))
    if conn is not None:
        rows = [dict(r._mapping) for r in conn.execute(stmt)]
    else:
        with engine.connect() as own:
            rows = [dict(r._mapping) for r in own.execute(stmt)]
    for r in rows:
        r["payload"] = json.loads(r["payload_json"])
    return rows


def get_entry(engine: Engine, entry_id: int) -> dict[str, Any] | None:
    with engine.connect() as conn:
        row = conn.execute(select(db.ledger_entries).where(db.ledger_entries.c.id == entry_id)).first()
    if row is None:
        return None
    out = dict(row._mapping)
    out["payload"] = json.loads(out["payload_json"])
    return out


def head(engine: Engine, conn: Connection | None = None) -> dict[str, Any]:
    stmt = select(db.ledger_head).where(db.ledger_head.c.id == 1)
    if conn is not None:
        row = conn.execute(stmt).one()
    else:
        with engine.connect() as own:
            row = own.execute(stmt).one()
    return {"seq": int(row.seq), "head_hash": row.head_hash}


def verify_chain(engine: Engine, upto: int | None = None) -> dict[str, Any]:
    """Recompute every hash from the genesis entry. Returns ok plus the first broken entry, if any."""
    t = db.ledger_entries
    stmt = select(t).order_by(t.c.id)
    if upto is not None:
        stmt = stmt.where(t.c.id <= upto)
    prev = db.GENESIS_HASH
    expected_id = 1
    count = 0
    with engine.connect() as conn:
        for r in conn.execute(stmt):
            problem = None
            if r.id != expected_id:
                problem = f"entry {expected_id} is missing (found {r.id})"
            elif r.prev_hash != prev:
                problem = "prev_hash does not match the previous entry"
            elif sha256_hex(r.payload_json.encode("utf-8")) != r.payload_sha256:
                problem = "payload was modified"
            elif entry_hash(r.id, r.ts, r.run_id, r.kind, r.actor, r.payload_sha256, r.prev_hash) != r.entry_hash:
                problem = "entry fields were modified"
            if problem:
                return {"ok": False, "entries_checked": count, "broken_entry_id": expected_id, "problem": problem}
            prev = r.entry_hash
            expected_id += 1
            count += 1
    result: dict[str, Any] = {"ok": True, "entries_checked": count, "head_hash": prev}
    if upto is None:
        current = head(engine)
        if current["seq"] != count or current["head_hash"] != prev:
            return {"ok": False, "entries_checked": count, "broken_entry_id": count + 1,
                    "problem": "chain head does not match the last entry (entries removed?)"}
    return result
