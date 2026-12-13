"""Test environment: dev mode with a strong throwaway JWT key, set before the app is imported."""

from __future__ import annotations

import os
import secrets

os.environ.setdefault("EQUIVGATE_ENV", "dev")
os.environ.setdefault("JWT_VERIFICATION_KEY", secrets.token_urlsafe(48))
os.environ.setdefault("EQUIVGATE_PROJECT", "plugins/insurance_claims/project.yaml")
# No model calls in tests: swarm tests that need a reviewer pass a scripted one.
os.environ.setdefault("EQUIVGATE_SWARM_REVIEWER", "off")

# app.py and the worker call load_dotenv(override=True). In tests the developer's .env (e.g. EQUIVGATE_PROJECT set
# to another plug-in) must never replace the settings above, so .env only fills in what is still unset.
import dotenv  # noqa: E402

_load_dotenv = dotenv.load_dotenv
dotenv.load_dotenv = lambda *args, **kwargs: _load_dotenv(*args, **{**kwargs, "override": False})
