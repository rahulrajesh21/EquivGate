"""Test environment: dev mode with a strong throwaway JWT key, set before the app is imported."""

from __future__ import annotations

import os
import secrets

os.environ.setdefault("EQUIVGATE_ENV", "dev")
os.environ.setdefault("JWT_VERIFICATION_KEY", secrets.token_urlsafe(48))
os.environ.setdefault("EQUIVGATE_PROJECT", "plugins/insurance_claims/project.yaml")
# No model calls in tests: swarm tests that need a reviewer pass a scripted one.
os.environ.setdefault("EQUIVGATE_SWARM_REVIEWER", "off")
