"""Export the evidence ledger for write-once (WORM) storage.

Writes ledger-<from>-<to>.jsonl (one entry per line, exactly as stored) and a manifest with the
chain head and the file's SHA-256. Upload both to object storage with a retention lock
(e.g. S3 Object Lock in compliance mode). Re-running from the last exported id makes the
export incremental; verify_chain is run first so a broken chain is never exported as good.

    python scripts/export_ledger.py OUT_DIR [--from-id N]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from control import db  # noqa: E402
from engine import ledger  # noqa: E402

FIELDS = ("id", "ts", "run_id", "kind", "actor", "payload_json", "payload_sha256", "prev_hash", "entry_hash")


def export_ledger(out_dir: Path, from_id: int = 1) -> dict[str, object]:
    engine = db.get_engine()
    check = ledger.verify_chain(engine)
    if not check["ok"]:
        raise SystemExit(f"Refusing to export: ledger broken at entry {check['broken_entry_id']}: {check['problem']}")
    rows = [e for e in ledger.entries(engine) if e["id"] >= from_id]
    out_dir.mkdir(parents=True, exist_ok=True)
    if not rows:
        return {"ok": True, "exported": 0}
    first, last = rows[0]["id"], rows[-1]["id"]
    data = "".join(json.dumps({k: r[k] for k in FIELDS}, sort_keys=True) + "\n" for r in rows).encode("utf-8")
    path = out_dir / f"ledger-{first:08d}-{last:08d}.jsonl"
    path.write_bytes(data)
    manifest = {
        "file": path.name,
        "file_sha256": hashlib.sha256(data).hexdigest(),
        "first_entry_id": first,
        "last_entry_id": last,
        "last_entry_hash": rows[-1]["entry_hash"],
        "prev_hash_of_first": rows[0]["prev_hash"],
    }
    (out_dir / f"{path.stem}.manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "exported": len(rows), **manifest}


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(override=True)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--from-id", type=int, default=1)
    args = parser.parse_args()
    print(json.dumps(export_ledger(args.out_dir, args.from_id)))
