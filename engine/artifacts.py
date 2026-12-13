"""Content-addressed artifact store: blobs are stored by SHA-256 and never overwritten.

Local directory layout ``<root>/sha256/<aa>/<full-hash>``. A deployed setup can swap this
for object storage with the same interface (put / path / read).
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ARTIFACT_ROOT = ROOT_DIR / "data" / "artifacts"


class ArtifactIntegrityError(RuntimeError):
    pass


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class ArtifactStore:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root or os.getenv("EQUIVGATE_ARTIFACT_DIR") or DEFAULT_ARTIFACT_ROOT)

    def path(self, digest: str) -> Path:
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError(f"Not a sha256 digest: {digest!r}")
        return self.root / "sha256" / digest[:2] / digest

    def put(self, data: bytes) -> str:
        """Store data and return its digest. Writing the same content twice is a no-op."""
        digest = sha256_hex(data)
        target = self.path(digest)
        if target.exists():
            return digest
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.chmod(tmp, 0o444)
            os.replace(tmp, target)  # atomic; concurrent writers of identical content are harmless
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return digest

    def read(self, digest: str) -> bytes:
        data = self.path(digest).read_bytes()
        if sha256_hex(data) != digest:
            raise ArtifactIntegrityError(f"Artifact {digest} does not match its hash")
        return data
