"""Agno AuthMiddleware + FastAPI RBAC dependencies for EquivGate."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request, status
from agno.os.middleware.jwt import AuthMiddleware

from auth.jwt_tokens import decode_jwt_token, get_jwt_verification_key


EQUIVGATE_SCOPE_MAPPINGS: dict[str, list[str]] = {
    "POST /api/runs/start": ["workflows:run"],
    "POST /api/runs/reset": ["workflows:run"],
    "POST /api/runs/*/cancel": ["workflows:run"],
    "GET /api/runs/*/status": ["replay:read"],
    "GET /api/runs/*/stream": ["replay:read"],
    "GET /api/certificate/*": ["replay:read"],
    "GET /api/workspace/modern-code": ["replay:read"],
    "POST /api/compliance/ruling": ["compliance:approve"],
    "POST /api/cutover/commit": ["cutover:commit"],
    "POST /api/releases/*/approve": ["cutover:commit"],
    "GET /api/ledger": ["replay:read"],
    "GET /api/project": ["replay:read"],
    "GET /api/ledger/verify": ["replay:read"],
    "POST /api/runs/*/generator-token": ["workflows:run"],
    "GET /api/runs/*/tasks": ["generator:run"],
    "POST /api/runs/*/split": ["generator:run"],
    "POST /api/runs/*/check-module": ["generator:run"],
    "POST /api/runs/*/check-candidate": ["generator:run"],
    "POST /api/runs/*/candidates": ["generator:run"],
    "GET /api/runs/*/progress": ["generator:run"],
    "GET /api/check-projects": ["replay:read"],
    "GET /api/checks": ["replay:read"],
    "GET /api/checks/*": ["replay:read"],
    "POST /api/checks": ["workflows:run"],
    "POST /api/checks/repository": ["workflows:run"],
    "POST /api/checks/*/rule": ["compliance:approve"],
    "POST /api/mappings": ["workflows:run"],
    "GET /api/mappings/*/file": ["mapping:write"],
    "POST /api/mappings/*/mapping": ["mapping:write"],
    "GET /api/mappings/*": ["replay:read"],
}

EQUIVGATE_EXCLUDED_PATHS: list[str] = [
    "/health",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/docs/oauth2-redirect",
    "/api/auth/demo-tokens",
    "/api/certificates/public-key",
]


def install_auth_middleware(app: Any) -> None:
    """Attach Agno AuthMiddleware configured for HS256 JWT RBAC."""
    app.add_middleware(
        AuthMiddleware,
        verification_keys=[get_jwt_verification_key()],
        algorithm="HS256",
        validate=True,
        authorization=True,
        scopes_claim="scopes",
        user_id_claim="sub",
        dependencies_claims=["scopes", "role", "sub"],
        scope_mappings=EQUIVGATE_SCOPE_MAPPINGS,
        excluded_route_paths=EQUIVGATE_EXCLUDED_PATHS,
    )


def get_verified_claims(request: Request) -> dict[str, Any]:
    """Extract and verify Bearer JWT claims from Authorization header."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Bearer token",
        )
    token = auth_header.removeprefix("Bearer ").strip()
    try:
        return decode_jwt_token(token)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid JWT token: {exc}",
        ) from exc


def require_scopes(*required_scopes: str):
    """FastAPI dependency enforcing that all required scopes exist in JWT claims."""

    def _checker(claims: dict[str, Any] = Depends(get_verified_claims)) -> dict[str, Any]:
        token_scopes = set(claims.get("scopes", []))
        missing = [s for s in required_scopes if s not in token_scopes]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "Forbidden: insufficient JWT scope",
                    "role": claims.get("role", "unknown"),
                    "required_scopes": list(required_scopes),
                    "missing_scopes": missing,
                },
            )
        return claims

    return _checker
