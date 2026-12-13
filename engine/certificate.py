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
from engine.project import load_project
from engine.audit_store import AuditStore


CERTIFICATE_VERSION = 5
EVIDENCE_KINDS = {"RUN_CREATED", "INPUTS_PINNED", "CANDIDATE_SUBMITTED", "REPLAY_RECORDED", "RULING_RECORDED"}


class CertificateError(RuntimeError):
    pass


def build_certificate_body(engine: Engine, run_id: str, conn: Connection | None = None) -> dict[str, Any]:
    """Unsigned certificate body, derived from the run's ledger entries."""
    evidence = ledger.entries(engine, run_id=run_id, kinds=EVIDENCE_KINDS, conn=conn)
    created = next((e for e in evidence if e["kind"] == "RUN_CREATED"), None)
    pinned_entry = next((e for e in reversed(evidence) if e["kind"] == "INPUTS_PINNED"), None)
    pinned = pinned_entry["payload"] if pinned_entry else {}
    candidates = [e for e in evidence if e["kind"] == "CANDIDATE_SUBMITTED"]
    replays = [e for e in evidence if e["kind"] == "REPLAY_RECORDED"]
    rulings = [e for e in evidence if e["kind"] == "RULING_RECORDED"]

    train_entry = next((r for r in reversed(replays) if r["payload"].get("split", "train") == "train"), None)
    holdout_entry = next(
        (r for r in reversed(replays)
         if r["payload"].get("split") == "holdout" and train_entry is not None and r["id"] > train_entry["id"]),
        None,
    )
    final = train_entry["payload"] if train_entry else None
    holdout = holdout_entry["payload"] if holdout_entry else None
    latest_candidate = candidates[-1]["payload"] if candidates else None
    final_sha = final.get("candidate_sha256") if final else None
    certified_candidate = next((c["payload"] for c in reversed(candidates) if c["payload"]["sha256"] == final_sha), None)
    pinned_rules = pinned.get("rules") or {}
    # Approvals that count: for a pinned rule, and for the exact rule version pinned at creation.
    approvals = {
        r["payload"]["rule_id"]: r for r in rulings
        if pinned_rules.get(r["payload"]["rule_id"]) and r["payload"].get("rule_sha256") == pinned_rules[r["payload"]["rule_id"]]
    }
    used_rules = sorted((final or {}).get("approved_rules") or [])

    def clean(replay: dict[str, Any] | None, split: str) -> bool:
        inputs = (replay or {}).get("inputs") or {}
        return bool(
            replay
            and replay["status"] == "EQUIVALENT"
            and int(replay["matched"]) == int(replay["total"])
            and int(replay["db_row_mismatch_count"]) == 0
            and replay.get("candidate_sha256") == final_sha
            # Replayed on exactly the inputs pinned when the run was created.
            and inputs.get("cases_sha256") == pinned.get(f"{split}_sha256")
            and inputs.get("baseline_db_sha256") == pinned.get("baseline_db_sha256")
            and inputs.get("legacy_code_sha256") == pinned.get("legacy_code_sha256")
            and inputs.get("project_sha256") == pinned.get("project_sha256")
            and sorted(replay.get("approved_rules") or []) == used_rules
        )

    cutover_ready = bool(
        final
        and pinned
        and final_sha
        and clean(final, "train")
        # The hidden holdout must also pass, and must have tested the rule's boundary cases.
        and clean(holdout, "holdout")
        and ((holdout or {}).get("coverage") or {}).get("boundary_cases_complete")
        # The verified candidate must still be the run's latest: no code change after verification.
        and latest_candidate is not None
        and latest_candidate["sha256"] == final_sha
        # Every rule the expected outputs relied on was approved, in the version pinned for this run.
        and all(rule_id in approvals for rule_id in used_rules)
    )
    project = load_project()
    current_head = ledger.head(engine, conn=conn)

    return {
        "certificate_type": "EQUIVGATE_CUTOVER_CERTIFICATE",
        "version": CERTIFICATE_VERSION,
        "run_id": run_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "submitter_sub": created["payload"]["submitter_sub"] if created else None,
        "project": {"id": pinned.get("project_id"), "sha256": pinned.get("project_sha256")},
        "legacy_code_sha256": pinned.get("legacy_code_sha256"),
        "modern_artifact": {
            "sha256": final_sha or "",
            "seq": certified_candidate["seq"] if certified_candidate else None,
            "line_count": certified_candidate["line_count"] if certified_candidate else 0,
            "path": f"artifacts/sha256/{final_sha[:2]}/{final_sha}" if final_sha else "",  # the manifest
            "entry": (certified_candidate or {}).get("entry"),
            # Every module of the candidate, by hash: the manifest above names exactly these.
            "files": (certified_candidate or {}).get("files") or [],
        },
        "inputs": pinned,
        "coverage": {
            "train": (final or {}).get("coverage"),
            "holdout": (holdout or {}).get("coverage"),
        },
        "rules": [
            {
                "id": rule_id,
                "title": project.rules[rule_id].title if rule_id in project.rules else None,
                "source": project.rules[rule_id].source if rule_id in project.rules else None,
                "sha256": rule_sha,
                "applied": rule_id in used_rules,
                "approval": (
                    {**approvals[rule_id]["payload"], "ledger_entry_id": approvals[rule_id]["id"],
                     "entry_hash": approvals[rule_id]["entry_hash"]}
                    if rule_id in approvals else None
                ),
            }
            for rule_id, rule_sha in sorted(pinned_rules.items())
        ],
        "replay_iterations": [
            {
                "ledger_entry_id": r["id"],
                "entry_hash": r["entry_hash"],
                "split": r["payload"].get("split", "train"),
                **{k: r["payload"][k] for k in (
                    "iteration", "status", "matched", "total", "migration_bug_count", "regulatory_conflict_count",
                    "db_row_mismatch_count", "total_dollar_drift", "candidate_sha256", "report_sha256",
                )},
                "approved_rules": r["payload"].get("approved_rules") or [],
            }
            for r in replays
        ],
        "holdout_replay_entry_id": holdout_entry["id"] if holdout_entry else None,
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
        f"- **Modern Artifact:** candidate #{art['seq']} ({len(art.get('files') or [])} module(s), "
        f"`{art['line_count']}` lines, manifest sha256 `{art['sha256']}`)",
        *[f"  - `{f['path']}`: {f['lines']} lines, sha256 `{f['sha256'][:16]}…`" for f in art.get("files") or []],
        f"- **Project:** `{body['project']['id']}` (config sha256 `{(body['project']['sha256'] or '')[:16]}…`)",
        f"- **Legacy code sha256:** `{(body['legacy_code_sha256'] or '')[:16]}…`",
        "- **Inputs (pinned at creation):** " + ", ".join(
            f"{k}=`{str(v)[:16]}…`" for k, v in sorted(body["inputs"].items()) if k.endswith("_sha256")
        ),
        f"- **Cases:** {body['inputs'].get('train_count', '?')} training (visible to the generator), "
        f"{body['inputs'].get('holdout_count', '?')} holdout (hidden, generated for this run)",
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
    lines += ["", "## Rules"]
    for rule in body["rules"]:
        approval = rule["approval"]
        lines.append(
            f"- `{rule['id']}` {rule['title'] or ''}: "
            + ("applied" if rule["applied"] else "not applied")
            + (f"; approved by `{approval['officer_sub']}` (ledger entry `{approval['ledger_entry_id']}`): "
               f"{approval['rationale']}" if approval else "; not approved")
        )
    if not body["rules"]:
        lines.append("- None registered.")
    lines += ["", "## Coverage"]
    for split in ("train", "holdout"):
        cov = (body.get("coverage") or {}).get(split)
        if cov:
            missing = cov.get("boundary_cases_missing") or {}
            lines.append(
                f"- {split.title()}: {cov['cases']} cases, legacy decision lines {cov['legacy_lines_percent']}% "
                f"(uncovered {cov['legacy_lines_uncovered'] or 'none'}), outcomes "
                + ", ".join(f"{k}×{v}" for k, v in cov["outcomes"].items())
                + ("" if split == "train" else f", boundary cases {'complete' if not missing else f'missing {missing}'}")
            )
        else:
            lines.append(f"- {split.title()}: no replay")
    lines += ["", "## Replay Iteration Proofs"]
    for r in body["replay_iterations"]:
        lines.append(
            f"- Iter {r['iteration']} ({r['split']}): `{r['status']}` ({r['matched']}/{r['total']}, bugs={r['migration_bug_count']}, "
            f"conflicts={r['regulatory_conflict_count']}, db_diffs={r['db_row_mismatch_count']}, "
            f"drift={r['total_dollar_drift']}) candidate `{(r['candidate_sha256'] or '')[:12]}` "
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
