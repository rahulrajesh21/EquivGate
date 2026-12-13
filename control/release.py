"""Release controller: verifies a run's signed certificate against the ledger and the stored
code before any release write. Any change after verification (new code, edited artifact,
edited or removed ledger entry, changed inputs, forged certificate) makes it refuse.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, select

from control import db
from control.candidates import CandidateRegistry
from engine import ledger, signing
from engine.artifacts import ArtifactIntegrityError, ArtifactStore
from engine.certificate import latest_certificate
from engine.inputs import legacy_code_sha256
from engine.project import load_project


def _candidate_entries(engine: Engine, run_id: str) -> list[dict[str, Any]]:
    return ledger.entries(engine, run_id=run_id, kinds={"CANDIDATE_SUBMITTED"})


def verify_run_certificate(engine: Engine, run_id: str, artifacts: ArtifactStore | None = None) -> dict[str, Any]:
    """Check everything the certificate claims. Returns {ok, problems, certificate_sha256, candidate_sha256}."""
    problems: list[str] = []
    record = latest_certificate(engine, run_id)
    if record is None:
        return {"ok": False, "problems": ["No certificate has been issued for this run"],
                "certificate_sha256": None, "candidate_sha256": None}
    body = record["body"]
    body_bytes = ledger.canonical_json(body)
    cert_sha = ledger.sha256_hex(body_bytes)
    candidate_sha = (body.get("modern_artifact") or {}).get("sha256")

    # 1. The certificate is exactly what was signed, by a trusted key.
    if record["body_json"].encode("utf-8") != body_bytes or cert_sha != record["certificate_sha256"]:
        problems.append("Certificate body does not match its recorded hash")
    if not signing.verify(body_bytes, record["signature"], record["key_id"]):
        problems.append("Certificate signature is invalid or the signing key is not trusted")
    if body.get("run_id") != run_id or not body.get("cutover_ready"):
        problems.append("Certificate is for another run or is not cutover-ready")

    # 2. The ledger is intact, and still contains what the certificate cites.
    chain = ledger.verify_chain(engine)
    if not chain["ok"]:
        problems.append(f"Evidence ledger is broken at entry {chain['broken_entry_id']}: {chain['problem']}")
    head = body.get("evidence", {}).get("ledger_head", {})
    head_entry = ledger.get_entry(engine, int(head.get("entry_id") or 0)) if head.get("entry_id") else None
    if head.get("entry_id") and (head_entry is None or head_entry["entry_hash"] != head.get("entry_hash")):
        problems.append("Ledger head recorded in the certificate no longer exists in the ledger")
    for cited in body.get("evidence", {}).get("ledger_entries", []):
        entry = ledger.get_entry(engine, int(cited["id"]))
        if entry is None or entry["entry_hash"] != cited["entry_hash"] or entry["run_id"] != run_id:
            problems.append(f"Ledger entry {cited['id']} cited by the certificate is missing or changed")
    issued = ledger.get_entry(engine, int(record["ledger_entry_id"]))
    if issued is None or issued["kind"] != "CERTIFICATE_ISSUED" or issued["payload"].get("certificate_sha256") != cert_sha:
        problems.append("No matching CERTIFICATE_ISSUED ledger entry")

    # 3. The code to release is the code that was verified, byte for byte.
    candidates = _candidate_entries(engine, run_id)
    if not candidates or candidates[-1]["payload"]["sha256"] != candidate_sha:
        problems.append("A different candidate was submitted after verification")
    with engine.connect() as conn:
        latest_row = conn.execute(
            select(db.candidates.c.sha256).where(db.candidates.c.run_id == run_id).order_by(db.candidates.c.seq.desc())
        ).first()
    if latest_row is None or latest_row.sha256 != candidate_sha:
        problems.append("Candidate registry's latest candidate differs from the certified one")
    # Every module: the manifest and each file it names must read back with their hashes intact,
    # and must be exactly the files the certificate lists.
    try:
        registry = CandidateRegistry(engine, artifacts or ArtifactStore())
        manifest = registry.manifest(candidate_sha or "")
        registry.files(candidate_sha or "")
        certified_files = {f["path"]: f["sha256"] for f in (body.get("modern_artifact") or {}).get("files") or []}
        if certified_files != manifest["files"]:
            problems.append("Certified candidate's module list differs from its stored manifest")
    except (ArtifactIntegrityError, FileNotFoundError, ValueError, KeyError) as exc:
        problems.append(f"Certified candidate artifact is missing or altered: {type(exc).__name__}")

    # 4. The inputs the verdict was reached on are intact, and the legacy code has not changed since.
    pinned = body.get("inputs") or {}
    store = artifacts or ArtifactStore()
    for key in ("train_sha256", "holdout_sha256", "baseline_db_sha256"):
        try:
            store.read(pinned.get(key) or "")
        except (ArtifactIntegrityError, FileNotFoundError, ValueError) as exc:
            problems.append(f"Pinned input {key.removesuffix('_sha256')} is missing or altered: {type(exc).__name__}")
    if pinned.get("legacy_code_sha256") != legacy_code_sha256():
        problems.append("Legacy code changed since certification; the expected outputs must be recomputed")
    if pinned.get("project_sha256") != load_project().sha256:
        problems.append("Project config or rule registry changed since certification; re-verify under the new config")

    return {"ok": not problems, "problems": problems, "certificate_sha256": cert_sha, "candidate_sha256": candidate_sha}
