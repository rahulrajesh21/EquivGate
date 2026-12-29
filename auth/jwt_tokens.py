"""HS256 JWT verification and dev-only persona token minting for EquivGate.

There is no built-in secret: the server refuses to start without JWT_VERIFICATION_KEY,
and outside EQUIVGATE_ENV=dev the key must be at least 32 bytes. Demo persona tokens
can only be minted in dev; production identity comes from an OIDC provider (Phase 2+).
"""

from __future__ import annotations

import os
import warnings
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from control import settings


MIN_KEY_BYTES = 32
_CACHED_JWT_KEY: str | None = None

PERSONA_SCOPES: dict[str, list[str]] = {
    "engineer": ["workflows:run", "replay:read"],
    "compliance_officer": [
        "workflows:run",
        "replay:read",
        "compliance:approve",
        "cutover:commit",
    ],
}


GENERATOR_ROLE = "generator"
GENERATOR_SCOPES = ["generator:run"]  # tasks, module and candidate checks, one final submission: nothing else
MAPPER_ROLE = "mapper"
MAPPER_SCOPES = ["mapping:write"]  # open the files of one mapping job and send its mapping: not even read the result


class JwtConfigError(RuntimeError):
    """Raised at startup when the JWT verification key is missing or too weak."""


def validate_jwt_key(key: str | None, dev: bool) -> str:
    """Return the key if acceptable; raise JwtConfigError otherwise."""
    if not key:
        raise JwtConfigError(
            "JWT_VERIFICATION_KEY is not set. Generate one with: "
            "python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )
    if len(key.encode("utf-8")) < MIN_KEY_BYTES:
        message = f"JWT_VERIFICATION_KEY is shorter than {MIN_KEY_BYTES} bytes and can be brute-forced."
        if not dev:
            raise JwtConfigError(message)
        warnings.warn(message + " Allowed only because EQUIVGATE_ENV=dev.", stacklevel=2)
    return key


def get_jwt_verification_key() -> str:
    """Return the validated JWT_VERIFICATION_KEY (loaded once per process)."""
    global _CACHED_JWT_KEY
    if _CACHED_JWT_KEY is None:
        _CACHED_JWT_KEY = validate_jwt_key(os.getenv("JWT_VERIFICATION_KEY"), dev=settings.is_dev())
    return _CACHED_JWT_KEY


def mint_persona_token(
    role: str,
    sub: str | None = None,
    expires_hours: int = 8,
) -> str:
    """Mint an HS256 JWT for 'engineer' or 'compliance_officer' (dev only)."""
    if not settings.is_dev():
        raise PermissionError("Persona tokens can only be minted when EQUIVGATE_ENV=dev")
    if role not in PERSONA_SCOPES:
        raise ValueError(f"Unsupported role '{role}'. Expected one of: {list(PERSONA_SCOPES)}")

    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": sub or f"demo-{role}",
        "role": role,
        "scopes": PERSONA_SCOPES[role],
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=expires_hours)).timestamp()),
    }
    return jwt.encode(payload, get_jwt_verification_key(), algorithm="HS256")


def mint_generator_token(run_id: str, issued_by: str, expires_hours: int = 8) -> str:
    """A token for an outside generator (a River Pilot agent), bound to one run. Minted by the server for the
    run's submitter, so it works outside dev too. It carries no approval, release or holdout scope."""
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": f"generator:{run_id}",
        "role": GENERATOR_ROLE,
        "scopes": GENERATOR_SCOPES,
        "run_id": run_id,
        "issued_by": issued_by,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=max(1, min(int(expires_hours), 24)))).timestamp()),
    }
    return jwt.encode(payload, get_jwt_verification_key(), algorithm="HS256")


def mint_mapper_token(mapping_id: str, issued_by: str) -> str:
    """A token for the agent that writes one mapping (control/mappings.py), bound to that job, for one hour."""
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": f"mapper:{mapping_id}",
        "role": MAPPER_ROLE,
        "scopes": MAPPER_SCOPES,
        "mapping_id": mapping_id,
        "issued_by": issued_by,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
    }
    return jwt.encode(payload, get_jwt_verification_key(), algorithm="HS256")


def mint_demo_tokens() -> dict[str, Any]:
    """Mint both demo persona JWTs for the local Next.js Role Switcher (dev only)."""
    return {
        role: {
            "role": role,
            "sub": f"demo-{role}",
            "scopes": PERSONA_SCOPES[role],
            "token": mint_persona_token(role, sub=f"demo-{role}"),
        }
        for role in ("engineer", "compliance_officer")
    }


def decode_jwt_token(token: str) -> dict[str, Any]:
    """Verify and decode an HS256 JWT using JWT_VERIFICATION_KEY (exp and sub required)."""
    return jwt.decode(
        token,
        get_jwt_verification_key(),
        algorithms=["HS256"],
        options={"require": ["exp", "sub"]},
    )
