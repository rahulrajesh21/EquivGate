"""Certificate service: builds cutover certificates from ledger entries only, and signs them.

The certificate names the exact candidate hash, the input-set hashes, every ledger entry
it relies on (id + entry hash) and the ledger head at issuance, and is signed with
Ed25519. The release controller (control/release.py) re-checks all of it before any write.
Mutable tables are never read here: if a replay row were edited, the certificate would not change.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Connection, Engine, insert, select

from control import db
from engine import ledger, signing
from engine.audit_store import AuditStore


CERTIFICATE_VERSION = 2
EVIDENCE_KINDS = {"RUN_CREATED", "CANDIDATE_SUBMITTED", "REPLAY_RECORDED", "RULING_RECORDED"}
DEFAULT_CLAUSES = ["Bulletin 2026-04 Sec 4.2 (30-Day Filing Window)"]
DEFAULT_LEGACY_MODULES = ["legacy/entrypoint.py", "legacy/intake_router.py"]


class CertificateError(RuntimeError):
    pass


def build_certificate_body(engine: Engine, run_id: str, conn: Connection | None = None) -> dict[str, Any]:
    """Unsigned certificate body, derived from the run's ledger entries."""
    evidence = ledger.entries(engine, run_id=run_id, kinds=EVIDENCE_KINDS, conn=conn)
    created = next((e for e in evidence if e["kind"] == "RUN_CREATED"), None)
    candidates = [e for e in evidence if e["kind"] == "CANDIDATE_SUBMITTED"]
    replays = [e for e in evidence if e["kind"] == "REPLAY_RECORDED"]
    rulings = [e for e in evidence if e["kind"] == "RULING_RECORDED"]

    final = replays[-1]["payload"] if replays else None
    latest_candidate = candidates[-1]["payload"] if candidates else None
    final_sha = final.get("candidate_sha256") if final else None
    certified_candidate = next((c["payload"] for c in reversed(candidates) if c["payload"]["sha256"] == final_sha), None)
    has_enforce = any(r["payload"]["decision"] == "ENFORCE_2026_30D" for r in rulings)

    cutover_ready = bool(
        final
        and final["status"] == "EQUIVALENT"
        and int(final["matched"]) == int(final["total"])
        and int(final["db_row_mismatch_count"]) == 0
        and final_sha
        # The verified candidate must still be the run's latest: no code change after verification.
        and latest_candidate is not None
        and latest_candidate["sha256"] == final_sha
        # A replay verified against the 30-day rule only counts if that rule was approved.
        and (not final.get("enforce_30d_ruling") or has_enforce)
    )
    latest_ruling = rulings[-1] if rulings else None
    current_head = ledger.head(engine, conn=conn)

    return {
        "certificate_type": "EQUIVGATE_CUTOVER_CERTIFICATE",
        "version": CERTIFICATE_VERSION,
        "run_id": run_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "submitter_sub": created["payload"]["submitter_sub"] if created else None,
        "bulletin_clauses": DEFAULT_CLAUSES,
        "legacy_modules": DEFAULT_LEGACY_MODULES,
        "modern_artifact": {
            "sha256": final_sha or "",
            "seq": certified_candidate["seq"] if certified_candidate else None,
            "line_count": certified_candidate["line_count"] if certified_candidate else 0,
            "path": f"artifacts/sha256/{final_sha[:2]}/{final_sha}" if final_sha else "",
        },
        "inputs": (final or {}).get("inputs") or {},
        "compliance_ruling": (
            {**latest_ruling["payload"], "id": latest_ruling["payload"]["ruling_id"],
             "ledger_entry_id": latest_ruling["id"], "entry_hash": latest_ruling["entry_hash"]}
            if latest_ruling else None
        ),
        "replay_iterations": [
            {
                "ledger_entry_id": r["id"],
                "entry_hash": r["entry_hash"],
                **{k: r["payload"][k] for k in (
                    "iteration", "status", "matched", "total", "migration_bug_count", "regulatory_conflict_count",
                    "db_row_mismatch_count", "total_dollar_drift", "candidate_sha256", "report_sha256",
                    "enforce_30d_ruling",
                )},
            }
            for r in replays
        ],
        "evidence": {
            "ledger_entries": [{"id": e["id"], "kind": e["kind"], "entry_hash": e["entry_hash"]} for e in evidence],
            "ledger_head": {"entry_id": current_head["seq"], "entry_hash": current_head["head_hash"]},
        },
        "cutover_ready": cutover_ready,
    }


