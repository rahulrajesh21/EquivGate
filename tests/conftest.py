"""Test environment: dev mode with a strong throwaway JWT key, set before the app is imported."""

from __future__ import annotations

import os
import secrets
import tempfile
from pathlib import Path

# Tests reset the demo state again and again (dropping every table, emptying the artifact, clone and run
# workspace folders). They get their own throwaway copies, so a test run never touches the developer's
# database, stored candidates or workspace/runs.
_SCRATCH = Path(tempfile.mkdtemp(prefix="equivgate-tests-"))
os.environ.setdefault("EQUIVGATE_DATABASE_URL", f"sqlite:///{_SCRATCH / 'equivgate.db'}")
os.environ.setdefault("EQUIVGATE_ARTIFACT_DIR", str(_SCRATCH / "artifacts"))
os.environ.setdefault("EQUIVGATE_WORKSPACE_DIR", str(_SCRATCH / "workspace"))
os.environ["EQUIVGATE_RECORDINGS_DIR"] = str(_SCRATCH / "recordings")  # never the developer's: they hold real data
os.environ.setdefault("EQUIVGATE_CLONES_DIR", str(_SCRATCH / "clones"))

os.environ.setdefault("EQUIVGATE_ENV", "dev")
os.environ.setdefault("EQUIVGATE_ALLOWED_HOSTS", "testserver")  # what fastapi's TestClient calls the server
os.environ.setdefault("JWT_VERIFICATION_KEY", secrets.token_urlsafe(48))
os.environ.setdefault("EQUIVGATE_PROJECT", "plugins/notion_workspace/project.yaml")

# app.py and the worker call load_dotenv(override=True). In tests the developer's .env (e.g. EQUIVGATE_PROJECT set
# to another plug-in) must never replace the settings above, so .env only fills in what is still unset.
import dotenv  # noqa: E402

_load_dotenv = dotenv.load_dotenv
dotenv.load_dotenv = lambda *args, **kwargs: _load_dotenv(*args, **{**kwargs, "override": False})

import pytest  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def starting_database() -> None:
    """git does not store the sample database, so a new clone has none."""
    from engine.project import load_project

    project = load_project()
    if not project.baseline_path.is_file():
        project.seed()
