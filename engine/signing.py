"""Ed25519 signing for cutover certificates.

Key sources, in order:
  * EQUIVGATE_SIGNING_KEY_FILE: PEM (PKCS#8) Ed25519 private key, e.g. mounted from a secret store
  * EQUIVGATE_SIGNING_KEY: base64 of the 32-byte raw private key
  * dev only: data/dev_signing_key.pem, generated on first use (mode 0600)
Outside dev a missing key is a startup error. A KMS-backed signer only needs the same
three members (key_id, public_key_b64, sign), so it can replace LocalSigner without
touching the certificate service or the release controller.

Verifiers trust the current key plus any EQUIVGATE_TRUSTED_PUBLIC_KEYS (comma-separated
base64 raw public keys), so certificates signed before a key rotation stay verifiable.
"""

from __future__ import annotations

import base64
import hashlib
import os
import threading
from pathlib import Path
from typing import Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from control import settings


ROOT_DIR = Path(__file__).resolve().parent.parent
DEV_KEY_PATH = ROOT_DIR / "data" / "dev_signing_key.pem"


class SigningConfigError(RuntimeError):
    pass


class Signer(Protocol):
    key_id: str
    public_key_b64: str

    def sign(self, data: bytes) -> str: ...


def _raw_public(public: Ed25519PublicKey) -> bytes:
    return public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def key_id_for(public_raw: bytes) -> str:
    return "ed25519:" + hashlib.sha256(public_raw).hexdigest()[:16]


class LocalSigner:
    def __init__(self, private_key: Ed25519PrivateKey) -> None:
        self._key = private_key
        raw = _raw_public(private_key.public_key())
        self.public_key_b64 = base64.b64encode(raw).decode()
        self.key_id = key_id_for(raw)

    def sign(self, data: bytes) -> str:
        return base64.b64encode(self._key.sign(data)).decode()


def _load_private_key() -> Ed25519PrivateKey:
    key_file = os.getenv("EQUIVGATE_SIGNING_KEY_FILE")
    if key_file:
        key = serialization.load_pem_private_key(Path(key_file).read_bytes(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise SigningConfigError("EQUIVGATE_SIGNING_KEY_FILE is not an Ed25519 private key")
        return key
    raw = os.getenv("EQUIVGATE_SIGNING_KEY")
    if raw:
        seed = base64.b64decode(raw)
        if len(seed) != 32:
            raise SigningConfigError("EQUIVGATE_SIGNING_KEY must be base64 of a 32-byte Ed25519 private key")
        return Ed25519PrivateKey.from_private_bytes(seed)
    if not settings.is_dev():
        raise SigningConfigError(
            "No certificate signing key: set EQUIVGATE_SIGNING_KEY_FILE (PEM) or EQUIVGATE_SIGNING_KEY. Generate one "
            "with: python -c \"import base64,os; print(base64.b64encode(os.urandom(32)).decode())\""
        )
    if DEV_KEY_PATH.exists():
        key = serialization.load_pem_private_key(DEV_KEY_PATH.read_bytes(), password=None)
        assert isinstance(key, Ed25519PrivateKey)
        return key
    key = Ed25519PrivateKey.generate()
    DEV_KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    fd = os.open(DEV_KEY_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    return key


_SIGNER: LocalSigner | None = None
_LOCK = threading.Lock()


def get_signer() -> LocalSigner:
    """Process-wide signer (validated once; call at startup to fail fast)."""
    global _SIGNER
    with _LOCK:
        if _SIGNER is None:
            _SIGNER = LocalSigner(_load_private_key())
        return _SIGNER


def trusted_public_keys() -> dict[str, bytes]:
    keys: dict[str, bytes] = {}
    current = base64.b64decode(get_signer().public_key_b64)
    keys[key_id_for(current)] = current
    for item in (os.getenv("EQUIVGATE_TRUSTED_PUBLIC_KEYS") or "").split(","):
        if item.strip():
            raw = base64.b64decode(item.strip())
            keys[key_id_for(raw)] = raw
    return keys


def verify(data: bytes, signature_b64: str, key_id: str) -> bool:
    public_raw = trusted_public_keys().get(key_id)
    if public_raw is None:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(public_raw).verify(base64.b64decode(signature_b64), data)
        return True
    except (InvalidSignature, ValueError):
        return False