def render_markdown(body: dict[str, Any], signature: dict[str, Any] | None = None) -> str:
    art = body["modern_artifact"]
    lines = [
        f"# EquivGate Cutover Certificate — Run `{body['run_id']}`",
        "",
        f"- **Generated At:** {body['generated_at']}",
        f"- **Cutover Ready:** `{body['cutover_ready']}`",
        f"- **Modern Artifact:** candidate #{art['seq']} (`{art['line_count']}` lines, sha256 `{art['sha256']}`)",
        f"- **Legacy Modules:** {', '.join(body['legacy_modules'])}",
        f"- **Regulatory Clauses:** {', '.join(body['bulletin_clauses'])}",
        f"- **Inputs:** " + ", ".join(f"{k}=`{v[:16]}…`" for k, v in sorted(body["inputs"].items())),
        f"- **Ledger head at issuance:** entry `{body['evidence']['ledger_head']['entry_id']}` "
        f"(`{body['evidence']['ledger_head']['entry_hash'][:16]}…`)",
    ]
    if signature:
        lines += [
            f"- **Certificate sha256:** `{signature['certificate_sha256']}`",
            f"- **Signature:** Ed25519, key `{signature['key_id']}`",
        ]
    else:
        lines.append("- **Signature:** _unsigned preview (run not certified)_")
    lines += ["", "## Compliance Officer Ruling"]
    ruling = body["compliance_ruling"]
    if ruling:
        lines += [
            f"- **Ruling ID:** `{ruling['ruling_id']}` (ledger entry `{ruling['ledger_entry_id']}`)",
            f"- **Decision:** `{ruling['decision']}`",
            f"- **Officer (`sub`):** `{ruling['officer_sub']}`",
            f"- **Rationale:** {ruling['rationale']}",
        ]
    else:
        lines.append("- None recorded.")
    lines += ["", "## Replay Iteration Proofs"]
    for r in body["replay_iterations"]:
        lines.append(
            f"- Iter {r['iteration']}: `{r['status']}` ({r['matched']}/{r['total']}, bugs={r['migration_bug_count']}, "
            f"conflicts={r['regulatory_conflict_count']}, db_diffs={r['db_row_mismatch_count']}, "
            f"drift=${r['total_dollar_drift']}) candidate `{(r['candidate_sha256'] or '')[:12]}` "
            f"ledger entry `{r['ledger_entry_id']}`"
        )
    return "\n".join(lines) + "\n"


def issue_certificate(engine: Engine, run_id: str, conn: Connection, actor: str = "system:certificate-service") -> dict[str, Any]:
    """Build, sign and store a certificate inside the caller's ledger transaction."""
    body = build_certificate_body(engine, run_id, conn=conn)
    if not body["cutover_ready"]:
        raise CertificateError(f"Run '{run_id}' evidence does not support a certificate")
    signer = signing.get_signer()
    body_bytes = ledger.canonical_json(body)
    cert_sha = ledger.sha256_hex(body_bytes)
    signature_b64 = signer.sign(body_bytes)
    entry = ledger.append(
        conn, run_id, "CERTIFICATE_ISSUED", actor,
        {"certificate_sha256": cert_sha, "key_id": signer.key_id, "candidate_sha256": body["modern_artifact"]["sha256"]},
    )
    conn.execute(
        insert(db.certificates).values(
            run_id=run_id,
            issued_at=body["generated_at"],
            certificate_sha256=cert_sha,
            key_id=signer.key_id,
            body_json=body_bytes.decode("utf-8"),
            signature=signature_b64,
            ledger_entry_id=entry["id"],
        )
    )
    return {"certificate_sha256": cert_sha, "key_id": signer.key_id, "ledger_entry_id": entry["id"]}


def latest_certificate(engine: Engine, run_id: str) -> dict[str, Any] | None:
    import json

    t = db.certificates
    with engine.connect() as conn:
        row = conn.execute(select(t).where(t.c.run_id == run_id).order_by(t.c.id.desc()).limit(1)).first()
    if row is None:
        return None
    record = dict(row._mapping)
    record["body"] = json.loads(record["body_json"])
    return record


def certificate_document(record: dict[str, Any]) -> dict[str, Any]:
    """API/UI shape: the signed body plus its signature block, and a Markdown rendering."""
    signature = {
        "algorithm": "Ed25519",
        "key_id": record["key_id"],
        "certificate_sha256": record["certificate_sha256"],
        "signature": record["signature"],
        "signed_bytes": "canonical JSON of `json` without the `signature` field (sorted keys, no spaces)",
        "ledger_entry_id": record["ledger_entry_id"],
    }
    return {"json": {**record["body"], "signature": signature}, "markdown": render_markdown(record["body"], signature)}


def build_cutover_certificate(run_id: str, audit_store: AuditStore | None = None) -> dict[str, Any]:
    """Signed certificate if one was issued, otherwise an unsigned preview built from the ledger."""
    store = audit_store or AuditStore()
    record = latest_certificate(store.engine, run_id)
    if record is not None:
        return certificate_document(record)
    body = build_certificate_body(store.engine, run_id)
    return {"json": {**body, "signature": None}, "markdown": render_markdown(body)}
